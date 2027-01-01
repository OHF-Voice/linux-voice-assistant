"""Unit tests for how a wake word detection is told to the Voice Incubator app."""

from pathlib import Path

import pytest

from linux_voice_assistant.incubator.detection import CallStart, call_start_for_detection
from linux_voice_assistant.models import AvailableWakeWord, DetectionResult, WakeWordType


def wake_word(wake_word_id, file_id="", phrase="Phrase"):
    return AvailableWakeWord(id=wake_word_id, type=WakeWordType.MICRO_WAKE_WORD, wake_word=phrase, trained_languages=[], wake_word_path=Path("x.json"), file_id=file_id)


AVAILABLE = {
    "Internal - MWW - Okay Nabu": wake_word("Internal - MWW - Okay Nabu", "okay_nabu"),
    "Internal - OWW - Hey Jarvis": wake_word("Internal - OWW - Hey Jarvis", "hey_jarvis_v0.1"),
    "Custom - MWW - Fancy": wake_word("Custom - MWW - Fancy", ""),
}


class TestCallStartForDetection:
    def test_the_name_is_the_model_file_the_app_knows(self):
        result = call_start_for_detection(DetectionResult("Internal - MWW - Okay Nabu", 0, 0.9, 0.7), AVAILABLE, "fallback")
        assert result.wake_word == "okay_nabu"

    def test_the_openwakeword_version_is_cut_off(self):
        result = call_start_for_detection(DetectionResult("Internal - OWW - Hey Jarvis", 1, 0.8, 0.5), AVAILABLE, "fallback")
        assert result.wake_word == "hey_jarvis"

    def test_a_model_without_file_id_is_named_by_its_id(self):
        result = call_start_for_detection(DetectionResult("Custom - MWW - Fancy", 0, 0.8, 0.5), AVAILABLE, "fallback")
        assert result.wake_word == "Custom - MWW - Fancy"

    def test_an_unknown_id_is_passed_on(self):
        assert call_start_for_detection(DetectionResult("something", 0, 0.8, 0.5), AVAILABLE, "fallback").wake_word == "something"

    def test_score_and_cutoff_use_the_range_of_the_protocol(self):
        result = call_start_for_detection(DetectionResult("Internal - MWW - Okay Nabu", 0, 1.0, 0.5), AVAILABLE, "fallback")
        assert (result.probability, result.max_probability, result.cutoff) == (255, 255, 128)

    @pytest.mark.parametrize("score, expected", [(0.0, 0), (0.5, 128), (1.0, 255), (1.7, 255), (-0.2, 0)])
    def test_values_are_limited_to_a_byte(self, score, expected):
        assert call_start_for_detection(DetectionResult("x", 0, score, 0.5), {}, "f").probability == expected

    def test_a_missing_score_is_zero(self):
        result = call_start_for_detection(DetectionResult("x", 0, None, None), {}, "f")
        assert (result.probability, result.cutoff) == (0, 0)

    def test_without_a_detection_the_fallback_name_is_used(self):
        assert call_start_for_detection(None, AVAILABLE, "okay nabu") == CallStart("okay nabu", 0, 0, 0)
