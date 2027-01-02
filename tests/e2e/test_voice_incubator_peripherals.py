"""Peripherals in the Voice Incubator mode (docs/behavior.md, "Voice Incubator mode (experimental)"): LEDs, buttons and the mute of a peripheral.

A peripheral registers its LED light, the button press event sensor and the button lock over the peripheral WebSocket API, and Home Assistant
shows them on the device page next to the entities of this mode. They run against their own LVA, because registering entities adds them to
the device and makes LVA reconnect Home Assistant once. No real Voice Incubator app, peripheral or LED hardware is involved.
"""

# pylint: disable=redefined-outer-name, unused-argument, duplicate-code

import asyncio
from dataclasses import dataclass
from typing import AsyncIterator, Iterator

import pytest

from .audio import VirtualAudio
from .conftest import LVA_START_TIMEOUT, _free_port, _store_log
from .fake_ha import FakeHomeAssistant
from .lva import LvaProcess
from .peripheral import PeripheralClient
from .test_voice_incubator import CALL_START, HANGUP, HELLO, OFFERED_ENTITIES, MockApp
from .waiting import wait_until

SETTLE_SECONDS = 2.5

LIGHT_REGISTRATION = {
    "name": "Incubator LEDs",
    "object_id": "incubator_leds",
    "effects": ["Voice Assistant", "Loop", "None"],
    "supports_rgb": True,
    "supports_brightness": True,
}
PERIPHERAL_ENTITIES = ["Incubator LEDs", "Button Press", "Disable button controls"]


@dataclass
class Session:
    """A fake Home Assistant and a peripheral, both connected to the same LVA."""

    ha: FakeHomeAssistant
    peripheral: PeripheralClient


@pytest.fixture(scope="module")
def incubator_port() -> int:
    return _free_port()


@pytest.fixture(scope="module")
def peripheral_port() -> int:
    """The port of the peripheral API in this mode, --incubator-peripheral-port."""
    return _free_port()


@pytest.fixture(scope="module")
def incubator_peripheral_lva(virtual_audio: VirtualAudio, tmp_path_factory: pytest.TempPathFactory, incubator_port: int, peripheral_port: int) -> Iterator[LvaProcess]:
    """An LVA in Voice Incubator mode. Its --peripheral-port is not the one of the peripheral API here."""
    process = LvaProcess(
        _free_port(),
        _free_port(),
        tmp_path_factory.mktemp("lva-incubator-peripheral"),
        extra_args=["--enable-incubator", "1", "--incubator-port", str(incubator_port), "--incubator-peripheral-port", str(peripheral_port)],
    )
    process.start()
    try:
        if not process.wait_for_log("Voice Incubator satellite started", LVA_START_TIMEOUT):
            raise RuntimeError(f"LVA did not start:\n{process.full_log()}")
        yield process
    finally:
        process.stop()
        _store_log(process, "lva-incubator-peripheral.log")


@pytest.fixture
async def session(incubator_peripheral_lva: LvaProcess, peripheral_port: int) -> AsyncIterator[Session]:
    ha = FakeHomeAssistant()
    await ha.connect(incubator_peripheral_lva.api_port)
    peripheral = PeripheralClient()
    await peripheral.connect(peripheral_port)
    if "Button Press" not in [entity.name for entity in ha.entities]:
        ha = await register_like_web_console(ha, peripheral, incubator_peripheral_lva)
    await asyncio.sleep(SETTLE_SECONDS)
    yield Session(ha, peripheral)
    await peripheral.disconnect()
    await ha.disconnect()


async def register_like_web_console(ha: FakeHomeAssistant, peripheral: PeripheralClient, lva: LvaProcess) -> FakeHomeAssistant:
    """Send the registrations of the web console and return the Home Assistant connection LVA forces to reconnect."""
    await peripheral.command("register_light", LIGHT_REGISTRATION)
    await peripheral.command("register_button")
    await peripheral.command("register_button_lock")
    await wait_until(lambda: ha.connection_lost, 15, "the reconnect of Home Assistant after the registrations")
    reconnected = FakeHomeAssistant()
    await reconnected.connect(lva.api_port)
    return reconnected


async def test_registrations_add_the_peripheral_entities_after_the_ones_of_the_mode(incubator_peripheral_lva: LvaProcess, peripheral_port: int) -> None:
    """A light, a button and a button lock registered by a peripheral are appended to the entities of the mode, and Home Assistant reconnects once."""
    ha = FakeHomeAssistant()
    await ha.connect(incubator_peripheral_lva.api_port)
    peripheral = PeripheralClient()
    await peripheral.connect(peripheral_port)
    before = [entity.name for entity in ha.entities]
    assert sorted(before) == sorted(OFFERED_ENTITIES)

    ha = await register_like_web_console(ha, peripheral, incubator_peripheral_lva)

    names = [entity.name for entity in ha.entities]
    assert names[: len(before)] == before, "registered entities must be appended, existing keys must not change"
    assert names[len(before) :] == PERIPHERAL_ENTITIES
    assert (await ha.device_info()).voice_assistant_feature_flags == 0

    # The console registers again on every connect, that must neither add entities nor reconnect Home Assistant
    await peripheral.command("register_light", LIGHT_REGISTRATION)
    await peripheral.command("register_button")
    await peripheral.command("register_button_lock")
    await asyncio.sleep(3.0)
    assert not ha.connection_lost
    assert [entity.name for entity in ha.entities] == names
    await peripheral.disconnect()
    await ha.disconnect()


async def test_the_snapshot_tells_that_home_assistant_is_connected(session: Session, peripheral_port: int) -> None:
    """A peripheral that connects receives a snapshot in which Home Assistant is connected and the microphone is not muted."""
    other = PeripheralClient()
    await other.connect(peripheral_port)
    assert other.snapshot["ha_connected"] is True
    assert other.snapshot["muted"] is False
    await other.disconnect()


async def test_button_presses_reach_home_assistant(session: Session) -> None:
    """Button presses of a peripheral arrive in Home Assistant as button events."""
    ha, peripheral = session.ha, session.peripheral
    button = ha.entity_by_name("Button Press")

    for press in ("single_press", "double_press", "triple_press", "long_press"):
        await peripheral.command(f"button_{press}")
        await wait_until(lambda press=press: button.key in ha.states and ha.states[button.key].event_type == press, description=f"the {press} event")  # type: ignore[misc]


async def test_light_command_from_home_assistant_is_forwarded(session: Session) -> None:
    """A light command from Home Assistant is forwarded to the peripheral."""
    ha, peripheral = session.ha, session.peripheral
    events = peripheral.mark()
    light = ha.entity_by_name("Incubator LEDs")

    ha.client.light_command(light.key, state=True, brightness=0.5, rgb=(1.0, 0.0, 0.0), effect="Voice Assistant")

    data = (await peripheral.wait_for("light_command", events))["data"]
    assert data["object_id"] == "incubator_leds"
    assert data["state"] is True
    assert data["effect"] == "Voice Assistant"
    assert abs(data["brightness"] - 0.5) < 0.01
    assert data["red"] > 0.9 and data["green"] < 0.1 and data["blue"] < 0.1


async def test_button_lock_from_home_assistant_is_reported(session: Session, peripheral_port: int) -> None:
    """The button lock switched in Home Assistant is reported to the peripheral and kept for a peripheral that connects later."""
    ha, peripheral = session.ha, session.peripheral
    events = peripheral.mark()
    lock = ha.entity_by_name("Disable button controls")

    ha.client.switch_command(lock.key, True)
    await peripheral.wait_for("button_lock_changed", events, where=lambda data: data["locked"] is True)
    other = PeripheralClient()
    await other.connect(peripheral_port)
    assert other.snapshot["button_controls_locked"] is True
    await other.disconnect()

    ha.client.switch_command(lock.key, False)
    await peripheral.wait_for("button_lock_changed", events, where=lambda data: data["locked"] is False)


async def test_mute_commands_of_a_peripheral_change_the_mute_switch_in_home_assistant(session: Session) -> None:
    """A peripheral mutes and unmutes the microphone, and the Mute switch in Home Assistant follows."""
    ha, peripheral = session.ha, session.peripheral
    events = peripheral.mark()
    mute = ha.entity_by_name("Mute")

    await peripheral.command("mute_mic")
    await peripheral.wait_for("muted", events, where=lambda data: data["muted"] is True)
    await wait_until(lambda: mute.key in ha.states and ha.states[mute.key].state is True, description="the Mute switch on")

    await peripheral.command("unmute_mic")
    await peripheral.wait_for("muted", events, where=lambda data: data["muted"] is False)
    await wait_until(lambda: ha.states[mute.key].state is False, description="the Mute switch off")


async def test_a_button_starts_a_call_without_a_wake_word(session: Session, incubator_port: int) -> None:
    """start_listening of a peripheral opens a call at the app, and the peripheral is told about it."""
    peripheral = session.peripheral
    app = await MockApp.connect(incubator_port)
    try:
        app.hello = await app.json_frame(HELLO)
        await asyncio.sleep(SETTLE_SECONDS)
        events = peripheral.mark()

        await peripheral.command("start_listening")

        assert (await app.json_frame(CALL_START, timeout=10))["wake_word"] == "manual"
        await peripheral.wait_for("wake_word_detected", events)
        app.send_json(HANGUP, {"reason": "done"})
    finally:
        await app.close()
