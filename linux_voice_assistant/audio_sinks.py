"""PulseAudio/PipeWire output sinks for the Audio Output Sink select in Home Assistant.

Lists the sinks with ``pactl``, turns sink names into labels for Home Assistant and into mpv device names, and decides
which output the players start with (a device set with ``--audio-output-device`` or the sink stored in the preferences). Inside LVA a
sink is its raw PulseAudio/PipeWire name or None for the default output; the ``pulse/`` prefix of mpv is only added at
the mpv boundary.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional

_LOGGER = logging.getLogger(__name__)

DEFAULT_SINK_LABEL = "default"
_DEFAULT_NAMES = ("default", "auto")
_MPV_PULSE_PREFIX = "pulse/"
_DEFAULT_DRIVER = "pulse"


@dataclass(frozen=True)
class AudioOutput:
    """Output the players start with."""

    device: Optional[str]
    """mpv device name, None for mpv's automatic output."""

    sink: Optional[str]
    """Sink shown by the Audio Output Sink select, None for the default output."""

    default_device: Optional[str]
    """mpv device name the players use when ``default`` is chosen in Home Assistant, None for mpv's automatic output."""


def startup_audio_output(cli_device: Optional[str], stored_sink: Optional[str]) -> AudioOutput:
    """
    Decide which output the players start with.
    :param cli_device: Value of --audio-output-device, None if not set.
    :param stored_sink: Sink chosen in Home Assistant and stored in the preferences, None if none.

    A device name with a driver prefix (``pulse/<sink>``) wins over the stored sink. A bare driver name such as the
    default ``pulse`` names no device, so the stored sink is used and the driver is the output for ``default``.
    ``default`` and ``auto`` mean mpv's automatic output.
    """
    default_device = None if not cli_device or cli_device in _DEFAULT_NAMES else cli_device
    if default_device is not None and "/" in default_device:
        _LOGGER.debug("Audio output: --audio-output-device %r, stored sink %r ignored", cli_device, stored_sink)
        return AudioOutput(device=default_device, sink=default_device.removeprefix(_MPV_PULSE_PREFIX), default_device=_DEFAULT_DRIVER)
    if stored_sink:
        _LOGGER.debug("Audio output: stored sink %r (--audio-output-device %r)", stored_sink, cli_device)
        return AudioOutput(device=sink_to_mpv_device(stored_sink), sink=stored_sink, default_device=default_device)
    _LOGGER.debug("Audio output: --audio-output-device %r, no stored sink", cli_device)
    return AudioOutput(device=default_device, sink=None, default_device=default_device)


def sink_to_mpv_device(sink_name: Optional[str]) -> Optional[str]:
    """
    Turn a sink name into an mpv device name.
    :param sink_name: Sink name with or without the ``pulse/`` prefix, None, ``default`` or ``auto`` for the default output.
    :return: ``pulse/<sink>``, or None for mpv's automatic output.
    """
    if not sink_name or sink_name in _DEFAULT_NAMES:
        return None
    if sink_name.startswith(_MPV_PULSE_PREFIX):
        return sink_name
    return f"{_MPV_PULSE_PREFIX}{sink_name}"


def sink_label(sink_name: Optional[str]) -> str:
    """
    Label of a sink in Home Assistant.
    :param sink_name: Sink name with or without the ``pulse/`` prefix, None for the default output.

    AirPlay (RAOP) sinks are shown by their device name and IP address.
    """
    if not sink_name or sink_name in _DEFAULT_NAMES:
        return DEFAULT_SINK_LABEL
    sink_name = sink_name.removeprefix(_MPV_PULSE_PREFIX)
    if sink_name.startswith("raop_sink."):
        return _raop_sink_label(sink_name)
    return sink_name


def sink_label_map(sink_names: List[str], *extra_sink_names: Optional[str]) -> Dict[str, Optional[str]]:
    """
    Map the labels shown in Home Assistant to their sinks, ``default`` first.
    :param sink_names: Sinks found on the system.
    :param extra_sink_names: Sinks to offer even if they were not found, for example the active one.

    A label that two sinks share is replaced by the sink name for the second one.
    """
    label_map: Dict[str, Optional[str]] = {DEFAULT_SINK_LABEL: None}
    names = list(sink_names)
    for extra in extra_sink_names:
        if extra and extra not in _DEFAULT_NAMES:
            names.append(extra.removeprefix(_MPV_PULSE_PREFIX))

    for sink_name in sorted(set(names)):
        label = sink_label(sink_name)
        if label in label_map and label_map[label] != sink_name:
            label = sink_name
        label_map[label] = sink_name
    return label_map


def parse_pulse_sinks(output: str) -> List[str]:
    """
    Read the sink names from the output of ``pactl list short sinks``.
    :param output: Text output, one tab-separated line per sink with the name in the second column.
    """
    names: List[str] = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        name = parts[1].strip()
        if name:
            names.append(name)
    return sorted(set(names))


def list_pulse_sinks() -> List[str]:
    """List the PulseAudio/PipeWire sinks with ``pactl``, an empty list after logging the error."""
    try:
        result = subprocess.run(["pactl", "list", "short", "sinks"], check=True, capture_output=True, text=True, timeout=3)
    except FileNotFoundError:
        _LOGGER.warning("pactl not found, cannot list the PulseAudio/PipeWire sinks")
        return []
    except subprocess.SubprocessError:
        _LOGGER.exception("Failed to list the PulseAudio/PipeWire sinks")
        return []
    sinks = parse_pulse_sinks(result.stdout)
    _LOGGER.debug("PulseAudio/PipeWire sinks: %s", sinks)
    return sinks


def _raop_sink_label(sink_name: str) -> str:
    body = sink_name.removeprefix("raop_sink.")
    match = re.search(r"\.local\.((?:\d{1,3}\.){3}\d{1,3})\.\d+$", body)
    ip_addr = match.group(1) if match else None

    friendly = body.split(".local.", 1)[0] if ".local." in body else body
    friendly = friendly.replace("-", " ")
    if friendly.startswith("Sonos "):
        friendly = "Sonos"

    if ip_addr:
        return f"{friendly} ({ip_addr})"
    return friendly
