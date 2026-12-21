"""Tests for the Output Device Default and Output Device Music selects of the satellite."""

import asyncio
import json
from unittest.mock import MagicMock

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    ListEntitiesRequest,
    ListEntitiesSelectResponse,
    SelectCommandRequest,
    SelectStateResponse,
    SubscribeHomeAssistantStatesRequest,
)

from linux_voice_assistant.entity import OutputDeviceSelectEntity
from linux_voice_assistant.player.output_choice import FOLLOW_AUDIO_OUTPUT
from linux_voice_assistant.player.output_devices import OutputDeviceList
from linux_voice_assistant.player.output_selects import refresh_output_devices

from .conftest import make_extra_connection, make_satellite

DEVICES = [
    {"name": "auto", "description": "Autoselect device"},
    {"name": "pulse/alsa_output.hdmi", "description": "HDMI"},
    {"name": "pulse/alsa_output.usb", "description": "USB"},
    {"name": "alsa/sysdefault", "description": "Default Audio Device"},
]
OFFERED = ["pulse", "pulse/alsa_output.hdmi", "pulse/alsa_output.usb"]


def _satellite(tmp_path, **state_overrides):
    state_overrides.setdefault("output_devices", DEVICES)
    return make_satellite(tmp_path, state_overrides)


def _select(satellite, device, entity_name="audio_output_device_entity"):
    entity = getattr(satellite.state, entity_name)
    return list(entity.handle_message(SelectCommandRequest(key=entity.key, state=device)))


def _select_music(satellite, choice):
    return _select(satellite, choice, "music_output_device_entity")


def _stored(state, key="audio_output_device"):
    return json.loads(state.preferences_path.read_text(encoding="utf-8"))[key]


def test_entity_is_created_once_and_reattached(tmp_path):
    satellite = _satellite(tmp_path)
    entity = satellite.state.audio_output_device_entity
    assert isinstance(entity, OutputDeviceSelectEntity)
    assert entity.server is satellite

    second = make_extra_connection(satellite.state)

    assert second.state.audio_output_device_entity is entity
    assert entity.server is second
    assert satellite.state.entities.count(entity) == 1


def test_entity_lists_the_sound_server_devices_and_the_active_one(tmp_path):
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.usb")
    entity = satellite.state.audio_output_device_entity

    listed = [msg for msg in entity.handle_message(ListEntitiesRequest()) if isinstance(msg, ListEntitiesSelectResponse)]
    states = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))

    assert listed[0].object_id == "output_device_default"
    assert listed[0].name == "Output Device Default"
    assert list(listed[0].options) == OFFERED
    assert states == [SelectStateResponse(key=entity.key, state="pulse/alsa_output.usb")]


def test_configured_and_active_device_are_offered_without_a_device_list(tmp_path):
    satellite = _satellite(tmp_path, output_devices=None, configured_audio_output_device="pulse", audio_output_device="alsa/sysdefault")
    assert satellite.state.audio_output_device_entity.options == ["pulse", "alsa/sysdefault"]


def test_selecting_a_device_switches_players_and_stores_it(tmp_path, caplog):
    caplog.set_level("INFO", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path)
    state = satellite.state

    responses = _select(satellite, "pulse/alsa_output.usb")

    assert responses == [SelectStateResponse(key=state.audio_output_device_entity.key, state="pulse/alsa_output.usb")]
    state.tts_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    state.alarm_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    state.music_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    assert state.audio_output_device == "pulse/alsa_output.usb"
    assert _stored(state) == "pulse/alsa_output.usb"
    assert "Switching the audio output from 'pulse' to 'pulse/alsa_output.usb'" in caplog.text


def test_selecting_the_bare_driver_switches_back_to_the_default_output(tmp_path):
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.usb")

    _select(satellite, "pulse")

    satellite.state.tts_player.set_audio_device.assert_called_once_with("pulse")
    assert _stored(satellite.state) == "pulse"


def test_music_player_keeps_its_own_output_device(tmp_path, caplog):
    caplog.set_level("DEBUG", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path, music_output_device="pulse/alsa_output.hdmi")

    _select(satellite, "pulse/alsa_output.usb")

    satellite.state.tts_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    satellite.state.music_player.set_audio_device.assert_not_called()
    assert "Music player stays on its own output device 'pulse/alsa_output.hdmi'" in caplog.text


def test_device_not_offered_keeps_the_active_one(tmp_path):
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.usb")

    responses = _select(satellite, "alsa/sysdefault")

    assert responses == [SelectStateResponse(key=satellite.state.audio_output_device_entity.key, state="pulse/alsa_output.usb")]
    satellite.state.tts_player.set_audio_device.assert_not_called()
    assert satellite.state.audio_output_device == "pulse/alsa_output.usb"


def test_selecting_the_active_device_does_not_stop_playback(tmp_path):
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.usb")

    _select(satellite, "pulse/alsa_output.usb")

    satellite.state.tts_player.set_audio_device.assert_not_called()


async def test_refresh_offers_new_devices(tmp_path, caplog):
    caplog.set_level("INFO", logger="linux_voice_assistant.player.output_selects")
    added = [*DEVICES, {"name": "pulse/bluez_sink.speaker", "description": "Speaker"}]
    satellite = _satellite(tmp_path, output_device_lister=MagicMock(return_value=OutputDeviceList(devices=added, step="list read")))

    await refresh_output_devices(satellite.state)

    assert satellite.state.output_devices == added
    assert satellite.state.audio_output_device_entity.options == [*OFFERED, "pulse/bluez_sink.speaker"]
    assert satellite.state.music_output_device_entity.options == [FOLLOW_AUDIO_OUTPUT, *OFFERED, "pulse/bluez_sink.speaker"]
    assert "Offered audio output devices changed" in caplog.text


async def test_refresh_keeps_the_list_when_mpv_reports_nothing(tmp_path, caplog):
    caplog.set_level("DEBUG", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path, output_device_lister=MagicMock(return_value=OutputDeviceList(devices=None, step="create mpv instance")))

    await refresh_output_devices(satellite.state)

    assert satellite.state.output_devices == DEVICES
    assert satellite.state.audio_output_device_entity.options == OFFERED
    assert "Output devices not refreshed" in caplog.text


async def test_refresh_with_unchanged_devices_logs_at_debug(tmp_path, caplog):
    caplog.set_level("DEBUG", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path, output_device_lister=MagicMock(return_value=OutputDeviceList(devices=list(DEVICES), step="list read")))

    await refresh_output_devices(satellite.state)

    assert "offered devices unchanged" in caplog.text


async def test_connection_starts_a_refresh(tmp_path):
    lister = MagicMock(return_value=OutputDeviceList(devices=DEVICES, step="list read"))
    satellite = _satellite(tmp_path, output_device_lister=lister)
    transport = MagicMock()
    transport.get_extra_info.return_value = None

    satellite.connection_made(transport)
    await asyncio.wait_for(satellite._output_device_refresh, 1)  # pylint: disable=protected-access

    lister.assert_called_once_with()


# ---------------------------------------------------------------------------
# Output Device Music
# ---------------------------------------------------------------------------


def test_music_select_follows_the_audio_output_by_default(tmp_path):
    satellite = _satellite(tmp_path)
    entity = satellite.state.music_output_device_entity

    listed = [msg for msg in entity.handle_message(ListEntitiesRequest()) if isinstance(msg, ListEntitiesSelectResponse)]
    states = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))

    assert listed[0].object_id == "output_device_music"
    assert listed[0].name == "Output Device Music"
    assert list(listed[0].options) == [FOLLOW_AUDIO_OUTPUT, *OFFERED]
    assert states == [SelectStateResponse(key=entity.key, state=FOLLOW_AUDIO_OUTPUT)]
    assert satellite.state.entities.index(entity) == satellite.state.entities.index(satellite.state.audio_output_device_entity) + 1


def test_music_select_offers_the_configured_music_device(tmp_path):
    satellite = _satellite(tmp_path, output_devices=None, configured_music_output_device="alsa/sysdefault")
    assert satellite.state.music_output_device_entity.options == [FOLLOW_AUDIO_OUTPUT, "alsa/sysdefault"]


def test_selecting_a_music_device_switches_only_the_music_player(tmp_path, caplog):
    caplog.set_level("INFO", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path)
    state = satellite.state

    responses = _select_music(satellite, "pulse/alsa_output.usb")

    assert responses == [SelectStateResponse(key=state.music_output_device_entity.key, state="pulse/alsa_output.usb")]
    state.music_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    state.tts_player.set_audio_device.assert_not_called()
    state.alarm_player.set_audio_device.assert_not_called()
    assert _stored(state, "music_output_device") == "pulse/alsa_output.usb"
    assert "Switching the music output from 'pulse' to 'pulse/alsa_output.usb' (choice 'pulse/alsa_output.usb')" in caplog.text


def test_music_back_to_the_audio_output_switches_the_music_player(tmp_path):
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.hdmi", music_output_device="pulse/alsa_output.usb")

    _select_music(satellite, FOLLOW_AUDIO_OUTPUT)

    satellite.state.music_player.set_audio_device.assert_called_once_with("pulse/alsa_output.hdmi")
    assert satellite.state.music_follows_audio_output
    assert _stored(satellite.state, "music_output_device") == FOLLOW_AUDIO_OUTPUT


def test_music_choice_on_the_same_device_does_not_stop_the_music(tmp_path, caplog):
    caplog.set_level("INFO", logger="linux_voice_assistant.player.output_selects")
    satellite = _satellite(tmp_path, audio_output_device="pulse/alsa_output.usb")

    _select_music(satellite, "pulse/alsa_output.usb")

    satellite.state.music_player.set_audio_device.assert_not_called()
    assert satellite.state.music_output_device == "pulse/alsa_output.usb"
    assert "the music player stays on 'pulse/alsa_output.usb'" in caplog.text


def test_audio_choice_moves_a_following_music_player(tmp_path):
    satellite = _satellite(tmp_path)

    _select(satellite, "pulse/alsa_output.usb")

    satellite.state.music_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")


def test_choosing_a_device_moves_the_system_volume(tmp_path):
    system_volume = MagicMock()
    satellite = _satellite(tmp_path, system_volume=system_volume)

    _select(satellite, "pulse/alsa_output.usb")

    system_volume.set_output_devices.assert_called_once_with(("pulse/alsa_output.usb", "pulse/alsa_output.usb"))


def test_choosing_a_music_device_adds_its_sink_to_the_system_volume(tmp_path):
    system_volume = MagicMock()
    satellite = _satellite(tmp_path, system_volume=system_volume)

    _select_music(satellite, "pulse/alsa_output.usb")

    system_volume.set_output_devices.assert_called_once_with(("pulse", "pulse/alsa_output.usb"))
