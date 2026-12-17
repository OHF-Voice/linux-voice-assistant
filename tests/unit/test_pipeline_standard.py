"""Tests for linux_voice_assistant/pipeline/standard.py used on its own, without a satellite (the conversation flow is covered by the test_satellite_* files), and for the stop decision."""

import logging
from unittest.mock import MagicMock, call

from aioesphomeapi.api_pb2 import VoiceAssistantAnnounceRequest, VoiceAssistantAudio  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.peripheral_api import LVAEvent
from linux_voice_assistant.pipeline import StandardPipeline
from linux_voice_assistant.pipeline.standard import PipelineStop

from .conftest import make_state


def _pipeline(tmp_path, **state_overrides):
    state = make_state(tmp_path, **state_overrides)
    state.duck_music = MagicMock()
    state.unduck_music = MagicMock()
    connection = MagicMock()
    return StandardPipeline(state, connection), connection


def test_new_pipeline_is_idle(tmp_path):
    pipeline, _ = _pipeline(tmp_path)

    assert pipeline.active is False
    assert pipeline.announcing is False


def test_audio_is_sent_through_the_connection_while_listening(tmp_path):
    pipeline, connection = _pipeline(tmp_path)
    pipeline._is_streaming_audio = True

    pipeline.handle_audio(b"\x01\x02", b"\x03\x04")

    connection.send_messages.assert_called_once_with([VoiceAssistantAudio(data=b"\x01\x02", data2=b"\x03\x04")])


def test_audio_is_not_sent_while_not_listening(tmp_path):
    pipeline, connection = _pipeline(tmp_path)

    pipeline.handle_audio(b"\x01\x02")

    connection.send_messages.assert_not_called()


def test_announcement_ducks_and_plays(tmp_path):
    pipeline, _ = _pipeline(tmp_path)

    pipeline.announce(VoiceAssistantAnnounceRequest(media_id="http://tts", preannounce_media_id="http://chime", text="Hello"))

    assert pipeline.announcing is True
    pipeline.state.duck_music.assert_called_once_with(owner="announce")
    pipeline.state.tts_player.play.assert_called_once()
    assert pipeline.state.tts_player.play.call_args.args[0] == ["http://chime", "http://tts"]


def test_peripheral_events_go_to_the_peripheral_api(tmp_path):
    pipeline, _ = _pipeline(tmp_path)
    pipeline.state.peripheral_api = MagicMock()

    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START, {})

    pipeline.state.peripheral_api.emit_event_sync.assert_called_once_with(LVAEvent.SPEECH_DETECTED, None)


def test_mute_stops_streaming_and_playback(tmp_path):
    pipeline, _ = _pipeline(tmp_path)
    pipeline._is_streaming_audio = True

    pipeline.mute()

    assert pipeline._is_streaming_audio is False
    pipeline.state.tts_player.stop.assert_called_once_with()


def test_reset_forgets_the_conversation(tmp_path):
    pipeline, _ = _pipeline(tmp_path)
    pipeline._pipeline_active = True
    pipeline._is_streaming_audio = True
    pipeline._announce_ducking = True
    pipeline._follow_up_pending = True
    pipeline._run_requested = True

    pipeline.reset()

    assert pipeline.active is False
    assert pipeline.announcing is False
    assert pipeline._is_streaming_audio is False
    assert pipeline._follow_up_pending is False
    assert pipeline._run_requested is False


def test_end_after_last_disconnect_releases_every_owner_and_stops_playback(tmp_path):
    pipeline, _ = _pipeline(tmp_path)

    pipeline.end_after_last_disconnect(timer_ringing=False)

    assert pipeline.state.unduck_music.call_args_list == [call(owner="conversation"), call(owner="timer"), call(owner="announce")]
    pipeline.state.tts_player.stop.assert_called_once_with()


def test_end_after_last_disconnect_keeps_the_ducking_of_a_ringing_timer(tmp_path):
    pipeline, _ = _pipeline(tmp_path)

    pipeline.end_after_last_disconnect(timer_ringing=True)

    assert pipeline.state.unduck_music.call_args_list == [call(owner="conversation"), call(owner="announce")]


def test_end_after_last_disconnect_logs_a_failing_player(tmp_path, caplog):
    pipeline, _ = _pipeline(tmp_path)
    pipeline.state.tts_player.stop.side_effect = RuntimeError("mpv gone")

    with caplog.at_level(logging.ERROR, logger="linux_voice_assistant.pipeline.standard"):
        pipeline.end_after_last_disconnect(timer_ringing=False)

    assert "Failed to stop TTS player during disconnect" in caplog.text


def test_open_run_without_reply_is_aborted():
    assert PipelineStop.for_phase(run_requested=True, reply_started=False, follow_up_pending=False, listening_pending=False) == PipelineStop.ABORT_RUN


def test_open_run_with_a_reply_stops_the_playback():
    assert PipelineStop.for_phase(run_requested=True, reply_started=True, follow_up_pending=False, listening_pending=False) == PipelineStop.STOP_PLAYBACK


def test_pause_before_a_follow_up_skips_it():
    assert PipelineStop.for_phase(run_requested=False, reply_started=False, follow_up_pending=True, listening_pending=False) == PipelineStop.SKIP_FOLLOW_UP


def test_sound_before_listening_skips_listening():
    assert PipelineStop.for_phase(run_requested=False, reply_started=False, follow_up_pending=False, listening_pending=True) == PipelineStop.SKIP_LISTENING


def test_without_run_or_follow_up_the_playback_is_stopped():
    assert PipelineStop.for_phase(run_requested=False, reply_started=False, follow_up_pending=False, listening_pending=False) == PipelineStop.STOP_PLAYBACK


def test_decision_is_logged(caplog):
    with caplog.at_level(logging.DEBUG):
        PipelineStop.for_phase(run_requested=True, reply_started=False, follow_up_pending=False, listening_pending=False)

    assert "Stopping the pipeline: abort_run (run requested: True, reply started: False, follow-up pending: False, listening pending: False)" in caplog.text
