"""Unit tests for the decisions in the life of a Voice Incubator call."""

import pytest

from linux_voice_assistant.incubator.call import Refusal, accepted_output_rate, refusal_to_start, reopens_microphone
from linux_voice_assistant.incubator.protocol import Hangup


class TestRefusalToStart:
    def test_a_call_can_start_with_an_app_and_a_microphone(self):
        assert refusal_to_start(connected=True, in_call=False, muted=False) is None

    def test_no_app_no_call(self):
        assert refusal_to_start(connected=False, in_call=False, muted=False) is Refusal.NO_APP

    def test_only_one_call_at_a_time(self):
        assert refusal_to_start(connected=True, in_call=True, muted=False) is Refusal.IN_CALL

    def test_a_muted_microphone_does_not_listen(self):
        assert refusal_to_start(connected=True, in_call=False, muted=True) is Refusal.MUTED

    @pytest.mark.parametrize(
        "connected, in_call, muted, expected",
        [
            (False, True, True, Refusal.IN_CALL),
            (False, False, True, Refusal.MUTED),
            (True, True, True, Refusal.IN_CALL),
        ],
    )
    def test_the_reason_to_report_is_the_most_important_one(self, connected, in_call, muted, expected):
        assert refusal_to_start(connected, in_call, muted) is expected

    def test_every_refusal_has_a_sentence_for_the_log(self):
        assert all(refusal.value for refusal in Refusal)


class TestReopensMicrophone:
    def test_a_hangup_that_wants_an_answer_reopens_it(self):
        assert reopens_microphone(Hangup(reason="question", listen=True), muted=False) is True

    def test_a_plain_hangup_does_not(self):
        assert reopens_microphone(Hangup(reason="done", listen=False), muted=False) is False

    def test_a_muted_microphone_stays_closed(self):
        assert reopens_microphone(Hangup(reason="question", listen=True), muted=True) is False


class TestAcceptedOutputRate:
    def test_a_rate_that_was_offered_is_accepted(self):
        assert accepted_output_rate(48000, (16000, 48000)) is True

    def test_a_rate_that_was_not_offered_is_not(self):
        assert accepted_output_rate(44100, (16000, 48000)) is False

    def test_16_khz_alone(self):
        assert accepted_output_rate(48000, (16000,)) is False
