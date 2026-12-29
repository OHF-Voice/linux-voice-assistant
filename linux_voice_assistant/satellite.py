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
    SubscribeVoiceAssistantRequest,
    SwitchCommandRequest,
    VoiceAssistantAnnounceRequest,
    VoiceAssistantConfigurationRequest,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantEventResponse,
    VoiceAssistantExternalWakeWord,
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

from .api_server import APIServer
from .entity import (
    SENDSPIN_URI_PREFIX,
    ActiveVoicePipelineSensorEntity,
    ButtonEventSensorEntity,
    ButtonLockEntity,
    DuckVolumeReductionNumberEntity,
    LEDLightEntity,
    MediaPlayerEntity,
    MicSettingEntity,
    MuteSwitchEntity,
    StopWordSensitivityNumberEntity,
    ThinkingSoundEntity,
    TimerRingingSwitchEntity,
    VoicePipelineSelectEntity,
    WakeWord1SensitivityNumberEntity,
    WakeWord2SensitivityNumberEntity,
)
from .home_assistant_time import check_clock_offset, clock_offset, request_time_periodically
from .models import ServerState
from .network import describe_peer
from .peripheral_api import LVAEvent
from .pipeline import StandardPipeline, VoicePipeline
from .pipeline.choice import FALLBACK_LABEL, PipelineChoice, active_pipeline_label, pipeline_choice_from_name, pipeline_options, running_pipeline
from .pipeline.wake_word_verification import WakeWordVerificationPipeline
from .player.output_selects import attach_output_device_selects, refresh_output_devices
from .timers import GET_TIMERS_TIMEOUT_SECONDS, TimerEvent, TimerSync
from .wake_word.detection import stored_slot_sensitivities
from .wake_word.download import describe_external_wake_word, download_external_wake_word, external_wake_word_id, is_supported, wake_words_to_download
from .wake_word.names import offered_wake_words
from .wake_word.reload import RECONNECT_DELAY_SECONDS, HandshakeAction, WakeWordListReload, handshake_action, reported_active_wake_words
from .wake_word.wake_word import find_matching_wake_word_id, wake_word_ids_for_selections, wake_word_selections_for_ids
from .wake_word_audio import is_wake_word_audio_requested

_LOGGER = logging.getLogger(__name__)

PROTO_TO_MESSAGE_TYPE = {v: k for k, v in MESSAGE_TYPE_TO_PROTO.items()}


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
            # The audio before a wake word, sent while Home Assistant asks for it, see pipeline/wake_word_verification.py.
            self.supported_features |= VoiceAssistantFeature.WAKE_WORD_AUDIO  # pylint: disable=no-member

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
                ducking=state.ducking,
                initial_volume=state.volume,
                sendspin_player=state.sendspin_player,
                system_volume=state.system_volume,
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
                remote_mute_enabled=state.remote_mute_enabled,
                get_hardware_muted=lambda: self.state.hardware_muted,
            )
            self.state.entities.append(mute_switch)
            self.state.mute_switch_entity = mute_switch
        elif mute_switch not in self.state.entities:
            self.state.entities.append(mute_switch)

        mute_switch.server = self
        mute_switch.update_get_muted(lambda: self.state.muted)
        mute_switch.update_set_muted(self._set_muted)
        mute_switch.update_get_hardware_muted(lambda: self.state.hardware_muted)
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

        # Add/update voice pipeline select
        pipeline_select = self.state.voice_pipeline_entity
        if pipeline_select is None:
            pipeline_select = VoicePipelineSelectEntity(
                server=self,
                key=len(state.entities),
                name="Voice pipeline",
                object_id="voice_pipeline",
                options=pipeline_options(),
                get_choice=self._get_voice_pipeline_name,
                set_choice=self._set_voice_pipeline,
            )
            self.state.entities.append(pipeline_select)
            self.state.voice_pipeline_entity = pipeline_select
        elif pipeline_select not in self.state.entities:
            self.state.entities.append(pipeline_select)

        pipeline_select.server = self
        pipeline_select.update_get_choice(self._get_voice_pipeline_name)
        pipeline_select.update_set_choice(self._set_voice_pipeline)
        pipeline_select.sync_with_state()

        # Add/update active voice pipeline sensor
        active_pipeline_sensor = self.state.active_voice_pipeline_entity
        if active_pipeline_sensor is None:
            active_pipeline_sensor = ActiveVoicePipelineSensorEntity(
                server=self,
                key=len(state.entities),
                name="Active voice pipeline",
                object_id="active_voice_pipeline",
                get_active=self._get_active_voice_pipeline_name,
            )
            self.state.entities.append(active_pipeline_sensor)
            self.state.active_voice_pipeline_entity = active_pipeline_sensor
        elif active_pipeline_sensor not in self.state.entities:
            self.state.entities.append(active_pipeline_sensor)

        active_pipeline_sensor.server = self
        active_pipeline_sensor.update_get_active(self._get_active_voice_pipeline_name)

        attach_output_device_selects(self.state, self)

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

        # Add/update the Timer ringing switch (like ESPHome Voice PE). It comes after the entities of the peripherals so their keys stay as they were.
        timer_ringing_switch = self.state.timer_ringing_entity
        if timer_ringing_switch is None:
            timer_ringing_switch = TimerRingingSwitchEntity(
                server=self,
                key=len(state.entities),
                name="Timer ringing",
                object_id="timer_ringing",
                get_ringing=lambda: self.timer_ringing,
                set_ringing=self._set_timer_ringing,
            )
            self.state.entities.append(timer_ringing_switch)
            self.state.timer_ringing_entity = timer_ringing_switch
        elif timer_ringing_switch not in self.state.entities:
            self.state.entities.append(timer_ringing_switch)

        timer_ringing_switch.server = self
        timer_ringing_switch.update_get_ringing(lambda: self.timer_ringing)
        timer_ringing_switch.update_set_ringing(self._set_timer_ringing)
        timer_ringing_switch.sync_with_state()

        # Add/update duck volume reduction number
        duck_reduction_entity = self.state.duck_volume_reduction_entity
        if duck_reduction_entity is None:
            duck_reduction_entity = DuckVolumeReductionNumberEntity(
                server=self,
                key=len(state.entities),
                name="Duck volume reduction",
                object_id="duck_volume_reduction",
                get_value=lambda: self.state.duck_volume_reduction,
                set_value=self.state.persist_duck_volume_reduction,
            )
            self.state.entities.append(duck_reduction_entity)
            self.state.duck_volume_reduction_entity = duck_reduction_entity
        elif duck_reduction_entity not in self.state.entities:
            self.state.entities.append(duck_reduction_entity)

        duck_reduction_entity.server = self
        duck_reduction_entity.update_get_value(lambda: self.state.duck_volume_reduction)
        duck_reduction_entity.update_set_value(self.state.persist_duck_volume_reduction)
        duck_reduction_entity.sync_with_state()

        # ---- Instance variables ----

        # Flags of this connection's SubscribeVoiceAssistantRequest, None while it is not subscribed.
        self._voice_subscription_flags: Optional[int] = None
        # A run of Home Assistant is open on this connection (RUN_START seen, RUN_END not yet), so the pipeline is not changed.
        self._run_open = False
        # The conversation with Home Assistant, see pipeline/interface.py. The satellite changes it only between conversations.
        self._standard_pipeline = StandardPipeline(state, self)
        self._verification_pipeline = WakeWordVerificationPipeline(state, self, lambda: self.wake_word_audio_active)
        self._pipeline: VoicePipeline = self._standard_pipeline
        self._pipeline_lock = threading.Lock()
        # State of the sensor "Active voice pipeline" last sent to Home Assistant
        self._reported_active_pipeline = PipelineChoice.STANDARD.display_name
        self._external_wake_words: Dict[str, VoiceAssistantExternalWakeWord] = {}
        # Set when LVA closes the connection itself to make Home Assistant read the wake word list again; music keeps playing then.
        self._keep_music_on_disconnect = False
        self._disconnect_event = asyncio.Event()
        self._time_requests: Optional[asyncio.Task] = None
        self._output_device_refresh: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # Peripheral API helper
    # ------------------------------------------------------------------

    def emit_media_playing(self) -> None:
        """Tell the peripherals that a Sendspin player started playing. Skipped while a conversation runs, so it does not replace its state."""
        if self.pipeline.active:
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
    def pipeline(self) -> VoicePipeline:
        """
        The voice pipeline of this connection: the Second-verification pipeline while :attr:`wake_word_audio_active`, otherwise the standard pipeline.

        The pipeline is changed only between conversations: while the current one is active or a run of Home Assistant is open,
        it stays. Every caller reads this property, so the change happens at the first call after the conversation ended.
        """
        self._select_pipeline()
        return self._pipeline

    @pipeline.setter
    def pipeline(self, pipeline: VoicePipeline) -> None:
        """Replace the pipeline with another one, which is then never changed (tests)."""
        self._pipeline = pipeline

    @property
    def wake_word_audio_active(self) -> bool:
        """Whether the Second-verification pipeline runs: it is chosen and Home Assistant asks for wake word audio, see ``pipeline/choice.py``."""
        return self._running_pipeline_choice() == PipelineChoice.SECOND_VERIFICATION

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

    def _set_timer_ringing(self, new_state: bool) -> None:
        if new_state:
            _LOGGER.debug("Timer ringing switch turned on, adding a timer that is due now")
            self.state.timer_alarm.add_switch_timer()
        else:
            _LOGGER.debug("Timer ringing switch turned off, stopping the alarm")
            self.state.timer_alarm.stop_ringing()

    def _get_voice_pipeline_name(self) -> str:
        """Name of the chosen voice pipeline, as the select shows it."""
        return PipelineChoice(self.state.voice_pipeline).display_name

    def _set_voice_pipeline(self, name: str) -> bool:
        """
        Store the voice pipeline chosen in Home Assistant. It runs from the next conversation on, see :attr:`pipeline`.
        :param name: Name of the option.
        :return: False if the name is unknown.
        """
        choice = pipeline_choice_from_name(name)
        if choice is None:
            _LOGGER.warning("Unknown voice pipeline '%s' chosen in Home Assistant, keeping %s", name, self.state.voice_pipeline)
            return False
        _LOGGER.debug("Voice pipeline %s chosen in Home Assistant", choice.value)
        self.state.voice_pipeline = choice.value
        self.state.preferences.voice_pipeline = choice.value
        self.state.preferences.save(self.state.preferences_path)
        self._select_pipeline()
        return True

    def _get_active_voice_pipeline_name(self) -> str:
        """State of the sensor "Active voice pipeline": the pipeline this connection runs, or an error while Second-verification falls back."""
        in_use = PipelineChoice.SECOND_VERIFICATION if self._pipeline is self._verification_pipeline else PipelineChoice.STANDARD
        return active_pipeline_label(
            self._chosen_pipeline(),
            in_use,
            subscription_flags_known=self._voice_subscription_flags is not None,
            wake_word_audio_requested=is_wake_word_audio_requested(self._voice_subscription_flags),
            output_only=self.state.output_only,
        )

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
            self.pipeline.mute()
            # Stop any ongoing voice processing
            self.state.stop_word.is_active = False  # type: ignore[attr-defined]
            self.state.tts_player.play(self.state.mute_sound)
        else:
            # voice_assistant.start_continuous behavior
            _LOGGER.debug("Unmuting voice assistant (voice_assistant.start_continuous)")
            self.state.tts_player.play(self.state.unmute_sound)
            self._emit(LVAEvent.IDLE)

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

            event_type = VoiceAssistantEventType(msg.event_type)
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START:
                self._run_open = True
            self.pipeline.handle_voice_event(event_type, data)
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END:
                self._run_open = False

        elif isinstance(msg, VoiceAssistantAnnounceRequest):
            self.pipeline.announce(msg)

        elif isinstance(msg, VoiceAssistantTimerEventResponse):
            self.handle_timer_event(VoiceAssistantTimerEventType(msg.event_type), msg)

        elif isinstance(msg, SubscribeVoiceAssistantRequest):
            self._voice_subscription_flags = msg.flags if msg.subscribe else None
            _LOGGER.debug(
                "Home Assistant %s the voice assistant (flags %s, wake word audio %s)",
                "subscribed to" if msg.subscribe else "unsubscribed from",
                msg.flags,
                "requested" if is_wake_word_audio_requested(self._voice_subscription_flags) else "not requested",
            )
            self._select_pipeline()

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

    def connection_made(self, transport) -> None:
        super().connection_made(transport)
        self._peer = describe_peer(transport.get_extra_info("peername"))
        # Track every live connection so asynchronous entity-state changes can be
        # broadcast to all of them (see ServerState.broadcast).
        if self not in self.state.connections:
            self.state.connections.append(self)
        _LOGGER.debug("Client %s connected, it now starts the voice pipelines (%d connection(s) open)", self._peer, len(self.state.connections))
        if self._loop is not None:
            self._output_device_refresh = self._loop.create_task(refresh_output_devices(self.state))

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def connection_lost(self, exc: Optional[Exception]) -> None:
        super().connection_lost(exc)

        self._disconnect_event.set()
        if self._time_requests is not None:
            self._time_requests.cancel()
            self._time_requests = None
        if self._output_device_refresh is not None:
            self._output_device_refresh.cancel()
            self._output_device_refresh = None
        self._voice_subscription_flags = None
        self._run_open = False
        self._pipeline.reset()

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
            self.pipeline.end_after_last_disconnect(timer_ringing=self.state.timer_alarm.ringing)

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
        """Moves on to the next step of reloading the wake word list after a configuration handshake, see wake_word/reload.py."""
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

    def _select_pipeline(self) -> None:
        """
        Change to the pipeline that runs for the chosen one (:attr:`wake_word_audio_active`), if no conversation runs, and report
        it to the sensor "Active voice pipeline".

        Called from the event loop and the audio thread. The new pipeline is reset first, so it never uses audio or state from
        the time it was not in use. A pipeline set by :attr:`pipeline`'s setter is never changed.
        """
        changed_to: Optional[VoicePipeline] = None
        with self._pipeline_lock:
            current = self._pipeline
            if current in (self._standard_pipeline, self._verification_pipeline):
                wanted: VoicePipeline = self._verification_pipeline if self.wake_word_audio_active else self._standard_pipeline
                if wanted is not current and not current.active and not self._run_open:
                    wanted.reset()
                    self._pipeline = wanted
                    changed_to = wanted
        if changed_to is not None:
            in_use = PipelineChoice.SECOND_VERIFICATION if changed_to is self._verification_pipeline else PipelineChoice.STANDARD
            _LOGGER.debug("Voice pipeline changed to %s (chosen: %s)", in_use.display_name, self.state.voice_pipeline)
        self._report_active_pipeline()

    def _report_active_pipeline(self) -> None:
        """Send the state of the sensor "Active voice pipeline" to Home Assistant when it changed; log when it changed to the fallback error."""
        label = self._get_active_voice_pipeline_name()
        with self._pipeline_lock:
            if label == self._reported_active_pipeline:
                return
            self._reported_active_pipeline = label
        if label == FALLBACK_LABEL:
            _LOGGER.warning(
                "Voice pipeline %s is chosen, but Home Assistant does not ask for wake word audio (flags %s, output only %s): the standard pipeline runs",
                self.state.voice_pipeline,
                self._voice_subscription_flags,
                self.state.output_only,
            )
        else:
            _LOGGER.debug("Active voice pipeline: %s", label)
        sensor = self.state.active_voice_pipeline_entity
        if sensor is not None:
            self.state.broadcast([sensor.state_message()])

    def _chosen_pipeline(self) -> PipelineChoice:
        """The pipeline chosen in the select "Voice pipeline"."""
        return pipeline_choice_from_name(self.state.voice_pipeline) or PipelineChoice.STANDARD

    def _running_pipeline_choice(self) -> PipelineChoice:
        """The pipeline that runs for the chosen one on this connection, see :func:`running_pipeline`."""
        return running_pipeline(self._chosen_pipeline(), is_wake_word_audio_requested(self._voice_subscription_flags), self.state.output_only)
