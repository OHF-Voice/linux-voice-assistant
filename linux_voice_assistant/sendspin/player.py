"""
Client for the control socket of a Sendspin player (``sendspin-cli``, for example the Music Assistant Local Audio add-on).

The player runs outside LVA, so LVA cannot duck it through mpv. This module talks to it through its control socket:
it reads the status for the media player entity, sends play, pause, stop, volume and mute, and carries out the ducking
commands of the switch in ``ducking.py``: stop the player and start it again (``stop`` mode), lower the volume of the whole
Sendspin group and restore it (``duck`` mode). The switch decides when and how the player is ducked; in ``pulse`` mode it
lowers the sound stream through ``pulse_stream_ducker.py`` instead.

A status loop in its own thread checks the socket and is the only place that decides whether it is connected. The
commands look at that state first: while the socket is not connected they log an error and do not try it. While it is
connected, the loop lets the switch catch up on what is still wanted (a requested ducking, the end of a ducking).
"""

import logging
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

from ..ducking import ducked_volume
from .connection import ConnectionChange, SendspinConnection, poll_interval, update_connection

CONTROL_SOCKET_NAME = "control.sock"

_LOGGER = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 1.0


@dataclass(frozen=True)
class SendspinStatus:
    """
    What the Sendspin player reports.
    :param state: ``playing`` or ``idle`` (paused, stopped, unknown or no server connected, the protocol does not tell them apart).
    :param volume: Group volume 0-100, None if unknown.
    :param muted: Whether the group is muted.
    """

    state: str
    volume: Optional[int]
    muted: bool


class StreamDucker(Protocol):
    """Lowers the sound stream of the player while ducking is requested (``pulse`` mode)."""

    def duck(self) -> None:
        """Lower the stream, also one that starts later."""

    def unduck(self) -> None:
        """Restore the stream."""

    def set_volume(self, volume: float) -> None:
        """
        Set the volume of the ducked stream: it gets the ducked volume of the new volume and is restored to it afterwards.
        :param volume: The new volume before ducking, 1.0 is 100 %.
        """


def parse_status(lines: List[str]) -> SendspinStatus:
    """
    Read the reply of ``status-kv`` (``key=value`` lines after the leading ``ok``).
    :param lines: The reply lines after ``ok``.
    :return: The status. ``state`` is ``playing`` also for ``playing (speed N/1000)``, everything else is ``idle``.
    """
    values: Dict[str, str] = {}
    for line in lines:
        key, separator, value = line.partition("=")
        if separator:
            values[key.strip()] = value.strip()

    state = "playing" if values.get("state", "").startswith("playing") else "idle"
    volume_text = values.get("group_volume", "")
    volume = int(volume_text) if volume_text.isdigit() else None
    return SendspinStatus(state=state, volume=volume, muted=values.get("group_muted") == "1")


class SendspinPlayer:
    """
    Controls a Sendspin player through its control socket.

    The protocol is one request line per connection. The first reply line is ``ok`` or ``error <kind>: <reason>``,
    ``status-kv`` continues with ``key=value`` lines. ``vol`` and ``mute`` address the whole Sendspin **group**.
    All methods are thread-safe and never raise: an unreachable player only means that nothing happens. Whether the socket is
    connected is decided by :meth:`status`, which the status loop of :meth:`start_polling` calls.
    """

    def __init__(self, socket_path: Union[str, Path]) -> None:
        """
        :param socket_path: Path of the control socket of the player (``--control-socket`` of ``sendspin-cli``).
        """
        self._socket_path = str(socket_path)
        self._lock = threading.Lock()
        self._ducked_from: Optional[int] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._connection = SendspinConnection()
        self._on_duck_changed: Optional[Callable[[Optional[int], Optional[int]], None]] = None
        self._recover: Optional[Tuple[int, int]] = None
        # Fraction of the group volume left by the running ducking (``duck`` mode)
        self._duck_factor = 1.0
        self._stopped_by_duck = False

    def set_duck_persistence(self, on_duck_changed: Callable[[Optional[int], Optional[int]], None], saved: Tuple[Optional[int], Optional[int]]) -> None:
        """
        Remember the ducked group volume across restarts (``duck`` mode). A volume saved by an earlier run is restored once the player is reachable.
        :param on_duck_changed: Called with ``(volume before, volume after)`` when ducking starts and with ``(None, None)`` when it ends.
        :param saved: ``(volume before, volume after)`` that an earlier run left behind, ``(None, None)`` if there is none.
        """
        self._on_duck_changed = on_duck_changed
        if saved[0] is not None and saved[1] is not None:
            self._recover = (saved[0], saved[1])

    @property
    def is_ducking(self) -> bool:
        """
        Whether ducking is requested or LVA's ducking is still in effect, in every mode. The group volume of the player is then not the real
        volume: LVA lowered it (``duck``), stopped the player (``stop``), or the player passed the lowered stream on to its group (``pulse``).
        """
        with self._lock:
            return bool(self._duck_owners) or self._ducked_from is not None or self._stopped_by_duck

    @property
    def lowers_volume(self) -> bool:
        """Whether LVA's ducking lowers the group volume of the player right now (``duck`` mode, or the stream in ``pulse`` mode), so the group reports a lowered volume."""
        with self._lock:
            return self._ducked_from is not None or self._stream_ducked

    @property
    def duck_factor(self) -> float:
        """Fraction of the volume that ducking leaves, as asked by the last :meth:`duck` (0.5 by default)."""
        with self._lock:
            return self._duck_factor

    @property
    def is_connected(self) -> bool:
        """Whether the last check of the status loop reached the control socket. False before the first check."""
        return self._connection.connected is True

    @property
    def socket_path(self) -> str:
        """Path of the control socket, for log messages."""
        return self._socket_path

    def start_polling(self, callback: Callable[[Optional[SendspinStatus]], None], refresh_ducking: Callable[[], None]) -> None:
        """
        Check the control socket at once and then once a second (less often while it is unreachable) from a daemon thread,
        and report the status of the player. While the socket is connected, the loop also ends a ducking left behind by an
        earlier run and calls ``refresh_ducking``.
        :param callback: Called with the status, or None while the player is unreachable.
        :param refresh_ducking: Lets the switch catch up on ducking (``Ducking.refresh_sendspin()`` in ``ducking.py``): duck the
            player that started playing while ducking is requested, end a ducking whose owners left while the socket was not connected.
        """
        if self._poll_thread is not None:
            return

        def poll() -> None:
            last: Optional[SendspinStatus] = None
            while True:
                try:
                    if self.is_connected:
                        self._recover_duck()
                        refresh_ducking()
                    status = self.status()
                    if status != last:
                        _LOGGER.debug("Sendspin status: %s", status)
                        last = status
                    callback(status)
                except Exception:  # pylint: disable=broad-exception-caught
                    _LOGGER.exception("Error in Sendspin status callback")
                time.sleep(self._poll_interval())

        self._poll_thread = threading.Thread(target=poll, daemon=True, name="sendspin-poll")
        self._poll_thread.start()

    def status(self) -> Optional[SendspinStatus]:
        """
        Check the control socket and read the status. This is the only call that changes whether the socket counts as connected.
        :return: The status of the player, None if it is unreachable or refused the request.
        """
        with self._lock:
            try:
                lines = self._exchange("status-kv")
            except OSError as err:
                self._update_connection(reachable=False, error=err)
                return None

            self._update_connection(reachable=True, error=None)
            if not lines or lines[0] != "ok":
                _LOGGER.debug("Sendspin player refused 'status-kv': %s", lines[0] if lines else "no reply")
                return None
            return parse_status(lines[1:])

    def play(self) -> None:
        """Start or resume playback."""
        self._send("play")

    def stop(self) -> None:
        """Stop playback."""
        self._send("stop")

    def pause_playback(self) -> None:
        """Pause playback on request of the user."""
        self._send("pause")

    def set_volume(self, percent: int) -> None:
        """
        Set the group volume. While the group or the stream is ducked, ``percent`` is the real volume that is restored afterwards, the group stays ducked relative to it.
        :param percent: Volume 0-100.
        """
        percent = max(0, min(100, percent))
        with self._lock:
            if self._stream_ducked and self._stream_ducker is not None:
                _LOGGER.debug("Sendspin volume %d set while its stream is ducked, the stream gets the ducked volume of it", percent)
                self._stream_ducker.set_volume(percent / 100)
                return

            if self._ducked_from is not None:
                ducked = ducked_volume(percent, self._duck_factor)
                if self._send(f"vol {ducked}"):
                    self._ducked_from = percent
                    self._notify_duck(percent, ducked)
                return

            self._send(f"vol {percent}")

    def set_muted(self, muted: bool) -> None:
        """
        Mute or unmute the group.
        :param muted: True to mute.
        """
        self._send("mute on" if muted else "mute off")

    def current_status(self) -> Optional[SendspinStatus]:
        """
        Read the status for a ducking decision. Does not change whether the socket counts as connected.
        :return: The status, None if the player is unreachable or refused the request.
        """
        with self._lock:
            return self._status()

    def stop_for_duck(self) -> bool:
        """
        Stop the player for a ducking (``stop`` mode), to be started again with :meth:`start_after_duck`.
        :return: True if the player accepted the command.
        """
        with self._lock:
            if not self._send("stop"):
                return False
            self._stopped_by_duck = True
            return True

    def start_after_duck(self) -> None:
        """Start the player again that :meth:`stop_for_duck` stopped."""
        with self._lock:
            if not self._stopped_by_duck:
                return
            self._stopped_by_duck = False
            self._send("play")

    def lower_group_volume(self, volume: int, factor: float) -> bool:
        """
        Lower the group volume for a ducking (``duck`` mode), to be restored with :meth:`restore_group_volume`. The volumes are kept for a restart.
        :param volume: The group volume now, restored afterwards.
        :param factor: Fraction of the volume that is left, 0.0 to 1.0. Also used for a volume set with :meth:`set_volume` while ducked.
        :return: True if the player accepted the command.
        """
        with self._lock:
            ducked = ducked_volume(volume, factor)
            if not self._send(f"vol {ducked}"):
                return False
            _LOGGER.debug("Sendspin group volume ducked from %d to %d, factor %.2f", volume, ducked, factor)
            self._duck_factor = factor
            self._ducked_from = volume
            self._notify_duck(volume, ducked)
            return True

    def restore_group_volume(self) -> None:
        """Set the group volume back that :meth:`lower_group_volume` lowered."""
        with self._lock:
            if self._ducked_from is None:
                return
            volume, self._ducked_from = self._ducked_from, None
            _LOGGER.debug("Sendspin group volume restored to %d", volume)
            self._send(f"vol {volume}")
            self._notify_duck(None, None)

    def _poll_interval(self) -> float:
        """Seconds to wait before the next check: the longer the socket is unreachable, the less often it is tried."""
        return poll_interval(self._connection, time.monotonic())

    def _update_connection(self, reachable: bool, error: Optional[OSError]) -> None:
        """Store the result of a check of the control socket and log when it changes. Expects the lock to be held."""
        self._connection, change = update_connection(self._connection, reachable, time.monotonic())
        if change == ConnectionChange.CONNECTED:
            _LOGGER.info("Sendspin control socket %s is reachable", self._socket_path)
        elif change == ConnectionChange.LOST:
            _LOGGER.critical(
                "Sendspin control socket %s is not reachable (%s). Check that the player runs, that the socket is mounted and that it belongs to the user of LVA",
                self._socket_path,
                error,
            )
        elif change == ConnectionChange.STILL_LOST:
            _LOGGER.debug("Sendspin control socket %s is still not reachable (%s)", self._socket_path, error)

    def _status(self) -> Optional[SendspinStatus]:
        """Read the status. Expects the lock to be held."""
        reply = self._request("status-kv")
        if reply is None:
            return None
        return parse_status(reply[1:])

    def _notify_duck(self, volume_from: Optional[int], volume_to: Optional[int]) -> None:
        if self._on_duck_changed is not None:
            self._on_duck_changed(volume_from, volume_to)

    def _recover_duck(self) -> None:
        """Restore the group volume of a ducking that an earlier run did not finish, once the player answers."""
        with self._lock:
            if self._recover is None:
                return

            status = self._status()
            if status is None or status.volume is None:
                return

            volume_from, volume_to = self._recover
            self._recover = None
            if status.volume == volume_to and status.volume != volume_from:
                _LOGGER.warning("Restoring the Sendspin group volume to %d, an earlier run left it ducked at %d", volume_from, volume_to)
                self._send(f"vol {volume_from}")
            else:
                _LOGGER.debug("Not restoring the Sendspin group volume: it is %d, an earlier run ducked it from %d to %d", status.volume, volume_from, volume_to)
            self._notify_duck(None, None)

    def _send(self, command: str) -> bool:
        """
        Send a command if the control socket is connected, otherwise log an error and do not try it.
        :return: True if the player accepted the command.
        """
        if not self.is_connected:
            _LOGGER.error("Sendspin command '%s' not sent: the control socket %s is not connected", command, self._socket_path)
            return False
        return self._request(command) is not None

    def _request(self, command: str) -> Optional[List[str]]:
        """
        Send one request. A failure is logged but does not change whether the socket counts as connected, the status loop decides that.
        :return: The reply lines starting with ``ok``, or None if the player is unreachable or refused the command.
        """
        try:
            lines = self._exchange(command)
        except OSError as err:
            _LOGGER.warning("Sendspin request '%s' failed: the control socket %s is not reachable (%s)", command, self._socket_path, err)
            return None

        if command != "status-kv":
            _LOGGER.debug("Sendspin command '%s' -> %s", command, lines[0] if lines else "no reply")
        if not lines or lines[0] != "ok":
            _LOGGER.debug("Sendspin player refused '%s': %s", command, lines[0] if lines else "no reply")
            return None

        return lines

    def _exchange(self, command: str) -> List[str]:
        """
        Send one request line and read the reply.
        :return: The reply lines.
        :raises OSError: If the socket cannot be opened or the player does not answer within the timeout.
        """
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(_TIMEOUT_SECONDS)
            sock.connect(self._socket_path)
            sock.sendall(f"{command}\n".encode("utf-8"))

            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)

        return b"".join(chunks).decode("utf-8", errors="replace").splitlines()
