"""Button sounds against a real LVA (docs/behavior.md, Button sounds): every button sound is a marker tone, the normal sounds stay."""

# pylint: disable=redefined-outer-name, unused-argument, duplicate-code

import asyncio
from pathlib import Path
from typing import AsyncIterator, Iterator, Tuple

import pytest

from ..audio import TTS_TONE_HZ, SpeakerRecorder
from ..fake_ha import FakeHomeAssistant
from ..instances import home_assistant_of, running_lva
from ..lva import LvaProcess
from ..waiting import wait_until
from .v2_client import V2Client

MARKER = str(Path(__file__).resolve().parents[1] / "fixtures" / "tts_marker.wav")
OPTIONS = ("wakeup", "pipeline-ended", "mute", "unmute", "volume-step", "volume-limit")


@pytest.fixture(scope="module")
def button_lva(virtual_audio: object, tmp_path_factory: pytest.TempPathFactory) -> Iterator[LvaProcess]:
    """An LVA with the marker tone as every button sound."""
    args = [value for name in OPTIONS for value in (f"--button-{name}-sound", MARKER)]
    with running_lva(tmp_path_factory.mktemp("lva-button-sounds"), "button-sounds", args) as process:
        yield process


@pytest.fixture
async def session(button_lva: LvaProcess) -> AsyncIterator[Tuple[FakeHomeAssistant, V2Client]]:
    async with home_assistant_of(button_lva) as ha:
        peripheral = V2Client()
        await peripheral.connect(button_lva.peripheral_port)
        try:
            yield ha, peripheral
        finally:
            await peripheral.disconnect()


async def test_button_start_and_stop_play_the_button_sounds(session: Tuple[FakeHomeAssistant, V2Client], speaker: SpeakerRecorder) -> None:
    """A button start and a button stop while listening play the configured button sounds."""
    _, peripheral = session
    events, mark = peripheral.mark(), speaker.mark()
    await peripheral.command("listening_start")
    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the button wake sound was not played"
    await peripheral.wait_for("state", events, state="listening")
    await asyncio.sleep(0.5)

    mark = speaker.mark()
    await peripheral.command("listening_stop")

    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the button pipeline ended sound was not played"
    await peripheral.wait_for("state", events, state="idle", timeout=8)


async def test_only_a_button_mute_plays_the_button_sounds(session: Tuple[FakeHomeAssistant, V2Client], speaker: SpeakerRecorder) -> None:
    """Mute and unmute by button play the button sounds, the Mute switch of Home Assistant keeps the normal sounds."""
    ha, peripheral = session
    mute = ha.entity_by_name("Mute").key
    for command in ("muted_on", "muted_off"):
        mark = speaker.mark()
        await peripheral.command(command)
        assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), f"the button sound of {command} was not played"
        await asyncio.sleep(2.5)

    for muted in (True, False):
        mark = speaker.mark()
        ha.client.switch_command(mute, muted)
        await _wait_for_switch(ha, mute, muted)
        assert await speaker.wait_for_sound(mark, timeout=5), "the normal sound was not played"
        await asyncio.sleep(1.5)
        assert not await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=0.5), "Home Assistant played a button sound"


@pytest.mark.parametrize("volume, command", [(50, "volume_up"), (100, "volume_up")])
async def test_volume_buttons_play_the_button_sounds(session: Tuple[FakeHomeAssistant, V2Client], speaker: SpeakerRecorder, volume: int, command: str) -> None:
    """The volume step and the volume limit play the configured button sounds."""
    _, peripheral = session
    await peripheral.command("volume_set", {"volume": volume})
    await asyncio.sleep(2.5)
    mark = speaker.mark()

    await peripheral.command(command)

    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the button volume sound was not played"


async def _wait_for_switch(ha: FakeHomeAssistant, key: int, muted: bool) -> None:
    await wait_until(lambda: key in ha.states and ha.states[key].state is muted, description="the mute switch")
