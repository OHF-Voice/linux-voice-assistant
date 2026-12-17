"""End-to-end tests: Home Assistant's wake word selects show the active wake words when it sets LVA up (docs/behavior.md, "Default wake words in Home Assistant")."""

import asyncio
from typing import AsyncIterator

import pytest

from .conftest import LVA_START_TIMEOUT
from .fake_ha import NO_WAKE_WORD, HomeAssistantSetup
from .lva import LvaProcess
from .waiting import wait_until

DEFAULT_WAKE_WORD = "Okay Nabu"
SECOND_WAKE_WORD = "Hey Jarvis"

#: LVA closes the connection 1 s after a handshake; waiting this long shows that no further reconnect follows
NO_RECONNECT_SECONDS = 4.0


@pytest.fixture
async def home_assistant(fresh_lva: LvaProcess) -> AsyncIterator[HomeAssistantSetup]:
    setup = HomeAssistantSetup(fresh_lva.api_port)
    yield setup
    await setup.disconnect()


async def _wait_for_first_select(home_assistant: HomeAssistantSetup, option: str) -> None:
    await wait_until(lambda: home_assistant.selects[0].option == option, 15.0, f"first wake word select shows {option!r}")


async def test_first_setup_shows_the_default_wake_word(home_assistant: HomeAssistantSetup) -> None:
    """When Home Assistant sets LVA up, its selects miss the first handshake. LVA reconnects once, after that the first select shows the default wake word."""
    await home_assistant.connect()
    assert home_assistant.selects[0].option is None

    await _wait_for_first_select(home_assistant, DEFAULT_WAKE_WORD)
    await asyncio.sleep(NO_RECONNECT_SECONDS)

    assert home_assistant.connects == 2
    assert home_assistant.selects[1].option == NO_WAKE_WORD


async def test_restart_before_setup_still_shows_the_default_wake_word(fresh_lva: LvaProcess, home_assistant: HomeAssistantSetup) -> None:
    """LVA restarts before Home Assistant sets it up. The default wake words are stored by then, the first select still shows the default wake word."""
    mark = fresh_lva.log_mark()
    fresh_lva.stop()
    fresh_lva.start()
    assert fresh_lva.wait_for_log("Server started", LVA_START_TIMEOUT, since=mark), fresh_lva.log_since(mark)

    await home_assistant.connect()

    await _wait_for_first_select(home_assistant, DEFAULT_WAKE_WORD)
    await asyncio.sleep(NO_RECONNECT_SECONDS)
    assert home_assistant.connects == 2


async def test_chosen_wake_words_stay_after_a_restart(fresh_lva: LvaProcess, home_assistant: HomeAssistantSetup) -> None:
    """After the setup a second wake word is chosen in Home Assistant. When LVA restarts, Home Assistant reconnects once and both selects keep their wake word."""
    await home_assistant.connect()
    await _wait_for_first_select(home_assistant, DEFAULT_WAKE_WORD)
    await asyncio.sleep(NO_RECONNECT_SECONDS)
    await home_assistant.select(1, SECOND_WAKE_WORD)
    assert [select.option for select in home_assistant.selects] == [DEFAULT_WAKE_WORD, SECOND_WAKE_WORD]

    connects = home_assistant.connects
    mark = fresh_lva.log_mark()
    fresh_lva.stop()
    fresh_lva.start()
    assert fresh_lva.wait_for_log("Server started", LVA_START_TIMEOUT, since=mark), fresh_lva.log_since(mark)

    await wait_until(lambda: home_assistant.connects == connects + 1, 30.0, "Home Assistant reconnected after the restart")
    await asyncio.sleep(NO_RECONNECT_SECONDS)
    assert home_assistant.connects == connects + 1
    assert [select.option for select in home_assistant.selects] == [DEFAULT_WAKE_WORD, SECOND_WAKE_WORD]
