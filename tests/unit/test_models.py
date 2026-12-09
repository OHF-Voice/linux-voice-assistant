"""Unit tests for shared models."""

import json
import logging
from unittest.mock import Mock, patch

import pytest

from tests.unit.conftest import make_state as make_server_state


def make_preferences(**kwargs):
    from linux_voice_assistant.models import Preferences

    return Preferences(**kwargs)


# ---------------------------------------------------------------------------
# WakeWordType
# ---------------------------------------------------------------------------


class TestWakeWordType:
    def test_micro_value(self):
        from linux_voice_assistant.models import WakeWordType

        assert WakeWordType.MICRO_WAKE_WORD == "micro"

    def test_open_wake_word_value(self):
        from linux_voice_assistant.models import WakeWordType

        assert WakeWordType.OPEN_WAKE_WORD == "openWakeWord"

    def test_is_string_enum(self):
        from linux_voice_assistant.models import WakeWordType

        assert isinstance(WakeWordType.MICRO_WAKE_WORD, str)


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------


class TestPreferences:
    def test_default_active_wake_words_is_empty_list(self):
        p = make_preferences()
        assert p.active_wake_words == []

    def test_default_volume_is_none(self):
        p = make_preferences()
        assert p.volume is None

    def test_default_thinking_sound_is_zero(self):
        p = make_preferences()
        assert p.thinking_sound == 0

    def test_default_mic_auto_gain_is_zero(self):
        p = make_preferences()
        assert p.mic_auto_gain == 0

    def test_default_mic_noise_suppression_is_zero(self):
        p = make_preferences()
        assert p.mic_noise_suppression == 0

    def test_custom_values_stored(self):
        p = make_preferences(
            volume=0.8,
            mic_auto_gain=5,
            mic_noise_suppression=2,
            thinking_sound=1,
        )
        assert p.volume == 0.8
        assert p.mic_auto_gain == 5
        assert p.mic_noise_suppression == 2
        assert p.thinking_sound == 1

    def test_active_wake_words_are_independent_per_instance(self):
        """Mutable default must not be shared between instances."""
        p1 = make_preferences()
        p2 = make_preferences()
        p1.active_wake_words.append("okay_nabu")
        assert p2.active_wake_words == []


class TestPreferencesFromDict:
    def test_known_keys_are_loaded(self):
        from linux_voice_assistant.models import Preferences

        p = Preferences.from_dict({"volume": 0.4, "active_wake_words": ["okay_nabu", None], "mic_volume": 80})
        assert p.volume == 0.4
        assert p.active_wake_words == ["okay_nabu", None]
        assert p.mic_volume == 80

    def test_empty_dict_gives_defaults(self):
        from linux_voice_assistant.models import Preferences

        assert Preferences.from_dict({}) == Preferences()

    def test_unknown_keys_are_ignored(self):
        """A preferences.json written by a newer or older version must not crash startup."""
        from linux_voice_assistant.models import Preferences

        p = Preferences.from_dict({"volume": 0.5, "removed_setting": 1, "future_setting": "x"})
        assert p.volume == 0.5
        assert not hasattr(p, "removed_setting")
        assert not hasattr(p, "future_setting")

    def test_unknown_keys_are_logged(self, caplog):
        from linux_voice_assistant.models import Preferences

        with caplog.at_level("WARNING", logger="linux_voice_assistant.models"):
            Preferences.from_dict({"future_setting": 1, "another_one": 2})

        assert "another_one, future_setting" in caplog.text

    def test_no_warning_for_known_keys(self, caplog):
        from linux_voice_assistant.models import Preferences

        with caplog.at_level("WARNING", logger="linux_voice_assistant.models"):
            Preferences.from_dict({"volume": 0.5})

        assert caplog.text == ""


# ---------------------------------------------------------------------------
# Preferences.save() via ServerState
# ---------------------------------------------------------------------------


class TestPreferencesSave:
    def test_creates_missing_parent_directories(self, tmp_path):
        from linux_voice_assistant.models import Preferences

        path = tmp_path / "nested" / "preferences.json"
        Preferences().save(path)
        assert path.exists()

    def test_round_trips_through_from_dict(self, tmp_path):
        from linux_voice_assistant.models import Preferences

        path = tmp_path / "preferences.json"
        preferences = Preferences(volume=0.5, mic_volume=40)
        preferences.save(path)
        with open(path, encoding="utf-8") as f:
            assert Preferences.from_dict(json.load(f)) == preferences


class TestSavePreferences:
    def test_creates_preferences_file(self, tmp_path):
        state = make_server_state(tmp_path)
        state.preferences.save(state.preferences_path)
        assert state.preferences_path.exists()

    def test_saved_json_is_valid(self, tmp_path):
        state = make_server_state(tmp_path)
        state.preferences.save(state.preferences_path)
        with open(state.preferences_path) as f:
            data = json.load(f)
        assert isinstance(data, dict)

    def test_saved_json_contains_expected_keys(self, tmp_path):
        state = make_server_state(tmp_path)
        state.preferences.save(state.preferences_path)
        with open(state.preferences_path) as f:
            data = json.load(f)
        assert "mic_auto_gain" in data
        assert "mic_noise_suppression" in data
        assert "volume" in data
        assert "thinking_sound" in data

    def test_saved_values_match_preferences(self, tmp_path):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=0.75, mic_auto_gain=3, mic_noise_suppression=1)
        state = make_server_state(tmp_path, preferences=prefs)
        state.preferences.save(state.preferences_path)
        with open(state.preferences_path) as f:
            data = json.load(f)
        assert data["volume"] == 0.75
        assert data["mic_auto_gain"] == 3
        assert data["mic_noise_suppression"] == 1

    def test_creates_parent_directory_if_missing(self, tmp_path):
        nested_path = tmp_path / "nested" / "dir" / "preferences.json"
        state = make_server_state(tmp_path, preferences_path=nested_path)
        state.preferences.save(state.preferences_path)
        assert nested_path.exists()


# ---------------------------------------------------------------------------
# ServerState.persist_volume()
# ---------------------------------------------------------------------------


class TestPersistMicVolume:
    def test_accepts_zero(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_volume(0.0)
        assert state.mic_volume == 0
        assert state.preferences.mic_volume == 0

    def test_clamps_below_zero(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_volume(-5.0)
        assert state.mic_volume == 0

    def test_clamps_above_100(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_volume(150.0)
        assert state.mic_volume == 100

    def test_saves_to_file(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_volume(0.0)
        with open(state.preferences_path) as f:
            assert json.load(f)["mic_volume"] == 0


class TestPersistVolume:
    def test_updates_volume_on_state(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(0.5)
        assert state.volume == 0.5

    def test_updates_volume_on_preferences(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(0.5)
        assert state.preferences.volume == 0.5

    def test_clamps_above_one(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(1.5)
        assert state.volume == 1.0

    def test_clamps_below_zero(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(-0.5)
        assert state.volume == 0.0

    def test_saves_to_file(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(0.6)
        with open(state.preferences_path) as f:
            data = json.load(f)
        assert data["volume"] == pytest.approx(0.6)

    def test_skips_save_when_volume_unchanged(self, tmp_path):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=0.5)
        state = make_server_state(tmp_path, preferences=prefs, volume=0.5)

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_volume(0.5)
            mock_save.assert_not_called()

    def test_saves_when_volume_changed(self, tmp_path):
        from linux_voice_assistant.models import Preferences

        prefs = Preferences(volume=0.5)
        state = make_server_state(tmp_path, preferences=prefs, volume=0.5)

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_volume(0.8)
            mock_save.assert_called_once()

    def test_boundary_value_zero(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(0.0)
        assert state.volume == 0.0

    def test_boundary_value_one(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_volume(1.0)
        assert state.volume == 1.0

    def test_emits_volume_muted_event_when_volume_zero(self, tmp_path):
        from linux_voice_assistant.peripheral_api import LVAEvent

        state = make_server_state(tmp_path)
        state.peripheral_api = Mock()

        state.persist_volume(0.0)

        state.peripheral_api.emit_event_sync.assert_any_call(LVAEvent.VOLUME_CHANGED, {"volume": 0.0})
        state.peripheral_api.emit_event_sync.assert_any_call(LVAEvent.VOLUME_MUTED, {"muted": True})


# ---------------------------------------------------------------------------
# ServerState.persist_mic_gain()
# ---------------------------------------------------------------------------


class TestPersistMicGain:
    def test_updates_mic_auto_gain_on_state(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_gain(5.0)
        assert state.mic_auto_gain == 5

    def test_updates_mic_auto_gain_on_preferences(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_gain(5.0)
        assert state.preferences.mic_auto_gain == 5

    def test_converts_float_to_int(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_gain(7.9)
        assert state.mic_auto_gain == 7

    def test_skips_save_when_gain_unchanged(self, tmp_path):
        state = make_server_state(tmp_path)
        state.mic_auto_gain = 3
        state.preferences.mic_auto_gain = 3

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_mic_gain(3.0)
            mock_save.assert_not_called()

    def test_saves_when_gain_changed(self, tmp_path):
        state = make_server_state(tmp_path)
        state.mic_auto_gain = 3
        state.preferences.mic_auto_gain = 3

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_mic_gain(10.0)
            mock_save.assert_called_once()


# ---------------------------------------------------------------------------
# ServerState.persist_mic_noise()
# ---------------------------------------------------------------------------


class TestPersistMicNoise:
    def test_updates_mic_noise_suppression_on_state(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_noise(2.0)
        assert state.mic_noise_suppression == 2

    def test_updates_mic_noise_suppression_on_preferences(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_noise(2.0)
        assert state.preferences.mic_noise_suppression == 2

    def test_converts_float_to_int(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_mic_noise(3.9)
        assert state.mic_noise_suppression == 3

    def test_skips_save_when_noise_unchanged(self, tmp_path):
        state = make_server_state(tmp_path)
        state.mic_noise_suppression = 2
        state.preferences.mic_noise_suppression = 2

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_mic_noise(2.0)
            mock_save.assert_not_called()

    def test_saves_when_noise_changed(self, tmp_path):
        state = make_server_state(tmp_path)
        state.mic_noise_suppression = 2
        state.preferences.mic_noise_suppression = 2

        with patch.object(state.preferences, "save") as mock_save:
            state.persist_mic_noise(4.0)
            mock_save.assert_called_once()


# ---------------------------------------------------------------------------
# initial_stop_word_threshold()
# ---------------------------------------------------------------------------


class TestInitialStopWordThreshold:
    def test_saved_sensitivity_is_restored(self):
        from linux_voice_assistant.models import initial_stop_word_threshold

        assert initial_stop_word_threshold(0.9, 0.5) == pytest.approx(0.9)

    def test_falls_back_to_model_cutoff_when_never_set(self, caplog):
        from linux_voice_assistant.models import initial_stop_word_threshold

        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.models"):
            assert initial_stop_word_threshold(None, 0.6) == pytest.approx(0.6)

        assert "No stop word sensitivity stored, using the cutoff 0.600 of the stop word model" in caplog.text

    def test_clamped_to_one_when_above(self):
        from linux_voice_assistant.models import initial_stop_word_threshold

        assert initial_stop_word_threshold(1.5, 0.5) == pytest.approx(1.0)

    def test_clamped_to_zero_when_below(self):
        from linux_voice_assistant.models import initial_stop_word_threshold

        assert initial_stop_word_threshold(-0.5, 0.5) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# ServerState.duck_music / unduck_music
# ---------------------------------------------------------------------------


class TestDuckMusic:
    def test_ducks_the_music_player(self, tmp_path):
        state = make_server_state(tmp_path)
        state.duck_music(owner="timer")
        state.unduck_music(owner="timer")
        state.music_player.duck.assert_called_once_with(owner="timer")
        state.music_player.unduck.assert_called_once_with(owner="timer")

    def test_ducks_the_sendspin_player_too(self, tmp_path):
        state = make_server_state(tmp_path, sendspin_player=Mock())
        state.duck_music(owner="conversation")
        state.unduck_music(owner="conversation")
        state.sendspin_player.duck.assert_called_once_with(owner="conversation")
        state.sendspin_player.unduck.assert_called_once_with(owner="conversation")


class TestDuckVolumeReduction:
    def test_default_halves_the_volume_of_every_ducked_player(self, tmp_path):
        state = make_server_state(tmp_path, sendspin_player=Mock())
        assert state.duck_volume_reduction == 50
        assert state.preferences.duck_volume_reduction is None  # main() stores the first value, see startup_duck_volume_reduction()
        state.music_player.set_duck_factor.assert_called_once_with(0.5)
        state.alarm_player.set_duck_factor.assert_called_once_with(0.5)
        state.sendspin_player.set_duck_factor.assert_called_once_with(0.5)

    def test_tts_player_is_never_given_a_factor(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_duck_volume_reduction(70)
        state.tts_player.set_duck_factor.assert_not_called()

    def test_value_at_startup_is_applied_to_the_players(self, tmp_path):
        state = make_server_state(tmp_path, duck_volume_reduction=80)
        assert state.music_player.set_duck_factor.call_args.args[0] == pytest.approx(0.2)

    def test_persist_applies_and_saves(self, tmp_path, caplog):
        state = make_server_state(tmp_path, sendspin_player=Mock())
        with caplog.at_level(logging.INFO, logger="linux_voice_assistant.models"):
            state.persist_duck_volume_reduction(75.0)

        assert state.duck_volume_reduction == 75
        assert state.preferences.duck_volume_reduction == 75
        assert state.music_player.set_duck_factor.call_args.args[0] == pytest.approx(0.25)
        assert state.alarm_player.set_duck_factor.call_args.args[0] == pytest.approx(0.25)
        assert state.sendspin_player.set_duck_factor.call_args.args[0] == pytest.approx(0.25)
        with open(state.preferences_path, encoding="utf-8") as f:
            assert json.load(f)["duck_volume_reduction"] == 75
        assert "Saving duck_volume_reduction 75" in caplog.text

    def test_persist_clamps(self, tmp_path):
        state = make_server_state(tmp_path)
        state.persist_duck_volume_reduction(150.0)
        assert state.duck_volume_reduction == 100
        state.persist_duck_volume_reduction(-3.0)
        assert state.duck_volume_reduction == 0

    def test_persist_of_the_same_value_does_nothing(self, tmp_path):
        state = make_server_state(tmp_path)
        state.preferences.duck_volume_reduction = 50
        state.music_player.set_duck_factor.reset_mock()
        state.persist_duck_volume_reduction(50.0)
        state.music_player.set_duck_factor.assert_not_called()
        assert not state.preferences_path.exists()

    def test_logs_the_factor(self, tmp_path, caplog):
        state = make_server_state(tmp_path)
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.models"):
            state.persist_duck_volume_reduction(30.0)
        assert "Duck volume reduction 30 %: ducked players keep 0.70 of their volume" in caplog.text
