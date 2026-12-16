"""Muting in the middle of a run ends the conversation, in every pipeline.

A reply played while muted is replaced by the unmute sound on the shared assistant player, which drops its
``done_callback``; the pipeline then stays active and ignores every wake word until a restart.
"""

from unittest.mock import MagicMock, patch

import pytest
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.pipeline import StandardPipeline
from linux_voice_assistant.pipeline.wake_word_verification import WakeWordVerificationPipeline

from .conftest import make_state

TTS_URL = "http://example.com/tts.mp3"


@pytest.fixture(name="pipeline", params=["standard", "wake_word_verification"])
def pipeline_fixture(request, tmp_path):
    state = make_state(tmp_path)
    if request.param == "standard":
        pipeline = StandardPipeline(state, MagicMock())
    else:
        pipeline = WakeWordVerificationPipeline(state, MagicMock(), lambda: False)
    pipeline._emit = MagicMock()  # type: ignore[method-assign]
    return pipeline


@pytest.fixture(name="timer", autouse=True)
def timer_fixture():
    timer = MagicMock()
    with (
        patch("linux_voice_assistant.pipeline.standard.threading.Timer", timer),
        patch("linux_voice_assistant.pipeline.wake_word_verification.threading.Timer", timer),
    ):
        yield timer


def _mute(pipeline):
    pipeline.state.muted = True
    pipeline.mute()


def _run_muted_before_reply(pipeline, continue_conversation="1"):
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": TTS_URL})
    _mute(pipeline)
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": "what time is it"})
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, {})
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END, {"continue_conversation": continue_conversation})
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": TTS_URL})
    pipeline.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, {})


def _played(pipeline):
    return [c.args[0] for c in pipeline.state.tts_player.play.call_args_list]


def test_reply_is_not_played_while_muted(pipeline):
    _run_muted_before_reply(pipeline)

    assert TTS_URL not in _played(pipeline)


def test_run_end_while_muted_ends_the_pipeline(pipeline, timer):
    _run_muted_before_reply(pipeline)

    assert pipeline.active is False
    assert not pipeline.state.stop_word_requests.active
    timer.assert_not_called()


def test_run_end_while_muted_plays_no_pipeline_ended_sound(pipeline):
    _run_muted_before_reply(pipeline, continue_conversation="0")

    assert pipeline.state.pipeline_ended_sound not in _played(pipeline)
    assert pipeline.active is False


def test_no_thinking_sound_while_muted(pipeline):
    pipeline.state.thinking_sound_enabled = True

    _run_muted_before_reply(pipeline)

    assert pipeline.state.processing_sound not in _played(pipeline)


def test_unmuting_after_the_run_leaves_the_pipeline_free(pipeline):
    _run_muted_before_reply(pipeline)

    pipeline.state.muted = False
    pipeline.state.tts_player.play(pipeline.state.unmute_sound)

    assert pipeline.active is False
