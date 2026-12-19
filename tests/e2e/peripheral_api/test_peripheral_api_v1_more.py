"""Further behavior of peripheral API version 1: the start button with a ringing timer and the mute without remote mute."""

# pylint: disable=unused-argument, duplicate-code

import asyncio
from pathlib import Path

from aioesphomeapi import VoiceAssistantTimerEventType

from ..instances import home_assistant_of, running_lva
from ..peripheral import PeripheralClient
from ..waiting import wait_until

RINGS = "Starting timer finished sound"
STOPS = "Stopping timer finished sound"


async def test_start_listening_silences_a_ringing_timer(tmp_path: Path, virtual_audio: object) -> None:
    """The start-listening button ends a ringing timer and starts a voice request."""
    with running_lva(tmp_path, "v1-button-timer") as lva:
        async with home_assistant_of(lva) as ha:
            peripheral = PeripheralClient()
            await peripheral.connect(lva.peripheral_port)
            log = lva.log_mark()
            ha.timer_event(VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED, "t1", 60, 0)
            await lva.wait_for_log_line(RINGS, log, timeout=5)

            await peripheral.command("start_listening")

            await lva.wait_for_log_line(STOPS, log, timeout=5)
            await ha.wait_for_start(1, timeout=10)
            ha.run_pipeline("never mind", None, None)
            await asyncio.sleep(2.0)
            await peripheral.disconnect()


async def test_a_version_1_peripheral_mutes_and_unmutes_without_remote_mute(tmp_path: Path, virtual_audio: object) -> None:
    """Without --enable-remote-mute (the default) a version 1 peripheral mutes and unmutes, and Home Assistant's Mute switch follows."""
    with running_lva(tmp_path, "v1-no-remote-mute") as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            peripheral = PeripheralClient()
            await peripheral.connect(lva.peripheral_port)
            mute = ha.entity_by_name("Mute").key
            events = peripheral.mark()

            await peripheral.command("mute_mic")
            await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="mute switch on")
            await peripheral.command("unmute_mic")
            await wait_until(lambda: ha.states[mute].state is False, description="mute switch off")
            await peripheral.wait_for("muted", events, where=lambda data: data["muted"] is False)
            await peripheral.disconnect()
