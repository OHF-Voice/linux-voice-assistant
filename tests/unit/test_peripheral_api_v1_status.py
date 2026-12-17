"""Unit tests for the status handshake of version 1 of the peripheral API (peripheral_api/v1/status.py and its use in PeripheralApiV1)."""

import json
import logging
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from linux_voice_assistant.peripheral_api.v1 import LVAEvent, PeripheralApiV1
from linux_voice_assistant.peripheral_api.v1.status import STATUSES, needs_home_assistant_reconnect, parse_status, unseen_entity_count
from tests.unit.conftest import make_state

LIGHT = {"name": "LEDs", "object_id": "leds", "effects": ["Voice Assistant"]}


def make_api(tmp_path, *, connected: bool = False) -> PeripheralApiV1:
    state = make_state(tmp_path, connected=connected)
    api = PeripheralApiV1()
    api.set_state(state)
    api._reconnect_home_assistant_for_missing_entities = MagicMock()  # type: ignore[method-assign]  # pylint: disable=protected-access
    return api


async def make_connected_api(tmp_path, *, entities: int = 3, read: int = 3) -> PeripheralApiV1:
    """An API whose Home Assistant is connected and has read ``read`` of ``entities`` entities. The reconnect runs for real."""
    state = make_state(tmp_path, connected=True)
    state.entities.extend(MagicMock() for _ in range(entities))
    state.entities_read_by_home_assistant = read
    state.satellite = MagicMock()
    api = PeripheralApiV1()
    api.set_state(state)
    await lva_status(api, "connected")
    return api


def reconnect_of(api: PeripheralApiV1) -> MagicMock:
    return cast(MagicMock, api._state.satellite.reconnect_home_assistant)  # type: ignore[union-attr]  # pylint: disable=protected-access


def make_client(addr: str = "10.0.0.5") -> AsyncMock:
    client = AsyncMock()
    client.remote_address = (addr, 40000)
    return client


async def command(api: PeripheralApiV1, client, name: str, data=None) -> None:
    payload = {"command": name}
    if data is not None:
        payload["data"] = data
    await api._dispatch_command(json.dumps(payload), client)  # pylint: disable=protected-access


async def lva_status(api: PeripheralApiV1, status: str) -> None:
    await api.emit_event(LVAEvent.LVA_STATUS, {"status": status})


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


class TestParseStatus:
    @pytest.mark.parametrize("status", STATUSES)
    def test_known_status(self, status):
        assert parse_status({"status": status}) == status

    @pytest.mark.parametrize("data", [None, "connected", {}, {"status": "ready"}, {"status": 1}])
    def test_invalid_status(self, data):
        assert parse_status(data) is None


class TestUnseenEntityCount:
    def test_entities_added_since_the_last_read(self):
        assert unseen_entity_count(12, 9) == 3

    def test_none_added(self):
        assert unseen_entity_count(9, 9) == 0

    def test_never_negative(self):
        assert unseen_entity_count(3, 9) == 0


class TestNeedsHomeAssistantReconnect:
    def test_reconnect_when_connected_home_assistant_misses_entities(self):
        assert needs_home_assistant_reconnect(True, 1) is True

    def test_no_reconnect_before_home_assistant_is_connected(self):
        assert needs_home_assistant_reconnect(False, 3) is False

    def test_no_reconnect_without_unseen_entities(self):
        assert needs_home_assistant_reconnect(True, 0) is False


# ---------------------------------------------------------------------------
# LVA status towards the peripherals
# ---------------------------------------------------------------------------


class TestLvaStatus:
    async def test_starts_as_starting(self, tmp_path):
        api = make_api(tmp_path)
        assert api._lva_status == "starting"  # pylint: disable=protected-access

    async def test_follows_the_lva_status_event(self, tmp_path):
        api = make_api(tmp_path)
        await lva_status(api, "connected")
        assert api._lva_status == "connected"  # pylint: disable=protected-access

    async def test_event_is_sent_to_clients(self, tmp_path):
        api = make_api(tmp_path)
        client = make_client()
        api._clients.add(client)  # pylint: disable=protected-access
        await lva_status(api, "started")
        client.send.assert_awaited_once_with(json.dumps({"event": "lva_status", "data": {"status": "started"}}))

    async def test_snapshot_contains_lva_status(self, tmp_path):
        api = make_api(tmp_path)
        await lva_status(api, "disconnected")
        client = make_client()
        await api._send_snapshot(client)  # pylint: disable=protected-access
        snapshot = json.loads(client.send.call_args_list[0].args[0])
        assert snapshot["data"]["lva_status"] == "disconnected"

    async def test_lva_status_is_not_replayed_as_state_event(self, tmp_path):
        api = make_api(tmp_path)
        await api.emit_event(LVAEvent.IDLE)
        await lva_status(api, "connected")
        assert api._current_state == LVAEvent.IDLE  # pylint: disable=protected-access


# ---------------------------------------------------------------------------
# Peripheral status towards LVA
# ---------------------------------------------------------------------------


class TestPeripheralStatus:
    async def test_status_is_kept_per_client(self, tmp_path):
        api = make_api(tmp_path)
        client = make_client()
        await command(api, client, "peripheral_status", {"status": "started"})
        assert api._peripheral_status[client] == "started"  # pylint: disable=protected-access

    async def test_status_change_is_logged(self, tmp_path, caplog):
        api = make_api(tmp_path)
        with caplog.at_level(logging.INFO):
            await command(api, make_client(), "peripheral_status", {"status": "started"})
        assert "Peripheral ('10.0.0.5', 40000) status: started (LVA status: starting)" in caplog.text

    async def test_invalid_status_is_ignored_with_warning(self, tmp_path, caplog):
        api = make_api(tmp_path)
        client = make_client()
        with caplog.at_level(logging.WARNING):
            await command(api, client, "peripheral_status", {"status": "ready"})
        assert client not in api._peripheral_status  # pylint: disable=protected-access
        assert "invalid status in peripheral_status command" in caplog.text

    async def test_status_is_forgotten_when_the_client_disconnects(self, tmp_path):
        api = make_api(tmp_path)
        client = make_client()

        async def messages():
            yield json.dumps({"command": "peripheral_status", "data": {"status": "started"}})

        client.__aiter__ = lambda _self: messages()
        await api.handle_client(client)
        assert client not in api._peripheral_status  # pylint: disable=protected-access


# ---------------------------------------------------------------------------
# Handshake: when Home Assistant reconnects
# ---------------------------------------------------------------------------


class TestHandshake:
    async def test_registration_waits_for_status_connected(self, tmp_path, caplog):
        api = make_api(tmp_path, connected=True)
        client = make_client()
        await lva_status(api, "connected")
        await command(api, client, "peripheral_status", {"status": "started"})
        with caplog.at_level(logging.DEBUG):
            await command(api, client, "register_button")
        api._reconnect_home_assistant_for_missing_entities.assert_not_called()  # pylint: disable=protected-access
        assert "button 'button_press_event' registered by a peripheral with status 'started' (LVA status 'connected'); waiting for its status 'connected'" in caplog.text

    async def test_status_connected_triggers_the_reconnect_check(self, tmp_path):
        api = make_api(tmp_path, connected=True)
        client = make_client()
        await command(api, client, "peripheral_status", {"status": "started"})
        await command(api, client, "register_light", LIGHT)
        await command(api, client, "peripheral_status", {"status": "connected"})
        api._reconnect_home_assistant_for_missing_entities.assert_called_once_with("entities of peripheral", "('10.0.0.5', 40000)")  # pylint: disable=protected-access

    async def test_peripheral_without_status_keeps_the_old_reconnect(self, tmp_path):
        api = make_api(tmp_path, connected=True)
        await command(api, make_client(), "register_light", LIGHT)
        api._reconnect_home_assistant_for_missing_entities.assert_called_once_with("light", "leds")  # pylint: disable=protected-access

    async def test_disconnect_of_a_status_peripheral_triggers_the_reconnect_check(self, tmp_path):
        api = make_api(tmp_path, connected=True)
        client = make_client()

        async def messages():
            yield json.dumps({"command": "peripheral_status", "data": {"status": "started"}})

        client.__aiter__ = lambda _self: messages()
        await api.handle_client(client)
        api._reconnect_home_assistant_for_missing_entities.assert_called_once_with("disconnect of peripheral", "('10.0.0.5', 40000)")  # pylint: disable=protected-access

    async def test_disconnect_of_a_peripheral_without_status_does_not(self, tmp_path):
        api = make_api(tmp_path, connected=True)
        client = make_client()

        async def messages():
            yield json.dumps({"command": "volume_up"})

        client.__aiter__ = lambda _self: messages()
        await api.handle_client(client)
        api._reconnect_home_assistant_for_missing_entities.assert_not_called()  # pylint: disable=protected-access


class TestReconnect:
    async def test_reconnects_when_home_assistant_misses_entities(self, tmp_path, caplog):
        api = await make_connected_api(tmp_path, entities=5, read=2)
        with caplog.at_level(logging.WARNING):
            api._reconnect_home_assistant_for_missing_entities("entities of peripheral", "10.0.0.5")  # pylint: disable=protected-access
        reconnect_of(api).assert_called_once_with(delay_seconds=0)
        assert (
            "Home Assistant misses 3 entities registered by peripherals (after entities of peripheral '10.0.0.5'): closing its connection so it reconnects and reads the entity list again"
            in caplog.text
        )

    async def test_no_reconnect_when_home_assistant_read_all_entities(self, tmp_path, caplog):
        api = await make_connected_api(tmp_path, entities=5, read=5)
        with caplog.at_level(logging.DEBUG):
            api._reconnect_home_assistant_for_missing_entities("entities of peripheral", "10.0.0.5")  # pylint: disable=protected-access
        reconnect_of(api).assert_not_called()
        assert "No Home Assistant reconnect after entities of peripheral '10.0.0.5' (Home Assistant connected: True, entities 5, read by Home Assistant 5)" in caplog.text

    async def test_no_reconnect_before_home_assistant_is_connected(self, tmp_path):
        api = await make_connected_api(tmp_path, entities=5, read=2)
        api._state.connected = False  # type: ignore[union-attr]  # pylint: disable=protected-access
        api._reconnect_home_assistant_for_missing_entities("light", "leds")  # pylint: disable=protected-access
        reconnect_of(api).assert_not_called()

    async def test_reconnects_at_once(self, tmp_path):
        """No delay: the connection is closed in the same call."""
        api = await make_connected_api(tmp_path, entities=5, read=2)
        api._reconnect_home_assistant_for_missing_entities("entities of peripheral", "10.0.0.5")  # pylint: disable=protected-access
        reconnect_of(api).assert_called_once_with(delay_seconds=0)

    async def test_no_second_reconnect_after_home_assistant_read_the_list(self, tmp_path):
        """Issue #373: once Home Assistant read the entity list again, a later call does not reconnect it again."""
        api = await make_connected_api(tmp_path, entities=5, read=2)
        api._reconnect_home_assistant_for_missing_entities("light", "leds")  # pylint: disable=protected-access
        api._state.entities_read_by_home_assistant = 5  # type: ignore[union-attr]  # pylint: disable=protected-access
        api._reconnect_home_assistant_for_missing_entities("button", "button_press_event")  # pylint: disable=protected-access
        reconnect_of(api).assert_called_once_with(delay_seconds=0)

    async def test_no_limit_on_later_reconnects(self, tmp_path):
        """There is no cooldown: a second peripheral that adds entities right after the first one gets its own reconnect."""
        api = await make_connected_api(tmp_path, entities=4, read=3)
        api._reconnect_home_assistant_for_missing_entities("entities of peripheral", "first")  # pylint: disable=protected-access

        # Home Assistant reconnected and read 4 entities, then a second peripheral adds one more
        state = api._state  # pylint: disable=protected-access
        state.entities_read_by_home_assistant = 4  # type: ignore[union-attr]
        state.entities.append(MagicMock())  # type: ignore[union-attr]
        api._reconnect_home_assistant_for_missing_entities("entities of peripheral", "second")  # pylint: disable=protected-access
        assert reconnect_of(api).call_count == 2
