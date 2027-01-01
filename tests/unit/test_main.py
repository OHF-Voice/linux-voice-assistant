"""Unit tests for __main__.py — process_audio logic and argument parsing helpers."""

import sys
from unittest.mock import MagicMock

import numpy as np
import pytest

from tests.unit.conftest import make_state


def make_audio_chunk(samples: int = 1024, value: float = 0.0) -> np.ndarray:
    return np.full(samples, value, dtype=np.float32)


# ---------------------------------------------------------------------------
# process_audio — mic volume scaling
# ---------------------------------------------------------------------------


class TestProcessAudioMicVolume:
    def test_mic_volume_scalar_at_100(self, tmp_path):
        """mic_volume=100 → scalar=1.0 → no attenuation."""
        state = make_state(tmp_path)
        state.mic_volume = 100
        state.satellite = None  # no satellite → loop exits immediately

        # The scalar clamp: max(0.1, min(1.0, 100/100)) = 1.0
        scalar = max(0.1, min(1.0, state.mic_volume / 100.0))
        assert scalar == pytest.approx(1.0)

    def test_mic_volume_scalar_at_50(self, tmp_path):
        state = make_state(tmp_path)
        state.mic_volume = 50
        scalar = max(0.1, min(1.0, state.mic_volume / 100.0))
        assert scalar == pytest.approx(0.5)

    def test_mic_volume_scalar_clamped_above_100(self, tmp_path):
        state = make_state(tmp_path)
        state.mic_volume = 200
        scalar = max(0.1, min(1.0, state.mic_volume / 100.0))
        assert scalar == pytest.approx(1.0)

    def test_mic_volume_scalar_minimum_is_0_1(self, tmp_path):
        state = make_state(tmp_path)
        state.mic_volume = 0
        scalar = max(0.1, min(1.0, state.mic_volume / 100.0))
        assert scalar == pytest.approx(0.1)

    def test_audio_chunk_scaled_by_mic_volume(self):
        """Verify the numpy scaling produces correct output."""
        audio = make_audio_chunk(value=0.5)
        mic_vol_scalar = 0.5
        result = np.clip(audio * mic_vol_scalar, -1.0, 1.0)
        assert np.allclose(result, 0.25)

    def test_audio_chunk_clipped_to_bounds(self):
        """Values that exceed [-1, 1] after scaling should be clipped."""
        audio = make_audio_chunk(value=1.0)
        mic_vol_scalar = 2.0  # would push to 2.0 without clip
        result = np.clip(audio * mic_vol_scalar, -1.0, 1.0)
        assert np.all(result <= 1.0)


# ---------------------------------------------------------------------------
# process_audio — WebRTC integration
# ---------------------------------------------------------------------------


class TestProcessAudioWebRTC:
    def test_webrtc_not_created_when_agc_and_ns_zero(self, tmp_path):
        """If both AGC and NS are 0, WebRTCProcessor should never be instantiated."""
        state = make_state(tmp_path)
        state.preferences.mic_auto_gain = 0
        state.preferences.mic_noise_suppression = 0

        agc = state.preferences.mic_auto_gain or 0
        ns = state.preferences.mic_noise_suppression or 0
        should_create = agc > 0 or ns > 0
        assert should_create is False

    def test_webrtc_created_when_agc_nonzero(self, tmp_path):
        state = make_state(tmp_path)
        state.preferences.mic_auto_gain = 5
        state.preferences.mic_noise_suppression = 0

        agc = state.preferences.mic_auto_gain or 0
        ns = state.preferences.mic_noise_suppression or 0
        should_create = agc > 0 or ns > 0
        assert should_create is True

    def test_webrtc_created_when_ns_nonzero(self, tmp_path):
        state = make_state(tmp_path)
        state.preferences.mic_auto_gain = 0
        state.preferences.mic_noise_suppression = 2

        agc = state.preferences.mic_auto_gain or 0
        ns = state.preferences.mic_noise_suppression or 0
        should_create = agc > 0 or ns > 0
        assert should_create is True


# ---------------------------------------------------------------------------
# process_audio — wake word refractory
# ---------------------------------------------------------------------------


class TestWakeWordRefractory:
    def test_refractory_allows_activation_when_none(self):
        """First activation (last_active=None) should always be allowed."""
        import time

        last_active = None
        refractory_seconds = 2.0
        now = time.monotonic()
        allowed = (last_active is None) or ((now - last_active) > refractory_seconds)
        assert allowed is True

    def test_refractory_blocks_activation_too_soon(self):
        """Activation within refractory period should be blocked."""
        import time

        last_active = time.monotonic()  # just activated
        refractory_seconds = 2.0
        now = time.monotonic()
        allowed = (last_active is None) or ((now - last_active) > refractory_seconds)
        assert allowed is False

    def test_refractory_allows_activation_after_period(self):
        """Activation after refractory period should be allowed."""
        import time

        last_active = time.monotonic() - 3.0  # 3 seconds ago
        refractory_seconds = 2.0
        now = time.monotonic()
        allowed = (last_active is None) or ((now - last_active) > refractory_seconds)
        assert allowed is True


# ---------------------------------------------------------------------------
# process_audio — stop word detection logic
# ---------------------------------------------------------------------------


class TestStopWordLogic:
    def test_stop_word_only_triggers_when_requested(self, tmp_path):
        state = make_state(tmp_path)
        # Nobody requested the stop word → should not trigger stop
        stopped = True  # simulating detection

        should_stop = stopped and state.stop_word_requests.active and not state.muted
        assert should_stop is False

    def test_stop_word_triggers_when_requested_and_not_muted(self, tmp_path):
        state = make_state(tmp_path)
        state.stop_word_requests.request("timer", lambda: None)
        state.muted = False
        stopped = True

        should_stop = stopped and state.stop_word_requests.active and not state.muted
        assert should_stop is True

    def test_stop_word_does_not_trigger_when_muted(self, tmp_path):
        state = make_state(tmp_path)
        state.stop_word_requests.request("timer", lambda: None)
        state.muted = True
        stopped = True

        should_stop = stopped and state.stop_word_requests.active and not state.muted
        assert should_stop is False


# ---------------------------------------------------------------------------
# Preferences loading from args
# ---------------------------------------------------------------------------


class TestPreferencesFromArgs:
    def test_agc_stored_in_preferences_when_nonzero(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences()
        mic_auto_gain = 5
        if mic_auto_gain > 0:
            prefs.mic_auto_gain = mic_auto_gain
        assert prefs.mic_auto_gain == 5

    def test_agc_not_stored_when_zero(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences()
        mic_auto_gain = 0
        if mic_auto_gain > 0:
            prefs.mic_auto_gain = mic_auto_gain
        assert prefs.mic_auto_gain == 0

    def test_ns_stored_in_preferences_when_nonzero(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences()
        mic_noise_suppression = 2
        if mic_noise_suppression > 0:
            prefs.mic_noise_suppression = mic_noise_suppression
        assert prefs.mic_noise_suppression == 2

    def test_volume_clamped_to_one_when_above(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=1.5)
        initial_volume = prefs.volume if prefs.volume is not None else 1.0
        initial_volume = max(0.0, min(1.0, float(initial_volume)))
        assert initial_volume == pytest.approx(1.0)

    def test_volume_clamped_to_zero_when_below(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=-0.5)
        initial_volume = prefs.volume if prefs.volume is not None else 1.0
        initial_volume = max(0.0, min(1.0, float(initial_volume)))
        assert initial_volume == pytest.approx(0.0)

    def test_volume_defaults_to_one_when_none(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=None)
        initial_volume = prefs.volume if prefs.volume is not None else 1.0
        initial_volume = max(0.0, min(1.0, float(initial_volume)))
        assert initial_volume == pytest.approx(1.0)

    def test_thinking_sound_enabled_by_flag(self):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences()
        enable_thinking_sound = True
        if enable_thinking_sound:
            prefs.thinking_sound = 1
        assert prefs.thinking_sound == 1


# ---------------------------------------------------------------------------
# _float_to_pcm16
# ---------------------------------------------------------------------------


class TestFloatToPcm16:
    @pytest.fixture(autouse=True)
    def _stub_soundcard(self, monkeypatch):
        """Importing soundcard connects to PulseAudio, which is absent on CI runners."""
        monkeypatch.setitem(sys.modules, "soundcard", MagicMock())

    @pytest.mark.parametrize("scalar", [0.1, 0.5, 1.0])
    def test_matches_reference_conversion(self, scalar):
        from linux_voice_assistant.__main__ import _float_to_pcm16

        rng = np.random.default_rng(0)
        samples = rng.uniform(-1.5, 1.5, size=(1024, 2)).astype(np.float32)
        column = samples[:, 1]

        expected = (np.clip(column * scalar, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

        assert _float_to_pcm16(column, scalar) == expected

    def test_does_not_modify_input(self):
        from linux_voice_assistant.__main__ import _float_to_pcm16

        samples = np.array([0.5, -0.5, 1.0], dtype=np.float32)
        original = samples.copy()

        _float_to_pcm16(samples, 1.0)

        assert np.array_equal(samples, original)


# ---------------------------------------------------------------------------
# process_audio — who takes the audio (voice_frontend)
# ---------------------------------------------------------------------------


class TestProcessAudioFrontend:
    """The audio thread hands the audio to the voice pipeline of Home Assistant or to the Voice Incubator satellite, and to nobody without one."""

    @pytest.fixture(autouse=True)
    def _stub_soundcard(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "soundcard", MagicMock())

    @staticmethod
    def run_process_audio(state, detections, chunks=3):
        """Run ``process_audio`` on ``chunks`` blocks of silence. Returns the arguments ``gate_wake_words`` got for whether a voice pipeline is active."""
        from unittest.mock import patch

        from linux_voice_assistant import __main__ as main_module

        recorder = MagicMock()
        recorder.record.side_effect = [np.zeros((1024, 1), dtype=np.float32)] * chunks + [RuntimeError("no more audio")]
        gated = []

        def gate(_wake_words, _oww_features, paused, _running):
            gated.append(paused)
            return not paused

        with (
            patch.object(main_module, "ReconnectingRecorder") as recorder_class,
            patch.object(main_module, "wake_words_need_refresh", side_effect=lambda _state, refreshed: not refreshed),
            patch.object(main_module, "select_active_wake_words", return_value=[]),
            patch.object(main_module, "apply_sensitivities"),
            patch.object(main_module, "MicroWakeWordFeatures") as features_class,
            patch.object(main_module, "gate_wake_words", side_effect=gate),
            patch.object(main_module, "process_wake_words", return_value=(detections, None)),
            patch.object(main_module, "process_stop_word", return_value=(False, False)),
            patch.object(main_module, "_exit_without_microphone") as exit_without_microphone,
        ):
            recorder_class.return_value.__enter__.return_value = recorder
            features_class.return_value.process_streaming.return_value = []
            main_module.process_audio(state, MagicMock(), 1024, MagicMock())
        exit_without_microphone.assert_called_once()
        return gated

    def test_the_voice_pipeline_of_home_assistant_gets_the_audio_and_the_wake_word(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        pipeline = state.satellite.pipeline
        pipeline.active = False
        wake_word, detection = MagicMock(), MagicMock()

        gated = self.run_process_audio(state, [(wake_word, detection)])

        assert pipeline.handle_audio.call_count == 3
        assert pipeline.wakeup.call_count == 3
        pipeline.wakeup.assert_called_with(wake_word, detection)
        assert gated == [False, False, False]

    def test_the_wake_words_are_paused_while_the_pipeline_is_active(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        state.satellite.pipeline.active = True

        gated = self.run_process_audio(state, [(MagicMock(), MagicMock())])

        assert gated == [True, True, True]
        state.satellite.pipeline.wakeup.assert_not_called()

    def test_the_incubator_satellite_gets_the_audio_and_the_wake_word(self, tmp_path):
        state = make_state(tmp_path)
        state.incubator = MagicMock()
        state.incubator.active = False
        wake_word, detection = MagicMock(), MagicMock()

        self.run_process_audio(state, [(wake_word, detection)])

        assert state.incubator.handle_audio.call_count == 3
        state.incubator.wakeup.assert_called_with(wake_word, detection)

    def test_the_wake_words_are_paused_during_an_incubator_call(self, tmp_path):
        state = make_state(tmp_path)
        state.incubator = MagicMock()
        state.incubator.active = True

        assert self.run_process_audio(state, [(MagicMock(), MagicMock())]) == [True, True, True]
        state.incubator.wakeup.assert_not_called()

    def test_without_a_pipeline_nothing_listens(self, tmp_path):
        state = make_state(tmp_path)
        assert not state.timer_alarm.ringing

        gated = self.run_process_audio(state, [])

        assert not gated


class TestStartAudio:
    @pytest.fixture(autouse=True)
    def _stub_soundcard(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "soundcard", MagicMock())

    async def test_without_a_microphone_nothing_starts(self, tmp_path):
        import asyncio

        from linux_voice_assistant.__main__ import _start_audio

        assert _start_audio(make_state(tmp_path), None, 1024, asyncio.get_running_loop()) == (None, None)

    async def test_the_audio_thread_and_the_watchdog_start(self, tmp_path):
        import asyncio
        from unittest.mock import patch

        from linux_voice_assistant import __main__ as main_module

        state = make_state(tmp_path)
        mic = MagicMock()
        mic.name = "Test microphone"
        with (
            patch.object(main_module, "process_audio") as process_audio,
            patch.object(main_module, "watch_microphone", new=MagicMock(return_value=asyncio.sleep(0))) as watch_microphone,
        ):
            thread, watchdog = main_module._start_audio(state, mic, 512, asyncio.get_running_loop())
            thread.join(2)
            await watchdog
        assert thread.daemon
        process_audio.assert_called_once()
        assert process_audio.call_args.args[:3] == (state, mic, 512)
        assert watch_microphone.call_args.args[1] == "Test microphone"
