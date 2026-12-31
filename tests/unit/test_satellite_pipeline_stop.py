"""Stopping the voice pipeline in every phase (satellite.pipeline.stop_listening(), used by stop_pipeline and listening_stop)."""

import logging
from unittest.mock import MagicMock, call

import pytest
from aioesphomeapi.api_pb2 import VoiceAssistantRequest  # type: ignore[attr-defined]
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.peripheral_api import LVAEvent

from .conftest import make_satellite

ABORT = VoiceAssistantRequest(start=False)
ENDED_SOUND = "/sounds/pipeline_ended_low.flac"


@pytest.fixture(name="timer")
def timer_fixture(monkeypatch):
    timer = MagicMock()
    monkeypatch.setattr("linux_voice_assistant.pipeline.standard.threading.Timer", timer)
    return timer


class _Player:
    """Assistant player that, like MpvMediaPlayer, invokes the pending done callback on stop() and drops it afterwards."""

    def __init__(self):
        self.played = []
        self.callback = None
        self.stop_calls = 0

    def play(self, url, done_callback=None):
        self.played.append(url)
        self.callback = done_callback

    def stop(self):
        self.stop_calls += 1
        callback = self.callback
        try:
            if callback is not None:
                callback()
        finally:
            self.callback = None

    def finish(self):
        callback, self.callback = self.callback, None
        if callback is not None:
            callback()


def _satellite(tmp_path, **state_overrides):
    satellite = make_satellite(tmp_path, state_overrides)
    satellite.state.tts_player = _Player()
    satellite.send_messages = MagicMock()
    satellite.pipeline._emit = MagicMock()
    satellite.state.wake_words = {"Internal - MWW - Hey Jarvis": MagicMock()}
    satellite.state.active_wake_words = {"Internal - MWW - Hey Jarvis"}
    return satellite


def _start_by_button(satellite):
    satellite.pipeline.start_listening()
    satellite.state.tts_player.finish()
    _reset(satellite)


def _reset(satellite):
    satellite.state.tts_player.played.clear()
    satellite.send_messages.reset_mock()
    satellite.pipeline._emit.reset_mock()


def _sent(satellite):
    return [message for sent in satellite.send_messages.call_args_list for message in sent.args[0]]


def _assert_ended_with_the_sound(satellite):
    """The stop plays the pipeline ended sound and goes idle when it has finished."""
    player = satellite.state.tts_player
    assert player.played == [ENDED_SOUND]
    assert satellite.pipeline.active
    satellite.pipeline._emit.assert_not_called()

    player.finish()

    assert not satellite.pipeline.active
    satellite.pipeline._emit.assert_called_once_with(LVAEvent.IDLE)
    assert call.unduck(owner="conversation") in satellite.state.ducking.calls.mock_calls


def test_stop_while_listening_aborts_the_run(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)

    satellite.pipeline.stop_listening()

    assert _sent(satellite) == [ABORT]
    assert not satellite.pipeline._is_streaming_audio
    _assert_ended_with_the_sound(satellite)


def test_stop_while_listening_logs_the_abort(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)

    with caplog.at_level(logging.DEBUG):
        satellite.pipeline.stop_listening()

    assert "Aborting the run in Home Assistant (streaming audio: True)" in caplog.text
    assert "Playing pipeline ended sound after the stop" in caplog.text
    assert "Pipeline stopped manually (abort_run)" in caplog.text


def test_stop_without_pipeline_ended_sound_goes_idle_at_once(tmp_path):
    satellite = _satellite(tmp_path, pipeline_ended_sound="")
    _start_by_button(satellite)

    satellite.pipeline.stop_listening()

    assert satellite.state.tts_player.played == []
    assert not satellite.pipeline.active
    satellite.pipeline._emit.assert_called_once_with(LVAEvent.IDLE)


def test_stop_while_thinking_aborts_the_run_and_ignores_its_reply(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": "hello"})
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})
    _reset(satellite)

    satellite.pipeline.stop_listening()
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, {})

    assert _sent(satellite) == [ABORT]
    assert not satellite.pipeline._run_aborted
    _assert_ended_with_the_sound(satellite)


def test_events_of_the_stopped_run_are_logged_as_ignored(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.pipeline.stop_listening()

    with caplog.at_level(logging.DEBUG):
        satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})

    assert "Ignoring voice event VOICE_ASSISTANT_TTS_END of the run that was stopped" in caplog.text


def test_next_run_is_handled_after_a_stopped_run(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.pipeline.stop_listening()
    satellite.state.tts_player.finish()
    _reset(satellite)

    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": "http://tts"})

    assert not satellite.pipeline._run_aborted
    assert satellite.state.tts_player.played == ["http://tts"]


def test_stop_during_the_wake_sound_of_a_button_start_does_not_listen(tmp_path, caplog):
    satellite = _satellite(tmp_path)
    satellite.pipeline.start_listening()
    _reset(satellite)

    with caplog.at_level(logging.DEBUG):
        satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()
    assert not satellite.pipeline._is_streaming_audio
    assert "Skipping listening after the wakeup sound: the pipeline was stopped while it played" in caplog.text
    assert "Pipeline stopped manually (skip_listening)" in caplog.text
    _assert_ended_with_the_sound(satellite)


def test_stop_during_the_wake_sound_does_not_listen(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"))
    _reset(satellite)

    satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()
    _assert_ended_with_the_sound(satellite)


def test_stop_during_the_wake_sound_while_listening_aborts_the_run(tmp_path):
    satellite = _satellite(tmp_path, listen_during_wake_sound=True)
    satellite.pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"))
    _reset(satellite)

    satellite.pipeline.stop_listening()

    assert _sent(satellite) == [ABORT]
    assert satellite.state.tts_player.stop_calls == 1
    _assert_ended_with_the_sound(satellite)


def test_stop_during_the_reply_does_not_abort_the_run_nor_play_the_ended_sound(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": "http://tts"})
    satellite.pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_PROGRESS, {"tts_start_streaming": "1"})
    _reset(satellite)

    satellite.pipeline.stop_listening()

    assert ABORT not in _sent(satellite)
    assert any(type(message).__name__ == "VoiceAssistantAnnounceFinished" for message in _sent(satellite))
    assert ENDED_SOUND not in satellite.state.tts_player.played


def test_stop_before_a_follow_up_skips_it(tmp_path, timer):
    satellite = _satellite(tmp_path)
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    _reset(satellite)

    satellite.pipeline.stop_listening()
    timer.call_args.args[1]()

    satellite.send_messages.assert_not_called()
    _assert_ended_with_the_sound(satellite)


def test_follow_up_skipped_by_a_stop_is_logged(tmp_path, timer, caplog):
    satellite = _satellite(tmp_path)
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    satellite.pipeline.stop_listening()

    with caplog.at_level(logging.DEBUG):
        timer.call_args.args[1]()

    assert "Skipping continued conversation: the pipeline was stopped during the settle delay" in caplog.text


def test_stop_during_the_follow_up_sound_does_not_listen(tmp_path, timer):
    satellite = _satellite(tmp_path, continue_conversation_sound="/sounds/continued.flac", continue_conversation_sound_enabled=True)
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    timer.call_args.args[1]()
    _reset(satellite)

    satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()
    _assert_ended_with_the_sound(satellite)


def test_stop_while_listening_for_a_follow_up_aborts_the_run(tmp_path, timer):
    satellite = _satellite(tmp_path)
    satellite.pipeline._continue_conversation = True
    satellite.pipeline._tts_finished()
    timer.call_args.args[1]()
    satellite.send_messages.reset_mock()

    satellite.pipeline.stop_listening()

    assert _sent(satellite) == [ABORT]


def test_stop_when_idle_sends_nothing(tmp_path):
    satellite = _satellite(tmp_path)

    satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()
    satellite.pipeline._emit.assert_not_called()
    assert satellite.state.tts_player.played == []


def test_stop_after_a_run_without_end_sends_nothing(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.pipeline._run_requested = True

    satellite.pipeline.stop_listening()

    satellite.send_messages.assert_not_called()


def test_stop_during_the_ended_sound_goes_idle(tmp_path):
    satellite = _satellite(tmp_path)
    _start_by_button(satellite)
    satellite.pipeline.stop_listening()
    satellite.pipeline._emit.reset_mock()

    satellite.pipeline.stop_listening()

    assert not satellite.pipeline.active
    satellite.pipeline._emit.assert_called_once_with(LVAEvent.IDLE)


def test_button_start_plays_the_start_listening_sound(tmp_path):
    satellite = _satellite(tmp_path)

    satellite.pipeline.start_listening()

    assert satellite.state.tts_player.played == [satellite.state.start_listening_sound]
    satellite.send_messages.assert_not_called()


def test_button_start_waits_for_the_start_listening_sound_with_listen_during_wake_sound(tmp_path):
    satellite = _satellite(tmp_path, listen_during_wake_sound=True)

    satellite.pipeline.start_listening()

    assert satellite.state.tts_player.played == [satellite.state.start_listening_sound]
    assert _sent(satellite) == []
    assert not satellite.pipeline._is_streaming_audio

    satellite.state.tts_player.finish()

    assert _sent(satellite)[0].start
    assert _sent(satellite)[0].wake_word_phrase == ""
    assert satellite.pipeline._is_streaming_audio
    satellite.pipeline._emit.assert_called_once_with(LVAEvent.LISTENING)


def test_disconnect_during_the_wake_sound_goes_idle_without_the_ended_sound(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.state.connections.append(satellite)
    satellite.pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"))
    _reset(satellite)

    satellite.connection_lost(None)

    satellite.send_messages.assert_not_called()
    assert satellite.state.tts_player.played == []
    assert call(LVAEvent.IDLE) in satellite.pipeline._emit.call_args_list
    assert call(LVAEvent.LISTENING) not in satellite.pipeline._emit.call_args_list
