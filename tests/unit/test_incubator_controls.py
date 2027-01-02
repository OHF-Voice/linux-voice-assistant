"""Unit tests for the peripherals in Voice Incubator mode: the controls the peripheral API talks to and the entities peripherals register."""

import asyncio
import json
from typing import Any, Dict, Optional
from unittest.mock import MagicMock

import pytest

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    AuthenticationRequest,
    EventResponse,
    LightCommandRequest,
    ListEntitiesEventResponse,
    ListEntitiesLightResponse,
    ListEntitiesRequest,
    SubscribeHomeAssistantStatesRequest,
    SwitchCommandRequest,
    SwitchStateResponse,
)

from linux_voice_assistant.incubator.controls import IncubatorControls
from linux_voice_assistant.incubator.home_assistant import PROTO_TO_MESSAGE_TYPE, HomeAssistantLink
from linux_voice_assistant.peripheral_api import LVAEvent
from linux_voice_assistant.peripheral_api.v1 import PeripheralApiV1
from linux_voice_assistant.peripheral_api.v2 import PeripheralApiV2
from tests.unit.conftest import make_state
from tests.unit.test_incubator_home_assistant import OFFERED, listed


def make_running(tmp_path, connected: bool = True, **state_overrides):
    """A state as run_incubator leaves it, with one connection of Home Assistant that has read the entity list."""
    state = make_state(tmp_path, **state_overrides)
    state.peripheral_api = MagicMock()
    state.incubator = MagicMock()
    state.satellite = IncubatorControls(state)
    link: Optional[HomeAssistantLink] = None
    if connected:
        link = connect(state)
        list(link.handle_message(ListEntitiesRequest()))
    return state, link


def connect(state) -> HomeAssistantLink:
    link = HomeAssistantLink(state)
    link._writelines = MagicMock()  # type: ignore[assignment]  # pylint: disable=protected-access
    link.close_connection = MagicMock()  # type: ignore[method-assign]
    state.connections.append(link)
    state.connected = True
    return link


def sent(link: HomeAssistantLink):
    """Every message sent to Home Assistant over this connection."""
    recorder: Any = link.send_messages
    messages = []
    for call in recorder.call_args_list:
        messages.extend(call.args[0])
    return messages


def with_recorder(link: HomeAssistantLink) -> HomeAssistantLink:
    link.send_messages = MagicMock()  # type: ignore[method-assign]
    return link


def events(state):
    return [call.args for call in state.peripheral_api.emit_event_sync.call_args_list]


async def command(api, name: str, data: Optional[Dict[str, Any]] = None) -> None:
    payload: Dict[str, Any] = {"command": name}
    if data is not None:
        payload["data"] = data
    await api._dispatch_command(json.dumps(payload))  # pylint: disable=protected-access


def api_v1(state) -> PeripheralApiV1:
    api = PeripheralApiV1()
    api.set_state(state)
    api._lva_status = "connected"  # pylint: disable=protected-access
    return api


def api_v2(state) -> PeripheralApiV2:
    api = PeripheralApiV2()
    api.set_state(state)
    api._lva_status = "connected"  # pylint: disable=protected-access
    return api


LIGHT = {"name": "LED Ring", "object_id": "led_ring", "effects": ["Spin", "Pulse"]}


class TestControls:
    def test_the_voice_calls_of_the_peripherals_go_to_the_voice_incubator_satellite(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        assert state.satellite.pipeline is state.incubator

    def test_there_is_no_voice_without_the_satellite(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        state.incubator = None
        with pytest.raises(RuntimeError):
            _ = state.satellite.pipeline

    def test_the_satellite_announces_nothing(self, tmp_path):
        # pylint: disable=import-outside-toplevel
        from linux_voice_assistant.incubator.satellite import IncubatorSatellite, IncubatorSettings

        assert IncubatorSatellite(make_state(tmp_path), IncubatorSettings(host="127.0.0.1", port=1)).announcing is False

    def test_messages_reach_every_home_assistant(self, tmp_path):
        state, first = make_running(tmp_path)
        second = connect(state)
        with_recorder(first)
        with_recorder(second)
        state.satellite.send_messages(["a"])
        first.send_messages.assert_called_once_with(["a"])
        second.send_messages.assert_called_once_with(["a"])

    def test_a_sendspin_player_that_started_is_passed_on_to_the_satellite(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        state.satellite.emit_media_playing()
        state.incubator.emit_media_playing.assert_called_once_with()

    def test_muting_is_stored_and_tells_the_peripherals(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        state.satellite.set_muted(True)
        assert state.muted is True
        assert state.preferences.muted == 1
        state.tts_player.play.assert_called_once_with(state.mute_sound)
        assert (LVAEvent.MUTED, {"muted": True}) in events(state)

    def test_unmuting_plays_the_sound_and_goes_idle(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False, muted=True)
        state.satellite.set_muted(False)
        assert state.muted is False
        state.tts_player.play.assert_called_once_with(state.unmute_sound)
        assert [event for event, _ in events(state)] == [LVAEvent.MUTED, LVAEvent.IDLE]

    def test_the_mute_switch_of_home_assistant_and_the_controls_mute_the_same_way(self, tmp_path):
        state, link = make_running(tmp_path)
        list(link.handle_message(SwitchCommandRequest(key=next(k for k, n in listed(link).items() if n == "Mute"), state=True)))
        assert state.muted is True
        assert (LVAEvent.MUTED, {"muted": True}) in events(state)


class TestConnected:
    def test_home_assistant_is_connected_once_it_has_logged_in(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        link = HomeAssistantLink(state)
        link._writelines = MagicMock()  # pylint: disable=protected-access
        assert state.connected is False
        link.process_packet(PROTO_TO_MESSAGE_TYPE[AuthenticationRequest], AuthenticationRequest().SerializeToString())
        assert state.connected is True

    def test_and_not_connected_after_the_last_connection_ended(self, tmp_path):
        state, first = make_running(tmp_path)
        second = connect(state)
        first.connection_lost(None)
        assert state.connected is True
        second.connection_lost(None)
        assert state.connected is False


class TestReconnect:
    def test_home_assistant_is_disconnected_at_once_and_the_music_keeps_playing(self, tmp_path):
        state, link = make_running(tmp_path)
        state.satellite.reconnect_home_assistant(delay_seconds=0)
        link.close_connection.assert_called_once_with()
        link.connection_lost(None)
        state.music_player.stop.assert_not_called()

    def test_a_normal_disconnect_stops_the_music(self, tmp_path):
        state, link = make_running(tmp_path)
        link.connection_lost(None)
        state.music_player.stop.assert_called_once_with()
        assert state.connected is False

    async def test_the_delay_is_waited_for(self, tmp_path):
        state, link = make_running(tmp_path)
        state.satellite.reconnect_home_assistant(delay_seconds=0.05)
        link.close_connection.assert_not_called()
        await asyncio.sleep(0.2)
        link.close_connection.assert_called_once_with()

    def test_a_delay_needs_the_event_loop(self, tmp_path):
        state, link = make_running(tmp_path)
        state.satellite.reconnect_home_assistant(delay_seconds=1)
        link.close_connection.assert_not_called()


class TestPeripheralEntities:
    async def test_the_led_light_of_a_peripheral_is_offered_to_home_assistant(self, tmp_path):
        state, link = make_running(tmp_path)
        await command(api_v1(state), "register_light", LIGHT)
        (entity,) = state.led_light_entities.values()
        assert entity in state.entities
        assert entity.key == len(OFFERED)

        responses = [r for r in link.handle_message(ListEntitiesRequest()) if isinstance(r, ListEntitiesLightResponse)]
        assert [(r.name, r.object_id, list(r.effects)) for r in responses] == [("LED Ring", "led_ring", ["Spin", "Pulse"])]

    async def test_the_button_press_sensor_is_offered(self, tmp_path):
        state, link = make_running(tmp_path)
        await command(api_v1(state), "register_button")
        responses = [r for r in link.handle_message(ListEntitiesRequest()) if isinstance(r, ListEntitiesEventResponse)]
        assert [(r.name, r.object_id) for r in responses] == [("Button Press", "button_press_event")]
        assert state.button_event_sensor_entity.key == len(OFFERED)

    async def test_the_button_lock_switch_is_offered(self, tmp_path):
        state, link = make_running(tmp_path)
        await command(api_v1(state), "register_button_lock")
        assert "Disable button controls" in listed(link).values()

    async def test_home_assistant_reconnects_to_read_what_a_peripheral_registered_late(self, tmp_path):
        state, link = make_running(tmp_path)
        assert state.entities_read_by_home_assistant == len(OFFERED)
        await command(api_v1(state), "register_light", LIGHT)
        link.close_connection.assert_called_once_with()

    async def test_nothing_is_reconnected_while_home_assistant_is_away(self, tmp_path):
        state, link = make_running(tmp_path)
        state.connected = False
        await command(api_v1(state), "register_button")
        link.close_connection.assert_not_called()

    async def test_what_a_peripheral_registered_before_home_assistant_connected_is_there_from_the_start(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False)
        api = api_v1(state)
        await command(api, "register_light", LIGHT)
        await command(api, "register_button")
        await command(api, "register_button_lock")
        assert not state.entities

        link = connect(state)
        assert list(listed(link).values()) == OFFERED + ["LED Ring", "Button Press", "Disable button controls"]

    async def test_the_keys_stay_when_home_assistant_connects_again(self, tmp_path):
        state, first = make_running(tmp_path)
        api = api_v1(state)
        await command(api, "register_light", LIGHT)
        await command(api, "register_button")
        keys = listed(first)

        state.connections.clear()
        second = connect(state)
        assert listed(second) == keys
        assert len(state.entities) == len(OFFERED) + 2
        assert state.button_event_sensor_entity.server is second
        assert all(entity.server is second for entity in state.led_light_entities.values())

    async def test_registering_again_keeps_the_entity(self, tmp_path):
        state, _ = make_running(tmp_path)
        api = api_v1(state)
        await command(api, "register_light", LIGHT)
        (entity,) = state.led_light_entities.values()
        await command(api, "register_light", LIGHT)
        assert list(state.led_light_entities.values()) == [entity]
        assert len(state.entities) == len(OFFERED) + 1

    async def test_the_light_of_home_assistant_reaches_the_peripheral(self, tmp_path):
        state, link = make_running(tmp_path)
        await command(api_v1(state), "register_light", LIGHT)
        key = state.led_light_entities["led_ring"].key
        list(link.handle_message(LightCommandRequest(key=key, has_state=True, state=True, has_effect=True, effect="Pulse")))
        name, data = [event for event in events(state) if event[0] == LVAEvent.LIGHT_COMMAND][-1]
        assert name == LVAEvent.LIGHT_COMMAND
        assert data is not None and data["object_id"] == "led_ring" and data["state"] is True and data["effect"] == "Pulse"

    async def test_the_button_lock_of_home_assistant_reaches_the_peripheral_and_is_stored(self, tmp_path):
        state, link = make_running(tmp_path)
        await command(api_v1(state), "register_button_lock")
        key = state.button_lock_entity.key
        (response,) = list(link.handle_message(SwitchCommandRequest(key=key, state=True)))
        assert isinstance(response, SwitchStateResponse) and response.state is True
        assert state.button_controls_locked is True
        assert state.preferences.button_controls_locked == 1
        assert (LVAEvent.BUTTON_LOCK_CHANGED, {"locked": True}) in events(state)

    async def test_the_stored_lock_is_what_home_assistant_sees_after_a_restart(self, tmp_path):
        state, _ = make_running(tmp_path, connected=False, button_controls_locked=True)
        await command(api_v1(state), "register_button_lock")
        link = connect(state)
        states = [r for r in link.handle_message(SubscribeHomeAssistantStatesRequest()) if r.key == state.button_lock_entity.key]
        assert [r.state for r in states] == [True]

    async def test_a_button_press_updates_the_sensor_in_home_assistant(self, tmp_path):
        state, link = make_running(tmp_path)
        api = api_v1(state)
        await command(api, "register_button")
        with_recorder(link)
        await command(api, "button_single_press")
        messages = sent(link)
        assert len(messages) == 1
        message = messages[0]
        assert isinstance(message, EventResponse)
        assert (message.key, message.event_type) == (state.button_event_sensor_entity.key, "single_press")

    @pytest.mark.parametrize("name,sound,event_type", [("button_double_press", "button_double_press_sound", "double_press"), ("button_long_press", "button_long_press_sound", "long_press")])
    async def test_the_other_presses_play_their_sound_and_are_reported(self, tmp_path, name, sound, event_type):
        state, link = make_running(tmp_path)
        api = api_v1(state)
        await command(api, "register_button")
        with_recorder(link)
        await command(api, name)
        state.tts_player.play.assert_called_once_with(getattr(state, sound))
        assert [m.event_type for m in sent(link)] == [event_type]


class TestPeripheralApiVersion1:
    async def test_the_button_starts_a_call(self, tmp_path):
        state, _ = make_running(tmp_path)
        await command(api_v1(state), "start_listening")
        state.incubator.start_listening.assert_called_once_with()

    async def test_and_is_not_heard_while_muted(self, tmp_path):
        state, _ = make_running(tmp_path, muted=True)
        await command(api_v1(state), "start_listening")
        state.incubator.start_listening.assert_not_called()

    async def test_the_stop_command_ends_a_call(self, tmp_path):
        state, _ = make_running(tmp_path)
        await command(api_v1(state), "stop_pipeline")
        state.incubator.stop_listening.assert_called_once_with()

    async def test_the_peripheral_mutes_and_the_mute_switch_of_home_assistant_follows(self, tmp_path):
        state, link = make_running(tmp_path)
        with_recorder(link)
        await command(api_v1(state), "mute_mic")
        assert state.muted is True
        messages = sent(link)
        assert len(messages) == 1
        message = messages[0]
        assert isinstance(message, SwitchStateResponse) and message.state is True
        await command(api_v1(state), "unmute_mic")
        assert state.muted is False
        assert sent(link)[-1].state is False

    async def test_the_volume_goes_through_the_media_player_and_home_assistant_is_told(self, tmp_path):
        state, link = make_running(tmp_path)
        with_recorder(link)
        await command(api_v1(state), "set_volume", {"volume": 0.25})
        assert state.volume == pytest.approx(0.25)
        assert sent(link), "Home Assistant is told the new volume"

    async def test_the_snapshot_tells_that_home_assistant_is_connected(self, tmp_path):
        state, _ = make_running(tmp_path)
        ws = MagicMock()
        sent_frames = []

        async def send(frame):
            sent_frames.append(json.loads(frame))

        ws.send = send
        await api_v1(state)._send_snapshot(ws)  # pylint: disable=protected-access
        assert sent_frames[0]["data"]["ha_connected"] is True


class TestPeripheralApiVersion2:
    async def test_the_button_starts_and_stops_a_call(self, tmp_path):
        state, _ = make_running(tmp_path)
        api = api_v2(state)
        await command(api, "listening_start")
        state.incubator.start_listening.assert_called_once_with()
        await command(api, "listening_stop")
        state.incubator.stop_listening.assert_called_once_with()

    async def test_the_peripheral_mutes_and_unmutes(self, tmp_path):
        state, link = make_running(tmp_path)
        with_recorder(link)
        api = api_v2(state)
        await command(api, "muted_on")
        assert state.muted is True
        assert sent(link)[-1].state is True
        await command(api, "muted_off")
        assert state.muted is False

    async def test_the_volume_is_set(self, tmp_path):
        state, link = make_running(tmp_path)
        with_recorder(link)
        await command(api_v2(state), "volume_set", {"volume": 40})
        assert state.volume == pytest.approx(0.4)
        assert sent(link)

    async def test_the_status_can_be_worked_out_without_an_assistant_pipeline(self, tmp_path):
        state, _ = make_running(tmp_path)
        state.incubator.announcing = False
        state.muted = True
        status = api_v2(state)._current_status()  # pylint: disable=protected-access
        assert status.lva_status == "connected"
        assert status.muted is True
