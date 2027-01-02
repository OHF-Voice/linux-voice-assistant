"""Unit tests for the connection to Home Assistant in Voice Incubator mode."""

import asyncio
from unittest.mock import MagicMock

import pytest

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    AuthenticationRequest,
    DeviceInfoRequest,
    DeviceInfoResponse,
    ListEntitiesDoneResponse,
    ListEntitiesRequest,
    MediaPlayerCommandRequest,
    NumberCommandRequest,
    SelectCommandRequest,
    SwitchCommandRequest,
    VoiceAssistantEventResponse,
)

from linux_voice_assistant.incubator.home_assistant import PROTO_TO_MESSAGE_TYPE, HomeAssistantLink
from linux_voice_assistant.peripheral_api import LVAEvent
from tests.unit.conftest import make_state

# What Home Assistant gets in this mode, in the order the entities are created
OFFERED = [
    "Media Player",
    "Mute",
    "Mic Auto Gain",
    "Mic Noise Suppression",
    "Mic Volume",
    "Output Device Default",
    "Output Device Music",
    "Duck volume reduction",
]


def make_link(tmp_path=None, state=None, **state_overrides):
    state = state or make_state(tmp_path, **state_overrides)
    state.peripheral_api = MagicMock()
    link = HomeAssistantLink(state)
    link._writelines = MagicMock()
    link._loop = None
    return link


def make_transport():
    transport = MagicMock()
    transport.get_extra_info.side_effect = lambda name: ("192.168.1.9", 5555) if name == "peername" else None
    return transport


def listed(link):
    """The entities Home Assistant sees when it lists them: name by key."""
    responses = list(link.handle_message(ListEntitiesRequest()))
    assert isinstance(responses[-1], ListEntitiesDoneResponse)
    return {response.key: response.name for response in responses[:-1]}


def key_of(link, name):
    return next(key for key, entity_name in listed(link).items() if entity_name == name)


def events(link):
    return [call.args for call in link.state.peripheral_api.emit_event_sync.call_args_list]


class TestEntities:
    def test_only_the_media_player_microphone_and_audio_settings_are_offered(self, tmp_path):
        assert list(listed(make_link(tmp_path)).values()) == OFFERED

    @pytest.mark.parametrize("name", ["Wake Word 1 Sensitivity", "Wake Word 2 Sensitivity", "Stop Word Sensitivity", "Voice pipeline", "Active voice pipeline", "Thinking Sound", "Timer ringing"])
    def test_what_belongs_to_the_voice_assistant_is_left_to_the_app(self, tmp_path, name):
        assert name not in listed(make_link(tmp_path)).values()

    def test_home_assistant_is_told_that_this_is_no_voice_assistant(self, tmp_path):
        (response,) = list(make_link(tmp_path).handle_message(DeviceInfoRequest()))
        assert isinstance(response, DeviceInfoResponse)
        assert response.voice_assistant_feature_flags == 0
        assert response.name == "lva-test"

    def test_the_keys_are_unique_and_count_from_zero(self, tmp_path):
        assert sorted(listed(make_link(tmp_path))) == list(range(len(OFFERED)))

    def test_a_reconnect_keeps_the_entities_and_their_keys(self, tmp_path):
        first = make_link(tmp_path)
        keys = listed(first)
        second = make_link(state=first.state)
        assert listed(second) == keys
        assert len(first.state.entities) == len(OFFERED)
        assert all(entity.server is second for entity in first.state.entities)

    def test_the_entities_are_kept_in_the_state_for_the_rest_of_lva(self, tmp_path):
        link = make_link(tmp_path)
        state = link.state
        for slot in ("media_player_entity", "mute_switch_entity", "mic_gain_entity", "mic_noise_suppression_entity", "mic_volume_entity", "duck_volume_reduction_entity"):
            assert getattr(state, slot) in state.entities
        assert state.audio_output_device_entity in state.entities and state.music_output_device_entity in state.entities

    def test_the_states_of_every_entity_are_sent_when_home_assistant_has_logged_in(self, tmp_path):
        link = make_link(tmp_path)
        link.send_messages = MagicMock()
        link.process_packet(PROTO_TO_MESSAGE_TYPE[AuthenticationRequest], AuthenticationRequest().SerializeToString())
        states = link.send_messages.call_args_list[-1].args[0]
        assert sorted(state.key for state in states) == sorted(listed(link))


class TestMute:
    def test_home_assistant_mutes_the_microphone(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(SwitchCommandRequest(key=key_of(link, "Mute"), state=True)))
        assert link.state.muted is True
        assert link.state.preferences.muted == 1
        link.state.tts_player.play.assert_called_once_with(link.state.mute_sound)
        assert (LVAEvent.MUTED, {"muted": True}) in events(link)

    def test_and_unmutes_it(self, tmp_path):
        link = make_link(tmp_path, muted=True)
        list(link.handle_message(SwitchCommandRequest(key=key_of(link, "Mute"), state=False)))
        assert link.state.muted is False
        assert link.state.preferences.muted == 0
        link.state.tts_player.play.assert_called_once_with(link.state.unmute_sound)
        assert events(link)[-2:] == [(LVAEvent.MUTED, {"muted": False}), (LVAEvent.IDLE, None)]

    def test_the_mute_is_stored(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(SwitchCommandRequest(key=key_of(link, "Mute"), state=True)))
        assert '"muted": 1' in link.state.preferences_path.read_text()

    def test_without_remote_unmute_the_switch_is_a_read_only_status(self, tmp_path):
        link = make_link(tmp_path, remote_unmute_enabled=False)
        assert "Mute" in listed(link).values()
        list(link.handle_message(SwitchCommandRequest(key=key_of(link, "Mute"), state=True)))
        assert link.state.muted is False


class TestMicrophoneSettings:
    def test_the_gain(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(NumberCommandRequest(key=key_of(link, "Mic Auto Gain"), state=12.0)))
        assert link.state.mic_auto_gain == 12

    def test_the_volume(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(NumberCommandRequest(key=key_of(link, "Mic Volume"), state=40.0)))
        assert link.state.mic_volume == 40

    def test_the_noise_suppression_by_its_label(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(SelectCommandRequest(key=key_of(link, "Mic Noise Suppression"), state="High")))
        assert link.state.mic_noise_suppression == 3


class TestAudioSettings:
    def test_the_duck_volume_reduction_is_set_and_stored(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(NumberCommandRequest(key=key_of(link, "Duck volume reduction"), state=80.0)))
        assert link.state.duck_volume_reduction == 80
        assert link.state.preferences.duck_volume_reduction == 80

    def test_the_duck_volume_reduction_applies_to_the_next_ducking(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(NumberCommandRequest(key=key_of(link, "Duck volume reduction"), state=80.0)))
        link.state.ducking.duck("conversation")
        link.state.music_player.lower_volume.assert_called_once()
        assert link.state.music_player.lower_volume.call_args.args[0] == pytest.approx(0.2)

    def test_the_output_device_of_the_assistant_is_chosen(self, tmp_path):
        devices = [{"name": "pulse/speaker", "description": "Speaker"}, {"name": "pulse/headset", "description": "Headset"}]
        link = make_link(tmp_path, output_devices=devices)
        list(link.handle_message(SelectCommandRequest(key=key_of(link, "Output Device Default"), state="pulse/headset")))
        link.state.tts_player.set_audio_device.assert_called_once_with("pulse/headset")
        link.state.alarm_player.set_audio_device.assert_called_once_with("pulse/headset")
        assert link.state.preferences.audio_output_device == "pulse/headset"

    def test_the_output_device_of_the_music_is_chosen(self, tmp_path):
        devices = [{"name": "pulse/speaker", "description": "Speaker"}, {"name": "pulse/headset", "description": "Headset"}]
        link = make_link(tmp_path, output_devices=devices)
        list(link.handle_message(SelectCommandRequest(key=key_of(link, "Output Device Music"), state="pulse/headset")))
        assert link.state.preferences.music_output_device == "pulse/headset"


class TestMediaPlayer:
    def test_music_from_home_assistant_tells_the_peripherals(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(MediaPlayerCommandRequest(key=key_of(link, "Media Player"), has_media_url=True, media_url="http://ha/music.mp3")))
        link.state.music_player.play.assert_called_once()
        assert (LVAEvent.MEDIA_PLAYER_PLAYING, None) in events(link)

    def test_an_announcement_does_not(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(MediaPlayerCommandRequest(key=key_of(link, "Media Player"), has_media_url=True, media_url="http://ha/say.mp3", has_announcement=True, announcement=True)))
        link.state.tts_player.play.assert_called_once()
        assert (LVAEvent.MEDIA_PLAYER_PLAYING, None) not in events(link)

    def test_a_sendspin_url_is_left_to_the_status_of_the_player(self, tmp_path):
        link = make_link(tmp_path)
        list(link.handle_message(MediaPlayerCommandRequest(key=key_of(link, "Media Player"), has_media_url=True, media_url="sendspin://group")))
        assert (LVAEvent.MEDIA_PLAYER_PLAYING, None) not in events(link)


class TestNoVoiceAssistant:
    def test_voice_events_are_ignored(self, tmp_path):
        link = make_link(tmp_path)
        assert list(link.handle_message(VoiceAssistantEventResponse())) == []
        assert link.state.satellite is None


class TestConnections:
    async def test_the_connection_is_tracked_for_state_changes_that_are_broadcast(self, tmp_path):
        link = make_link(tmp_path)
        link._loop = None
        link.connection_made(make_transport())
        assert link.state.connections == [link]
        link.connection_lost(None)
        assert link.state.connections == []
        assert link.state.client_disconnected.is_set()

    async def test_the_last_connection_ends_the_music(self, tmp_path):
        first = make_link(tmp_path)
        second = make_link(state=first.state)
        for link in (first, second):
            link.connection_made(make_transport())
        first.connection_lost(None)
        first.state.music_player.stop.assert_not_called()
        second.connection_lost(None)
        first.state.music_player.stop.assert_called_once()

    async def test_the_list_of_output_devices_is_read_again_on_a_connect(self, tmp_path):
        link = make_link(tmp_path)
        lister = MagicMock(return_value=MagicMock(devices=None))
        link.state.output_device_lister = lister
        link._loop = asyncio.get_running_loop()
        link.connection_made(make_transport())
        await asyncio.wait_for(link._output_device_refresh, 3)
        lister.assert_called_once_with()
        link.connection_lost(None)
