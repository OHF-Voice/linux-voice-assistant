"""Tests for linux_voice_assistant/pipeline/wake_word_verification.py (placeholder: every member raises NotImplementedError)."""

from unittest.mock import MagicMock

import pytest
from aioesphomeapi.model import VoiceAssistantEventType

from linux_voice_assistant.pipeline import VoicePipeline
from linux_voice_assistant.pipeline.wake_word_verification import WakeWordVerificationPipeline

from .conftest import make_state


def _pipeline(tmp_path) -> VoicePipeline:
    return WakeWordVerificationPipeline(make_state(tmp_path), MagicMock())


@pytest.mark.parametrize(
    "use",
    [
        lambda p: p.active,
        lambda p: p.announcing,
        lambda p: p.wakeup(MagicMock()),
        lambda p: p.start_listening(),
        lambda p: p.stop_listening(),
        lambda p: p.handle_voice_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {}),
        lambda p: p.handle_audio(b"\x00"),
        lambda p: p.announce(MagicMock()),
        lambda p: p.duck(),
        lambda p: p.unduck(),
        lambda p: p.mute(),
        lambda p: p.reset(),
        lambda p: p.end_after_last_disconnect(timer_ringing=False),
    ],
)
def test_every_member_is_not_implemented_yet(tmp_path, use):
    with pytest.raises(NotImplementedError, match="The wake word verification pipeline is not implemented yet"):
        use(_pipeline(tmp_path))
