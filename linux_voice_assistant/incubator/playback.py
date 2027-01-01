"""
Playing the audio the Voice Incubator app sends (``AUDIO_OUT``).

The app does not send a URL like Home Assistant, it streams raw PCM and paces itself by TCP backpressure: the satellite reads the
socket no faster than it can play. :class:`PcmPlayer` is that bounded buffer. A worker thread takes the audio from it and writes it to a
:class:`PcmSink`, which blocks until the audio is taken over by the sound server, so a full buffer holds the writer (and with it the
socket) back.
"""

import asyncio
import logging
import math
import threading
import time
from typing import Any, Callable, Optional, Protocol

import numpy as np

from .protocol import MAX_PAYLOAD, SAMPLE_RATE, SAMPLE_WIDTH

_LOGGER = logging.getLogger(__name__)

BUFFER_SECONDS = 1.0
"""How much audio the buffer holds, at the highest output rate, before :meth:`PcmPlayer.write` waits."""

OUTPUT_BUFFER_BYTES = int(BUFFER_SECONDS * SAMPLE_RATE * SAMPLE_WIDTH)
"""What ``HELLO`` says about the buffer: a second of 16 kHz audio."""

_BLOCK_SIZE = 1024
_DRAIN_MARGIN_SECONDS = 0.05
_MAX_LATENCY_SECONDS = 2.0
_DATA, _END, _FLUSH, _STOP = "data", "end", "flush", "stop"


class PcmSink(Protocol):
    """Where the audio goes. Used from one thread only."""

    def open(self) -> None:
        """Open the output for a stream. Raises if it cannot be opened."""

    def write(self, pcm: bytes) -> None:
        """Write 16-bit mono PCM at the rate the sink was made for. Blocks until the sound server has taken it."""

    def close(self, drain: bool = True) -> None:
        """
        Close the output.
        :param drain: Wait until what was written has been heard, False drops what can still be dropped.
        """


class PlayheadClock:
    """
    When the audio that was written to the sound server has been heard, if the sound server plays it at the speed of time. The sound
    server takes audio faster than it plays it, and ``soundcard`` does not wait for it when a stream is closed.
    """

    def __init__(self) -> None:
        self._ends_at = 0.0

    def wrote(self, seconds: float, now: float) -> None:
        """
        Audio was handed to the sound server.
        :param seconds: Duration of the audio.
        :param now: The time, from a monotonic clock.
        """
        self._ends_at = max(self._ends_at, now) + seconds

    def remaining(self, now: float) -> float:
        """
        How long it takes until everything written has been played.
        :param now: The time, from the same clock.
        """
        return max(0.0, self._ends_at - now)


class PcmPlayer:  # pylint: disable=too-many-instance-attributes
    """
    A bounded buffer between the connection to the app and the sound output. Streams are played one after the other; a stream is the
    audio from the first ``AUDIO_OUT`` to ``AUDIO_OUT_END``.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        sink_factory: Callable[[int], PcmSink],
        on_started: Callable[[], None],
        on_drained: Callable[[], None],
        max_sample_rate: int = SAMPLE_RATE,
        buffer_frames: Optional[int] = None,
    ) -> None:
        """
        :param loop: The event loop the connection runs on. Both callbacks are called on it.
        :param sink_factory: Makes the output of one stream, for the sample rate it is given.
        :param on_started: Called when the audio of a stream starts to play.
        :param on_drained: Called when a stream that was ended has been played completely, also when there was nothing to play.
        :param max_sample_rate: The highest rate a stream can come in, which sets how many frames make a second of audio.
        :param buffer_frames: How many frames the buffer holds before :meth:`write` waits, by default about :data:`BUFFER_SECONDS`.
        """
        self._loop = loop
        self._sink_factory = sink_factory
        self._on_started = on_started
        self._on_drained = on_drained
        self._buffer_frames = buffer_frames or math.ceil(BUFFER_SECONDS * max_sample_rate * SAMPLE_WIDTH / MAX_PAYLOAD)
        self._sample_rate = SAMPLE_RATE
        self._odd_byte = b""
        self._queue: Optional["asyncio.Queue[Any]"] = None
        self._generation = 0
        self._thread: Optional[threading.Thread] = None

    @property
    def sample_rate(self) -> int:
        """The rate of the audio that is written now."""
        return self._sample_rate

    def set_sample_rate(self, sample_rate: int) -> None:
        """
        Play the streams that follow at another rate. A stream that is playing keeps its rate.
        :param sample_rate: Samples per second.
        """
        self._sample_rate = sample_rate

    def start(self) -> None:
        """Start the worker. Call it on the event loop."""
        self._queue = asyncio.Queue(maxsize=self._buffer_frames)
        self._thread = threading.Thread(target=self._run, name="incubator-playback", daemon=True)
        self._thread.start()

    async def write(self, pcm: bytes) -> None:
        """
        Add audio to the stream. Waits while the buffer is full, which is what holds the socket back.
        :param pcm: Raw PCM audio. A sample that is split between two frames is put together again.
        """
        assert self._queue is not None
        data = self._odd_byte + pcm
        self._odd_byte = data[-1:] if len(data) % SAMPLE_WIDTH else b""
        if self._odd_byte:
            data = data[:-1]
        if data:
            await self._queue.put((_DATA, self._generation, (self._sample_rate, data)))

    async def end_stream(self) -> None:
        """The stream is complete. ``on_drained`` is called when it has been played."""
        assert self._queue is not None
        self._odd_byte = b""
        await self._queue.put((_END, self._generation, None))

    def abort(self) -> None:
        """Drop everything that was not played yet and stop the output now. Call it on the event loop."""
        assert self._queue is not None
        self._odd_byte = b""
        self._generation += 1
        self._empty_queue()
        self._queue.put_nowait((_FLUSH, self._generation, None))

    def stop(self) -> None:
        """Stop the worker without playing what is left. Call it on the event loop."""
        if self._queue is None:
            return
        self._generation += 1
        self._empty_queue()
        self._queue.put_nowait((_STOP, self._generation, None))

    def _empty_queue(self) -> None:
        assert self._queue is not None
        while not self._queue.empty():
            self._queue.get_nowait()

    def _started(self, generation: int) -> None:
        """Runs on the event loop: a stream began to play, unless it was aborted meanwhile."""
        if generation == self._generation:
            self._on_started()

    def _drained(self, generation: int) -> None:
        """Runs on the event loop: a stream was played to its end, unless it was aborted meanwhile."""
        if generation == self._generation:
            self._on_drained()

    def _run(self) -> None:
        """Worker thread: play what the buffer holds."""
        assert self._queue is not None
        sink: Optional[PcmSink] = None
        sink_rate = 0
        # The output of this stream could not be opened or broke: the rest of the stream is dropped, but its end is still answered
        failed = False
        while True:
            try:
                kind, generation, payload = asyncio.run_coroutine_threadsafe(self._queue.get(), self._loop).result()
            except Exception:  # pylint: disable=broad-except
                # The loop is gone, nothing can be played any more
                break
            if kind == _STOP:
                _close(sink, drain=False)
                break
            if kind == _FLUSH:
                _close(sink, drain=False)
                sink, failed = None, False
                continue
            if generation != self._generation:
                continue
            if kind == _END:
                _close(sink, drain=not failed)
                sink, failed = None, False
                self._loop.call_soon_threadsafe(self._drained, generation)
                continue
            if failed:
                continue
            sample_rate, pcm = payload
            if sink is None:
                sink = self._open_sink(sample_rate)
                if sink is None:
                    failed = True
                    continue
                sink_rate = sample_rate
                self._loop.call_soon_threadsafe(self._started, generation)
            elif sample_rate != sink_rate:
                _LOGGER.warning("The output rate changed from %s to %s Hz inside a stream, the audio is played at the old rate", sink_rate, sample_rate)
            try:
                sink.write(pcm)
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Cannot play audio, the rest of this stream is dropped")
                _close(sink, drain=False)
                sink, failed = None, True

    def _open_sink(self, sample_rate: int) -> Optional[PcmSink]:
        """Open the output for a new stream, None if that fails."""
        try:
            sink = self._sink_factory(sample_rate)
            sink.open()
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Cannot open the audio output, the audio of this stream is dropped")
            return None
        return sink


class SoundcardSink:
    """The sound server through the ``soundcard`` library, which LVA already uses for the microphone."""

    def __init__(self, speaker: Optional[str], sample_rate: int, volume: Callable[[], float]) -> None:
        """
        :param speaker: Name or id of the output device, None for the default one.
        :param sample_rate: Rate of the audio that is written. The sound server converts it to what the device does.
        :param volume: LVA's volume (0.0 to 1.0) at the moment audio is written, or 1.0 if the sound server holds the volume.
        """
        self._speaker = speaker
        self._sample_rate = sample_rate
        self._volume = volume
        self._player: Any = None
        self._playhead = PlayheadClock()

    def open(self) -> None:
        """Open a mono stream on the output device."""
        import soundcard as sc  # pylint: disable=import-outside-toplevel

        speaker = sc.get_speaker(self._speaker) if self._speaker else sc.default_speaker()
        _LOGGER.debug("Opening audio output: %s at %s Hz", speaker.name, self._sample_rate)
        self._player = speaker.player(samplerate=self._sample_rate, channels=1, blocksize=_BLOCK_SIZE)
        self._player.__enter__()  # pylint: disable=unnecessary-dunder-call

    def write(self, pcm: bytes) -> None:
        """
        Play audio at LVA's volume.
        :param pcm: 16-bit mono PCM.
        """
        samples = np.frombuffer(pcm[: len(pcm) - len(pcm) % SAMPLE_WIDTH], dtype="<i2").astype(np.float32)
        samples *= max(0.0, min(1.0, self._volume())) / 32768.0
        self._player.play(samples)
        self._playhead.wrote(len(samples) / self._sample_rate, time.monotonic())

    def close(self, drain: bool = True) -> None:
        """
        Close the stream.
        :param drain: Wait for what the sound server still holds. ``play()`` returns before the audio has been heard, and leaving the
            stream does not wait for it.
        """
        player, self._player = self._player, None
        if player is None:
            return
        if drain:
            time.sleep(self._remaining_seconds(player))
        player.__exit__(None, None, None)

    def _remaining_seconds(self, player: Any) -> float:
        """How long the audio that is still in the sound server needs, whichever of the two estimates is longer, plus a margin."""
        remaining = self._playhead.remaining(time.monotonic())
        try:
            remaining = max(remaining, min(float(player.latency), _MAX_LATENCY_SECONDS))
        except Exception:  # pylint: disable=broad-except
            _LOGGER.debug("The latency of the audio output is not known, waiting for the playhead only")
        return remaining + _DRAIN_MARGIN_SECONDS


def speaker_for_mpv_device(device: Optional[str]) -> Optional[str]:
    """
    The output device for ``soundcard`` from the mpv device name of ``--audio-output-device``.
    :param device: Name as mpv knows it, for example ``pulse/alsa_output.usb-Jabra`` or ``pipewire/<sink>``, None for the default.
    :return: The sink name, None for the default output (or for a device that is not a sound server sink).
    """
    if not device:
        return None
    for prefix in ("pulse/", "pipewire/"):
        if device.startswith(prefix):
            return device[len(prefix) :] or None
    _LOGGER.debug("The incubator plays on the default output: %s is not a PulseAudio or PipeWire device", device)
    return None


def _close(sink: Optional[PcmSink], drain: bool) -> None:
    """Close a sink that may not exist."""
    if sink is None:
        return
    try:
        sink.close(drain=drain)
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Cannot close the audio output")
