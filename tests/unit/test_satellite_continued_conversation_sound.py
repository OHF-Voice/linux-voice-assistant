"""Sound played when the microphone opens again for a follow-up question."""

import logging
from unittest.mock import MagicMock

import pytest

from .conftest import make_satellite

SOUND = "/sounds/continued_conversation.flac"


@pytest.fixture(name="timer")
def timer_fixture(monkeypatch):
    timer = MagicMock()
    monkeypatch.setattr("linux_voice_assistant.pipeline.standard.threading.Timer", timer)
    return timer


def _continue_conversation(tmp_path, timer, enabled=True, **state_overrides):
    """Finish a reply that asked a follow-up question and let the settle delay pass."""
    satellite = make_satellite(tmp_path, {"continue_conversation_sound": SOUND, "continue_conversation_sound_enabled": enabled, **state_overrides})
    satellite.send_messages = MagicMock()
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    satellite.send_messages.reset_mock()
    timer.call_args.args[1]()
    return satellite


def _finish_sound(satellite):
    satellite.state.tts_player.play.call_args.kwargs["done_callback"]()


def test_listens_after_the_sound(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer)

    assert satellite.state.tts_player.play.call_args.args == (SOUND,)
    satellite.send_messages.assert_not_called()
    assert not satellite.pipeline._is_streaming_audio

    _finish_sound(satellite)

    assert satellite.send_messages.call_args.args[0][0].start
    assert satellite.pipeline._is_streaming_audio


def test_listens_at_once_with_listen_during_wake_sound(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer, listen_during_wake_sound=True)

    satellite.state.tts_player.play.assert_called_once_with(SOUND)
    assert satellite.pipeline._is_streaming_audio


def test_no_sound_when_disabled(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer, enabled=False)

    satellite.state.tts_player.play.assert_not_called()
    assert satellite.pipeline._is_streaming_audio


def test_no_follow_up_when_muted_before_the_reply_ends(tmp_path, timer, caplog):
    satellite = make_satellite(tmp_path, {"continue_conversation_sound": SOUND, "muted": True})
    satellite.pipeline._continue_conversation = True
    with caplog.at_level(logging.DEBUG):
        satellite.pipeline._tts_finished()

    assert "Skipping continued conversation: muted" in caplog.text
    timer.assert_not_called()
    satellite.state.tts_player.play.assert_not_called()
    satellite.state.music_player.unduck.assert_called()
    assert not satellite.pipeline._is_streaming_audio
    assert not satellite.pipeline.active


def test_no_sound_when_muted_during_the_settle_delay(tmp_path, timer):
    satellite = make_satellite(tmp_path, {"continue_conversation_sound": SOUND})
    satellite.send_messages = MagicMock()
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    satellite.state.muted = True
    timer.call_args.args[1]()

    satellite.state.tts_player.play.assert_not_called()
    assert not satellite.pipeline._is_streaming_audio
    assert not satellite.pipeline.active


def test_stop_during_the_sound_ends_the_conversation_with_the_pipeline_ended_sound(tmp_path, timer, caplog):
    satellite = _continue_conversation(tmp_path, timer)
    satellite.state.tts_player.stop.side_effect = lambda: _finish_sound(satellite)

    with caplog.at_level(logging.DEBUG):
        satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()
    assert not satellite.pipeline._is_streaming_audio
    assert satellite.state.tts_player.play.call_args.args == (satellite.state.pipeline_ended_sound,)
    assert "Skipping listening after the continued conversation sound: the pipeline was stopped while it played" in caplog.text


def test_disconnect_during_the_sound_does_not_listen(tmp_path, timer):
    satellite = _continue_conversation(tmp_path, timer)
    satellite.state.tts_player.stop.side_effect = lambda: _finish_sound(satellite)

    satellite.connection_lost(None)

    satellite.send_messages.assert_not_called()
    assert not satellite.pipeline._is_streaming_audio
