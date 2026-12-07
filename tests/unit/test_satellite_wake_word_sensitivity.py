"""Unit tests for the stored wake word sensitivities when Home Assistant changes the active wake words."""

from unittest.mock import MagicMock, patch

from aioesphomeapi.api_pb2 import VoiceAssistantSetConfiguration  # type: ignore  # pylint: disable=no-name-in-module

from linux_voice_assistant.models import AvailableWakeWord, WakeWordSelection, WakeWordType
from tests.unit.conftest import make_satellite

OKAY_NABU = "Internal - MWW - Okay Nabu"
HEY_JARVIS = "Internal - MWW - Hey Jarvis"


def make_sat_with_okay_nabu_in_first_slot(tmp_path, first_sensitivity):
    sat = make_satellite(tmp_path)
    words = [
        AvailableWakeWord(f"Internal - MWW - {phrase}", WakeWordType.MICRO_WAKE_WORD, phrase, ["en"], tmp_path / f"{file_id}.json", origin="internal", file_id=file_id, probability_cutoff=cutoff)
        for phrase, file_id, cutoff in (("Okay Nabu", "okay_nabu", 0.85), ("Hey Jarvis", "hey_jarvis", 0.97))
    ]
    sat.state.available_wake_words = {word.id: word for word in words}
    sat.state.wake_words = {OKAY_NABU: MagicMock()}
    sat.state.active_wake_words = {OKAY_NABU}
    sat.state.preferences.active_wake_words = [WakeWordSelection("internal", "mww", "okay_nabu"), None]
    sat.state.preferences.wake_word_1_sensitivity = first_sensitivity
    return sat


def test_other_wake_word_in_slot_stores_its_cutoff(tmp_path):
    sat = make_sat_with_okay_nabu_in_first_slot(tmp_path, first_sensitivity=0.5)

    with patch.object(AvailableWakeWord, "load", return_value=MagicMock()):
        list(sat.handle_message(VoiceAssistantSetConfiguration(active_wake_words=[HEY_JARVIS])))

    assert sat.state.preferences.active_wake_words == [WakeWordSelection("internal", "mww", "hey_jarvis"), None]
    assert sat.state.preferences.wake_word_1_sensitivity == 0.97


def test_same_wake_word_keeps_its_stored_sensitivity(tmp_path):
    sat = make_sat_with_okay_nabu_in_first_slot(tmp_path, first_sensitivity=0.5)

    list(sat.handle_message(VoiceAssistantSetConfiguration(active_wake_words=[OKAY_NABU])))

    assert sat.state.preferences.wake_word_1_sensitivity == 0.5
