"""
The connection to Home Assistant in Voice Incubator mode.

LVA is still an ESPHome device for Home Assistant, but not a voice assistant: it does not announce voice assistant features, so Home
Assistant creates no Assist satellite and starts no pipeline. The voice side is the business of the Voice Incubator app. What Home
Assistant gets is the device itself:

- the media player (music, announcements of the media player, volume),
- the microphone settings: *Mic Auto Gain*, *Mic Noise Suppression*, *Mic Volume* and the *Mute* switch,
- the audio settings: *Duck volume reduction* and the selects *Output Device Default* and *Output Device Music*,
- what peripherals register with the peripheral API (see ``controls.py``): their LED light, the button press event sensor and the
  button lock switch.

Everything else of the normal mode (wake word, voice pipeline, timer and thinking sound entities) is not offered. Nothing here imports
the satellite or the pipelines of the normal mode.
"""

import asyncio
import logging
from typing import Any, Callable, Iterable, List, Optional, Union

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    AuthenticationRequest,
    DeviceInfoRequest,
    DeviceInfoResponse,
    LightCommandRequest,
    ListEntitiesDoneResponse,
    ListEntitiesRequest,
    MediaPlayerCommandRequest,
    NumberCommandRequest,
    SelectCommandRequest,
    SubscribeHomeAssistantStatesRequest,
    SubscribeStatesRequest,
    SwitchCommandRequest,
)
from aioesphomeapi.core import MESSAGE_TYPE_TO_PROTO
from google.protobuf import message

from ..api_server import APIServer
from ..entity import SENDSPIN_URI_PREFIX, DuckVolumeReductionNumberEntity, MediaPlayerEntity, MicSettingEntity, MuteSwitchEntity
from ..models import ServerState
from ..network import describe_peer
from ..peripheral_api import LVAEvent
from ..player.output_selects import attach_output_device_selects, refresh_output_devices
from .controls import IncubatorControls

_LOGGER = logging.getLogger(__name__)

PROTO_TO_MESSAGE_TYPE = {v: k for k, v in MESSAGE_TYPE_TO_PROTO.items()}

_NOISE_OPTIONS = ["Off", "Low", "Medium", "High", "Max"]
_NOISE_TO_INT = {label: i for i, label in enumerate(_NOISE_OPTIONS)}

# Messages that one of the entities answers
_ENTITY_MESSAGES = (
    ListEntitiesRequest,
    SubscribeHomeAssistantStatesRequest,
    MediaPlayerCommandRequest,
    SwitchCommandRequest,
    NumberCommandRequest,
    SelectCommandRequest,
    LightCommandRequest,
)


class HomeAssistantLink(APIServer):
    """One connection of Home Assistant in Voice Incubator mode. Offers the entities listed in the module docstring and nothing else."""

    def __init__(self, state: ServerState) -> None:
        """
        :param state: Shared server state. The entities live in it, so they outlive a connection and keep their keys.
        """
        super().__init__(state.name, noise_psk=state.noise_psk, mac_address=state.mac_address)
        self.state = state
        self.controls = IncubatorControls(state)
        # Set when LVA closes the connection itself so Home Assistant reads the entity list again, the music keeps playing then
        self._keep_music_on_disconnect = False
        self._peer = "unknown"
        self._output_device_refresh: Optional["asyncio.Task[None]"] = None
        self._attach_entities()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, DeviceInfoRequest):
            yield DeviceInfoResponse(
                uses_password=False,
                name=self.state.name,
                friendly_name=self.state.friendly_name,
                project_name="Open Home Foundation.Linux Voice Assistant",
                project_version=self.state.version,
                esphome_version=self.state.esphome_version,
                mac_address=self.state.mac_address,
                manufacturer="Open Home Foundation",
                model="Linux Voice Assistant",
                voice_assistant_feature_flags=0,
                api_encryption_supported=self.state.noise_psk is not None,
            )
        elif isinstance(msg, SubscribeStatesRequest):
            for entity in self.state.entities:
                yield from entity.handle_message(SubscribeHomeAssistantStatesRequest())
        elif isinstance(msg, _ENTITY_MESSAGES):
            for entity in self.state.entities:
                yield from entity.handle_message(msg)

            if isinstance(msg, MediaPlayerCommandRequest) and msg.has_media_url and not msg.media_url.startswith(SENDSPIN_URI_PREFIX):
                if not (msg.has_announcement and msg.announcement):
                    self._emit(LVAEvent.MEDIA_PLAYER_PLAYING)

            if isinstance(msg, ListEntitiesRequest):
                self.state.entities_read_by_home_assistant = len(self.state.entities)
                _LOGGER.debug("Home Assistant read the entity list (%d entities)", len(self.state.entities))
                yield ListEntitiesDoneResponse()

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self._peer = describe_peer(transport.get_extra_info("peername"))
        if self not in self.state.connections:
            # In this mode the connections are HomeAssistantLinks. They offer what the peripheral API and the audio thread use of a connection
            self.state.connections.append(self)  # type: ignore[arg-type]
        _LOGGER.info("Home Assistant connected from %s (media player, microphone and audio settings only, the voice assistant is the Voice Incubator app)", self._peer)
        if self._loop is not None:
            self._output_device_refresh = self._loop.create_task(refresh_output_devices(self.state))

    def connection_lost(self, exc: Optional[Exception]) -> None:
        super().connection_lost(exc)
        if self._output_device_refresh is not None:
            self._output_device_refresh.cancel()
            self._output_device_refresh = None
        if self in self.state.connections:
            self.state.connections.remove(self)  # type: ignore[arg-type]
        self.state.client_disconnected.set()
        _LOGGER.debug("Home Assistant %s disconnected (%s), %d connection(s) left", self._peer, exc if exc is not None else "closed", len(self.state.connections))

        # Music belongs to the client that started it, so it ends with the last one
        if not self.state.connections:
            self.state.connected = False
            if not self._keep_music_on_disconnect:
                try:
                    self.state.music_player.stop()
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Failed to stop the music player during disconnect")

        for entity in (self.state.mute_switch_entity, self.state.mic_gain_entity, self.state.mic_noise_suppression_entity, self.state.mic_volume_entity):
            if entity is not None:
                entity.sync_with_state()

    def process_packet(self, msg_type: int, packet_data: bytes) -> None:
        super().process_packet(msg_type, packet_data)

        if msg_type == PROTO_TO_MESSAGE_TYPE[AuthenticationRequest]:
            self.state.connected = True
            states: List[message.Message] = []
            for entity in self.state.entities:
                states.extend(entity.handle_message(SubscribeHomeAssistantStatesRequest()))
            self.send_messages(states)
            _LOGGER.debug("Sent the state of %d entities after the connect", len(self.state.entities))

    def _attach_entities(self) -> None:
        """Create the entities the first time, and attach them to this connection every time."""
        state = self.state
        self._media_player()

        mute = self._entity(
            "mute_switch_entity",
            lambda: MuteSwitchEntity(
                server=self,
                key=len(state.entities),
                name="Mute",
                object_id="mute",
                get_muted=lambda: state.muted,
                set_muted=self.controls.set_muted,
                remote_unmute_enabled=state.remote_unmute_enabled,
            ),
        )
        mute.update_get_muted(lambda: state.muted)
        mute.update_set_muted(self.controls.set_muted)
        mute.sync_with_state()

        def set_noise(label: Union[float, str]) -> None:
            state.persist_mic_noise(float(_NOISE_TO_INT.get(str(label), 0)))

        def noise_label() -> str:
            return _NOISE_OPTIONS[max(0, min(4, state.mic_noise_suppression))]

        gain = self._entity(
            "mic_gain_entity",
            lambda: MicSettingEntity(
                server=self,
                key=len(state.entities),
                name="Mic Auto Gain",
                object_id="mic_gain",
                min_value=0.0,
                max_value=31.0,
                get_value=lambda: float(state.mic_auto_gain),
                set_value=lambda val: state.persist_mic_gain(float(val)),
                icon="mdi:microphone-plus",
            ),
        )
        gain.update_get_value(lambda: float(state.mic_auto_gain))
        gain.update_set_value(lambda val: state.persist_mic_gain(float(val)))  # type: ignore[arg-type]
        gain.sync_with_state()

        noise = self._entity(
            "mic_noise_suppression_entity",
            lambda: MicSettingEntity(
                server=self,
                key=len(state.entities),
                name="Mic Noise Suppression",
                object_id="mic_noise",
                options=_NOISE_OPTIONS,
                get_value=noise_label,
                set_value=set_noise,
                icon="mdi:waveform",
            ),
        )
        noise.update_get_value(noise_label)
        noise.update_set_value(set_noise)
        noise.sync_with_state()

        volume = self._entity(
            "mic_volume_entity",
            lambda: MicSettingEntity(
                server=self,
                key=len(state.entities),
                name="Mic Volume",
                object_id="mic_volume",
                min_value=0.0,
                max_value=100.0,
                get_value=lambda: float(state.mic_volume),
                set_value=lambda val: state.persist_mic_volume(float(val)),
                icon="mdi:microphone-settings",
            ),
        )
        volume.update_get_value(lambda: float(state.mic_volume))
        volume.update_set_value(lambda val: state.persist_mic_volume(float(val)))

        attach_output_device_selects(state, self)

        duck = self._entity(
            "duck_volume_reduction_entity",
            lambda: DuckVolumeReductionNumberEntity(
                server=self,
                key=len(state.entities),
                name="Duck volume reduction",
                object_id="duck_volume_reduction",
                get_value=lambda: state.duck_volume_reduction,
                set_value=state.persist_duck_volume_reduction,
            ),
        )
        duck.update_get_value(lambda: state.duck_volume_reduction)
        duck.update_set_value(state.persist_duck_volume_reduction)
        duck.sync_with_state()

        # Appended after the entities above, so their keys do not change when a peripheral registers later
        self.controls.register_pending_lights(self)
        self.controls.register_pending_button(self)
        self.controls.register_pending_button_lock(self)

    def _media_player(self) -> None:
        state = self.state
        player = self._entity(
            "media_player_entity",
            lambda: MediaPlayerEntity(
                server=self,
                key=len(state.entities),
                name="Media Player",
                object_id="linux_voice_assistant_media_player",
                music_player=state.music_player,
                announce_player=state.tts_player,
                alarm_player=state.alarm_player,
                ducking=state.ducking,
                initial_volume=state.volume,
                sendspin_player=state.sendspin_player,
                system_volume=state.system_volume,
            ),
        )
        player.volume = state.volume
        player.previous_volume = state.volume

    def _entity(self, slot: str, create: Callable[[], Any]) -> Any:
        """Get-or-create the entity kept in a slot of the state, append it if it is missing and attach it to this connection."""
        entity = getattr(self.state, slot)
        if entity is None:
            entity = create()
            setattr(self.state, slot, entity)
        if entity not in self.state.entities:
            self.state.entities.append(entity)
        entity.server = self
        return entity

    def _emit(self, event: LVAEvent, data: Optional[dict] = None) -> None:
        api = self.state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)
