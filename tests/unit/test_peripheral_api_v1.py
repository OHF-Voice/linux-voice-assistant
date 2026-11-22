"""Unit tests for version 1 of the peripheral WebSocket API (PeripheralApiV1)."""

import asyncio
import json
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from linux_voice_assistant.peripheral_api.v1 import LVACommand, LVAEvent, PeripheralApiV1
from tests.unit.conftest import make_state

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_server(state=None) -> PeripheralApiV1:
    """Return a PeripheralApiV1, optionally attached to a ServerState."""
    server = PeripheralApiV1()
    if state is not None:
        server.set_state(state)
    return server


def make_media_entity(key: int = 1, volume: float = 0.5, muted: bool = False):
    entity = MagicMock()
    entity.key = key
    entity.volume = volume
    entity.muted = muted
    entity.previous_volume = volume
    return entity


async def dispatch(server: PeripheralApiV1, command: str, data: Optional[dict] = None) -> None:
    payload: Dict[str, Any] = {"command": command}
    if data is not None:
        payload["data"] = data
    await server._dispatch_command(json.dumps(payload))  # pylint: disable=protected-access


# ---------------------------------------------------------------------------
# __init__ / set_state
# ---------------------------------------------------------------------------


class TestInit:
    def test_default_volume_step(self):
        server = PeripheralApiV1()
        assert server._volume_step == PeripheralApiV1.DEFAULT_VOLUME_STEP

    def test_custom_volume_step(self):
        server = PeripheralApiV1(volume_step=0.1)
        assert server._volume_step == pytest.approx(0.1)

    def test_no_clients_on_init(self):
        server = PeripheralApiV1()
        assert server._clients == set()

    def test_no_state_on_init(self):
        server = PeripheralApiV1()
        assert server._state is None

    def test_no_current_state_on_init(self):
        server = PeripheralApiV1()
        assert server._current_state is None


class TestSetState:
    def test_attaches_state(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server()
        server.set_state(state)
        assert server._state is state


# ---------------------------------------------------------------------------
# stop()
# ---------------------------------------------------------------------------


class TestStop:
    @pytest.mark.asyncio
    async def test_stop_cancels_pending_reconnect_task(self):
        server = make_server()
        pending_task = MagicMock()
        server._pending_entity_reconnect_task = pending_task

        await server.stop()

        pending_task.cancel.assert_called_once()
        assert server._pending_entity_reconnect_task is None

    @pytest.mark.asyncio
    async def test_stop_without_pending_task_does_not_raise(self):
        server = make_server()
        await server.stop()


# ---------------------------------------------------------------------------
# _send_snapshot()
# ---------------------------------------------------------------------------


class TestSendSnapshot:
    @pytest.mark.asyncio
    async def test_no_state_does_nothing(self):
        server = make_server()
        websocket = AsyncMock()
        await server._send_snapshot(websocket)  # pylint: disable=protected-access
        websocket.send.assert_not_called()

    @pytest.mark.asyncio
    async def test_sends_snapshot_payload(self, tmp_path):
        state = make_state(tmp_path, volume=0.75, muted=False, connected=True)
        server = make_server(state)
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        sent = json.loads(websocket.send.call_args_list[0].args[0])
        assert sent["event"] == "snapshot"
        assert sent["data"]["volume"] == pytest.approx(0.75)
        assert sent["data"]["muted"] is False
        assert sent["data"]["ha_connected"] is True

    @pytest.mark.asyncio
    async def test_snapshot_includes_last_conversation_text(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        server._last_stt_text = "turn on the lights"  # pylint: disable=protected-access
        server._last_tts_text = "OK"  # pylint: disable=protected-access
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        sent = json.loads(websocket.send.call_args_list[0].args[0])
        assert sent["data"]["last_stt_text"] == "turn on the lights"
        assert sent["data"]["last_tts_text"] == "OK"

    @pytest.mark.asyncio
    async def test_no_current_state_skips_replay(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        assert websocket.send.await_count == 1

    @pytest.mark.asyncio
    async def test_replays_current_state(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        server._current_state = LVAEvent.THINKING  # pylint: disable=protected-access
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        assert websocket.send.await_count == 2
        replayed = json.loads(websocket.send.call_args_list[1].args[0])
        assert replayed["event"] == "thinking"

    @pytest.mark.asyncio
    async def test_replays_current_state_with_data(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        server._current_state = LVAEvent.TIMER_TICKING  # pylint: disable=protected-access
        server._current_state_data = {"id": "1", "seconds_left": 30}  # pylint: disable=protected-access
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        replayed = json.loads(websocket.send.call_args_list[1].args[0])
        assert replayed["data"]["seconds_left"] == 30

    @pytest.mark.asyncio
    async def test_skips_replay_of_disconnected_when_connected(self, tmp_path):
        state = make_state(tmp_path, connected=True)
        server = make_server(state)
        server._current_state = LVAEvent.DISCONNECTED  # pylint: disable=protected-access
        websocket = AsyncMock()

        await server._send_snapshot(websocket)  # pylint: disable=protected-access

        # Only the snapshot itself should have been sent
        assert websocket.send.await_count == 1


# ---------------------------------------------------------------------------
# _dispatch_command() — basic parsing
# ---------------------------------------------------------------------------


class TestDispatchCommandParsing:
    @pytest.mark.asyncio
    async def test_invalid_json_does_not_raise(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        await server._dispatch_command("not json")  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_missing_command_is_noop(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        await server._dispatch_command(json.dumps({}))  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_no_state_attached_is_noop(self):
        server = make_server()
        await dispatch(server, LVACommand.START_LISTENING.value)  # should not raise


# ---------------------------------------------------------------------------
# _dispatch_command() — voice pipeline
# ---------------------------------------------------------------------------


class TestDispatchStartListening:
    @pytest.mark.asyncio
    async def test_calls_satellite_start_listening(self, tmp_path):
        state = make_state(tmp_path, muted=False)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.START_LISTENING.value)

        satellite.start_listening.assert_called_once()

    @pytest.mark.asyncio
    async def test_noop_when_muted(self, tmp_path):
        state = make_state(tmp_path, muted=True)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.START_LISTENING.value)

        satellite.start_listening.assert_not_called()

    @pytest.mark.asyncio
    async def test_noop_when_no_satellite(self, tmp_path):
        state = make_state(tmp_path, muted=False)
        state.satellite = None
        server = make_server(state)

        await dispatch(server, LVACommand.START_LISTENING.value)  # should not raise


class TestDispatchStopPipeline:
    @pytest.mark.asyncio
    async def test_calls_satellite_stop(self, tmp_path):
        state = make_state(tmp_path)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_PIPELINE.value)

        satellite.stop.assert_called_once()

    @pytest.mark.asyncio
    async def test_noop_when_no_satellite(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = None
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_PIPELINE.value)  # should not raise


# ---------------------------------------------------------------------------
# _dispatch_command() — microphone mute
# ---------------------------------------------------------------------------


class TestDispatchMute:
    @pytest.mark.asyncio
    async def test_mute_mic_calls_set_muted(self, tmp_path):
        state = make_state(tmp_path, muted=False)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.MUTE_MIC.value)

        satellite._set_muted.assert_called_once_with(True)  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_mute_mic_noop_when_already_muted(self, tmp_path):
        state = make_state(tmp_path, muted=True)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.MUTE_MIC.value)

        satellite._set_muted.assert_not_called()  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_unmute_mic_calls_set_muted(self, tmp_path):
        state = make_state(tmp_path, muted=True)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.UNMUTE_MIC.value)

        satellite._set_muted.assert_called_once_with(False)  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_unmute_mic_works_when_remote_unmute_disabled(self, tmp_path):
        state = make_state(tmp_path, muted=True, remote_unmute_enabled=False)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.UNMUTE_MIC.value)

        satellite._set_muted.assert_called_once_with(False)  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_unmute_mic_noop_when_already_unmuted(self, tmp_path):
        state = make_state(tmp_path, muted=False)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.UNMUTE_MIC.value)

        satellite._set_muted.assert_not_called()  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_mute_mic_pushes_switch_state_to_ha(self, tmp_path):
        state = make_state(tmp_path, muted=False)
        state.mute_switch_entity = MagicMock(key=1)
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.MUTE_MIC.value)

        satellite.send_messages.assert_called_once()


# ---------------------------------------------------------------------------
# _dispatch_command() — volume
# ---------------------------------------------------------------------------


class TestDispatchVolume:
    @pytest.mark.asyncio
    async def test_volume_up_increases_volume(self, tmp_path):
        state = make_state(tmp_path, volume=0.5)
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_UP.value)

        assert state.volume == pytest.approx(0.5 + PeripheralApiV1.DEFAULT_VOLUME_STEP)

    @pytest.mark.asyncio
    async def test_volume_down_decreases_volume(self, tmp_path):
        state = make_state(tmp_path, volume=0.5)
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_DOWN.value)

        assert state.volume == pytest.approx(0.5 - PeripheralApiV1.DEFAULT_VOLUME_STEP)

    @pytest.mark.asyncio
    async def test_volume_up_clamped_at_one(self, tmp_path):
        state = make_state(tmp_path, volume=1.0)
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_UP.value)

        assert state.volume == pytest.approx(1.0)

    @pytest.mark.asyncio
    async def test_volume_down_clamped_at_zero(self, tmp_path):
        state = make_state(tmp_path, volume=0.0)
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_DOWN.value)

        assert state.volume == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_volume_up_updates_music_and_tts_players(self, tmp_path):
        state = make_state(tmp_path, volume=0.5)
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_UP.value)

        state.music_player.set_volume.assert_called_once()
        state.tts_player.set_volume.assert_called_once()

    @pytest.mark.asyncio
    async def test_volume_up_pushes_media_player_state(self, tmp_path):
        state = make_state(tmp_path, volume=0.5)
        state.media_player_entity = make_media_entity()
        satellite = MagicMock()
        state.satellite = satellite
        server = make_server(state)

        await dispatch(server, LVACommand.VOLUME_UP.value)

        satellite.send_messages.assert_called_once()

    @pytest.mark.asyncio
    async def test_volume_goes_through_the_media_player_entity(self, tmp_path):
        state = make_state(tmp_path, volume=0.5)
        state.media_player_entity = make_media_entity()
        state.satellite = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": 0.8})

        state.media_player_entity.set_volume.assert_called_once_with(0.8)
        state.music_player.set_volume.assert_not_called()
        message = state.satellite.send_messages.call_args.args[0][0]
        assert message.volume == pytest.approx(0.8)
        assert message.key == state.media_player_entity.key

    @pytest.mark.asyncio
    async def test_volume_without_entity_persists_and_sets_players(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": 0.6})

        state.music_player.set_volume.assert_called_once_with(60)
        state.tts_player.set_volume.assert_called_once_with(60)
        assert state.volume == pytest.approx(0.6)

    @pytest.mark.asyncio
    async def test_set_volume_sets_exact_value(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": 0.9})

        assert state.volume == pytest.approx(0.9)

    @pytest.mark.asyncio
    async def test_set_volume_clamps_above_one(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": 5.0})

        assert state.volume == pytest.approx(1.0)

    @pytest.mark.asyncio
    async def test_set_volume_clamps_below_zero(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": -5.0})

        assert state.volume == pytest.approx(0.0)

    @pytest.mark.asyncio
    async def test_set_volume_ignores_non_numeric(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": "loud"})

        assert state.volume == pytest.approx(0.2)

    @pytest.mark.asyncio
    async def test_set_volume_accepts_int(self, tmp_path):
        state = make_state(tmp_path, volume=0.2)
        server = make_server(state)

        await dispatch(server, LVACommand.SET_VOLUME.value, {"volume": 1})

        assert state.volume == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# _dispatch_command() — timer
# ---------------------------------------------------------------------------


def _ring(state):
    """Let a timer of the timer list ring, then forget the calls that made it ring."""
    from aioesphomeapi.model import VoiceAssistantTimerEventType

    from linux_voice_assistant.timers import TimerEvent

    state.timer_alarm.handle_event(TimerEvent(VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED, "t1", "pasta", 60, 0, True))
    state.tts_player.reset_mock()
    state.music_player.reset_mock()


class TestDispatchStopTimerRinging:
    @pytest.mark.asyncio
    async def test_stops_ringing_timer(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        _ring(state)
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_TIMER_RINGING.value)

        assert not state.timer_alarm.ringing
        assert state.stop_word.id not in state.active_wake_words
        state.tts_player.stop.assert_called_once()
        state.music_player.unduck.assert_called_once_with(owner="timer")

    @pytest.mark.asyncio
    async def test_noop_when_not_ringing(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_TIMER_RINGING.value)

        state.tts_player.stop.assert_not_called()

    @pytest.mark.asyncio
    async def test_stops_ringing_timer_without_home_assistant(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = None
        _ring(state)
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_TIMER_RINGING.value)

        assert not state.timer_alarm.ringing


class TestTimerCommandsWithoutHomeAssistant:
    @pytest.mark.asyncio
    async def test_stop_pipeline_stops_a_ringing_timer(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = None
        _ring(state)

        await dispatch(make_server(state), LVACommand.STOP_PIPELINE.value)

        assert not state.timer_alarm.ringing

    @pytest.mark.asyncio
    async def test_start_listening_stops_a_ringing_timer(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = None
        _ring(state)

        await dispatch(make_server(state), LVACommand.START_LISTENING.value)

        assert not state.timer_alarm.ringing


# ---------------------------------------------------------------------------
# _dispatch_command() — media player
# ---------------------------------------------------------------------------


class TestDispatchMediaPlayer:
    @pytest.mark.asyncio
    async def test_stop_media_player_stops_music(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_MEDIA_PLAYER.value)

        state.music_player.stop.assert_called_once()

    @pytest.mark.asyncio
    async def test_pause_media_player_pauses_music(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        await dispatch(server, LVACommand.PAUSE_MEDIA_PLAYER.value)

        state.music_player.pause.assert_called_once()

    @pytest.mark.asyncio
    async def test_resume_media_player_resumes_music(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        await dispatch(server, LVACommand.RESUME_MEDIA_PLAYER.value)

        state.music_player.resume.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "command, method",
        [
            (LVACommand.STOP_MEDIA_PLAYER, "stop"),
            (LVACommand.PAUSE_MEDIA_PLAYER, "pause"),
            (LVACommand.RESUME_MEDIA_PLAYER, "resume"),
        ],
    )
    async def test_goes_through_entity_and_pushes_its_state(self, tmp_path, command, method):
        state = make_state(tmp_path)
        state.media_player_entity = make_media_entity()
        state.satellite = MagicMock()
        server = make_server(state)

        await dispatch(server, command.value)

        getattr(state.media_player_entity, method).assert_called_once()
        getattr(state.music_player, method).assert_not_called()
        state.satellite.send_messages.assert_called_once_with([getattr(state.media_player_entity, method).return_value])

    @pytest.mark.asyncio
    async def test_entity_command_without_satellite_does_not_raise(self, tmp_path):
        state = make_state(tmp_path)
        state.media_player_entity = make_media_entity()
        server = make_server(state)

        await dispatch(server, LVACommand.STOP_MEDIA_PLAYER.value)

        state.media_player_entity.stop.assert_called_once()


# ---------------------------------------------------------------------------
# _dispatch_command() — button events
# ---------------------------------------------------------------------------


class TestDispatchButtonPress:
    @pytest.mark.asyncio
    async def test_single_press_updates_entity(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_SINGLE_PRESS.value)

        state.button_event_sensor_entity.update_state.assert_called_once_with("single_press")

    @pytest.mark.asyncio
    async def test_single_press_does_not_play_sound(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_SINGLE_PRESS.value)

        state.tts_player.play.assert_not_called()

    @pytest.mark.asyncio
    async def test_double_press_plays_sound_and_updates_entity(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_DOUBLE_PRESS.value)

        state.tts_player.play.assert_called_once_with(state.button_double_press_sound)
        state.button_event_sensor_entity.update_state.assert_called_once_with("double_press")

    @pytest.mark.asyncio
    async def test_triple_press_plays_sound_and_updates_entity(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_TRIPLE_PRESS.value)

        state.tts_player.play.assert_called_once_with(state.button_triple_press_sound)
        state.button_event_sensor_entity.update_state.assert_called_once_with("triple_press")

    @pytest.mark.asyncio
    async def test_long_press_plays_sound_and_updates_entity(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = MagicMock()
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_LONG_PRESS.value)

        state.tts_player.play.assert_called_once_with(state.button_long_press_sound)
        state.button_event_sensor_entity.update_state.assert_called_once_with("long_press")

    @pytest.mark.asyncio
    async def test_button_press_noop_when_entity_not_registered(self, tmp_path):
        state = make_state(tmp_path)
        state.button_event_sensor_entity = None
        server = make_server(state)

        await dispatch(server, LVACommand.BUTTON_SINGLE_PRESS.value)  # should not raise


# ---------------------------------------------------------------------------
# register_light() / register_button()
# ---------------------------------------------------------------------------


class TestRegisterLight:
    def test_missing_object_id_is_ignored(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        server._register_light({}, None)  # pylint: disable=protected-access

        assert state.pending_lights == []

    def test_adds_light_registration(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        server._register_light(  # pylint: disable=protected-access
            {"name": "LEDs", "object_id": "leds", "effects": ["Voice Assistant"]},
            None,
        )

        assert len(state.pending_lights) == 1
        assert state.pending_lights[0].object_id == "leds"

    def test_duplicate_object_id_is_ignored(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        data = {"name": "LEDs", "object_id": "leds"}

        server._register_light(data, None)  # pylint: disable=protected-access
        server._register_light(data, None)  # pylint: disable=protected-access

        assert len(state.pending_lights) == 1

    def test_calls_register_pending_lights_on_satellite(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        satellite = MagicMock()

        server._register_light({"object_id": "leds"}, satellite)  # pylint: disable=protected-access

        satellite.register_pending_lights.assert_called_once()

    def test_no_state_is_noop(self):
        server = make_server()
        server._register_light({"object_id": "leds"}, None)  # pylint: disable=protected-access  # should not raise


class TestRegisterButton:
    def test_sets_pending_button(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        server._register_button(None)  # pylint: disable=protected-access

        assert state.pending_button is True

    def test_idempotent_when_already_registered(self, tmp_path):
        state = make_state(tmp_path)
        state.pending_button = True
        server = make_server(state)
        satellite = MagicMock()

        server._register_button(satellite)  # pylint: disable=protected-access

        satellite.register_pending_button.assert_not_called()

    def test_calls_register_pending_button_on_satellite(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)
        satellite = MagicMock()

        server._register_button(satellite)  # pylint: disable=protected-access

        satellite.register_pending_button.assert_called_once()

    def test_no_state_is_noop(self):
        server = make_server()
        server._register_button(None)  # pylint: disable=protected-access  # should not raise


# ---------------------------------------------------------------------------
# _dispatch_command() — register_light / register_button routing
# ---------------------------------------------------------------------------


class TestDispatchRegistration:
    @pytest.mark.asyncio
    async def test_register_light_command_routes_correctly(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        await dispatch(server, LVACommand.REGISTER_LIGHT.value, {"object_id": "leds"})

        assert len(state.pending_lights) == 1

    @pytest.mark.asyncio
    async def test_register_button_command_routes_correctly(self, tmp_path):
        state = make_state(tmp_path)
        server = make_server(state)

        await dispatch(server, LVACommand.REGISTER_BUTTON.value)

        assert state.pending_button is True


# ---------------------------------------------------------------------------
# _schedule_ha_reconnect_for_late_entity()
# ---------------------------------------------------------------------------


class TestLateEntityReconnect:
    @staticmethod
    def make_connected_server(tmp_path):
        state = make_state(tmp_path)
        state.connected = True
        state.satellite = MagicMock()
        server = make_server(state)
        server._loop = asyncio.get_running_loop()  # pylint: disable=protected-access
        server.LATE_ENTITY_RECONNECT_DEBOUNCE_S = 0
        return server, state.satellite._transport

    @staticmethod
    async def schedule_at(server, monotonic_now: float) -> None:
        with patch("linux_voice_assistant.peripheral_api.v1.api.time") as mock_time:
            mock_time.monotonic.return_value = monotonic_now
            server._schedule_ha_reconnect_for_late_entity("light", "leds")  # pylint: disable=protected-access
            await server._pending_entity_reconnect_task  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_reconnects_within_first_cooldown_after_boot(self, tmp_path):
        server, transport = self.make_connected_server(tmp_path)

        await self.schedule_at(server, 5.0)

        transport.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_second_reconnect_within_cooldown_is_skipped(self, tmp_path):
        server, transport = self.make_connected_server(tmp_path)

        await self.schedule_at(server, 5.0)
        await self.schedule_at(server, 30.0)

        transport.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_reconnects_again_after_cooldown(self, tmp_path):
        server, transport = self.make_connected_server(tmp_path)

        await self.schedule_at(server, 5.0)
        await self.schedule_at(server, 5.0 + PeripheralApiV1.LATE_ENTITY_RECONNECT_COOLDOWN_S)

        assert transport.close.call_count == 2


# ---------------------------------------------------------------------------
# emit_event()
# ---------------------------------------------------------------------------


class TestEmitEvent:
    @pytest.mark.asyncio
    async def test_broadcasts_to_all_clients(self):
        server = make_server()
        ws1, ws2 = AsyncMock(), AsyncMock()
        server._clients = {ws1, ws2}  # pylint: disable=protected-access

        await server.emit_event(LVAEvent.IDLE)

        ws1.send.assert_awaited_once()
        ws2.send.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_no_clients_does_not_raise(self):
        server = make_server()
        await server.emit_event(LVAEvent.IDLE)  # should not raise

    @pytest.mark.asyncio
    async def test_speech_detected_is_not_sent_and_keeps_the_state(self):
        server = make_server()
        ws = AsyncMock()
        server._clients = {ws}  # pylint: disable=protected-access
        await server.emit_event(LVAEvent.LISTENING)
        ws.send.reset_mock()

        await server.emit_event(LVAEvent.SPEECH_DETECTED)

        ws.send.assert_not_awaited()
        assert server._current_state == LVAEvent.LISTENING  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_payload_includes_data(self):
        server = make_server()
        ws = AsyncMock()
        server._clients = {ws}  # pylint: disable=protected-access

        await server.emit_event(LVAEvent.STT_TEXT, {"text": "hello"})

        sent = json.loads(ws.send.call_args.args[0])
        assert sent["data"]["text"] == "hello"

    @pytest.mark.asyncio
    async def test_dead_client_is_removed(self):
        server = make_server()
        dead_ws = AsyncMock()
        dead_ws.send.side_effect = ConnectionError
        alive_ws = AsyncMock()
        server._clients = {dead_ws, alive_ws}  # pylint: disable=protected-access

        await server.emit_event(LVAEvent.IDLE)

        assert dead_ws not in server._clients  # pylint: disable=protected-access
        assert alive_ws in server._clients  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_caches_last_stt_text(self):
        server = make_server()
        await server.emit_event(LVAEvent.STT_TEXT, {"text": "turn on the lights"})
        assert server._last_stt_text == "turn on the lights"  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_caches_last_tts_text(self):
        server = make_server()
        await server.emit_event(LVAEvent.TTS_TEXT, {"text": "OK"})
        assert server._last_tts_text == "OK"  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_listening_clears_cached_text(self):
        server = make_server()
        server._last_stt_text = "old"  # pylint: disable=protected-access
        server._last_tts_text = "old"  # pylint: disable=protected-access

        await server.emit_event(LVAEvent.LISTENING)

        assert server._last_stt_text is None  # pylint: disable=protected-access
        assert server._last_tts_text is None  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_tracks_current_state_for_state_events(self):
        server = make_server()
        await server.emit_event(LVAEvent.TTS_SPEAKING)
        assert server._current_state == LVAEvent.TTS_SPEAKING  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_does_not_track_transient_events(self):
        server = make_server()
        await server.emit_event(LVAEvent.STT_TEXT, {"text": "hi"})
        assert server._current_state is None  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_timer_updated_refreshes_ticking_data(self):
        server = make_server()
        await server.emit_event(LVAEvent.TIMER_TICKING, {"seconds_left": 30})
        await server.emit_event(LVAEvent.TIMER_UPDATED, {"seconds_left": 25})

        assert server._current_state == LVAEvent.TIMER_TICKING  # pylint: disable=protected-access
        assert server._current_state_data["seconds_left"] == 25  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_timer_updated_ignored_when_not_ticking(self):
        server = make_server()
        await server.emit_event(LVAEvent.IDLE)
        await server.emit_event(LVAEvent.TIMER_UPDATED, {"seconds_left": 25})

        assert server._current_state == LVAEvent.IDLE  # pylint: disable=protected-access


class TestTimerAutoStopped:
    @pytest.mark.asyncio
    async def test_event_is_broadcast_with_the_seconds_and_is_not_a_state(self):
        server = make_server()
        ws = AsyncMock()
        server._clients = {ws}  # pylint: disable=protected-access

        await server.emit_event(LVAEvent.TIMER_AUTO_STOPPED, {"seconds": 900})

        assert json.loads(ws.send.call_args.args[0]) == {"event": "timer_auto_stopped", "data": {"seconds": 900}}
        assert server._current_state is None  # pylint: disable=protected-access
