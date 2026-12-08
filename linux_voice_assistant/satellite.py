"""Voice satellite protocol."""

import asyncio
import logging
import threading
import time
from collections.abc import Iterable
from functools import partial
from typing import Any, Dict, List, Optional, Set, Union

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    AuthenticationRequest,
    DeviceInfoRequest,
    DeviceInfoResponse,
    GetTimeResponse,
    HomeassistantActionResponse,
    LightCommandRequest,
    ListEntitiesDoneResponse,
    ListEntitiesRequest,
    MediaPlayerCommandRequest,
    NumberCommandRequest,
    SelectCommandRequest,
    SubscribeHomeassistantServicesRequest,
    SubscribeHomeAssistantStatesRequest,
    SubscribeStatesRequest,
    SwitchCommandRequest,
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAnnounceRequest,
    VoiceAssistantAudio,
    VoiceAssistantAudioSettings,
    VoiceAssistantConfigurationRequest,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantEventResponse,
    VoiceAssistantExternalWakeWord,
    VoiceAssistantRequest,
    VoiceAssistantSetConfiguration,
    VoiceAssistantTimerEventResponse,
    VoiceAssistantWakeWord,
)
from aioesphomeapi.core import MESSAGE_TYPE_TO_PROTO
from aioesphomeapi.model import (
    VoiceAssistantEventType,
    VoiceAssistantFeature,
    VoiceAssistantTimerEventType,
)
from google.protobuf import message
from pymicro_wakeword import MicroWakeWord
from pyopen_wakeword import OpenWakeWord

from .api_server import APIServer
from .entity import (
    SENDSPIN_URI_PREFIX,
    ButtonEventSensorEntity,
    ButtonLockEntity,
    LEDLightEntity,
    MediaPlayerEntity,
    MicSettingEntity,
    MuteSwitchEntity,
    StopWordSensitivityNumberEntity,
    ThinkingSoundEntity,
    WakeWord1SensitivityNumberEntity,
    WakeWord2SensitivityNumberEntity,
)
from .home_assistant_time import check_clock_offset, clock_offset, request_time_periodically
from .models import DetectionResult, ServerState
from .network import describe_peer
from .peripheral_api import LVAEvent
from .pipeline_stop import PipelineStop, pipeline_stop
from .timers import GET_TIMERS_TIMEOUT_SECONDS, TimerEvent, TimerSync
from .wake_word.wake_word import find_matching_wake_word_id, wake_word_ids_for_selections, wake_word_selections_for_ids
from .wake_word.wake_word_detection import has_active_wake_word, stored_slot_sensitivities
from .wake_word.wake_word_download import describe_external_wake_word, download_external_wake_word, external_wake_word_id, is_supported, wake_words_to_download
from .wake_word.wake_word_names import name_for_wake_word_id, offered_wake_words
from .wake_word.wake_word_reload import RECONNECT_DELAY_SECONDS, HandshakeAction, WakeWordListReload, handshake_action, reported_active_wake_words

_LOGGER = logging.getLogger(__name__)

# Error code Home Assistant sends to the satellites that lost a wake word to another one
# (homeassistant/components/assist_pipeline, DuplicateWakeUpDetectedError).
_STOP_WORD_OWNER = "speech"
_DUPLICATE_WAKE_UP_CODE = "duplicate_wake_up_detected"

PROTO_TO_MESSAGE_TYPE = {v: k for k, v in MESSAGE_TYPE_TO_PROTO.items()}

_HAS_AUDIO_DATA2 = "data2" in {f.name for f in VoiceAssistantAudio.DESCRIPTOR.fields}


class VoiceSatelliteProtocol(APIServer):

    def __init__(self, state: ServerState) -> None:
        super().__init__(state.name, noise_psk=state.noise_psk, mac_address=state.mac_address)

        self.state = state
        self.state.satellite = self
        self._peer = "unknown"

        # Report capabilities appropriately
        if state.output_only:
            _LOGGER.debug("Output only features")
            self.supported_features = VoiceAssistantFeature.API_AUDIO | VoiceAssistantFeature.ANNOUNCE
        else:
            _LOGGER.debug("Voice assistant features")
            self.supported_features = (
                VoiceAssistantFeature.VOICE_ASSISTANT | VoiceAssistantFeature.API_AUDIO | VoiceAssistantFeature.ANNOUNCE | VoiceAssistantFeature.START_CONVERSATION | VoiceAssistantFeature.TIMERS
            )
            # data2 carries the microphone before any LVA processing (WebRTC gain / noise suppression).
            self.supported_features |= VoiceAssistantFeature.MULTI_CHANNEL_AUDIO  # pylint: disable=no-member

        existing_mute_switches = [entity for entity in self.state.entities if isinstance(entity, MuteSwitchEntity)]
        existing_media_players = [entity for entity in self.state.entities if isinstance(entity, MediaPlayerEntity)]

        if existing_media_players:
            # Keep the first instance and remove any extras.
            self.state.media_player_entity = existing_media_players[0]
            for extra_player in existing_media_players[1:]:
                self.state.entities.remove(extra_player)

        if existing_mute_switches:
            self.state.mute_switch_entity = existing_mute_switches[0]
            for extra_mute in existing_mute_switches[1:]:
                self.state.entities.remove(extra_mute)

        if self.state.media_player_entity is None:
            self.state.media_player_entity = MediaPlayerEntity(
                server=self,
                key=len(state.entities),
                name="Media Player",
                object_id="linux_voice_assistant_media_player",
                music_player=state.music_player,
                announce_player=state.tts_player,
                alarm_player=state.alarm_player,
                initial_volume=state.volume,
                sendspin_player=state.sendspin_player,
            )
            self.state.entities.append(self.state.media_player_entity)
        elif self.state.media_player_entity not in self.state.entities:
            self.state.entities.append(self.state.media_player_entity)

        self.state.media_player_entity.server = self
        self.state.media_player_entity.volume = state.volume
        self.state.media_player_entity.previous_volume = state.volume

        # Add/update mute switch entity (like ESPHome Voice PE)
        mute_switch = self.state.mute_switch_entity
        if mute_switch is None:
            mute_switch = MuteSwitchEntity(
                server=self,
                key=len(state.entities),
                name="Mute",
                object_id="mute",
                get_muted=lambda: self.state.muted,
                set_muted=self._set_muted,
                remote_unmute_enabled=state.remote_unmute_enabled,
            )
            self.state.entities.append(mute_switch)
            self.state.mute_switch_entity = mute_switch
        elif mute_switch not in self.state.entities:
            self.state.entities.append(mute_switch)

        mute_switch.server = self
        mute_switch.update_get_muted(lambda: self.state.muted)
        mute_switch.update_set_muted(self._set_muted)
        mute_switch.sync_with_state()

        existing_thinking_sound_switches = [entity for entity in self.state.entities if isinstance(entity, ThinkingSoundEntity)]
        if existing_thinking_sound_switches:
            self.state.thinking_sound_entity = existing_thinking_sound_switches[0]
            for extra_thinking in existing_thinking_sound_switches[1:]:
                self.state.entities.remove(extra_thinking)

        # Add/update thinking sound entity
        thinking_sound_switch = self.state.thinking_sound_entity
        if thinking_sound_switch is None:
            thinking_sound_switch = ThinkingSoundEntity(
                server=self,
                key=len(state.entities),
                name="Thinking Sound",
                object_id="thinking_sound",
                get_thinking_sound_enabled=lambda: self.state.thinking_sound_enabled,
                set_thinking_sound_enabled=self._set_thinking_sound_enabled,
            )
            self.state.entities.append(thinking_sound_switch)
            self.state.thinking_sound_entity = thinking_sound_switch
        elif thinking_sound_switch not in self.state.entities:
            self.state.entities.append(thinking_sound_switch)

        # Load thinking sound enabled state from preferences
        if hasattr(self.state.preferences, "thinking_sound") and self.state.preferences.thinking_sound in (0, 1):
            self.state.thinking_sound_enabled = bool(self.state.preferences.thinking_sound)
        else:
            self.state.thinking_sound_enabled = False

        thinking_sound_switch.server = self
        thinking_sound_switch.update_get_thinking_sound_enabled(lambda: self.state.thinking_sound_enabled)
        thinking_sound_switch.update_set_thinking_sound_enabled(self._set_thinking_sound_enabled)
        thinking_sound_switch.sync_with_state()

        # Add/update Wake Word 1 sensitivity number entity
        sensitivity_1_entity = self.state.sensitivity_1_number_entity
        if sensitivity_1_entity is None:
            sensitivity_1_entity = WakeWord1SensitivityNumberEntity(
                server=self,
                key=len(state.entities),
                name="Wake Word 1 Sensitivity",
                object_id="wake_word_1_sensitivity",
                get_sensitivity=lambda: self.state.wake_word_1_threshold,
                set_sensitivity=self._set_sensitivity_1,
                initial_value=self.state.wake_word_1_threshold,
            )
            self.state.entities.append(sensitivity_1_entity)
            self.state.sensitivity_1_number_entity = sensitivity_1_entity
        elif sensitivity_1_entity not in self.state.entities:
            self.state.entities.append(sensitivity_1_entity)

        sensitivity_1_entity.server = self
        sensitivity_1_entity.update_get_sensitivity(lambda: self.state.wake_word_1_threshold)
        sensitivity_1_entity.update_set_sensitivity(self._set_sensitivity_1)

        sensitivity_1_entity.sync_with_state()
        _LOGGER.debug("INIT: Wake Word 1 entity initialized with value %.3f", sensitivity_1_entity.value)

        # Add/update Wake Word 2 sensitivity number entity
        sensitivity_2_entity = self.state.sensitivity_2_number_entity
        if sensitivity_2_entity is None:
            sensitivity_2_entity = WakeWord2SensitivityNumberEntity(
                server=self,
                key=len(state.entities),
                name="Wake Word 2 Sensitivity",
                object_id="wake_word_2_sensitivity",
                get_sensitivity=lambda: self.state.wake_word_2_threshold,
                set_sensitivity=self._set_sensitivity_2,
                initial_value=self.state.wake_word_2_threshold,
            )
            self.state.entities.append(sensitivity_2_entity)
            self.state.sensitivity_2_number_entity = sensitivity_2_entity
        elif sensitivity_2_entity not in self.state.entities:
            self.state.entities.append(sensitivity_2_entity)

        sensitivity_2_entity.server = self
        sensitivity_2_entity.update_get_sensitivity(lambda: self.state.wake_word_2_threshold)
        sensitivity_2_entity.update_set_sensitivity(self._set_sensitivity_2)

        sensitivity_2_entity.sync_with_state()

        # Add/update Stop Word sensitivity number entity
        stop_sensitivity_entity = self.state.stop_sensitivity_number_entity
        if stop_sensitivity_entity is None:
            stop_sensitivity_entity = StopWordSensitivityNumberEntity(
                server=self,
                key=len(state.entities),
                name="Stop Word Sensitivity",
                object_id="stop_word_sensitivity",
                get_sensitivity=lambda: self.state.stop_word_threshold,
                set_sensitivity=self._set_stop_sensitivity,
                initial_value=self.state.stop_word_threshold,
            )
            self.state.entities.append(stop_sensitivity_entity)
            self.state.stop_sensitivity_number_entity = stop_sensitivity_entity
        elif stop_sensitivity_entity not in self.state.entities:
            self.state.entities.append(stop_sensitivity_entity)

        stop_sensitivity_entity.server = self
        stop_sensitivity_entity.update_get_sensitivity(lambda: self.state.stop_word_threshold)
        stop_sensitivity_entity.update_set_sensitivity(self._set_stop_sensitivity)

        stop_sensitivity_entity.sync_with_state()

        # Mic Gain
        if self.state.mic_gain_entity is None:
            self.state.mic_gain_entity = MicSettingEntity(
                server=self,
                key=len(self.state.entities),
                name="Mic Auto Gain",
                object_id="mic_gain",
                min_value=0.0,
                max_value=31.0,
                get_value=lambda: float(self.state.mic_auto_gain),
                set_value=lambda val: self.state.persist_mic_gain(float(val)),
                icon="mdi:microphone-plus",
            )
            self.state.entities.append(self.state.mic_gain_entity)
        elif self.state.mic_gain_entity not in self.state.entities:
            self.state.entities.append(self.state.mic_gain_entity)

        self.state.mic_gain_entity.server = self
        self.state.mic_gain_entity.update_get_value(lambda: float(self.state.mic_auto_gain))
        self.state.mic_gain_entity.update_set_value(lambda val: self.state.persist_mic_gain(float(val)))  # type: ignore[arg-type]
        self.state.mic_gain_entity.sync_with_state()

        # Mic Noise Suppression
        _NOISE_OPTIONS = ["Off", "Low", "Medium", "High", "Max"]
        _NOISE_TO_INT = {label: i for i, label in enumerate(_NOISE_OPTIONS)}

        def _get_noise_label() -> str:
            return _NOISE_OPTIONS[max(0, min(4, self.state.mic_noise_suppression))]

        def _set_noise_label(label: Union[float, str]) -> None:
            self.state.persist_mic_noise(float(_NOISE_TO_INT.get(str(label), 0)))

        if self.state.mic_noise_suppression_entity is None:
            self.state.mic_noise_suppression_entity = MicSettingEntity(
                server=self,
                key=len(self.state.entities),
                name="Mic Noise Suppression",
                object_id="mic_noise",
                options=_NOISE_OPTIONS,
                get_value=_get_noise_label,
                set_value=_set_noise_label,
                icon="mdi:waveform",
            )
            self.state.entities.append(self.state.mic_noise_suppression_entity)
        elif self.state.mic_noise_suppression_entity not in self.state.entities:
            self.state.entities.append(self.state.mic_noise_suppression_entity)

        self.state.mic_noise_suppression_entity.server = self
        self.state.mic_noise_suppression_entity.update_get_value(_get_noise_label)
        self.state.mic_noise_suppression_entity.update_set_value(_set_noise_label)
        self.state.mic_noise_suppression_entity.sync_with_state()

        # Mic Volume
        if self.state.mic_volume_entity is None:
            self.state.mic_volume_entity = MicSettingEntity(
                server=self,
                key=len(self.state.entities),
                name="Mic Volume",
                object_id="mic_volume",
                min_value=0.0,
                max_value=100.0,
                get_value=lambda: float(self.state.mic_volume),
                set_value=lambda val: self.state.persist_mic_volume(float(val)),
                icon="mdi:microphone-settings",
            )
            self.state.entities.append(self.state.mic_volume_entity)
        elif self.state.mic_volume_entity not in self.state.entities:
            self.state.entities.append(self.state.mic_volume_entity)

        self.state.mic_volume_entity.server = self
        self.state.mic_volume_entity.update_get_value(lambda: float(self.state.mic_volume))
        self.state.mic_volume_entity.update_set_value(lambda val: self.state.persist_mic_volume(float(val)))

        # NOTE: ButtonEventSensorEntity is NOT created here unconditionally.
        # It is only materialised when a peripheral sends the register_button
        # command (see register_pending_button below), mirroring the same
        # opt-in pattern used by register_light for LEDLightEntity.

        # Materialise the Light entities peripherals registered before
        # this satellite was constructed (or reattach existing ones).
        self.register_pending_lights()
        # Materialise ButtonEventSensorEntity if a peripheral already registered
        # button support before this satellite was constructed (e.g. on an HA
        # reconnect while the peripheral container stayed connected to LVA).
        self.register_pending_button()
        # Materialise ButtonLockEntity if a peripheral already registered
        # the button-lock switch before this satellite was constructed.
        self.register_pending_button_lock()

        # ---- Instance variables ----

        self._is_streaming_audio = False
        self._tts_url: Optional[str] = None
        self._tts_played = False
        # HA gave this run to another satellite that heard the same wake word.
        self._run_taken_by_other = False
        # HA ended the run after speech recognition, so something else (e.g. an automation) handles the transcript.
        self._intent_started = False
        self._stt_text_received = False
        self._continue_conversation = False
        self._announce_ducking = False
        # Phrase that started the conversation. HA selects the pipeline from it, so a
        # follow-up request without it would run the first pipeline instead of the one
        # the user woke up. Empty after a button press or an HA announcement.
        self._wake_word_phrase = ""
        self._processing = False
        self._pipeline_active = False
        # LVA asked Home Assistant to start a run that has not ended yet; a stop then aborts it in Home Assistant.
        self._run_requested = False
        # The run was aborted by a stop, so its remaining events are ignored until the next run starts.
        self._run_aborted = False
        # LVA waits before listening for the answer to a follow-up question.
        self._follow_up_pending = False
        # A sound plays and listening starts in its done callback (wake or follow-up sound).
        self._listening_pending = False
        self._external_wake_words: Dict[str, VoiceAssistantExternalWakeWord] = {}
        # Set when LVA closes the connection itself to make Home Assistant read the wake word list again; music keeps playing then.
        self._keep_music_on_disconnect = False
        self._disconnect_event = asyncio.Event()
        self._time_requests: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # Peripheral API helper
    # ------------------------------------------------------------------

    def emit_media_playing(self) -> None:
        """Tell the peripherals that a Sendspin player started playing. Skipped while a conversation runs, so it does not replace its state."""
        if self._pipeline_active:
            _LOGGER.debug("Not sending media_player_playing for Sendspin, a conversation is running")
            return
        self._emit(LVAEvent.MEDIA_PLAYER_PLAYING)

    def _emit(
        self,
        event: LVAEvent,
        data: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Emit a peripheral LED/button event.

        Thread-safe: delegates to ``emit_event_sync`` which uses
        ``run_coroutine_threadsafe`` when called from outside the event loop.
        """
        api = self.state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)

    @property
    def timer_ringing(self) -> bool:
        """True while a timer rings."""
        return self.state.timer_alarm.ringing

    @property
    def announcing(self) -> bool:
        """True while a voice announcement of Home Assistant plays."""
        return self._announce_ducking

    def reconnect_home_assistant(self, *, delay_seconds: float) -> None:
        """
        Closes every client connection so Home Assistant reconnects and reads the device again (entity list, wake word list).
        :param delay_seconds: Wait before closing the connections, 0 closes them at once.

        Home Assistant reconnects at once, as after any unexpected disconnect. Music keeps playing; everything else is handled as on any disconnect.
        """
        if delay_seconds <= 0:
            _LOGGER.debug("Closing %d connection(s) so Home Assistant reads the device again", len(self.state.connections))
            self._close_connections_for_reconnect()
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _LOGGER.warning("Home Assistant cannot be reconnected outside the event loop")
            return

        _LOGGER.debug("Closing %d connection(s) in %.1f s so Home Assistant reads the device again", len(self.state.connections), delay_seconds)
        loop.call_later(delay_seconds, self._close_connections_for_reconnect)

    def register_pending_lights(self) -> None:
        """Materialise LightEntities for peripheral registered lights.

        Called from __init__ so entities exist by the time HA enumerates,
        and again from the peripheral_api dispatcher when a light arrives
        after the satellite is already running. HA only sees a late
        registration after its next reconnect, but LVA stays consistent.
        """
        for spec in self.state.pending_lights:
            if spec.object_id in self.state.led_light_entities:
                # Already materialised. Reattach the server in case the
                # satellite has been reconstructed (HA reconnect).
                self.state.led_light_entities[spec.object_id].server = self
                if self.state.led_light_entities[spec.object_id] not in self.state.entities:
                    self.state.entities.append(self.state.led_light_entities[spec.object_id])
                continue

            object_id = spec.object_id
            entity = LEDLightEntity(
                server=self,
                key=len(self.state.entities),
                name=spec.name,
                object_id=object_id,
                icon=spec.icon,
                effects=spec.effects,
                supports_rgb=spec.supports_rgb,
                supports_brightness=spec.supports_brightness,
                on_changed=partial(self._on_led_light_changed, object_id),
            )
            self.state.entities.append(entity)
            self.state.led_light_entities[object_id] = entity

    def register_pending_button(self) -> None:
        """Materialise ButtonEventSensorEntity once a peripheral has registered button support.

        Called from __init__ (handles HA reconnects where the peripheral container
        stayed connected to LVA and pending_button is already True) and from
        PeripheralAPIServer._register_button() when the command arrives at runtime.

        Safe to call multiple times: idempotent — if the entity already exists
        it is only reattached to the current satellite server instance.
        """
        if not self.state.pending_button:
            return

        if self.state.button_event_sensor_entity is not None:
            # Already materialised — reattach the server in case the satellite
            # has been reconstructed for an HA reconnect.
            self.state.button_event_sensor_entity.server = self
            if self.state.button_event_sensor_entity not in self.state.entities:
                self.state.entities.append(self.state.button_event_sensor_entity)
            return

        entity = ButtonEventSensorEntity(
            server=self,
            key=len(self.state.entities),
            name="Button Press",
            object_id="button_press_event",
        )
        self.state.entities.append(entity)
        self.state.button_event_sensor_entity = entity
        _LOGGER.info("Button event sensor entity materialised")

    def register_pending_button_lock(self) -> None:
        """Materialise the button-lock switch once a peripheral has registered it.

        Called from __init__ (handles HA reconnects where the peripheral
        container stayed connected to LVA and pending_button_lock is already
        True) and from PeripheralAPIServer._register_button_lock() when the
        command arrives at runtime.

        Safe to call multiple times: idempotent — if the entity already
        exists it is only reattached to the current satellite server
        instance, preserving its current lock state.
        """
        if not self.state.pending_button_lock:
            return

        if self.state.button_lock_entity is not None:
            self.state.button_lock_entity.server = self
            if self.state.button_lock_entity not in self.state.entities:
                self.state.entities.append(self.state.button_lock_entity)
            return

        entity = ButtonLockEntity(
            server=self,
            key=len(self.state.entities),
            name="Disable button controls",
            object_id="disable_button_controls",
            get_locked=lambda: self.state.button_controls_locked,
            set_locked=self._set_button_controls_locked,
        )
        self.state.entities.append(entity)
        self.state.button_lock_entity = entity
        entity.sync_with_state()
        _LOGGER.info("Button lock switch entity materialised")

    def _on_led_light_changed(self, object_id: str) -> None:
        """Forward an HA Light entity change to peripherals as light_command.

        The event carries object_id so a peripheral that registered more
        than one light can route it to the correct hardware.
        """
        entity = self.state.led_light_entities.get(object_id)
        if entity is None:
            return
        self._emit(LVAEvent.LIGHT_COMMAND, entity.state_dict())

    def _on_button_lock_changed(self, is_locked: bool) -> None:
        """Forward a button-lock switch change to peripherals as button_lock_changed."""
        self._emit(LVAEvent.BUTTON_LOCK_CHANGED, {"locked": is_locked})

    # ------------------------------------------------------------------
    # Mute / thinking sound
    # ------------------------------------------------------------------

    def _set_thinking_sound_enabled(self, new_state: bool) -> None:
        self.state.thinking_sound_enabled = bool(new_state)
        self.state.preferences.thinking_sound = 1 if self.state.thinking_sound_enabled else 0

        if self.state.thinking_sound_enabled:
            _LOGGER.debug("Thinking sound enabled")
        else:
            _LOGGER.debug("Thinking sound disabled")
            pass
        self.state.preferences.save(self.state.preferences_path)

    def _set_button_controls_locked(self, new_state: bool) -> None:
        self.state.button_controls_locked = bool(new_state)
        self.state.preferences.button_controls_locked = 1 if self.state.button_controls_locked else 0
        self.state.preferences.save(self.state.preferences_path)

        if self.state.button_controls_locked:
            _LOGGER.debug("On-board button controls locked")
        else:
            _LOGGER.debug("On-board button controls unlocked")

        if self.state.button_lock_entity is not None:
            self.state.button_lock_entity.sync_with_state()

        self._emit(LVAEvent.BUTTON_LOCK_CHANGED, {"locked": self.state.button_controls_locked})

    def _set_sensitivity_1(self, new_value: float) -> None:
        self.state.wake_word_1_threshold = float(new_value)
        self.state.preferences.wake_word_1_sensitivity = float(new_value)
        self.state.preferences.save(self.state.preferences_path)
        _LOGGER.debug("Wake Word 1 Sensitivity value set to: %s", new_value)
        # Sync entity state
        if self.state.sensitivity_1_number_entity is not None:
            self.state.sensitivity_1_number_entity.sync_with_state()

    def _set_sensitivity_2(self, new_value: float) -> None:
        self.state.wake_word_2_threshold = float(new_value)
        self.state.preferences.wake_word_2_sensitivity = float(new_value)
        self.state.preferences.save(self.state.preferences_path)
        _LOGGER.debug("Wake Word 2 Sensitivity value set to: %s", new_value)
        # Sync entity state
        if self.state.sensitivity_2_number_entity is not None:
            self.state.sensitivity_2_number_entity.sync_with_state()

    def _set_stop_sensitivity(self, new_value: float) -> None:
        self.state.stop_word_threshold = float(new_value)
        self.state.preferences.stop_word_sensitivity = float(new_value)
        self.state.preferences.save(self.state.preferences_path)
        _LOGGER.debug("Stop Word Sensitivity value set to: %s", new_value)
        # Sync entity state
        if self.state.stop_sensitivity_number_entity is not None:
            self.state.stop_sensitivity_number_entity.sync_with_state()

    def _set_muted(self, new_state: bool) -> None:
        self.state.muted = bool(new_state)
        self.state.preferences.muted = 1 if self.state.muted else 0
        self.state.preferences.save(self.state.preferences_path)
        self._emit(LVAEvent.MUTED, {"muted": self.state.muted})

        if self.state.muted:
            # voice_assistant.stop behavior
            _LOGGER.debug("Muting voice assistant (voice_assistant.stop)")
            self._is_streaming_audio = False
            self.state.tts_player.stop()
            # Stop any ongoing voice processing
            self.state.stop_word.is_active = False  # type: ignore[attr-defined]
            self.state.tts_player.play(self.state.mute_sound)
        else:
            # voice_assistant.start_continuous behavior
            _LOGGER.debug("Unmuting voice assistant (voice_assistant.start_continuous)")
            self.state.tts_player.play(self.state.unmute_sound)
            self._emit(LVAEvent.IDLE)

    # ------------------------------------------------------------------
    # Voice pipeline event handler
    # ------------------------------------------------------------------

    def handle_voice_event(self, event_type: VoiceAssistantEventType, data: Dict[str, str]) -> None:
        _LOGGER.info("Voice event: type=%s, data=%s", event_type.name, data)

        if self._run_aborted and event_type != VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START:
            _LOGGER.debug("Ignoring voice event %s of the run that was stopped", event_type.name)
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END:
                self._run_aborted = False
            return

        if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START:
            self._run_aborted = False
            self._tts_url = data.get("url")
            self._tts_played = False
            self._run_taken_by_other = False
            self._intent_started = False
            self._stt_text_received = False
            self._continue_conversation = False
            self._pipeline_active = True

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START:
            self._emit(LVAEvent.SPEECH_DETECTED)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START:
            self._intent_started = True
            self._emit(LVAEvent.THINKING)
            # Play optional audible thinking sound
            if self.state.thinking_sound_enabled:
                processing = getattr(self.state, "processing_sound", None)
                if processing:
                    _LOGGER.debug("Playing processing sound: %s", processing)
                    self.state.stop_word.is_active = True  # type: ignore[attr-defined]
                    self._processing = True
                    self.duck()
                    self.state.tts_player.play(self.state.processing_sound)

        elif event_type in (
            VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_END,
            VoiceAssistantEventType.VOICE_ASSISTANT_STT_END,
        ):
            self._is_streaming_audio = False
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_STT_END:
                stt_text = data.get("text", "").strip()
                if stt_text:
                    self._stt_text_received = True
                    self._emit(LVAEvent.STT_TEXT, {"text": stt_text})
                    _LOGGER.debug("STT transcript: %s", stt_text)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_PROGRESS:
            if data.get("tts_start_streaming") == "1":
                # Start streaming early
                self.play_tts()

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END:
            if data.get("continue_conversation") == "1":
                self._continue_conversation = True

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_TTS_START:
            tts_text = data.get("text", "").strip()
            if tts_text:
                self._emit(LVAEvent.TTS_TEXT, {"text": tts_text})
                _LOGGER.debug("TTS response text: %s", tts_text)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END:
            self._tts_url = data.get("url")
            self.play_tts()

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END:
            self._is_streaming_audio = False
            self._run_requested = False
            if not self._tts_played:
                self._pipeline_active = False
                # The pipeline ended sound is for the user's own run, not one another satellite answers
                # and not one that stopped after speech recognition (the transcript is handled elsewhere).
                stt_only_run = self._stt_text_received and not self._intent_started
                self._tts_finished(pipeline_ended=not (self._run_taken_by_other or stt_only_run))
            # When TTS is playing, keep _pipeline_active = True to block
            # false wake word detections from speaker audio feedback.
            # _tts_finished() callback will clear it when playback ends.

            self._tts_played = False
            self._run_taken_by_other = False
            self._intent_started = False
            self._stt_text_received = False

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_ERROR:
            self._emit(LVAEvent.PIPELINE_ERROR)
            if data.get("code") == _DUPLICATE_WAKE_UP_CODE:
                self._run_taken_by_other = True

    # ------------------------------------------------------------------
    # Timer event handler
    # ------------------------------------------------------------------

    def handle_timer_event(
        self,
        event_type: VoiceAssistantTimerEventType,
        msg: VoiceAssistantTimerEventResponse,
    ) -> None:
        _LOGGER.debug("Timer event: type=%s", event_type.name)
        self.state.timer_alarm.handle_event(TimerEvent(event_type, msg.timer_id, msg.name, msg.total_seconds, msg.seconds_left, msg.is_active))

    # ------------------------------------------------------------------
    # Message routing
    # ------------------------------------------------------------------

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:  # noqa: C901  (acceptable complexity for a message router)
        if isinstance(msg, VoiceAssistantEventResponse):
            # Pipeline event
            data: Dict[str, str] = {}
            for arg in msg.data:
                data[arg.name] = arg.value

            self.handle_voice_event(VoiceAssistantEventType(msg.event_type), data)

        elif isinstance(msg, VoiceAssistantAnnounceRequest):
            _LOGGER.debug("Announcing: %s", msg.text)

            assert self.state.media_player_entity is not None

            urls = []
            if msg.preannounce_media_id:
                urls.append(msg.preannounce_media_id)
            urls.append(msg.media_id)

            self.state.stop_word_requests.request(_STOP_WORD_OWNER, self.stop_listening)
            self._continue_conversation = msg.start_conversation
            self._wake_word_phrase = ""

            self._announce_ducking = True
            self.duck(owner="announce")
            self._emit(LVAEvent.TTS_SPEAKING)
            self.state.tts_player.play(urls, done_callback=self._tts_finished)

        elif isinstance(msg, VoiceAssistantTimerEventResponse):
            self.handle_timer_event(VoiceAssistantTimerEventType(msg.event_type), msg)

        elif isinstance(msg, SubscribeHomeassistantServicesRequest):
            # Home Assistant accepts actions from now on, so the timer list it kept while LVA was away can be read
            self._request_timer_list()

        elif isinstance(msg, HomeassistantActionResponse):
            timers = self.state.timer_sync.handle_response(msg.call_id, msg.success, msg.error_message, msg.response_data, self.state.timer_alarm.now())
            if timers is not None:
                self.state.timer_alarm.merge(timers)

        elif isinstance(msg, GetTimeResponse):
            self.state.home_assistant_time_offset = clock_offset(msg.epoch_seconds, time.time())
            check_clock_offset(self.state.home_assistant_time_offset)

        elif isinstance(msg, DeviceInfoRequest):
            _LOGGER.debug("Device info request")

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
                voice_assistant_feature_flags=self.supported_features,
                api_encryption_supported=self.state.noise_psk is not None,
            )
        elif isinstance(msg, SubscribeStatesRequest):
            # Standard ESPHome state subscription. Replay current entity state to
            # the subscribing client. (Entities answer SubscribeHomeAssistantStatesRequest;
            # initial state was previously only sent as a side effect of auth.)
            for entity in self.state.entities:
                yield from entity.handle_message(SubscribeHomeAssistantStatesRequest())
        elif isinstance(
            msg,
            (ListEntitiesRequest, SubscribeHomeAssistantStatesRequest, MediaPlayerCommandRequest, SwitchCommandRequest, NumberCommandRequest, SelectCommandRequest, LightCommandRequest),
        ):
            for entity in self.state.entities:
                yield from entity.handle_message(msg)

            # Emit peripheral event when background music starts playing.
            # Announcements (TTS) are explicitly excluded — those are covered
            # by TTS_SPEAKING. A sendspin:// URL is reported by the Sendspin status poll once the player plays.
            if isinstance(msg, MediaPlayerCommandRequest) and msg.has_media_url and not msg.media_url.startswith(SENDSPIN_URI_PREFIX):
                is_announcement = msg.has_announcement and msg.announcement
                if not is_announcement:
                    self._emit(LVAEvent.MEDIA_PLAYER_PLAYING)

            if isinstance(msg, ListEntitiesRequest):
                self.state.entities_read_by_home_assistant = len(self.state.entities)
                _LOGGER.debug("Home Assistant read the entity list (%d entities)", len(self.state.entities))
                yield ListEntitiesDoneResponse()

        elif isinstance(msg, VoiceAssistantConfigurationRequest):
            _LOGGER.debug("✅ Received VoiceAssistantConfigurationRequest from Home Assistant")
            _LOGGER.debug("   -> Request contains %d external wake words", len(msg.external_wake_words))

            self._external_wake_words = {}
            for eww in msg.external_wake_words:
                _LOGGER.debug("   -> External wake word from Home Assistant: %s", describe_external_wake_word(eww))
                if not is_supported(eww):
                    _LOGGER.debug("      → Not offered: model type '%s' is not supported, only microWakeWord", eww.model_type)
                    continue

                self._external_wake_words[external_wake_word_id(eww)] = eww

            if msg.external_wake_words:
                _LOGGER.info("Home Assistant offers %d wake words for download, %d of them usable", len(msg.external_wake_words), len(self._external_wake_words))

            offered = offered_wake_words(self.state.available_wake_words, self._external_wake_words)
            _LOGGER.debug("   -> Offering %d wake words to Home Assistant", len(offered))
            for ww in offered:
                _LOGGER.debug("      - %s: '%s' (langs: %s)", ww.id, ww.name, list(ww.trained_languages))

            action = handshake_action(self.state.wake_word_list_reload)
            slot_ids = wake_word_ids_for_selections(self.state.preferences.active_wake_words, self.state.available_wake_words)
            active_ww_ids = reported_active_wake_words(slot_ids, set(self.state.wake_words) & self.state.active_wake_words, action.report_first_only)
            _LOGGER.debug("   -> Active wake word IDs: %s", active_ww_ids)

            yield VoiceAssistantConfigurationResponse(
                available_wake_words=[VoiceAssistantWakeWord(id=ww.id, wake_word=ww.name, trained_languages=list(ww.trained_languages)) for ww in offered],
                active_wake_words=active_ww_ids,
                max_active_wake_words=2,
            )

            self._apply_handshake_action(action)
            _LOGGER.info("✅ Connected to Home Assistant - Configuration handshake completed")
            _LOGGER.debug("✅ VoiceAssistantConfigurationResponse sent successfully")
        elif isinstance(msg, VoiceAssistantSetConfiguration):
            self._set_active_wake_words(list(msg.active_wake_words))

    # ------------------------------------------------------------------
    # Audio streaming
    # ------------------------------------------------------------------

    # handle_audio — both channels in ONE message
    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:
        if not self._is_streaming_audio or self.state.muted:
            return
        use_data2 = _HAS_AUDIO_DATA2 and audio_chunk_2 is not None
        _LOGGER.debug("Sending audio with %d channel(s)", 2 if use_data2 else 1)
        if use_data2:
            self.send_messages([VoiceAssistantAudio(data=audio_chunk, data2=audio_chunk_2)])
        else:
            self.send_messages([VoiceAssistantAudio(data=audio_chunk)])

    # ------------------------------------------------------------------
    # Wake word / stop
    # ------------------------------------------------------------------

    @property
    def pipeline_active(self) -> bool:
        """Whether a voice pipeline is running, in which case wake words are ignored."""
        return self._pipeline_active

    def wakeup(self, wake_word: Union[MicroWakeWord, OpenWakeWord], detection: Optional[DetectionResult] = None) -> None:
        """
        Start the voice pipeline after a wake word detection.
        :param wake_word: The detected wake word model.
        :param detection: Slot and score of the detection, forwarded to peripherals.
        """

        if self.state.muted:
            # Don't respond to wake words when muted (voice_assistant.stop behavior)
            return

        if self._pipeline_active:
            _LOGGER.debug("Ignoring wake word - pipeline already active")
            return

        # Home Assistant compares the phrase with the name in its wake word selection to choose the pipeline
        wake_word_phrase = name_for_wake_word_id(detection.wake_word_id, self.state.available_wake_words) if detection is not None else wake_word.wake_word  # type: ignore[union-attr]
        _LOGGER.debug("Detected wake word: %s", wake_word_phrase)

        self._pipeline_active = True
        self._emit(LVAEvent.WAKE_WORD_DETECTED, self._detection_event_data(detection))
        self._begin_conversation(wake_word_phrase)

    @staticmethod
    def _detection_event_data(detection: Optional[DetectionResult]) -> Optional[Dict[str, Any]]:
        """
        Build the ``wake_word_detected`` event payload.
        :param detection: Detection result, or None when unknown.
        """
        if detection is None:
            return None
        return {"wake_word_id": detection.wake_word_id, "slot": detection.slot, "score": detection.score}

    def _start_audio_streaming(self, wake_word_phrase: str) -> None:
        """Start streaming audio during wake sound detection."""
        _LOGGER.debug("Sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s'", wake_word_phrase)
        self._request_run(wake_word_phrase)
        self._emit(LVAEvent.LISTENING)

    def _on_wakeup_sound_finished(self, wake_word_phrase: str) -> None:
        """Callback invoked when the wakeup chime finishes or is stopped; begin STT streaming unless the pipeline was stopped meanwhile."""
        if self._skip_listening_after_sound("wakeup sound"):
            return
        _LOGGER.debug("Wakeup sound finished, sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s'", wake_word_phrase)
        self._request_run(wake_word_phrase)
        self._emit(LVAEvent.LISTENING)

    def start_listening(self) -> None:
        """
        Start the voice pipeline from a button press, like :meth:`wakeup` but without a wake word phrase.

        Plays the wake sound and starts listening like a wake word does, also with ``--listen-during-wake-sound``.
        Also stops a ringing timer. Ignored while muted, without an active wake word or while a pipeline runs.
        """
        if self.state.muted:
            return

        if not has_active_wake_word(self.state):
            _LOGGER.debug("Ignoring start_listening - no wake word is active")
            return

        if self._pipeline_active:
            _LOGGER.debug("Ignoring start_listening - pipeline already active")
            return

        _LOGGER.debug("Button start_listening triggered")
        self._pipeline_active = True
        self._begin_conversation("")

    def stop_listening(self) -> None:
        """
        End the active pipeline in any phase. Ringing timers are not touched.

        While a reply or announcement plays it is cut off and the conversation finishes as if it had ended (a follow-up question
        is still asked). While LVA listens or waits for Home Assistant, the run is aborted in Home Assistant. In the pause before a
        follow-up question and while a sound plays before listening, the assistant does not listen. These stops end with the
        pipeline ended sound.
        """
        stop = pipeline_stop(
            run_requested=self._run_requested and self._pipeline_active,
            reply_started=self._tts_played,
            follow_up_pending=self._follow_up_pending,
            listening_pending=self._listening_pending and self._pipeline_active,
        )
        self._pipeline_active = False
        self._follow_up_pending = False
        # The done callback of the sound must not finish the conversation, the stop does that below
        self._listening_pending = False
        self.state.stop_word_requests.release(_STOP_WORD_OWNER)
        if stop == PipelineStop.ABORT_RUN:
            self._abort_run()
        # tts_player.stop() invokes the done_callback (_tts_finished or the callback of a sound),
        # so we don't call _tts_finished() again explicitly.
        self.state.tts_player.stop()
        if stop != PipelineStop.STOP_PLAYBACK:
            # Played only after tts_player.stop() has returned, because stop() drops a done callback set while it runs
            self._finish_stopped_pipeline()
        _LOGGER.debug("Pipeline stopped manually (%s)", stop.value)

    # ------------------------------------------------------------------
    # TTS
    # ------------------------------------------------------------------

    def play_tts(self) -> None:
        if (not self._tts_url) or self._tts_played:
            return

        self._tts_played = True
        _LOGGER.debug("Playing TTS response: %s", self._tts_url)

        self.state.stop_word_requests.request(_STOP_WORD_OWNER, self.stop_listening)
        self._emit(LVAEvent.TTS_SPEAKING)
        self.state.tts_player.play(self._tts_url, done_callback=self._tts_finished)

    def _tts_finished(self, pipeline_ended: bool = False) -> None:
        """
        Clean up after playback ended or the pipeline finished, then continue the conversation or go idle.
        :param pipeline_ended: True if the pipeline ended without a spoken reply, which plays the pipeline ended sound.
        """
        self._pipeline_active = False
        self.state.stop_word_requests.release(_STOP_WORD_OWNER)
        self.send_messages([VoiceAssistantAnnounceFinished()])
        self._emit(LVAEvent.TTS_FINISHED)

        if self._announce_ducking:
            self._announce_ducking = False
            if self._continue_conversation:
                # The conversation takes over the ducking of an announcement without a gap
                self.duck(owner="conversation")
            self.unduck(owner="announce")

        if self._continue_conversation:
            self._continue_conversation = False
            # Keep pipeline active during the settle delay so the mic stays closed
            # and does not capture the tail end of the TTS audio from the speaker.
            self._pipeline_active = True
            self._follow_up_pending = True
            self._emit(LVAEvent.LISTENING)
            _LOGGER.debug("Continuing conversation after %.2fs settle delay", self.state.continue_conversation_delay)

            def _start_continued_conversation() -> None:
                if not self._follow_up_pending:
                    _LOGGER.debug("Skipping continued conversation: the pipeline was stopped during the settle delay")
                    return
                self._follow_up_pending = False
                if self.state.muted:
                    _LOGGER.debug("Skipping continued conversation: muted")
                    self._pipeline_active = False
                    self.unduck()
                    return

                if not (self.state.continue_conversation_sound_enabled and self.state.continue_conversation_sound):
                    self._send_continued_conversation_request()
                elif self.state.listen_during_wake_sound:
                    _LOGGER.debug("Playing continued conversation sound while listening (listen_during_wake_sound enabled)")
                    self.state.tts_player.play(self.state.continue_conversation_sound)
                    self._send_continued_conversation_request()
                else:
                    # The sound plays first, so the microphone does not stream it back to Home Assistant
                    _LOGGER.debug("Playing continued conversation sound before listening")
                    self._listening_pending = True
                    self.state.tts_player.play(self.state.continue_conversation_sound, done_callback=self._on_continued_conversation_sound_finished)

            threading.Timer(self.state.continue_conversation_delay, _start_continued_conversation).start()
        elif pipeline_ended and self.state.pipeline_ended_sound:
            _LOGGER.debug("Playing pipeline ended sound")
            # Keep the pipeline active so the sound can't trigger the wake word.
            self._pipeline_active = True
            self.state.tts_player.play(self.state.pipeline_ended_sound, done_callback=self._pipeline_ended_sound_finished)
        else:
            self._continue_conversation = False
            self.unduck()
            self._emit(LVAEvent.IDLE)

        _LOGGER.debug("TTS response finished")

    def _on_continued_conversation_sound_finished(self) -> None:
        """Callback invoked when the continued conversation sound finishes or is stopped; begin STT streaming unless the conversation was ended meanwhile."""
        # tts_player.stop() also invokes this callback, after stop() or a disconnect has ended the conversation
        if self._skip_listening_after_sound("continued conversation sound"):
            return
        if self.state.muted:
            _LOGGER.debug("Skipping continued conversation after the continued conversation sound: muted")
            self._pipeline_active = False
            self.unduck()
            self._emit(LVAEvent.IDLE)
            return
        self._send_continued_conversation_request()

    def _send_continued_conversation_request(self) -> None:
        """Ask Home Assistant to listen for the answer to a follow-up question."""
        _LOGGER.debug("Sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s' (continued conversation)", self._wake_word_phrase)
        self._request_run(self._wake_word_phrase)
        _LOGGER.debug("Continued conversation started")

    def _pipeline_ended_sound_finished(self) -> None:
        self._pipeline_active = False
        self.unduck()
        self._emit(LVAEvent.IDLE)

    def _begin_conversation(self, wake_word_phrase: str) -> None:
        """
        Duck, stop a ringing timer, play the wake sound and start listening, during or after the sound (``--listen-during-wake-sound``).
        :param wake_word_phrase: Name of the wake word that started the conversation, empty for a button start.
        """
        self._wake_word_phrase = wake_word_phrase
        self.duck()
        self.state.timer_alarm.stop_ringing(report_idle=False)
        if self.state.listen_during_wake_sound:
            _LOGGER.debug("Starting audio streaming immediately (listen_during_wake_sound enabled)")
            self.state.tts_player.play(self.state.wakeup_sound)
            self._start_audio_streaming(wake_word_phrase)
        else:
            self._listening_pending = True
            self.state.tts_player.play(
                self.state.wakeup_sound,
                done_callback=lambda: self._on_wakeup_sound_finished(wake_word_phrase),
            )

    def _request_run(self, wake_word_phrase: str) -> None:
        """
        Ask Home Assistant to start a run and stream the microphone to it.
        :param wake_word_phrase: Name of the wake word that started the conversation, empty if none did.
        """
        self.send_messages([_pipeline_start_request(wake_word_phrase)])
        self._run_requested = True
        self._is_streaming_audio = True

    def _abort_run(self) -> None:
        """Stop streaming and abort the open run in Home Assistant, so it neither processes the speech nor answers."""
        _LOGGER.debug("Aborting the run in Home Assistant (streaming audio: %s)", self._is_streaming_audio)
        self._is_streaming_audio = False
        self._run_requested = False
        self._run_aborted = True
        self.send_messages([VoiceAssistantRequest(start=False)])

    def _skip_listening_after_sound(self, sound: str) -> bool:
        """
        Do not listen if the pipeline was stopped while the sound played. After a disconnect the assistant goes idle here,
        after :meth:`stop_listening` that method finishes the conversation.
        :param sound: Name of the sound for the log.
        :return: True if listening is skipped.
        """
        finished_here = self._listening_pending
        self._listening_pending = False
        if self._pipeline_active:
            return False
        if not finished_here:
            _LOGGER.debug("Skipping listening after the %s: the pipeline was stopped while it played", sound)
            return True
        _LOGGER.debug("Skipping listening after the %s: the pipeline ended while it played", sound)
        self.unduck()
        self._emit(LVAEvent.IDLE)
        return True

    def _finish_stopped_pipeline(self) -> None:
        """Finish a conversation that a stop ended before its reply: play the pipeline ended sound, then go idle."""
        self._continue_conversation = False
        if not self.state.pipeline_ended_sound:
            self.unduck()
            self._emit(LVAEvent.IDLE)
            return
        _LOGGER.debug("Playing pipeline ended sound after the stop")
        # Keep the pipeline active so the sound can't trigger the wake word.
        self._pipeline_active = True
        self.state.tts_player.play(self.state.pipeline_ended_sound, done_callback=self._pipeline_ended_sound_finished)

    # ------------------------------------------------------------------
    # Ducking
    # ------------------------------------------------------------------

    def duck(self, owner: str = "conversation") -> None:
        """
        Duck the music and the timer alarm. They stay ducked until every owner has called :meth:`unduck`.
        :param owner: ``conversation``, ``timer`` (ringing) or ``announce`` (voice announcements). A ringing timer ducks only the music, never its own alarm.
        """
        _LOGGER.debug("Duck requested by %s", owner)
        self.state.duck_music(owner=owner)
        if owner != "timer":
            self.state.alarm_player.duck(owner=owner)

    def unduck(self, owner: str = "conversation") -> None:
        """
        End the ducking of an owner. The volume is restored when no owner is left.
        :param owner: The owner that called :meth:`duck`.
        """
        _LOGGER.debug("Unduck requested by %s", owner)
        self.state.unduck_music(owner=owner)
        if owner != "timer":
            self.state.alarm_player.unduck(owner=owner)

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self._peer = describe_peer(transport.get_extra_info("peername"))
        # Track every live connection so asynchronous entity-state changes can be
        # broadcast to all of them (see ServerState.broadcast).
        if self not in self.state.connections:
            self.state.connections.append(self)
        _LOGGER.debug("Client %s connected, it now starts the voice pipelines (%d connection(s) open)", self._peer, len(self.state.connections))

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def connection_lost(self, exc: Optional[Exception]) -> None:
        super().connection_lost(exc)

        self._disconnect_event.set()
        if self._time_requests is not None:
            self._time_requests.cancel()
            self._time_requests = None
        self._is_streaming_audio = False
        self._tts_url = None
        self._tts_played = False
        self._continue_conversation = False
        self._announce_ducking = False
        self._pipeline_active = False
        self._run_requested = False
        self._run_aborted = False
        self._follow_up_pending = False

        # Deregister this connection.
        if self in self.state.connections:
            self.state.connections.remove(self)
        self.state.client_disconnected.set()
        _LOGGER.debug("Client %s disconnected (%s), %d connection(s) left", self._peer, exc if exc is not None else "closed", len(self.state.connections))

        # Only tear down shared playback/state when the LAST client disconnects.
        # Otherwise a secondary client (a diagnostic tool, a second dashboard, or
        # Home Assistant's own overlapping reconnect) dropping would stop audio
        # that belongs to a client still connected.
        if not self.state.connections:
            # Stop any ongoing audio playback and wake/stop word processing.
            if self._keep_music_on_disconnect:
                _LOGGER.debug("Music keeps playing: LVA closed the connection itself so Home Assistant reads the device again")
            else:
                try:
                    self.state.music_player.stop()
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Failed to stop music player during disconnect")

            # A ringing timer keeps ringing without Home Assistant, with its sound, its ducking and the stop word.
            timer_ringing = self.state.timer_alarm.ringing
            for owner in ("conversation", "announce") if timer_ringing else ("conversation", "timer", "announce"):
                self.unduck(owner=owner)

            try:
                self.state.tts_player.stop()
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Failed to stop TTS player during disconnect")

            self.state.stop_word.is_active = False  # type: ignore[attr-defined]
            self.state.connected = False

        if self.state.satellite is self:
            # Hand the satellite slot to another live connection instead of
            # clearing it. The audio thread only listens for the wake word
            # while state.satellite is set, so clearing it while another
            # client is still connected would stop the wake word until a new
            # connection arrives.
            successor = self.state.connections[-1] if self.state.connections else None
            self.state.satellite = successor
            if successor is None:
                _LOGGER.debug("No client left to start a voice pipeline, the wake word is not listened for")
            else:
                _LOGGER.debug("Client %s took over the voice pipelines from %s", successor._peer, self._peer)  # pylint: disable=protected-access

        if self.state.mute_switch_entity is not None:
            self.state.mute_switch_entity.sync_with_state()

        if self.state.mic_gain_entity is not None:
            self.state.mic_gain_entity.sync_with_state()

        if self.state.mic_noise_suppression_entity is not None:
            self.state.mic_noise_suppression_entity.sync_with_state()

        if self.state.mic_volume_entity is not None:
            self.state.mic_volume_entity.sync_with_state()

        if self.state.connections:
            _LOGGER.debug("%d other connection(s) still open, peripherals are not told about a disconnect", len(self.state.connections))
            return

        # Notify peripheral container that HA is no longer reachable
        self._emit(LVAEvent.DISCONNECTED)
        if not self.state.connections:
            self._emit(LVAEvent.LVA_STATUS, {"status": "disconnected"})

        _LOGGER.info("Disconnected from Home Assistant; waiting for reconnection")

    def process_packet(self, msg_type: int, packet_data: bytes) -> None:
        super().process_packet(msg_type, packet_data)

        if msg_type == PROTO_TO_MESSAGE_TYPE[AuthenticationRequest]:
            self.state.connected = True
            _LOGGER.debug("Authentication successful, connected to Home Assistant over %s (%d connection(s) open)", self._peer, len(self.state.connections))

            # Send states after connect
            states: List[message.Message] = []
            _LOGGER.debug("Found %d entities in state", len(self.state.entities))
            for i, entity in enumerate(self.state.entities):
                entity_states = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))
                states.extend(entity_states)
                _LOGGER.debug("Entity %d (%s) returned %d state messages", i, type(entity).__name__, len(entity_states))

            _LOGGER.debug("Total state messages to send: %d", len(states))
            self.send_messages(states)
            for i, msg in enumerate(states):
                _LOGGER.debug("Sent state message %d: %s", i, type(msg).__name__)
            _LOGGER.debug("All entity states sent after connect")

            # Notify peripherals that Home Assistant is now connected
            self._emit(LVAEvent.ZEROCONF, {"status": "connected"})
            self._emit(LVAEvent.LVA_STATUS, {"status": "connected"})

            if self._loop is not None and self._time_requests is None:
                self._time_requests = self._loop.create_task(request_time_periodically(self.send_messages))

    def _request_timer_list(self) -> None:
        call_id = self.state.timer_sync.start_request()
        self.send_messages([TimerSync.get_timers_request(call_id)])
        if self._loop is not None:
            self._loop.call_later(GET_TIMERS_TIMEOUT_SECONDS, self.state.timer_sync.give_up, call_id)

    # ------------------------------------------------------------------
    # Active wake words
    # ------------------------------------------------------------------

    def _set_active_wake_words(self, requested_ids: List[str]) -> None:
        """
        Activates the wake words Home Assistant chose. Offered wake words that are not on disk yet are downloaded in a worker thread first.
        :param requested_ids: Wake word ids from `VoiceAssistantSetConfiguration.active_wake_words`.

        A newer selection cancels a download that is still running, so only the newest selection is applied.
        """
        running = self.state.wake_word_download
        if running is not None and not running.done():
            _LOGGER.debug("Wake word download cancelled: Home Assistant sent a newer selection %s", requested_ids)
            running.cancel()
        self.state.wake_word_download = None

        downloads = wake_words_to_download(requested_ids, self.state.available_wake_words, self._external_wake_words)
        if not downloads:
            self._activate_wake_words(requested_ids)
            return

        if self._loop is None:
            _LOGGER.warning("Wake words %s cannot be downloaded without a running connection, skipped", [eww.id for eww in downloads])
            self._activate_wake_words(requested_ids)
            return

        _LOGGER.info("Downloading wake words %s, the active wake words change when the download has finished", [eww.id for eww in downloads])
        self.state.wake_word_download = self._loop.create_task(self._download_and_activate_wake_words(requested_ids, downloads))

    async def _download_and_activate_wake_words(self, requested_ids: List[str], downloads: List[VoiceAssistantExternalWakeWord]) -> None:
        """
        Downloads offered wake words in a worker thread, then activates the selection.
        :param requested_ids: Wake word ids from `VoiceAssistantSetConfiguration.active_wake_words`.
        :param downloads: Offered wake words of that selection that are not on disk yet.
        """
        directory = self.state.wake_word_root / "downloaded" / "microwakeword"
        downloaded = False
        for external_wake_word in downloads:
            try:
                model_info = await asyncio.to_thread(download_external_wake_word, external_wake_word, directory)
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Download of wake word '%s' failed", external_wake_word.id)
                model_info = None

            if model_info is None:
                _LOGGER.warning("Wake word '%s' could not be downloaded and stays inactive", external_wake_word.id)
                continue

            _LOGGER.info("Wake word '%s' downloaded as '%s'", external_wake_word.id, model_info.id)
            self.state.available_wake_words[model_info.id] = model_info
            downloaded = True

        self._activate_wake_words(requested_ids)
        if downloaded:
            _LOGGER.info("Wake word names changed by the download, Home Assistant reconnects to read the wake word list again")
            self.state.wake_word_list_reload = WakeWordListReload.NAMES_CHANGED
            self.reconnect_home_assistant(delay_seconds=RECONNECT_DELAY_SECONDS)

    def _activate_wake_words(self, requested_ids: List[str]) -> None:
        """
        Activates the chosen wake words that are available and keeps each in its slot.
        :param requested_ids: Wake word ids from `VoiceAssistantSetConfiguration.active_wake_words`.
        """
        # Change active wake words
        active_wake_words: Set[str] = set()
        new_wake_words: List[Optional[str]] = [None, None]

        # Get old positions before modification
        old_positions: Dict[str, int] = {}
        stored_wake_word_ids = wake_word_ids_for_selections(self.state.preferences.active_wake_words, self.state.available_wake_words)
        for idx, ww_id in enumerate(stored_wake_word_ids):
            if ww_id is not None and idx < 2:
                old_positions[ww_id] = idx

        # Process new active wake words
        for requested_id in requested_ids:
            wake_word_id = find_matching_wake_word_id(self.state.available_wake_words, requested_id) or requested_id
            if wake_word_id != requested_id:
                _LOGGER.debug("Wake word id '%s' from Home Assistant resolved to '%s'", requested_id, wake_word_id)

            if wake_word_id in self.state.wake_words:
                # Already active
                active_wake_words.add(wake_word_id)
            else:
                model_info = self.state.available_wake_words.get(wake_word_id)
                if not model_info:
                    _LOGGER.debug("Wake word '%s' from Home Assistant is not available, skipped", wake_word_id)
                    continue

                _LOGGER.debug("Loading wake word: %s", model_info.wake_word_path)
                self.state.wake_words[wake_word_id] = model_info.load()

                _LOGGER.info("Wake word set: %s", wake_word_id)
                active_wake_words.add(wake_word_id)

        # Keep old positions
        remaining_ww = list(active_wake_words)
        placed = set()

        # First, place Wake Words in their old positions.
        for ww_id in remaining_ww:
            if ww_id in old_positions:
                pos = old_positions[ww_id]
                if pos < 2:
                    new_wake_words[pos] = ww_id
                    placed.add(ww_id)

        # Add remaining wake words to free slots
        free_slots = [i for i in range(2) if new_wake_words[i] is None]
        for ww_id in remaining_ww:
            if ww_id not in placed and free_slots:
                pos = free_slots.pop(0)
                new_wake_words[pos] = ww_id
                placed.add(ww_id)

        # If only one wake word is left and it was at position 1, position 0 remains None
        # Position 2 automatically stays None if not occupied

        if active_wake_words:
            # Replace the dict instead of deleting keys so the audio thread never iterates a dict that changes size.
            self.state.wake_words = {ww_id: model for ww_id, model in self.state.wake_words.items() if ww_id in active_wake_words}

        self.state.active_wake_words = active_wake_words
        _LOGGER.debug("Active wake words: %s", active_wake_words)
        _LOGGER.debug("Wake word positions: [0]=%s, [1]=%s", new_wake_words[0], new_wake_words[1])

        self.state.preferences.wake_word_1_sensitivity, self.state.preferences.wake_word_2_sensitivity = stored_slot_sensitivities(
            stored_wake_word_ids,
            new_wake_words,
            self.state.available_wake_words,
            first_sensitivity=self.state.preferences.wake_word_1_sensitivity,
            second_sensitivity=self.state.preferences.wake_word_2_sensitivity,
        )
        self.state.preferences.active_wake_words = wake_word_selections_for_ids(new_wake_words, self.state.available_wake_words)
        self.state.preferences.save(self.state.preferences_path)
        self.state.wake_words_changed = True

    # ------------------------------------------------------------------
    # Wake word list in Home Assistant
    # ------------------------------------------------------------------

    def _apply_handshake_action(self, action: HandshakeAction) -> None:
        """Moves on to the next step of reloading the wake word list after a configuration handshake, see wake_word/wake_word_reload.py."""
        if action.next_step != self.state.wake_word_list_reload:
            _LOGGER.debug("Wake word list reload: %s -> %s", self.state.wake_word_list_reload.value, action.next_step.value)
        self.state.wake_word_list_reload = action.next_step
        preferences = self.state.preferences
        if action.next_step == WakeWordListReload.NONE and (preferences.wake_word_names_changed or preferences.default_wake_words_pending):
            preferences.wake_word_names_changed = False
            preferences.default_wake_words_pending = False
            preferences.save(self.state.preferences_path)

        if action.reconnect:
            self.reconnect_home_assistant(delay_seconds=RECONNECT_DELAY_SECONDS)

    def _close_connections_for_reconnect(self) -> None:
        """Closes every client connection and keeps the music playing."""
        for connection in list(self.state.connections):
            connection._keep_music_on_disconnect = True  # pylint: disable=protected-access
            connection.close_connection()


def _pipeline_start_request(wake_word_phrase: str) -> VoiceAssistantRequest:
    """
    Build the request that starts a voice pipeline, with audio settings that leave the audio unchanged.
    :param wake_word_phrase: Name of the wake word that started the pipeline, empty if none did (button, peripheral).

    Home Assistant applies these settings to the microphone audio. Without them protobuf sends a volume multiplier
    of 0.0 and Home Assistant mutes the audio. LVA processes the audio itself (Mic Volume, WebRTC), so it asks for no processing.
    """
    audio_settings = VoiceAssistantAudioSettings(noise_suppression_level=0, auto_gain=0, volume_multiplier=1.0)
    return VoiceAssistantRequest(start=True, wake_word_phrase=wake_word_phrase, audio_settings=audio_settings)
