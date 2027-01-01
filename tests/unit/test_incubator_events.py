"""Unit tests for the mapping of Voice Incubator events to peripheral events."""

import pytest

from linux_voice_assistant.incubator.events import peripheral_events
from linux_voice_assistant.incubator.protocol import AppEvent
from linux_voice_assistant.peripheral_api import LVAEvent


def events(event_type, **data):
    return peripheral_events(AppEvent(event_type, data))


class TestPeripheralEvents:
    def test_listening(self):
        assert events("listening") == [(LVAEvent.LISTENING, None)]

    def test_processing_is_thinking(self):
        assert events("processing") == [(LVAEvent.THINKING, None)]

    def test_recognized_carries_the_text(self):
        assert events("recognized", text="  turn on the light ") == [(LVAEvent.STT_TEXT, {"text": "turn on the light"})]

    def test_not_recognized_carries_what_was_heard(self):
        assert events("not_recognized", heard="blah") == [(LVAEvent.STT_TEXT, {"text": "blah"})]

    @pytest.mark.parametrize("event", [("recognized", {"text": ""}), ("recognized", {}), ("not_recognized", {"heard": None}), ("responding", {"text": "  "})])
    def test_no_text_no_event(self, event):
        assert peripheral_events(AppEvent(*event)) == []

    def test_responding_carries_the_reply(self):
        assert events("responding", text="Done.") == [(LVAEvent.TTS_TEXT, {"text": "Done."})]

    def test_a_failed_result_is_an_error(self):
        assert events("result", ok=False) == [(LVAEvent.PIPELINE_ERROR, None)]

    @pytest.mark.parametrize("data", [{"ok": True}, {}])
    def test_a_good_result_shows_nothing(self, data):
        assert events("result", **data) == []

    def test_wake_rejected(self):
        assert events("wake_rejected") == [(LVAEvent.WAKE_WORD_REJECTED, None)]

    @pytest.mark.parametrize("event_type", ["timer_progress", "timer_ringing", "timer_stopped", "announcement", "night", "wake_overturned", "something_new"])
    def test_what_has_no_peripheral_event_yet_is_ignored(self, event_type):
        assert events(event_type, whatever=1) == []
