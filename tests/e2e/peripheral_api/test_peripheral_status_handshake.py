"""The status handshake of version 1 of the peripheral API (issue #522), see docs/peripheral_api/v1.md#status-handshake.

LVA reports its status with the ``lva_status`` event, a peripheral reports its own with the ``peripheral_status`` command.
LVA does not wait for peripherals at startup; it only makes Home Assistant read the entity list again when a peripheral
reports ``connected`` while Home Assistant is connected and misses entities. Each test uses a fresh LVA, because
registered entities stay on the device.
"""

import asyncio

from ..fake_ha import FakeHomeAssistant
from ..lva import LvaProcess
from ..peripheral import PeripheralClient
from ..waiting import wait_until

#: Long enough to notice a reconnect, LVA closes the Home Assistant connection at once
NO_RECONNECT_SECONDS = 3.0

LIGHT_REGISTRATION = {
    "name": "Handshake LEDs",
    "object_id": "handshake_leds",
    "effects": ["Voice Assistant"],
    "supports_rgb": True,
    "supports_brightness": True,
}

ENTITY_NAMES = ["Handshake LEDs", "Button Press", "Disable button controls"]


async def test_lva_reports_its_status(fresh_lva: LvaProcess) -> None:
    """LVA reports started before Home Assistant connects, connected while it is connected and disconnected after it left."""
    peripheral = PeripheralClient()
    await peripheral.connect(fresh_lva.peripheral_port)
    assert await _lva_status(peripheral) == "started"

    mark = peripheral.mark()
    ha = FakeHomeAssistant()
    await ha.connect(fresh_lva.api_port)
    await peripheral.wait_for("lva_status", mark, where=lambda data: data["status"] == "connected")

    other = PeripheralClient()
    await other.connect(fresh_lva.peripheral_port)
    assert other.snapshot["lva_status"] == "connected"
    await other.disconnect()

    mark = peripheral.mark()
    await ha.disconnect()
    await peripheral.wait_for("lva_status", mark, where=lambda data: data["status"] == "disconnected")
    await peripheral.disconnect()


async def test_peripheral_ready_before_home_assistant_needs_no_reconnect(fresh_lva: LvaProcess) -> None:
    """A peripheral that registered before Home Assistant connects: Home Assistant sees its entities at once and is not reconnected."""
    peripheral = PeripheralClient()
    await peripheral.connect(fresh_lva.peripheral_port)
    await _register_with_status(peripheral)
    await asyncio.sleep(0.5)  # let LVA handle the commands before Home Assistant connects

    ha = FakeHomeAssistant()
    await ha.connect(fresh_lva.api_port)
    assert [entity.name for entity in ha.entities][-3:] == ENTITY_NAMES

    await asyncio.sleep(NO_RECONNECT_SECONDS)
    assert not ha.connection_lost
    await peripheral.disconnect()
    await ha.disconnect()


async def test_peripheral_ready_after_home_assistant_reconnects_it_once(fresh_lva: LvaProcess) -> None:
    """A peripheral that registers while Home Assistant is connected: one reconnect after it reported connected, none before."""
    ha = FakeHomeAssistant()
    await ha.connect(fresh_lva.api_port)
    names_before = [entity.name for entity in ha.entities]
    peripheral = PeripheralClient()
    await peripheral.connect(fresh_lva.peripheral_port)
    assert peripheral.snapshot["lva_status"] == "connected"

    await peripheral.command("peripheral_status", {"status": "started"})
    await _register(peripheral)
    await asyncio.sleep(NO_RECONNECT_SECONDS)
    assert not ha.connection_lost, "LVA must wait for the status connected of the peripheral"

    await peripheral.command("peripheral_status", {"status": "connected"})
    await wait_until(lambda: ha.connection_lost, 15, "the reconnect of Home Assistant after the status connected")

    reconnected = FakeHomeAssistant()
    await reconnected.connect(fresh_lva.api_port)
    assert [entity.name for entity in reconnected.entities] == names_before + ENTITY_NAMES

    # The peripheral restarts and registers the same entities again: nothing new, so no reconnect
    await peripheral.disconnect()
    peripheral = PeripheralClient()
    await peripheral.connect(fresh_lva.peripheral_port)
    await _register_with_status(peripheral)
    await asyncio.sleep(NO_RECONNECT_SECONDS)
    assert not reconnected.connection_lost
    await peripheral.disconnect()
    await reconnected.disconnect()


async def _lva_status(peripheral: PeripheralClient) -> str:
    """The status of LVA: from the snapshot, or from the next event while LVA is still starting."""
    status: str = peripheral.snapshot["lva_status"]
    if status == "starting":
        event = await peripheral.wait_for("lva_status", 0, timeout=5)
        status = event["data"]["status"]
    return status


async def _register(peripheral: PeripheralClient) -> None:
    await peripheral.command("register_light", LIGHT_REGISTRATION)
    await peripheral.command("register_button")
    await peripheral.command("register_button_lock")


async def _register_with_status(peripheral: PeripheralClient) -> None:
    await peripheral.command("peripheral_status", {"status": "started"})
    await _register(peripheral)
    await peripheral.command("peripheral_status", {"status": "connected"})
