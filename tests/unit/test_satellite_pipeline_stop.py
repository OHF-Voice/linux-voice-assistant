"""Stopping the voice pipeline in every phase (satellite.stop_listening(), used by stop_pipeline and listening_stop)."""

import logging
from unittest.mock import MagicMock, call

import pytest
from aioesphomeapi.api_pb2 import VoiceAssistantRequest  # type: ignore[attr-defined]
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.peripheral_api import LVAEvent

from .conftest import make_satellite

ABORT = VoiceAssistantRequest(start=False)


@pytest.fixture(name="timer")
def timer_fixture(monkeypatch):
    timer = MagicMock()
    monkeypatch.setattr("linux_voice_assistant.satellite.threading.Timer", timer)
    return timer


def _satellite(tmp_path, **state_overrides):
    satellite = make_satellite(tmp_path, state_overrides)
    satellite.send_messages = MagicMock()
    satellite._emit = MagicMock()
    satellite.state.wake_words = {"Internal - MWW - Hey Jarvis": MagicMock()}
    satellite.state.active_wake_words = {"Internal - MWW - Hey Jarvis"}
    # The real player invokes a pending done callback when it is stopped
    satellite.state.tts_player.stop.side_effect = lambda: _invoke_pending_callback(satellite)
    return satellite


def _invoke_pending_callback(satellite):
    play = satellite.state.tts_player.play
    callback = play.call_args.kwargs.get("done_callback") if play.call_args else None
    play.reset_mock()
    if callback is not None:
        callback()


def _start_by_button(satellite):
    satellite.start_listening()
    satellite.state.tts_player.play.call_args.kwargs["done_callback"]()
    satellite.state.tts_player.play.reset_mock()
    satellite.send_messages.reset_mock()
    satellite._emit.reset_mock()


def _sent(satellite):
    return [message for sent in satellite.send_messages.call_args_list for message in sent.args[0]]


def test_stop_while_listening_aborts_the_run(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)

    satellite.stop_listening()

    assert _sent(satellite) == [ABORT]
    assert not satellite._is_streaming_audio
    assert not satellite.pipeline_active
    satellite._emit.assert_called_once_with(LVAEvent.IDLE)
    assert call.unduck(owner="conversation") in satellite.state.music_player.mock_calls


def test_stop_while_listening_logs_the_abort(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)

    with caplog.at_level(logging.DEBUG):
        satellite.stop_listening()

    assert "Aborting the run in Home Assistant (streaming audio: True)" in caplog.text
    assert "Pipeline stopped manually (abort_run)" in caplog.text


def test_stop_while_thinking_aborts_the_run_and_ignores_its_reply(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": "hello"})
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})

    satellite.stop_listening()
    satellite._emit.reset_mock()
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, {})

    assert _sent(satellite) == [ABORT]
    satellite.state.tts_player.play.assert_not_called()
    satellite._emit.assert_not_called()
    assert not satellite._run_aborted


def test_events_of_the_stopped_run_are_logged_as_ignored(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.stop_listening()

    with caplog.at_level(logging.DEBUG):
        satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})

    assert "Ignoring voice event VOICE_ASSISTANT_TTS_END of the run that was stopped" in caplog.text


def test_next_run_is_handled_after_a_stopped_run(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.stop_listening()

    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})

    assert not satellite._run_aborted
    assert satellite.state.tts_player.play.call_args.args == ("http://tts",)


def test_stop_during_the_start_listening_sound_does_not_listen(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    satellite.start_listening()

    with caplog.at_level(logging.DEBUG):
        satellite.stop_listening()

    assert (satellite.send_messages.called, satellite._is_streaming_audio, satellite.pipeline_active) == (False, False, False)
    satellite._emit.assert_called_once_with(LVAEvent.IDLE)
    assert "Skipping listening after the start-listening sound: the pipeline was stopped while it played" in caplog.text


def test_stop_during_the_wake_sound_does_not_listen(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.wakeup(MagicMock(wake_word="Hey Jarvis"))
    satellite._emit.reset_mock()

    satellite.stop_listening()

    satellite.send_messages.assert_not_called()
    satellite._emit.assert_called_once_with(LVAEvent.IDLE)


def test_stop_during_the_wake_sound_while_listening_aborts_the_run(tmp_path):
    satellite = _satellite(tmp_path, listen_during_wake_sound=True)
    satellite.wakeup(MagicMock(wake_word="Hey Jarvis"))
    satellite.send_messages.reset_mock()
    satellite._emit.reset_mock()

    satellite.stop_listening()

    assert _sent(satellite) == [ABORT]
    satellite.state.tts_player.stop.assert_called_once_with()
    satellite._emit.assert_called_once_with(LVAEvent.IDLE)


def test_stop_during_the_reply_does_not_abort_the_run(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_PROGRESS, {"tts_start_streaming": "1"})
    satellite.send_messages.reset_mock()

    satellite.stop_listening()

    assert ABORT not in _sent(satellite)
    assert any(type(message).__name__ == "VoiceAssistantAnnounceFinished" for message in _sent(satellite))


def test_stop_before_a_follow_up_skips_it(tmp_path, timer):
    satellite = _satellite(tmp_path)
    satellite._continue_conversation = True
    satellite._tts_finished()
    satellite.send_messages.reset_mock()
    satellite._emit.reset_mock()

    satellite.stop_listening()
    timer.call_args.args[1]()

    satellite.send_messages.assert_not_called()
    assert not satellite.pipeline_active
    satellite._emit.assert_called_once_with(LVAEvent.IDLE)


def test_follow_up_skipped_by_a_stop_is_logged(tmp_path, timer, caplog):
    satellite = _satellite(tmp_path)
    satellite._continue_conversation = True
    satellite._tts_finished()
    satellite.stop_listening()

    with caplog.at_level(logging.DEBUG):
        timer.call_args.args[1]()

    assert "Skipping continued conversation: the pipeline was stopped during the settle delay" in caplog.text


def test_stop_while_listening_for_a_follow_up_aborts_the_run(tmp_path, timer):
    satellite = _satellite(tmp_path)
    satellite._continue_conversation = True
    satellite._tts_finished()
    timer.call_args.args[1]()
    satellite.send_messages.reset_mock()

    satellite.stop_listening()

    assert _sent(satellite) == [ABORT]


def test_stop_when_idle_sends_nothing(tmp_path):
    satellite = _satellite(tmp_path)

    satellite.stop_listening()

    satellite.send_messages.assert_not_called()
    satellite._emit.assert_not_called()


def test_stop_after_a_run_without_end_sends_nothing(tmp_path):
    satellite = _satellite(tmp_path)
    satellite._run_requested = True

    satellite.stop_listening()

    satellite.send_messages.assert_not_called()


def test_disconnect_during_the_wake_sound_does_not_listen(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.state.connections.append(satellite)
    satellite.wakeup(MagicMock(wake_word="Hey Jarvis"))
    satellite._emit.reset_mock()

    satellite.connection_lost(None)

    satellite.send_messages.assert_not_called()
    assert call(LVAEvent.IDLE) in satellite._emit.call_args_list
    assert call(LVAEvent.LISTENING) not in satellite._emit.call_args_list
