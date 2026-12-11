"""
Recording from the microphone and detecting a microphone that stopped delivering audio.

``ReconnectingRecorder`` reopens the recording stream when the audio server reports it as failed. soundcard only
raises an error in that case. A stream that stays connected but gets no data (for example a suspended source) blocks
the read in the audio thread for good, and the assistant stays online without hearing anything (issue #669). The
recorder reports every wait for the microphone through ``MicrophoneActivity``, and ``watch_microphone()`` checks this
from the event loop.

The watchdog counts its own checks instead of comparing clock times, so a process that was frozen as a whole
(``docker pause``, a stopped debugger) is not taken for a stuck microphone.

The audio server offers two kinds of input devices: real microphones and monitor sources, which record what a speaker
plays. soundcard's ``default_microphone()`` also returns a monitor source, for example when no microphone is
connected, and LVA would then listen to its own speaker (issue #671). ``select_default_microphone()`` never chooses
a monitor as default, ``find_input_device()`` still finds one chosen by name, and ``input_device_lines()`` lists the
two kinds separately. The caller does the lookups in the audio server and passes the devices in.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Optional, Union

import numpy as np
import soundcard as sc

_LOGGER = logging.getLogger(__name__)

MIC_RETRY_DELAY_SECONDS = 2.0
CHECK_INTERVAL_SECONDS = 5.0
STALL_TIMEOUT_SECONDS = 10.0


MicrophoneLookup = Callable[..., Any]
"""soundcard's ``get_microphone(id, include_loopback=...)``: returns the device or raises ``IndexError``."""


@dataclass(frozen=True)
class InputDevices:
    """Input devices of the audio server, split by kind."""

    microphones: tuple
    """Devices that record from a microphone or another real input."""
    monitors: tuple
    """Monitor sources, which record what a speaker plays."""


def is_monitor(device: Any) -> bool:
    """
    Tell whether an input device is a monitor source.
    :param device: soundcard microphone.
    """
    return bool(getattr(device, "isloopback", False))


def split_input_devices(devices: Iterable[Any]) -> InputDevices:
    """
    Split input devices into microphones and monitor sources, keeping their order.
    :param devices: soundcard microphones, including monitor sources (``all_microphones(include_loopback=True)``).
    """
    devices = list(devices)
    return InputDevices(
        microphones=tuple(device for device in devices if not is_monitor(device)),
        monitors=tuple(device for device in devices if is_monitor(device)),
    )


def input_device_lines(devices: InputDevices) -> List[str]:
    """
    Describe the input devices for the device list and for error messages, microphones first.
    :param devices: Input devices of the audio server.
    """
    lines = ["Microphones:"]
    lines += _device_lines(devices.microphones)
    lines.append("Monitor sources (record what a speaker plays, only used when chosen with --audio-input-device):")
    lines += _device_lines(devices.monitors)
    return lines


def find_input_device(requested: Union[str, int], lookup: MicrophoneLookup, required: bool = True) -> Optional[Any]:
    """
    Find the input device given with ``--audio-input-device``, microphones first, then monitor sources.
    :param requested: Device id, name or part of a name.
    :param lookup: soundcard's ``get_microphone``.
    :param required: False if the assistant can run without a microphone (``--output-only``).
    :return: The device, or None if neither a microphone nor a monitor source matches. None is logged as an error,
        or as a warning if no microphone is required.

    Microphones are searched first, so a part of a name that matches a microphone and a monitor source (for example
    ``Built-in Audio``) keeps choosing the microphone. A matching monitor source is used with a warning in the log.
    """
    for include_monitors in (False, True):
        try:
            device = lookup(requested, include_loopback=include_monitors)
        except IndexError:
            continue
        except TypeError:
            # soundcard's PulseAudio backend matches with `if id in name`, which raises TypeError for a non-string
            # request. That is no match, not a crash: a number is not a device name.
            continue
        if is_monitor(device):
            _LOGGER.warning("Input device %r is the monitor source '%s': it records what a speaker plays, not a microphone", requested, device.name)
        else:
            _LOGGER.debug("Input device %r matched microphone '%s'", requested, device.name)
        return device
    _log_no_microphone(f"input device {requested!r} matches neither a microphone nor a monitor source", required)
    return None


def select_default_microphone(default: Optional[Any], devices: InputDevices, required: bool = True) -> Optional[Any]:
    """
    Choose the microphone to use without ``--audio-input-device``. Monitor sources are never chosen.
    :param default: Default input of the audio server (soundcard's ``default_microphone()``), None if it has none.
    :param devices: Input devices of the audio server.
    :param required: False if the assistant can run without a microphone (``--output-only``).
    :return: The default input if it is a microphone, otherwise the first microphone, or None if there is no
        microphone. None is logged as an error, or as a warning if no microphone is required.
    """
    if default is not None and not is_monitor(default):
        _LOGGER.debug("Using the default input '%s' as microphone", default.name)
        return default
    if devices.microphones:
        microphone = devices.microphones[0]
        if default is None:
            _LOGGER.debug("The audio server reports no default input, using the first microphone '%s'", microphone.name)
        else:
            _LOGGER.warning(
                "The default input '%s' is a monitor source (it records what a speaker plays) and is not used, using the first microphone '%s' instead",
                default.name,
                microphone.name,
            )
        return microphone
    _log_no_microphone(f"the audio server offers no microphone ({len(devices.monitors)} monitor sources, used only with --audio-input-device)", required)
    return None


class MicrophoneActivity:
    """
    Tells the watchdog which microphone read is pending.

    Written by the audio thread, read by the event loop. The pending read is kept in a single attribute, so a reader
    never sees a half-written state.
    """

    def __init__(self) -> None:
        self._reads = 0
        self._pending_read: Optional[int] = None

    def start_read(self) -> None:
        """Call before waiting for the microphone (opening the stream or reading a block)."""
        self._reads += 1
        self._pending_read = self._reads

    def finish_read(self) -> None:
        """Call when the wait for the microphone is over, with or without audio."""
        self._pending_read = None

    @property
    def pending_read(self) -> Optional[int]:
        """Number of the read the audio thread is waiting for, or None while it does not wait."""
        return self._pending_read


class ReconnectingRecorder:
    """Microphone recorder that reopens its stream when the audio server reports a failure."""

    def __init__(self, mic, n_channels: int, block_size: int, activity: MicrophoneActivity) -> None:
        """
        :param mic: soundcard microphone to record from.
        :param n_channels: Number of channels to record.
        :param block_size: Frames per recorded block.
        :param activity: Receives every wait for the microphone (opening, reading, reconnecting).
        """
        self._mic = mic
        self._n_channels = n_channels
        self._block_size = block_size
        self._activity = activity
        self._recorder: Any = None

    def __enter__(self) -> "ReconnectingRecorder":
        self._activity.start_read()
        try:
            self._open()
        finally:
            self._activity.finish_read()
        return self

    def __exit__(self, *exc_info) -> None:
        self._close()

    def record(self, frames: int) -> np.ndarray:
        """
        Record a block, reopening the microphone stream if it failed.
        :param frames: Number of frames to record.
        """
        self._activity.start_read()
        try:
            return self._recorder.record(frames)  # type: ignore[no-any-return]
        except RuntimeError as err:
            self._recover(err)
            return self._recorder.record(frames)  # type: ignore[no-any-return]
        finally:
            self._activity.finish_read()

    def _open(self) -> None:
        self._recorder = self._mic.recorder(samplerate=16000, channels=self._n_channels, blocksize=self._block_size)
        self._recorder.__enter__()  # pylint: disable=unnecessary-dunder-call

    def _close(self) -> None:
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            try:
                recorder.__exit__(None, None, None)
            except Exception:  # pylint: disable=broad-except
                _LOGGER.debug("Ignoring error while closing failed microphone stream", exc_info=True)

    def _recover(self, err: Exception) -> None:
        """
        Reopen the microphone stream immediately and, if that fails, once more after a short delay.
        :param err: Error that interrupted recording.
        """
        name = getattr(self._mic, "name", self._mic)
        _LOGGER.error(
            "Recording from microphone '%s' failed: %s. The device may have been suspended, unplugged or the audio server restarted. Trying to reconnect...",
            name,
            err,
        )
        last_err: Exception = err
        for attempt in (1, 2):
            if attempt == 2:
                time.sleep(MIC_RETRY_DELAY_SECONDS)
            self._close()
            try:
                self._refresh_mic()
                self._open()
                _LOGGER.info("Microphone '%s' reconnected (attempt %d)", name, attempt)
                return
            except Exception as open_err:  # pylint: disable=broad-except
                last_err = open_err
                _LOGGER.warning("Reconnecting microphone '%s' failed (attempt %d): %s", name, attempt, open_err)

        self._close()
        raise RuntimeError(f"Microphone '{name}' did not recover after 2 reconnect attempts: {last_err}") from last_err

    def _refresh_mic(self) -> None:
        """Look up the microphone again, because the device object can be stale after a suspend or replug."""
        mic_id = getattr(self._mic, "id", None)
        if mic_id is not None:
            self._mic = sc.get_microphone(mic_id, include_loopback=True)


@dataclass(frozen=True)
class MicrophoneCheck:
    """Result of one watchdog check."""

    pending_read: Optional[int] = None
    """Read that was pending at this check, None if the audio thread was not waiting."""
    checks: int = 0
    """Number of earlier checks in a row that saw the same read pending."""

    def waited_seconds(self, interval: float) -> float:
        """
        How long the read has been seen pending, counted in watchdog checks.
        :param interval: Seconds between two checks.
        """
        return self.checks * interval


def check_microphone(previous: MicrophoneCheck, pending_read: Optional[int]) -> MicrophoneCheck:
    """
    Compare the pending read with the previous check.
    :param previous: Result of the previous check.
    :param pending_read: Read the audio thread is waiting for now, None if it does not wait.
    :return: The count goes up only if the same read is still pending, any other case starts again at 0.
    """
    if pending_read is None or pending_read != previous.pending_read:
        return MicrophoneCheck(pending_read=pending_read, checks=0)
    return MicrophoneCheck(pending_read=pending_read, checks=previous.checks + 1)


def is_microphone_stalled(check: MicrophoneCheck, interval: float, timeout: float) -> bool:
    """
    Decide whether the microphone counts as stalled.
    :param check: Result of the latest check.
    :param interval: Seconds between two checks.
    :param timeout: Seconds a single read may stay pending.
    """
    return check.pending_read is not None and check.waited_seconds(interval) >= timeout


async def watch_microphone(
    activity: MicrophoneActivity,
    microphone_name: str,
    on_stall: Callable[[], None],
    interval: float = CHECK_INTERVAL_SECONDS,
    timeout: float = STALL_TIMEOUT_SECONDS,
) -> None:
    """
    Check the microphone every ``interval`` seconds and call ``on_stall`` once when a read stays pending too long.
    :param activity: Activity reported by the audio thread.
    :param microphone_name: Name of the microphone for the log.
    :param on_stall: Called when the microphone stalled. The watchdog stops afterwards.
    :param interval: Seconds between two checks.
    :param timeout: Seconds a single read may stay pending.

    A read counts as pending from the first check that sees it, so a stall is detected between ``timeout`` and
    ``timeout + interval`` seconds after the read started.
    """
    _LOGGER.debug("Microphone watchdog started for '%s' (check every %.1f s, timeout %.1f s)", microphone_name, interval, timeout)
    check = MicrophoneCheck()
    while True:
        await asyncio.sleep(interval)
        check = check_microphone(check, activity.pending_read)
        if is_microphone_stalled(check, interval, timeout):
            _LOGGER.error(
                "No audio from microphone '%s' for at least %.1f s (timeout %.1f s). The device or the audio server stopped delivering audio without reporting an error. "
                "Exiting so that Docker or systemd restarts the assistant",
                microphone_name,
                check.waited_seconds(interval),
                timeout,
            )
            on_stall()
            return


def _device_lines(devices: tuple) -> List[str]:
    if not devices:
        return ["  (none)"]
    return [f"  [{idx}] {device.name}" for idx, device in enumerate(devices)]


def _log_no_microphone(reason: str, required: bool) -> None:
    if required:
        _LOGGER.error("No microphone found: %s. Exiting so that Docker or systemd tries again", reason)
    else:
        _LOGGER.warning("No microphone found: %s. Running without a microphone (output only): no wake word and no stop word", reason)
