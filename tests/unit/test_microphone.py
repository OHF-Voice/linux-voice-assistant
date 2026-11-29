"""Unit tests for microphone.py: reconnecting recorder."""

import sys
from unittest.mock import MagicMock

import numpy as np
import pytest


@pytest.fixture
def microphone(monkeypatch):
    """The microphone module with a fresh soundcard mock, because importing soundcard connects to PulseAudio, which is absent on CI runners."""
    monkeypatch.setitem(sys.modules, "soundcard", MagicMock())
    from linux_voice_assistant import microphone as module

    monkeypatch.setattr(module, "sc", MagicMock())
    return module


def make_audio_chunk(samples: int = 1024, value: float = 0.0) -> np.ndarray:
    return np.full(samples, value, dtype=np.float32)


# ---------------------------------------------------------------------------
# ReconnectingRecorder: recovery from a failed microphone stream
# ---------------------------------------------------------------------------


class TestReconnectingRecorder:
    @staticmethod
    def _make_mic(*recorders):
        mic = MagicMock()
        mic.name = "Test Mic"
        mic.id = "test-mic-id"
        mic.recorder.side_effect = list(recorders)
        return mic

    @staticmethod
    def _make_recorder(**kwargs):
        recorder = MagicMock()
        recorder.configure_mock(**kwargs)
        return recorder

    def test_record_passes_through_when_healthy(self, microphone):
        block = make_audio_chunk()
        recorder = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(recorder)

        with microphone.ReconnectingRecorder(mic, 1, 1024) as rec:
            assert rec.record(1024) is block

        mic.recorder.assert_called_once_with(samplerate=16000, channels=1, blocksize=1024)
        recorder.__exit__.assert_called_once()

    def test_reopens_stream_after_failure(self, microphone, monkeypatch):
        monkeypatch.setattr(microphone.time, "sleep", lambda _s: None)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024) as rec:
            assert rec.record(1024) is block

        failed.__exit__.assert_called_once()
        assert mic.recorder.call_count == 2

    def test_retries_until_open_succeeds(self, microphone, monkeypatch):
        monkeypatch.setattr(microphone.time, "sleep", lambda _s: None)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, OSError("device busy"), healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024) as rec:
            assert rec.record(1024) is block

        assert mic.recorder.call_count == 3

    def test_first_retry_is_immediate_second_waits(self, microphone, monkeypatch):
        sleeps = []
        monkeypatch.setattr(microphone.time, "sleep", sleeps.append)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, OSError("device busy"), healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024) as rec:
            assert rec.record(1024) is block

        assert sleeps == [2.0]

    def test_raises_after_two_failed_reconnects(self, microphone, monkeypatch):
        sleeps = []
        monkeypatch.setattr(microphone.time, "sleep", sleeps.append)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id: mic)

        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        mic = self._make_mic(failed, OSError("gone"), OSError("still gone"))

        with microphone.ReconnectingRecorder(mic, 1, 1024) as rec:
            with pytest.raises(RuntimeError, match="Test Mic.*did not recover"):
                rec.record(1024)

        assert sleeps == [2.0]
        assert mic.recorder.call_count == 3

    def test_keeps_old_mic_object_without_id(self, microphone, monkeypatch):
        get_mic = MagicMock()
        monkeypatch.setattr(microphone.sc, "get_microphone", get_mic)

        mic = MagicMock(spec=["name", "recorder"])
        mic.name = "Test Mic"
        mic.recorder.return_value = self._make_recorder()

        microphone.ReconnectingRecorder(mic, 1, 1024)._refresh_mic()

        get_mic.assert_not_called()
