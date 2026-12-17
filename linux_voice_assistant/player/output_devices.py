"""Audio output devices as mpv reports them, for the startup check of the output device options.

mpv accepts an unknown ``--audio-device`` without an error and plays nothing, so LVA checks the names at startup.
To list the devices, mpv opens a client of every audio driver it knows (PipeWire, PulseAudio, ALSA, ...). This
sometimes did not return in the end-to-end tests, and LVA then hung at startup without any log line. The list is
therefore read in a thread of its own with a time limit, and every step is logged at debug level together with mpv's
own log, so a hang shows which step did not finish.
"""

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

_LOGGER = logging.getLogger(__name__)

OUTPUT_DEVICE_LIST_TIMEOUT_SECONDS = 20.0

OutputDevice = Dict[str, str]
"""One entry of mpv's ``audio-device-list``, with the keys ``name`` and ``description``."""


@dataclass(frozen=True)
class OutputDeviceList:
    """Result of :py:func:`list_output_devices`."""

    devices: Optional[List[OutputDevice]]
    """The devices, None if mpv did not report them in time or failed."""

    step: str
    """Last step that was reached, names the step that hung when ``devices`` is None."""


def output_device_exists(device: str, devices: List[OutputDevice]) -> bool:
    """
    Check whether mpv knows the given output device.
    :param device: Device name as passed to --audio-output-device, a bare driver name like "pulse" matches any "pulse/..." device.
    :param devices: Devices from :py:func:`list_output_devices`.
    """
    names = [entry["name"] for entry in devices]
    return device in names or any(name.startswith(f"{device}/") for name in names)


def list_output_devices(create_player: Callable[..., Any], timeout: float = OUTPUT_DEVICE_LIST_TIMEOUT_SECONDS) -> OutputDeviceList:
    """
    Ask mpv for its audio output devices, waiting at most ``timeout`` seconds.
    :param create_player: ``mpv.MPV``, called with keyword options and ``log_handler``.
    :param timeout: Seconds to wait for the list.

    The mpv instance is terminated afterwards in the same thread; the caller does not wait for that. A thread that
    hangs stays behind as a daemon thread.
    """
    reader = _DeviceListReader(create_player)
    thread = threading.Thread(target=reader.run, name="mpv-output-devices", daemon=True)
    started = time.monotonic()
    thread.start()
    if not reader.done.wait(timeout):
        _LOGGER.warning("mpv did not list the audio output devices within %.1f s (hung at step: %s)", timeout, reader.step)
        return OutputDeviceList(devices=None, step=reader.step)
    if reader.devices is not None:
        _LOGGER.debug("mpv listed %d audio output devices in %.2f s: %s", len(reader.devices), time.monotonic() - started, [entry["name"] for entry in reader.devices])
    return OutputDeviceList(devices=reader.devices, step=reader.finished_step)


class _DeviceListReader:
    """Reads the device list in its own thread and records how far it got."""

    def __init__(self, create_player: Callable[..., Any]) -> None:
        self._create_player = create_player
        self.done = threading.Event()
        self.devices: Optional[List[OutputDevice]] = None
        self.step = "not started"
        self.finished_step = self.step

    def run(self) -> None:
        """Create the mpv instance, read the list, report it, then terminate the instance."""
        player = None
        try:
            self._enter("create mpv instance")
            player = self._create_player(audio_display=False, video=False, log_handler=_log_mpv_message, loglevel="v")
            self._enter("read audio-device-list")
            self.devices = [dict(entry) for entry in player.audio_device_list]
            self._enter("list read")
        except Exception:  # pylint: disable=broad-exception-caught
            _LOGGER.exception("mpv failed to list the audio output devices (step: %s)", self.step)
        finally:
            self.finished_step = self.step
            self.done.set()
        if player is not None:
            self._enter("terminate mpv instance")
            started = time.monotonic()
            player.terminate()
            _LOGGER.debug("mpv instance for the device list terminated in %.2f s", time.monotonic() - started)

    def _enter(self, step: str) -> None:
        self.step = step
        _LOGGER.debug("Output device list: %s", step)


def _log_mpv_message(level: str, prefix: str, text: str) -> None:
    """Pass a log message of the device list's mpv instance on to the debug log."""
    _LOGGER.debug("mpv [%s] %s: %s", level, prefix, text.rstrip())
