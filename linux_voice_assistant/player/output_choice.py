"""Choice of the output devices in Home Assistant (selects *Output Device Default* and *Output Device Music*).

The selects offer the devices mpv reports for the sound server, by the same names that ``--list-output-devices`` prints
and ``--audio-output-device`` / ``--music-output-device`` accept (``pulse``, ``pulse/<sink>``). The music select also
offers :py:data:`FOLLOW_AUDIO_OUTPUT`, the music then plays where the assistant sounds play. This module decides what is
offered, which device the players start with and whether a choice from Home Assistant switches them. Reading the device
list (:py:mod:`.output_devices`) and switching the players is left to the caller (:py:mod:`.output_selects`).
"""

import logging
from typing import List, Optional

from .output_devices import OutputDevice, output_device_exists

_LOGGER = logging.getLogger(__name__)

SOUND_SERVER_DRIVERS = ("pulse", "pipewire")
"""mpv drivers that play through PulseAudio/PipeWire. Only their devices are offered in Home Assistant."""

FOLLOW_AUDIO_OUTPUT = "Same as Output Device Default"
"""Option of the music select (and its stored value): the music player uses the device of the assistant sounds."""


def offered_output_devices(devices: Optional[List[OutputDevice]], *always_offered: Optional[str]) -> List[str]:
    """
    Device names the select offers: each sound server driver (``pulse``) followed by its devices (``pulse/<sink>``), in mpv's order.
    :param devices: Devices from :py:func:`.output_devices.list_output_devices`, None if mpv did not report them.
    :param always_offered: Devices offered even if mpv does not report them, for example --audio-output-device and the active device.

    mpv does not list a bare driver name such as ``pulse`` (the default output of the sound server), so it is added
    in front of the first device of that driver.
    """
    offered: List[str] = []
    for entry in devices or []:
        name = entry["name"]
        driver = name.split("/", 1)[0]
        if driver not in SOUND_SERVER_DRIVERS:
            continue
        for option in (driver, name):
            if option not in offered:
                offered.append(option)
    for extra in always_offered:
        if extra and extra not in offered:
            offered.append(extra)
    return offered


def offered_music_output_devices(devices: Optional[List[OutputDevice]], configured: Optional[str], active: str) -> List[str]:
    """
    Options of the music select: :py:data:`FOLLOW_AUDIO_OUTPUT` first, then the devices of :py:func:`offered_output_devices`.
    :param devices: Devices from :py:func:`.output_devices.list_output_devices`, None if mpv did not report them.
    :param configured: Value of --music-output-device, None if not set.
    :param active: Choice the music player uses now, a device name or :py:data:`FOLLOW_AUDIO_OUTPUT`.
    """
    return [FOLLOW_AUDIO_OUTPUT, *offered_output_devices(devices, configured, None if active == FOLLOW_AUDIO_OUTPUT else active)]


def startup_output_device(configured: str, stored: Optional[str], devices: Optional[List[OutputDevice]], option: str = "--audio-output-device") -> str:
    """
    Decide which output device the players start with.
    :param configured: Value of --audio-output-device.
    :param stored: Device chosen in Home Assistant and stored in the preferences, None if none was chosen.
    :param devices: Devices from :py:func:`.output_devices.list_output_devices`, None if mpv did not report them.
    :param option: Name of the option of ``configured``, for the log.

    A configured device name (``pulse/<sink>``) wins over the stored choice, a bare driver name such as the default
    ``pulse`` does not. A stored device that mpv does not report is not used, but stays stored.
    """
    if "/" in configured:
        _LOGGER.debug("Output device: %s %r names a device, stored choice %r not used", option, configured, stored)
        return configured
    if not stored:
        _LOGGER.debug("Output device: %s %r, nothing chosen in Home Assistant", option, configured)
        return configured
    if devices is not None and not output_device_exists(stored, devices):
        _LOGGER.warning("Output device %r chosen in Home Assistant not found, using %s %r", stored, option, configured)
        return configured
    _LOGGER.debug("Output device: %r chosen in Home Assistant (%s %r)", stored, option, configured)
    return stored


def startup_music_output_device(configured: Optional[str], stored: Optional[str], devices: Optional[List[OutputDevice]]) -> str:
    """
    Decide which choice the music player starts with, same rules as :py:func:`startup_output_device`.
    :param configured: Value of --music-output-device, None if not set (the music then follows the audio output).
    :param stored: Choice of the music select stored in the preferences, None if none was chosen.
    :param devices: Devices from :py:func:`.output_devices.list_output_devices`, None if mpv did not report them.
    :return: A device name or :py:data:`FOLLOW_AUDIO_OUTPUT`.
    """
    if stored == FOLLOW_AUDIO_OUTPUT and not (configured and "/" in configured):
        _LOGGER.debug("Output device: music follows the audio output, chosen in Home Assistant (--music-output-device %r)", configured)
        return FOLLOW_AUDIO_OUTPUT
    return startup_output_device(configured or FOLLOW_AUDIO_OUTPUT, stored, devices, option="--music-output-device")


def music_player_device(music_choice: str, audio_device: str) -> str:
    """
    Device the music player plays on.
    :param music_choice: Choice of the music select, a device name or :py:data:`FOLLOW_AUDIO_OUTPUT`.
    :param audio_device: Device of the assistant sounds.
    """
    return audio_device if music_choice == FOLLOW_AUDIO_OUTPUT else music_choice


def output_device_to_switch_to(choice: str, offered: List[str], active: str) -> Optional[str]:
    """
    Decide whether a choice from Home Assistant switches the players.
    :param choice: Option chosen in the select.
    :param offered: Options the select offers.
    :param active: Option the players use now.
    :return: The option to switch to, None if the choice is not offered or already active.
    """
    if choice not in offered:
        _LOGGER.warning("Output device %r not offered, keeping %r (offered: %s)", choice, active, offered)
        return None
    if choice == active:
        _LOGGER.debug("Output device %r is already active", choice)
        return None
    return choice
