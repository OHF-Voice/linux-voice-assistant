"""End-to-end tests: where the wake word and stop word sensitivities come from and when they change (docs/behavior.md, "Two wake words" and "Stop word")."""

import json
from pathlib import Path
from typing import Any, AsyncIterator, Dict

import pytest

from .conftest import LVA_START_TIMEOUT
from .fake_ha import FakeHomeAssistant
from .lva import LvaProcess
from .waiting import wait_until

WAKE_WORD_1_SENSITIVITY = "Wake Word 1 Sensitivity"
HEY_JARVIS = "Internal - MWW - Hey Jarvis"

#: ``probability_cutoff`` in wakewords/internal/microwakeword/okay_nabu.json, hey_jarvis.json and stop.json
OKAY_NABU_CUTOFF = 0.85
HEY_JARVIS_CUTOFF = 0.97
STOP_CUTOFF = 0.5

CHOSEN_SENSITIVITY = 0.6


@pytest.fixture
async def home_assistant(fresh_lva: LvaProcess) -> AsyncIterator[FakeHomeAssistant]:
    connection = FakeHomeAssistant()
    await connection.connect(fresh_lva.api_port)
    yield connection
    await connection.disconnect()


async def test_missing_sensitivities_are_taken_from_the_models_and_stored(tmp_path: Path, home_assistant: FakeHomeAssistant) -> None:
    """A new installation stores the cutoffs of the default wake word and the stop word model, and Home Assistant shows the wake word's one."""
    preferences = _read_preferences(tmp_path)
    assert preferences["wake_word_1_sensitivity"] == pytest.approx(OKAY_NABU_CUTOFF)
    assert preferences["stop_word_sensitivity"] == pytest.approx(STOP_CUTOFF)

    await _wait_for_number(home_assistant, WAKE_WORD_1_SENSITIVITY, OKAY_NABU_CUTOFF)


async def test_other_wake_word_replaces_the_chosen_sensitivity_with_its_cutoff(tmp_path: Path, home_assistant: FakeHomeAssistant) -> None:
    """A sensitivity chosen in Home Assistant is stored. When another wake word is selected for the slot, the new model's cutoff is stored and shown."""
    await _choose_sensitivity(home_assistant, tmp_path, CHOSEN_SENSITIVITY)

    await home_assistant.client.set_voice_assistant_configuration([HEY_JARVIS])

    await wait_until(lambda: _stored_wake_word_1_sensitivity(tmp_path) == pytest.approx(HEY_JARVIS_CUTOFF), 10.0, "Hey Jarvis cutoff stored")
    await _wait_for_number(home_assistant, WAKE_WORD_1_SENSITIVITY, HEY_JARVIS_CUTOFF)


async def test_chosen_sensitivity_stays_after_a_restart(fresh_lva: LvaProcess, tmp_path: Path, home_assistant: FakeHomeAssistant) -> None:
    """A sensitivity chosen in Home Assistant is kept when LVA restarts with the same wake word."""
    await _choose_sensitivity(home_assistant, tmp_path, CHOSEN_SENSITIVITY)
    await home_assistant.disconnect()

    mark = fresh_lva.log_mark()
    fresh_lva.stop()
    fresh_lva.start()
    assert fresh_lva.wait_for_log("Server started", LVA_START_TIMEOUT, since=mark), fresh_lva.log_since(mark)

    assert _stored_wake_word_1_sensitivity(tmp_path) == pytest.approx(CHOSEN_SENSITIVITY)
    after_restart = FakeHomeAssistant()
    await after_restart.connect(fresh_lva.api_port)
    try:
        await _wait_for_number(after_restart, WAKE_WORD_1_SENSITIVITY, CHOSEN_SENSITIVITY)
    finally:
        await after_restart.disconnect()


async def _choose_sensitivity(home_assistant: FakeHomeAssistant, preferences_dir: Path, value: float) -> None:
    home_assistant.client.number_command(home_assistant.entity_by_name(WAKE_WORD_1_SENSITIVITY).key, value)
    await wait_until(lambda: _stored_wake_word_1_sensitivity(preferences_dir) == pytest.approx(value), 10.0, f"sensitivity {value} stored")


async def _wait_for_number(home_assistant: FakeHomeAssistant, name: str, value: float) -> None:
    key = home_assistant.entity_by_name(name).key
    await wait_until(lambda: key in home_assistant.states and home_assistant.states[key].state == pytest.approx(value), 10.0, f"{name} shows {value}")


def _stored_wake_word_1_sensitivity(preferences_dir: Path) -> Any:
    """Stored value, or None while LVA is still writing the file."""
    try:
        return _read_preferences(preferences_dir).get("wake_word_1_sensitivity")
    except json.JSONDecodeError:
        return None


def _read_preferences(preferences_dir: Path) -> Dict[str, Any]:
    preferences: Dict[str, Any] = json.loads((preferences_dir / "preferences.json").read_text(encoding="utf-8"))
    return preferences
