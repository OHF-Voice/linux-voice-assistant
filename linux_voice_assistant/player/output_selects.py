"""Selects *Output Device Default* and *Output Device Music* in Home Assistant.

Creates the two selects, switches the players when a device is chosen, stores the choice and refreshes the offered
devices. The decisions are made by :py:mod:`.output_choice`; this module carries them out, so the satellite only
calls :py:func:`attach_output_device_selects` and :py:func:`refresh_output_devices`.
"""

import asyncio
import logging
from typing import TYPE_CHECKING, Callable, List, Optional

from ..entity import OutputDeviceSelectEntity
from .output_choice import offered_music_output_devices, offered_output_devices, output_device_to_switch_to

if TYPE_CHECKING:
    from ..api_server import APIServer
    from ..models import ServerState

_LOGGER = logging.getLogger(__name__)


def attach_output_device_selects(state: "ServerState", server: "APIServer") -> None:
    """
    Create both selects or reattach them to a new connection, with the devices offered now.
    :param state: Shared server state that holds the selects.
    :param server: Connection the selects answer on.
    """
    state.audio_output_device_entity = _attach_select(
        state,
        server,
        state.audio_output_device_entity,
        name="Output Device Default",
        object_id="output_device_default",
        icon="mdi:speaker",
        get_value=lambda: state.audio_output_device,
        set_value=lambda choice: set_audio_output_device(state, choice),
        options=_offered_audio(state),
    )
    state.music_output_device_entity = _attach_select(
        state,
        server,
        state.music_output_device_entity,
        name="Output Device Music",
        object_id="output_device_music",
        icon="mdi:music",
        get_value=lambda: state.music_output_device,
        set_value=lambda choice: set_music_output_device(state, choice),
        options=_offered_music(state),
    )


def set_audio_output_device(state: "ServerState", choice: str) -> None:
    """
    Switch the assistant player, the alarm player and a music player that follows them to the chosen device, and store it.
    :param state: Shared server state.
    :param choice: mpv device name as offered by the Output Device Default select.
    """
    device = output_device_to_switch_to(choice, _offered_audio(state), state.audio_output_device)
    if device is None:
        return
    _LOGGER.info("Switching the audio output from %r to %r", state.audio_output_device, device)
    state.tts_player.set_audio_device(device)
    state.alarm_player.set_audio_device(device)
    if state.music_follows_audio_output:
        state.music_player.set_audio_device(device)
    else:
        _LOGGER.debug("Music player stays on its own output device %r", state.music_output_device)
    state.persist_audio_output_device(device)
    _move_system_volume(state)


def set_music_output_device(state: "ServerState", choice: str) -> None:
    """
    Switch the music player to the chosen device (or to the device of the assistant sounds) and store the choice.
    :param state: Shared server state.
    :param choice: Option of the Output Device Music select, a device name or ``FOLLOW_AUDIO_OUTPUT``.

    The music player is only switched if the device it plays on changes. What it plays moves along and keeps playing.
    """
    new_choice = output_device_to_switch_to(choice, _offered_music(state), state.music_output_device)
    if new_choice is None:
        return
    before = state.music_player_device
    state.persist_music_output_device(new_choice)
    after = state.music_player_device
    if after == before:
        _LOGGER.info("Music output set to %r, the music player stays on %r", new_choice, after)
        return
    _LOGGER.info("Switching the music output from %r to %r (choice %r)", before, after, new_choice)
    state.music_player.set_audio_device(after)
    _move_system_volume(state)


async def refresh_output_devices(state: "ServerState") -> None:
    """
    Read the output devices again and offer the new list in both selects.
    :param state: Shared server state, ``state.output_device_lister`` reads the list (in a thread).

    Home Assistant reads the new options the next time it lists the entities.
    """
    lister = state.output_device_lister
    if lister is None:
        return
    result = await asyncio.to_thread(lister)
    if result.devices is None:
        _LOGGER.debug("Output devices not refreshed, keeping the list read before")
        return
    before = (_offered_audio(state), _offered_music(state))
    state.output_devices = result.devices
    offered_audio, offered_music = _offered_audio(state), _offered_music(state)
    if (offered_audio, offered_music) == before:
        _LOGGER.debug("Output devices refreshed, offered devices unchanged: %s", offered_audio)
        return
    _LOGGER.info("Offered audio output devices changed: %s", offered_audio)
    if state.audio_output_device_entity is not None:
        state.audio_output_device_entity.update_options(offered_audio)
    if state.music_output_device_entity is not None:
        state.music_output_device_entity.update_options(offered_music)


def _move_system_volume(state: "ServerState") -> None:
    """With --enable-volume-hardware-sync 1, set LVA's volume on the sinks of the devices that are active now."""
    if state.system_volume is not None:
        state.system_volume.set_output_devices((state.audio_output_device, state.music_player_device))


def _offered_audio(state: "ServerState") -> List[str]:
    return offered_output_devices(state.output_devices, state.configured_audio_output_device, state.audio_output_device)


def _offered_music(state: "ServerState") -> List[str]:
    return offered_music_output_devices(state.output_devices, state.configured_music_output_device, state.music_output_device)


def _attach_select(
    state: "ServerState",
    server: "APIServer",
    entity: Optional[OutputDeviceSelectEntity],
    *,
    name: str,
    object_id: str,
    icon: str,
    get_value: Callable[[], str],
    set_value: Callable[[str], None],
    options: List[str],
) -> OutputDeviceSelectEntity:
    """Get-or-create one select, append it to the entities if missing and reattach it to the connection."""
    if entity is None:
        entity = OutputDeviceSelectEntity(
            server=server,
            key=len(state.entities),
            name=name,
            object_id=object_id,
            get_value=get_value,
            set_value=set_value,
            options=options,
            icon=icon,
        )
        state.entities.append(entity)
    elif entity not in state.entities:
        state.entities.append(entity)

    entity.server = server
    entity.update_get_value(get_value)
    entity.update_set_value(set_value)
    entity.update_options(options)
    entity.sync_with_state()
    return entity
