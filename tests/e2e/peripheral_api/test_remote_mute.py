"""Remote mute and the hardware mute (docs/behavior.md, "Mute", and docs/peripheral_api/v2.md, "Hardware mute")."""

# pylint: disable=unused-argument

import asyncio
from pathlib import Path

from ..instances import home_assistant_of, read_preferences, running_lva
from ..waiting import wait_until
from .v2_client import V2Client


async def test_the_mute_switch_does_nothing_without_remote_mute(tmp_path: Path, virtual_audio: object) -> None:
    """With remote mute off (the default) the Mute switch goes back to off and muted_on is ignored."""
    with running_lva(tmp_path, "remote-mute-off") as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            peripheral = V2Client()
            await peripheral.connect(lva.peripheral_port)
            mute = ha.entity_by_name("Mute").key
            mark = peripheral.mark()
            log = lva.log_mark()

            ha.client.switch_command(mute, True)
            await lva.wait_for_log_line("Ignoring the Mute switch change to True", log, timeout=5)
            await peripheral.command("muted_on")
            await lva.wait_for_log_line("Ignoring muted_on", log, timeout=5)

            await wait_until(lambda: mute in ha.states and ha.states[mute].state is False, description="mute switch still off")
            assert not peripheral.values("mute_status", "status", mark)
            assert not read_preferences(tmp_path).get("muted")
            await peripheral.disconnect()


async def test_the_hardware_mute_locks_the_mute_switch_and_muted_off(tmp_path: Path, virtual_audio: object) -> None:
    """While the hardware mute is on, neither Home Assistant nor muted_off changes the mute, and LVA's own mute is still on when the hardware is switched back."""
    with running_lva(tmp_path, "hardware-mute-lock", ["--enable-remote-mute", "1"]) as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            peripheral = V2Client()
            await peripheral.connect(lva.peripheral_port)
            mute = ha.entity_by_name("Mute").key
            mark = peripheral.mark()
            log = lva.log_mark()

            await peripheral.command("muted_on")
            await peripheral.wait_for("mute_status", mark, status="muted")
            await peripheral.event("hardware_mute_type", {"type": "read_only"})
            await peripheral.event("hardware_mute_status", {"status": "muted"})
            await lva.wait_for_log_line("Hardware mute reported: muted", log, timeout=5)

            ha.client.switch_command(mute, False)
            await lva.wait_for_log_line("Ignoring the Mute switch change to False", log, timeout=5)
            await peripheral.command("muted_off")
            await lva.wait_for_log_line("Ignoring muted_off", log, timeout=5)
            await asyncio.sleep(0.5)
            assert ha.states[mute].state is True
            assert peripheral.values("mute_status", "status", mark) == ["muted"]

            await peripheral.event("hardware_mute_status", {"status": "unmuted"})
            await asyncio.sleep(0.5)
            assert ha.states[mute].state is True, "LVA's own mute is still on"
            await peripheral.command("muted_off")
            await peripheral.wait_for("mute_status", mark, status="unmuted")
            await wait_until(lambda: ha.states[mute].state is False, description="mute switch off after muted_off")
            await peripheral.disconnect()


async def test_the_hardware_mute_locks_muted_on_and_shows_on_the_mute_switch(tmp_path: Path, virtual_audio: object) -> None:
    """While the hardware mute is on, the Mute switch shows on and muted_on and the switch cannot mute LVA, until the hardware is switched back."""
    with running_lva(tmp_path, "hardware-mute-shows", ["--enable-remote-mute", "1"]) as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            peripheral = V2Client()
            await peripheral.connect(lva.peripheral_port)
            mute = ha.entity_by_name("Mute").key
            mark = peripheral.mark()
            log = lva.log_mark()

            await peripheral.event("hardware_mute_type", {"type": "read_only"})
            await peripheral.event("hardware_mute_status", {"status": "muted"})
            await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="mute switch on with the hardware mute")

            await peripheral.command("muted_on")
            await lva.wait_for_log_line("Ignoring muted_on", log, timeout=5)
            assert not peripheral.values("mute_status", "status", mark)
            assert not read_preferences(tmp_path).get("muted")

            await peripheral.event("hardware_mute_status", {"status": "unmuted"})
            await wait_until(lambda: ha.states[mute].state is False, description="mute switch off after the hardware is switched back")
            ha.client.switch_command(mute, True)
            await peripheral.wait_for("mute_status", mark, status="muted")
            await wait_until(lambda: ha.states[mute].state is True, description="mute switch on after the switch was turned on")
            await peripheral.disconnect()


async def test_a_lost_peripheral_does_not_keep_the_mute_switch_locked(tmp_path: Path, virtual_audio: object) -> None:
    """When the last version 2 peripheral disconnects, its hardware mute is unknown again and the Mute switch is released."""
    with running_lva(tmp_path, "hardware-mute-disconnect", ["--enable-remote-mute", "1"]) as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            peripheral = V2Client()
            await peripheral.connect(lva.peripheral_port)
            mute = ha.entity_by_name("Mute").key
            await peripheral.event("hardware_mute_type", {"type": "read_only"})
            await peripheral.event("hardware_mute_status", {"status": "muted"})
            await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="mute switch on with the hardware mute")

            await peripheral.disconnect()

            await wait_until(lambda: ha.states[mute].state is False, description="mute switch off after the peripheral left")
