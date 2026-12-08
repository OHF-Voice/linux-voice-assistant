"""Tests for the Audio Output Sink select of the satellite."""

import json
from unittest.mock import patch

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    ListEntitiesRequest,
    ListEntitiesSelectResponse,
    SelectCommandRequest,
    SelectStateResponse,
    SubscribeHomeAssistantStatesRequest,
)

from linux_voice_assistant.entity import AudioOutputSinkEntity

from .conftest import make_extra_connection, make_satellite

SINKS = ["alsa_output.hdmi", "alsa_output.usb"]


def _satellite(tmp_path, **state_overrides):
    satellite = make_satellite(tmp_path, state_overrides)
    with patch("linux_voice_assistant.satellite.list_pulse_sinks", return_value=SINKS):
        satellite._attach_audio_output_sink_entity()  # pylint: disable=protected-access
    return satellite


def _select(satellite, label):
    entity = satellite.state.audio_output_sink_entity
    with patch("linux_voice_assistant.satellite.list_pulse_sinks", return_value=SINKS):
        return list(entity.handle_message(SelectCommandRequest(key=entity.key, state=label)))


def test_entity_is_created_once_and_reattached(tmp_path):
    satellite = _satellite(tmp_path)
    entity = satellite.state.audio_output_sink_entity
    assert isinstance(entity, AudioOutputSinkEntity)
    assert entity.server is satellite

    second = make_extra_connection(satellite.state)

    assert second.state.audio_output_sink_entity is entity
    assert entity.server is second
    assert satellite.state.entities.count(entity) == 1


def test_entity_lists_sinks_and_active_sink(tmp_path):
    satellite = _satellite(tmp_path, audio_output_sink="alsa_output.usb")
    entity = satellite.state.audio_output_sink_entity

    listed = [msg for msg in entity.handle_message(ListEntitiesRequest()) if isinstance(msg, ListEntitiesSelectResponse)]
    states = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))

    assert listed[0].object_id == "audio_output_sink"
    assert listed[0].name == "Audio Output Sink"
    assert list(listed[0].options) == ["default", *SINKS]
    assert states == [SelectStateResponse(key=entity.key, state="alsa_output.usb")]


def test_active_sink_is_offered_even_if_not_found(tmp_path):
    satellite = make_satellite(tmp_path, {"audio_output_sink": "alsa_output.gone"})
    assert satellite.state.audio_output_sink_entity.options == ["default", "alsa_output.gone"]


def test_selecting_a_sink_switches_players_and_stores_it(tmp_path):
    satellite = _satellite(tmp_path)
    state = satellite.state

    responses = _select(satellite, "alsa_output.usb")

    assert responses == [SelectStateResponse(key=state.audio_output_sink_entity.key, state="alsa_output.usb")]
    state.tts_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    state.alarm_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    state.music_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    assert state.audio_output_sink == "alsa_output.usb"
    assert json.loads(state.preferences_path.read_text(encoding="utf-8"))["audio_output_sink"] == "alsa_output.usb"


def test_selecting_default_clears_the_stored_sink(tmp_path):
    satellite = _satellite(tmp_path, audio_output_sink="alsa_output.usb")
    satellite.state.preferences.audio_output_sink = "alsa_output.usb"

    _select(satellite, "default")

    satellite.state.tts_player.set_audio_device.assert_called_once_with("pulse")
    assert satellite.state.audio_output_sink is None
    assert json.loads(satellite.state.preferences_path.read_text(encoding="utf-8"))["audio_output_sink"] is None


def test_music_player_keeps_its_own_output_device(tmp_path, caplog):
    caplog.set_level("DEBUG", logger="linux_voice_assistant.satellite")
    satellite = _satellite(tmp_path, music_follows_audio_output=False)

    _select(satellite, "alsa_output.usb")

    satellite.state.tts_player.set_audio_device.assert_called_once_with("pulse/alsa_output.usb")
    satellite.state.music_player.set_audio_device.assert_not_called()
    assert "Music player stays on --music-output-device" in caplog.text


def test_unknown_sink_keeps_the_active_one(tmp_path, caplog):
    satellite = _satellite(tmp_path, audio_output_sink="alsa_output.usb")

    responses = _select(satellite, "alsa_output.gone")

    assert responses == [SelectStateResponse(key=satellite.state.audio_output_sink_entity.key, state="alsa_output.usb")]
    satellite.state.tts_player.set_audio_device.assert_not_called()
    assert satellite.state.audio_output_sink == "alsa_output.usb"
    assert "Audio output sink 'alsa_output.gone' not found" in caplog.text


def test_selecting_the_active_sink_does_not_stop_playback(tmp_path, caplog):
    caplog.set_level("DEBUG", logger="linux_voice_assistant.satellite")
    satellite = _satellite(tmp_path, audio_output_sink="alsa_output.usb")

    _select(satellite, "alsa_output.usb")

    satellite.state.tts_player.set_audio_device.assert_not_called()
    assert "is already active" in caplog.text
