"""Tests for linux_voice_assistant/pipeline/wake_word_verification.py: buffer, verified start, accept, reject, timeout and stop."""

import logging
from typing import Any, Callable, List
from unittest.mock import MagicMock, patch

from aioesphomeapi.api_pb2 import VoiceAssistantAudio, VoiceAssistantRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.models import DetectionResult
from linux_voice_assistant.peripheral_api import LVAEvent
from linux_voice_assistant.pipeline import VoicePipeline
from linux_voice_assistant.pipeline.wake_word_verification import WakeWordVerificationPipeline

from .conftest import make_state

DETECTION = DetectionResult("Internal - MWW - Hey Jarvis", 0, 0.93, 0.7)
DATA = b"\x01\x00" * 1024
DATA2 = b"\x02\x00" * 1024


class FakeTimer:
    """A threading.Timer that only runs when the test says so."""

    created: List["FakeTimer"] = []

    def __init__(self, interval: float, function: Callable[[], Any]) -> None:
        self.interval = interval
        self.function = function
        self.cancelled = False
        self.daemon = False
        FakeTimer.created.append(self)

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self) -> None:
        self.function()


class Wanted:
    """What the pipeline's ``verification_wanted`` callback returns, changeable by the test."""

    def __init__(self, value: bool = True) -> None:
        self.value = value

    def __call__(self) -> bool:
        return self.value


def make_pipeline(tmp_path, wanted: bool = True) -> WakeWordVerificationPipeline:
    pipeline = WakeWordVerificationPipeline(make_state(tmp_path), MagicMock(), Wanted(wanted))
    pipeline._emit = MagicMock()  # type: ignore[method-assign]
    pipeline.duck = MagicMock()  # type: ignore[method-assign]
    return pipeline


def sent(pipeline) -> List[Any]:
    return [message for call in pipeline._connection.send_messages.call_args_list for message in call.args[0]]


def emitted(pipeline) -> List[LVAEvent]:
    return [call.args[0] for call in pipeline._emit.call_args_list]


def detect(pipeline) -> None:
    """Feed one block of audio, as the audio thread does before the wake words see it, then detect the wake word."""
    FakeTimer.created = []
    with patch("linux_voice_assistant.pipeline.wake_word_verification.threading.Timer", FakeTimer):
        pipeline.handle_audio(DATA, DATA2)
        pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"), DETECTION)


def fire_timeout() -> None:
    with patch("linux_voice_assistant.pipeline.wake_word_verification.threading.Timer", FakeTimer):
        FakeTimer.created[0].fire()


def event(pipeline, event_type: VoiceAssistantEventType, data=None) -> None:
    pipeline.handle_voice_event(event_type, data or {})


def test_implements_the_interface(tmp_path):
    pipeline: VoicePipeline = make_pipeline(tmp_path)
    assert not pipeline.active
    assert not pipeline.announcing


class TestBuffer:
    def test_kept_while_wanted(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        pipeline.handle_audio(DATA, DATA2)

        assert len(pipeline._wake_word_audio) == 1

    def test_not_kept_while_not_wanted(self, tmp_path):
        pipeline = make_pipeline(tmp_path, wanted=False)

        pipeline.handle_audio(DATA, DATA2)

        assert pipeline._wake_word_audio == ()

    def test_not_kept_while_muted(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.state.muted = True

        pipeline.handle_audio(DATA, DATA2)

        assert pipeline._wake_word_audio == ()

    def test_not_kept_without_second_channel(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        pipeline.handle_audio(DATA)

        assert pipeline._wake_word_audio == ()

    def test_dropped_while_a_conversation_runs(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.handle_audio(DATA, DATA2)
        pipeline._pipeline_active = True

        pipeline.handle_audio(DATA, DATA2)

        assert pipeline._wake_word_audio == ()

    def test_dropped_on_reset(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.handle_audio(DATA, DATA2)

        pipeline.reset()

        assert pipeline._wake_word_audio == ()


class TestVerifiedStart:
    def test_start_request_carries_the_wake_word_audio(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        detect(pipeline)

        request = sent(pipeline)[0]
        assert isinstance(request, VoiceAssistantRequest)
        assert request.start
        assert request.wake_word_id == DETECTION.wake_word_id
        assert request.wake_word_audio_bytes == len(DATA)
        assert request.wake_word_audio_bytes2 == len(DATA2)
        assert request.audio_settings.volume_multiplier == 1.0

    def test_buffered_audio_follows_the_request(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        detect(pipeline)

        audio = [message for message in sent(pipeline) if isinstance(message, VoiceAssistantAudio)]
        assert b"".join(m.data for m in audio) == DATA
        assert b"".join(m.data2 for m in audio) == DATA2

    def test_live_audio_streams_at_once(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        detect(pipeline)

        assert pipeline._is_streaming_audio
        assert pipeline._run_requested
        assert emitted(pipeline) == [LVAEvent.WAKE_WORD_DETECTED, LVAEvent.LISTENING]

    def test_no_wake_sound_and_no_ducking(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        detect(pipeline)

        pipeline.state.tts_player.play.assert_not_called()
        pipeline.duck.assert_not_called()

    def test_verdict_timeout_starts(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        detect(pipeline)

        assert [timer.interval for timer in FakeTimer.created] == [2.0]

    def test_not_wanted_starts_as_the_standard_pipeline(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.handle_audio(DATA, DATA2)
        pipeline._verification_wanted.value = False

        pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"), DETECTION)

        assert not sent(pipeline)
        pipeline.state.tts_player.play.assert_called_once()
        pipeline.duck.assert_called_once_with()

    def test_without_buffered_audio_starts_as_the_standard_pipeline(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"), DETECTION)

        pipeline.state.tts_player.play.assert_called_once()

    def test_button_starts_as_the_standard_pipeline(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.handle_audio(DATA, DATA2)

        with patch("linux_voice_assistant.pipeline.wake_word_verification.has_active_wake_word", return_value=True):
            pipeline.start_listening()

        pipeline.state.tts_player.play.assert_called_once()
        pipeline.duck.assert_called_once_with()

    def test_button_start_waits_for_the_start_listening_sound_with_listen_during_wake_sound(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.state.listen_during_wake_sound = True

        with patch("linux_voice_assistant.pipeline.wake_word_verification.has_active_wake_word", return_value=True):
            pipeline.start_listening()

        assert not sent(pipeline)
        assert pipeline.state.tts_player.play.call_args.args == (pipeline.state.start_listening_sound,)
        pipeline.state.tts_player.play.call_args.kwargs["done_callback"]()

        assert sent(pipeline)[0].start
        assert sent(pipeline)[0].wake_word_phrase == ""

    def test_start_is_logged(self, tmp_path, caplog):
        pipeline = make_pipeline(tmp_path)

        with caplog.at_level(logging.DEBUG):
            detect(pipeline)

        assert "with wake word audio for verification (phrase 'Internal - MWW - Hey Jarvis', probability 0.930, threshold 0.700)" in caplog.text


class TestVerdict:
    def test_accepted_ducks_and_stops_the_timeout(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)

        pipeline.duck.assert_called_once_with()
        assert FakeTimer.created[0].cancelled
        pipeline.state.tts_player.play.assert_not_called()

    def test_accepted_plays_the_wake_sound_with_wake_sound_after_verification(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.state.wake_sound_after_verification = True
        detect(pipeline)
        pipeline.state.tts_player.play.assert_not_called()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)

        pipeline.state.tts_player.play.assert_called_once_with(pipeline.state.wakeup_sound)
        assert pipeline._is_streaming_audio

    def test_rejected_plays_no_wake_sound_with_wake_sound_after_verification(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.state.wake_sound_after_verification = True
        detect(pipeline)

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        pipeline.state.tts_player.play.assert_not_called()

    def test_wake_word_end_without_verification_does_not_duck(self, tmp_path):
        pipeline = make_pipeline(tmp_path)

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)

        pipeline.duck.assert_not_called()

    def test_rejected_goes_idle(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        pipeline._emit.reset_mock()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        assert not pipeline._is_streaming_audio
        assert not pipeline.active
        assert emitted(pipeline) == [LVAEvent.WAKE_WORD_REJECTED, LVAEvent.IDLE]
        assert FakeTimer.created[0].cancelled
        pipeline.duck.assert_not_called()

    def test_run_end_after_rejection_is_quiet(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member
        pipeline._emit.reset_mock()
        pipeline._connection.send_messages.reset_mock()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        pipeline.state.tts_player.play.assert_not_called()
        pipeline._emit.assert_not_called()
        pipeline._connection.send_messages.assert_not_called()

    def test_next_run_ends_normally_again(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        pipeline.state.tts_player.play.assert_called_once_with(pipeline.state.pipeline_ended_sound, done_callback=pipeline._pipeline_ended_sound_finished)

    def test_rejection_is_logged(self, tmp_path, caplog):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        with caplog.at_level(logging.DEBUG):
            event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        assert "Wake word verification ended: rejected" in caplog.text

    def test_rejection_without_verification_is_ignored(self, tmp_path, caplog):
        pipeline = make_pipeline(tmp_path)

        with caplog.at_level(logging.DEBUG):
            event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        pipeline._emit.assert_not_called()
        assert "Ignoring wake word rejection, LVA is not waiting for a verdict" in caplog.text


class TestTimeout:
    def test_aborts_the_run_and_shows_the_error(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        pipeline._emit.reset_mock()
        pipeline._connection.send_messages.reset_mock()

        fire_timeout()

        assert not pipeline._is_streaming_audio
        assert sent(pipeline) == [VoiceAssistantRequest(start=False)]
        assert emitted(pipeline) == [LVAEvent.PIPELINE_ERROR]
        assert pipeline.active

    def test_goes_idle_after_one_second(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        fire_timeout()
        pipeline._emit.reset_mock()

        idle_timer = FakeTimer.created[1]
        idle_timer.fire()

        assert idle_timer.interval == 1.0
        assert not pipeline.active
        assert emitted(pipeline) == [LVAEvent.IDLE]

    def test_events_after_the_timeout_change_nothing(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        fire_timeout()
        pipeline._emit.reset_mock()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_ERROR, {"code": "stt-stream-failed"})
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        pipeline._emit.assert_not_called()
        pipeline.state.tts_player.play.assert_not_called()

    def test_late_rejection_is_ignored(self, tmp_path, caplog):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        fire_timeout()
        pipeline._emit.reset_mock()

        with caplog.at_level(logging.DEBUG):
            event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)  # pylint: disable=no-member

        pipeline._emit.assert_not_called()
        assert pipeline.active
        assert "Ignoring voice event VOICE_ASSISTANT_WAKE_WORD_REJECTED of the run that was stopped" in caplog.text

    def test_late_acceptance_is_ignored(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        fire_timeout()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)

        pipeline.duck.assert_not_called()

    def test_cancelled_timeout_does_nothing(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)
        pipeline._connection.send_messages.reset_mock()

        FakeTimer.created[0].fire()

        pipeline._connection.send_messages.assert_not_called()

    def test_timeout_is_logged(self, tmp_path, caplog):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        with caplog.at_level(logging.WARNING):
            fire_timeout()

        assert "neither accepted nor rejected the wake word within 2.0 s (wake-word-verification-timeout)" in caplog.text


class TestTimeoutCancelled:
    def test_by_run_end(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        assert FakeTimer.created[0].cancelled

    def test_by_error(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_ERROR, {"code": "stt-no-text-recognized"})

        assert FakeTimer.created[0].cancelled
        assert LVAEvent.PIPELINE_ERROR in emitted(pipeline)

    def test_by_stop(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        pipeline.stop_listening()

        assert FakeTimer.created[0].cancelled

    def test_by_mute(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        pipeline.mute()

        assert FakeTimer.created[0].cancelled

    def test_by_reset(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)

        pipeline.reset()

        assert FakeTimer.created[0].cancelled


class TestStop:
    def test_stop_while_waiting_aborts_the_run(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        pipeline._connection.send_messages.reset_mock()

        pipeline.stop_listening()

        assert not pipeline._is_streaming_audio
        assert sent(pipeline) == [VoiceAssistantRequest(start=False)]
        pipeline.state.tts_player.play.assert_called_once_with(pipeline.state.pipeline_ended_sound, done_callback=pipeline._pipeline_ended_sound_finished)

    def test_events_after_the_stop_change_nothing(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        pipeline.stop_listening()
        pipeline.state.tts_player.play.reset_mock()

        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        pipeline.duck.assert_not_called()
        pipeline.state.tts_player.play.assert_not_called()

    def test_stop_after_acceptance_aborts_the_run(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        detect(pipeline)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)
        pipeline._connection.send_messages.reset_mock()

        pipeline.stop_listening()

        assert sent(pipeline) == [VoiceAssistantRequest(start=False)]


class TestFollowUp:
    def test_follow_up_starts_without_wake_word_audio(self, tmp_path):
        pipeline = make_pipeline(tmp_path)
        pipeline.state.continue_conversation_sound_enabled = False
        detect(pipeline)
        verified_phrase = sent(pipeline)[0].wake_word_phrase
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)
        event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END, {"continue_conversation": "1"})
        pipeline._connection.send_messages.reset_mock()
        FakeTimer.created = []

        with patch("linux_voice_assistant.pipeline.wake_word_verification.threading.Timer", FakeTimer):
            # The run ends without a spoken reply, so the follow-up starts after the settle delay
            event(pipeline, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)
            FakeTimer.created[0].fire()

        requests = [message for message in sent(pipeline) if isinstance(message, VoiceAssistantRequest)]
        assert len(requests) == 1
        assert requests[0].start
        assert requests[0].wake_word_phrase == verified_phrase
        assert requests[0].wake_word_id == ""
        assert requests[0].wake_word_audio_bytes == 0
