"""Tests for the Mute switch with a hardware mute: the switch shows it and nothing changes the mute while it is on."""

# pylint: disable=protected-access

import logging
from unittest.mock import MagicMock

import pytest
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    ListEntitiesRequest,
    ListEntitiesSwitchResponse,
    SubscribeHomeAssistantStatesRequest,
    SwitchCommandRequest,
    SwitchStateResponse,
)

from tests.unit.test_peripheral_api_v2 import FakeWebSocket, dispatch, make_server, report


class TestMuteSwitchEntityLocked:
    def make_switch(self, muted=False, remote_mute_enabled=True, hardware_muted=None):
        from linux_voice_assistant.entity import MuteSwitchEntity

        flags = {"muted": muted, "hardware": hardware_muted}
        set_muted = MagicMock()
        entity = MuteSwitchEntity(
            server=MagicMock(),
            key=3,
            name="Mute",
            object_id="mute",
            get_muted=lambda: flags["muted"],
            set_muted=set_muted,
            remote_mute_enabled=remote_mute_enabled,
            get_hardware_muted=lambda: flags["hardware"],
        )
        return entity, set_muted, flags

    @pytest.mark.parametrize("remote_mute_enabled", [True, False])
    def test_it_is_always_a_switch(self, remote_mute_enabled):
        entity, _, _ = self.make_switch(remote_mute_enabled=remote_mute_enabled)
        msgs = list(entity.handle_message(ListEntitiesRequest()))
        assert [(type(m), m.object_id) for m in msgs] == [(ListEntitiesSwitchResponse, "mute")]
        assert isinstance(entity.state_message(), SwitchStateResponse)

    def test_it_is_on_while_the_hardware_mute_is_on(self):
        entity, _, _ = self.make_switch(muted=False, hardware_muted=True)
        msgs = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))
        assert [(type(m), m.key, m.state) for m in msgs] == [(SwitchStateResponse, 3, True)]

    def test_it_is_off_when_neither_mute_is_on(self):
        entity, _, _ = self.make_switch(muted=False, hardware_muted=False)
        assert entity.state_message().state is False

    def test_it_follows_the_hardware_mute_after_a_sync(self):
        entity, _, flags = self.make_switch()
        flags["hardware"] = True
        entity.sync_with_state()
        assert entity.state_message().state is True
        flags["hardware"] = False
        entity.sync_with_state()
        assert entity.state_message().state is False

    def test_it_stays_on_for_the_soft_mute_when_the_hardware_is_switched_back(self):
        entity, _, flags = self.make_switch(muted=True, hardware_muted=True)
        flags["hardware"] = False
        entity.sync_with_state()
        assert entity.state_message().state is True

    @pytest.mark.parametrize("new_state", [True, False])
    def test_a_change_from_home_assistant_is_ignored_while_the_hardware_mute_is_on(self, new_state):
        entity, set_muted, _ = self.make_switch(muted=False, hardware_muted=True)
        msgs = list(entity.handle_message(SwitchCommandRequest(key=3, state=new_state)))
        set_muted.assert_not_called()
        assert [(type(m), m.state) for m in msgs] == [(SwitchStateResponse, True)]

    def test_turning_off_while_the_hardware_mute_is_on_keeps_the_switch_on(self):
        entity, set_muted, _ = self.make_switch(muted=True, hardware_muted=True)
        msgs = list(entity.handle_message(SwitchCommandRequest(key=3, state=False)))
        set_muted.assert_not_called()
        assert msgs[0].state is True

    def test_a_change_from_home_assistant_works_while_the_hardware_mute_is_off(self):
        entity, set_muted, _ = self.make_switch(hardware_muted=False)
        list(entity.handle_message(SwitchCommandRequest(key=3, state=True)))
        set_muted.assert_called_once_with(True)

    @pytest.mark.parametrize("muted", [True, False])
    def test_a_change_from_home_assistant_is_ignored_with_remote_mute_disabled(self, muted):
        entity, set_muted, _ = self.make_switch(muted=muted, remote_mute_enabled=False)
        msgs = list(entity.handle_message(SwitchCommandRequest(key=3, state=not muted)))
        set_muted.assert_not_called()
        assert [(type(m), m.state) for m in msgs] == [(SwitchStateResponse, muted)]

    def test_update_get_hardware_muted_replaces_callback(self):
        entity, _, _ = self.make_switch()
        entity.update_get_hardware_muted(lambda: True)
        entity.sync_with_state()
        assert entity.state_message().state is True


class TestHardwareMuteInPeripheralApiV2:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["muted", "unmuted"])
    async def test_home_assistant_gets_the_mute_switch_with_the_hardware_mute(self, tmp_path, status):
        server = make_server(tmp_path)
        state = server._state  # pylint: disable=protected-access
        entity = MagicMock()
        state.mute_switch_entity = entity
        state.broadcast = MagicMock()

        await report(server, "hardware_mute_status", {"status": status})

        entity.sync_with_state.assert_called_once_with()
        state.broadcast.assert_called_once_with([entity.state_message.return_value])

    @pytest.mark.asyncio
    async def test_an_unchanged_status_is_not_sent_to_home_assistant_again(self, tmp_path):
        server = make_server(tmp_path)
        state = server._state  # pylint: disable=protected-access
        state.mute_switch_entity = MagicMock()
        state.broadcast = MagicMock()
        await report(server, "hardware_mute_status", {"status": "muted"})
        state.broadcast.reset_mock()

        await report(server, "hardware_mute_status", {"status": "muted"})

        state.broadcast.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_hardware_mute_is_unknown_again_when_the_last_peripheral_leaves(self, tmp_path):
        server = make_server(tmp_path)
        state = server._state  # pylint: disable=protected-access
        entity = MagicMock()
        state.mute_switch_entity = entity
        state.broadcast = MagicMock()
        state.hardware_muted = True

        await server.handle_client(FakeWebSocket())

        assert state.hardware_muted is None
        state.broadcast.assert_called_once_with([entity.state_message.return_value])

    @pytest.mark.asyncio
    async def test_the_hardware_mute_is_kept_while_another_peripheral_is_connected(self, tmp_path):
        server = make_server(tmp_path)
        state = server._state  # pylint: disable=protected-access
        state.hardware_muted = True
        server._clients.add(object())  # pylint: disable=protected-access

        await server.handle_client(FakeWebSocket())

        assert state.hardware_muted is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("command,muted", [("muted_on", False), ("muted_off", True)])
    @pytest.mark.parametrize("remote_mute_enabled", [True, False])
    async def test_a_peripheral_cannot_change_the_mute_while_the_hardware_mute_is_on(self, tmp_path, command, muted, remote_mute_enabled, caplog):
        server = make_server(tmp_path, remote_mute_enabled=remote_mute_enabled)
        server._state.muted = muted  # pylint: disable=protected-access
        server._state.hardware_muted = True  # pylint: disable=protected-access

        with caplog.at_level(logging.DEBUG):
            await dispatch(server, command)

        server._state.satellite._set_muted.assert_not_called()  # pylint: disable=protected-access
        server._state.satellite.send_messages.assert_not_called()  # pylint: disable=protected-access
        assert f"Ignoring {command}: remote mute is {remote_mute_enabled}, hardware mute is True" in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("command,muted", [("muted_on", False), ("muted_off", True)])
    async def test_a_peripheral_can_change_the_mute_again_when_the_hardware_is_switched_back(self, tmp_path, command, muted):
        server = make_server(tmp_path, remote_mute_enabled=True)
        server._state.muted = muted  # pylint: disable=protected-access
        await report(server, "hardware_mute_status", {"status": "muted"})
        await report(server, "hardware_mute_status", {"status": "unmuted"})

        await dispatch(server, command)

        server._state.satellite._set_muted.assert_called_once_with(command == "muted_on")  # pylint: disable=protected-access
