"""
Recording from the microphone and detecting a microphone that stopped delivering audio.

``ReconnectingRecorder`` reopens the recording stream when the audio server reports it as failed. soundcard only
raises an error in that case. A stream that stays connected but gets no data (for example a suspended source) blocks
the read in the audio thread for good, and the assistant stays online without hearing anything (issue #669). The
recorder reports every wait for the microphone through ``MicrophoneActivity``, and ``watch_microphone()`` checks this
from the event loop.

The watchdog counts its own checks instead of comparing clock times, so a process that was frozen as a whole
(``docker pause``, a stopped debugger) is not taken for a stuck microphone.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

import numpy as np
import soundcard as sc

_LOGGER = logging.getLogger(__name__)

MIC_RETRY_DELAY_SECONDS = 2.0
CHECK_INTERVAL_SECONDS = 5.0
STALL_TIMEOUT_SECONDS = 10.0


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
            self._mic = sc.get_microphone(mic_id)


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
