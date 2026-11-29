"""
Recording from the microphone.

``ReconnectingRecorder`` reopens the recording stream when the audio server reports it as failed, so a suspended,
replugged or restarted audio device does not leave the assistant deaf.
"""

import logging
import time
from typing import Any

import numpy as np
import soundcard as sc

_LOGGER = logging.getLogger(__name__)

MIC_RETRY_DELAY_SECONDS = 2.0


class ReconnectingRecorder:
    """Microphone recorder that reopens its stream when the audio server reports a failure."""

    def __init__(self, mic, n_channels: int, block_size: int) -> None:
        """
        :param mic: soundcard microphone to record from.
        :param n_channels: Number of channels to record.
        :param block_size: Frames per recorded block.
        """
        self._mic = mic
        self._n_channels = n_channels
        self._block_size = block_size
        self._recorder: Any = None

    def __enter__(self) -> "ReconnectingRecorder":
        self._open()
        return self

    def __exit__(self, *exc_info) -> None:
        self._close()

    def record(self, frames: int) -> np.ndarray:
        """
        Record a block, reopening the microphone stream if it failed.
        :param frames: Number of frames to record.
        """
        try:
            return self._recorder.record(frames)  # type: ignore[no-any-return]
        except RuntimeError as err:
            self._recover(err)
            return self._recorder.record(frames)  # type: ignore[no-any-return]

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
