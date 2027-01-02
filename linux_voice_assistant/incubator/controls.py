"""
What the peripheral API and the entities of peripherals need of "the satellite" in Voice Incubator mode.

In the normal mode the peripheral API talks to the connection to Home Assistant, ``state.satellite``: it starts and stops the
conversation through it, mutes the microphone, sends entity states to Home Assistant and asks it to read the entity list again. In
Voice Incubator mode there is no such connection to an Assist pipeline, but the same peripherals (LEDs, buttons, volume, mute) must
keep working, and the API versions are frozen. So :class:`IncubatorControls` answers the same calls, and the calls that belong to the
voice go to the Voice Incubator satellite instead.

It keeps no state of its own, everything lives in the :class:`ServerState`, so any number of instances do the same.
"""

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, Any, Iterable, Optional

from google.protobuf import message

from ..api_server import APIServer
from ..entity import ButtonEventSensorEntity, ButtonLockEntity, LEDLightEntity
from ..peripheral_api import LVAEvent

if TYPE_CHECKING:
    from ..models import ServerState
    from .home_assistant import HomeAssistantLink
    from .satellite import IncubatorSatellite

_LOGGER = logging.getLogger(__name__)


class IncubatorControls:
    """Stands in for the connection to Home Assistant towards the peripheral API, see the module docstring."""

    def __init__(self, state: "ServerState") -> None:
        """
        :param state: Shared server state.
        """
        self.state = state

    @property
    def pipeline(self) -> "IncubatorSatellite":
        """The Voice Incubator satellite. It plays the part of the voice pipeline: ``start_listening()``, ``stop_listening()``, ``active``, ``announcing``."""
        incubator = self.state.incubator
        if incubator is None:
            raise RuntimeError("The Voice Incubator satellite is not running")
        return incubator

    def send_messages(self, msgs: Iterable[message.Message]) -> None:
        """
        Send messages to every connected Home Assistant.
        :param msgs: Entity states.
        """
        self.state.broadcast(msgs)

    def set_muted(self, new_state: bool) -> None:
        """
        Mute or unmute the microphone. A call that is open is cancelled by the satellite when the next audio block arrives.
        :param new_state: True to mute.
        """
        state = self.state
        state.muted = bool(new_state)
        state.preferences.muted = 1 if state.muted else 0
        state.preferences.save(state.preferences_path)
        self._emit(LVAEvent.MUTED, {"muted": state.muted})
        if state.muted:
            _LOGGER.debug("Microphone muted")
            state.tts_player.play(state.mute_sound)
        else:
            _LOGGER.debug("Microphone unmuted")
            state.tts_player.play(state.unmute_sound)
            self._emit(LVAEvent.IDLE)

    def emit_media_playing(self) -> None:
        """Tell the peripherals that a Sendspin player started playing. Skipped during a call, so it does not replace the state of the call."""
        incubator = self.state.incubator
        if incubator is not None:
            incubator.emit_media_playing()

    def reconnect_home_assistant(self, *, delay_seconds: float) -> None:
        """
        Close every connection of Home Assistant so it reconnects and reads the entity list again. The music keeps playing.
        :param delay_seconds: Wait before closing the connections, 0 closes them at once.
        """
        if delay_seconds <= 0:
            self._close_connections()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _LOGGER.warning("Home Assistant cannot be reconnected outside the event loop")
            return
        loop.call_later(delay_seconds, self._close_connections)

    def register_pending_lights(self, server: "Optional[APIServer]" = None) -> None:
        """
        Create the lights that peripherals registered, and attach the existing ones to a connection.
        :param server: The connection of Home Assistant to attach them to, the newest one when None. Nothing happens without a connection:
            the entity is created when Home Assistant connects.
        """
        server = server or self._latest_connection()
        if server is None:
            return
        state = self.state
        for spec in state.pending_lights:
            existing = state.led_light_entities.get(spec.object_id)
            if existing is not None:
                existing.server = server
                if existing not in state.entities:
                    state.entities.append(existing)
                continue

            entity = LEDLightEntity(
                server=server,
                key=len(state.entities),
                name=spec.name,
                object_id=spec.object_id,
                icon=spec.icon,
                effects=spec.effects,
                supports_rgb=spec.supports_rgb,
                supports_brightness=spec.supports_brightness,
                on_changed=partial(self._on_led_light_changed, spec.object_id),
            )
            state.entities.append(entity)
            state.led_light_entities[spec.object_id] = entity

    def register_pending_button(self, server: "Optional[APIServer]" = None) -> None:
        """
        Create the button press event sensor once a peripheral registered button support, and attach an existing one to a connection.
        :param server: The connection of Home Assistant to attach it to, the newest one when None. Nothing happens without a connection.
        """
        state = self.state
        server = server or self._latest_connection()
        if not state.pending_button or server is None:
            return

        existing = state.button_event_sensor_entity
        if existing is not None:
            existing.server = server
            if existing not in state.entities:
                state.entities.append(existing)
            return

        entity = ButtonEventSensorEntity(server=server, key=len(state.entities), name="Button Press", object_id="button_press_event")
        state.entities.append(entity)
        state.button_event_sensor_entity = entity
        _LOGGER.info("Button event sensor entity materialised")

    def register_pending_button_lock(self, server: "Optional[APIServer]" = None) -> None:
        """
        Create the button lock switch once a peripheral registered it, and attach an existing one to a connection.
        :param server: The connection of Home Assistant to attach it to, the newest one when None. Nothing happens without a connection.
        """
        state = self.state
        server = server or self._latest_connection()
        if not state.pending_button_lock or server is None:
            return

        existing = state.button_lock_entity
        if existing is not None:
            existing.server = server
            if existing not in state.entities:
                state.entities.append(existing)
            return

        entity = ButtonLockEntity(
            server=server,
            key=len(state.entities),
            name="Disable button controls",
            object_id="disable_button_controls",
            get_locked=lambda: state.button_controls_locked,
            set_locked=self._set_button_controls_locked,
        )
        state.entities.append(entity)
        state.button_lock_entity = entity
        entity.sync_with_state()
        _LOGGER.info("Button lock switch entity materialised")

    def _set_muted(self, new_state: bool) -> None:
        """The name under which the peripheral API of version 1 mutes the microphone."""
        self.set_muted(new_state)

    def _latest_connection(self) -> "Optional[HomeAssistantLink]":
        connections: Any = self.state.connections
        return connections[-1] if connections else None

    def _close_connections(self) -> None:
        _LOGGER.debug("Closing %d connection(s) so Home Assistant reads the device again", len(self.state.connections))
        for connection in list(self.state.connections):
            connection._keep_music_on_disconnect = True  # pylint: disable=protected-access
            connection.close_connection()

    def _on_led_light_changed(self, object_id: str) -> None:
        """Forward a change of a light in Home Assistant to the peripherals as ``light_command``."""
        entity = self.state.led_light_entities.get(object_id)
        if entity is not None:
            self._emit(LVAEvent.LIGHT_COMMAND, entity.state_dict())

    def _set_button_controls_locked(self, new_state: bool) -> None:
        state = self.state
        state.button_controls_locked = bool(new_state)
        state.preferences.button_controls_locked = 1 if state.button_controls_locked else 0
        state.preferences.save(state.preferences_path)
        _LOGGER.debug("On-board button controls %s", "locked" if state.button_controls_locked else "unlocked")
        if state.button_lock_entity is not None:
            state.button_lock_entity.sync_with_state()
        self._emit(LVAEvent.BUTTON_LOCK_CHANGED, {"locked": state.button_controls_locked})

    def _emit(self, event: LVAEvent, data: Optional[dict] = None) -> None:
        api = self.state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)
