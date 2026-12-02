"""Sound played when the microphone opens again for a follow-up question."""

import logging
from unittest.mock import MagicMock

import pytest

from .conftest import make_satellite

SOUND = "/sounds/continued_conversation.flac"


@pytest.fixture(name="timer")
def timer_fixture(monkeypatch):
    timer = MagicMock()
    monkeypatch.setattr("linux_voice_assistant.satellite.threading.Timer", timer)
    return timer


def _continue_conversation(tmp_path, timer, enabled=True, **state_overrides):
    """Finish a reply that asked a follow-up question and let the settle delay pass."""
    satellite = make_satellite(tmp_path, {"continue_conversation_sound": SOUND, **state_overrides})
    satellite.state.continue_conversation_sound_enabled = enabled
    satellite.send_messages = MagicMock()
    satellite._continue_conversation = True
    satellite._tts_finished()
    satellite.send_messages.reset_mock()
    timer.call_args.args[1]()
    return satellite


def _finish_sound(satellite):
    satellite.state.tts_player.play.call_args.kwargs["done_callback"]()


def test_listens_after_the_sound(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer)

    assert satellite.state.tts_player.play.call_args.args == (SOUND,)
    satellite.send_messages.assert_not_called()
    assert not satellite._is_streaming_audio

    _finish_sound(satellite)

    assert satellite.send_messages.call_args.args[0][0].start
    assert satellite._is_streaming_audio


def test_listens_at_once_with_listen_during_wake_sound(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer, listen_during_wake_sound=True)

    satellite.state.tts_player.play.assert_called_once_with(SOUND)
    assert satellite._is_streaming_audio


def test_no_sound_when_disabled(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer, enabled=False)

    satellite.state.tts_player.play.assert_not_called()
    assert satellite._is_streaming_audio


def test_no_sound_when_muted(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer, muted=True)

    satellite.state.tts_player.play.assert_not_called()
    assert not satellite._is_streaming_audio


def test_stop_during_the_sound_ends_the_conversation(tmp_path, timer, caplog):
    satellite = _continue_conversation(tmp_path, timer)
    satellite.state.tts_player.stop.side_effect = lambda: _finish_sound(satellite)

    with caplog.at_level(logging.DEBUG):
        satellite.stop()

    satellite.send_messages.assert_not_called()
    assert not satellite._is_streaming_audio
    assert not satellite.pipeline_active
    assert "Skipping continued conversation after the continued conversation sound" in caplog.text


def test_disconnect_during_the_sound_does_not_listen(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer)
    satellite.state.tts_player.stop.side_effect = lambda: _finish_sound(satellite)

    satellite.connection_lost(None)

    satellite.send_messages.assert_not_called()
    assert not satellite._is_streaming_audio


def test_switch_is_off_by_default(tmp_path):
    satellite = make_satellite(tmp_path)

    assert satellite.state.continue_conversation_sound_enabled is False


def test_switch_stores_the_setting(tmp_path):
    satellite = make_satellite(tmp_path)

    satellite._set_continue_conversation_sound_enabled(True)

    assert satellite.state.continue_conversation_sound_enabled
    assert satellite.state.preferences.continue_conversation_sound == 1
    assert satellite.state.preferences_path.exists()
