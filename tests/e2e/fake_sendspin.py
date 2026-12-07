"""
Fake Sendspin player of the end-to-end tests: a control socket that answers like ``sendspin-cli``, and its sound stream.

The control socket reports a playing player and records the commands LVA sends, so a test can follow how LVA ducks it.
The sound stream is separate: a test of the duck mode ``pulse`` starts it, so the sound server has a stream with the
application name of ``sendspin-cli`` that LVA can lower.
"""

import socket
import subprocess
import threading
from pathlib import Path
from typing import List, Optional

import numpy as np

from .audio import SAMPLE_RATE, SPEAKER_SINK

APPLICATION_NAME = "sendspin-cli"

#: Frequency of the tone of the stream, apart from the tones of tests/e2e/generate_fixtures.py
STREAM_TONE_HZ = 700

_STREAM_AMPLITUDE = 8000


class FakeSendspinPlayer:
    """Unix socket server at ``<directory>/control.sock`` that answers ``status-kv`` and accepts every other command with ``ok``."""

    def __init__(self, directory: Path, volume: int = 80) -> None:
        """
        :param directory: Directory for ``control.sock``, passed to LVA as ``--sendspin-control-dir``.
        :param volume: Group volume reported until LVA sets another one with ``vol``.
        """
        self.directory = directory
        self.volume = volume
        self._requests: List[str] = []
        self._lock = threading.Lock()
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._thread = threading.Thread(target=self._serve, daemon=True, name="fake-sendspin")

    def start(self) -> None:
        self._server.bind(str(self.directory / "control.sock"))
        self._server.listen(8)
        self._thread.start()

    def stop(self) -> None:
        self._server.close()

    @property
    def polled(self) -> bool:
        """Whether LVA has asked for the status at least once."""
        with self._lock:
            return "status-kv" in self._requests

    def commands(self) -> List[str]:
        """The commands LVA sent, without the status requests."""
        with self._lock:
            return [request for request in self._requests if request != "status-kv"]

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self._server.accept()
            except OSError:
                return
            with connection:
                request = connection.makefile().readline().strip()
                with self._lock:
                    self._requests.append(request)
                    if request.startswith("vol "):
                        self.volume = int(request.split()[1])
                    reply = "ok\n"
                    if request == "status-kv":
                        reply += f"version=1\nstate=playing\ngroup_volume={self.volume}\ngroup_muted=0\n"
                connection.sendall(reply.encode())


class FakeSendspinStream:
    """
    Endless tone played on the virtual speaker as a stream with the application name ``sendspin-cli``, like the player plays music.

    ``pacat --client-name`` sets ``application.name``, which LVA uses to find the stream. The stream starts at 100 %, so a
    volume the sound server remembers for the application (stream-restore) does not change the start of a test.
    """

    def __init__(self) -> None:
        self._process: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._running = threading.Event()

    def start(self) -> None:
        # pylint: disable-next=consider-using-with
        self._process = subprocess.Popen(
            [
                "pacat",
                "--playback",
                f"--client-name={APPLICATION_NAME}",
                f"--device={SPEAKER_SINK}",
                "--format=s16le",
                f"--rate={SAMPLE_RATE}",
                "--channels=1",
                "--volume=65536",
                "--latency-msec=50",
            ],
            stdin=subprocess.PIPE,
        )
        self._running.set()
        self._thread = threading.Thread(target=self._feed, daemon=True, name="fake-sendspin-stream")
        self._thread.start()

    def stop(self) -> None:
        """End the stream. The feeding thread ends with the broken pipe."""
        self._running.clear()
        if self._process is not None:
            self._process.kill()
            self._process.wait()
            self._process = None
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _feed(self) -> None:
        assert self._process is not None and self._process.stdin is not None
        stdin = self._process.stdin
        # One second holds a whole number of periods, so the repeated chunk is a continuous tone.
        chunk = (_STREAM_AMPLITUDE * np.sin(2 * np.pi * STREAM_TONE_HZ * np.arange(SAMPLE_RATE) / SAMPLE_RATE)).astype("<i2").tobytes()
        while self._running.is_set():
            try:
                stdin.write(chunk)
                stdin.flush()
            except (BrokenPipeError, ValueError, OSError):
                return
