"""Tests for linux_voice_assistant/audio_sinks.py."""

import logging
import subprocess
from unittest.mock import patch

from linux_voice_assistant.audio_sinks import (
    AudioOutput,
    list_pulse_sinks,
    parse_pulse_sinks,
    sink_label,
    sink_label_map,
    sink_to_mpv_device,
    startup_audio_output,
)

RAOP_SINK = "raop_sink.Sonos-542A1BFB1574.local.192.168.86.226.7000"


def test_startup_without_device_or_stored_sink_uses_automatic_output():
    assert startup_audio_output(None, None) == AudioOutput(device=None, sink=None, default_device=None)


def test_startup_with_bare_driver_and_no_stored_sink_uses_the_driver(caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.audio_sinks")
    assert startup_audio_output("pulse", None) == AudioOutput(device="pulse", sink=None, default_device="pulse")
    assert "Audio output: --audio-output-device 'pulse', no stored sink" in caplog.text


def test_startup_stored_sink_wins_over_bare_driver(caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.audio_sinks")
    assert startup_audio_output("pulse", "alsa_output.usb") == AudioOutput(device="pulse/alsa_output.usb", sink="alsa_output.usb", default_device="pulse")
    assert "Audio output: stored sink 'alsa_output.usb'" in caplog.text


def test_startup_device_name_wins_over_stored_sink(caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.audio_sinks")
    assert startup_audio_output("pulse/alsa_output.hdmi", "alsa_output.usb") == AudioOutput(device="pulse/alsa_output.hdmi", sink="alsa_output.hdmi", default_device="pulse")
    assert "stored sink 'alsa_output.usb' ignored" in caplog.text


def test_startup_default_or_auto_means_automatic_output():
    assert startup_audio_output("default", None) == AudioOutput(device=None, sink=None, default_device=None)
    assert startup_audio_output("auto", "alsa_output.usb") == AudioOutput(device="pulse/alsa_output.usb", sink="alsa_output.usb", default_device=None)


def test_sink_to_mpv_device():
    assert sink_to_mpv_device(None) is None
    assert sink_to_mpv_device("default") is None
    assert sink_to_mpv_device("auto") is None
    assert sink_to_mpv_device("alsa_output.usb") == "pulse/alsa_output.usb"
    assert sink_to_mpv_device("pulse/alsa_output.usb") == "pulse/alsa_output.usb"


def test_sink_label():
    assert sink_label(None) == "default"
    assert sink_label("auto") == "default"
    assert sink_label("pulse/alsa_output.usb") == "alsa_output.usb"
    assert sink_label(RAOP_SINK) == "Sonos (192.168.86.226)"
    assert sink_label("raop_sink.Kitchen-Speaker.local.10.0.0.5.7000") == "Kitchen Speaker (10.0.0.5)"
    assert sink_label("raop_sink.Kitchen") == "Kitchen"


def test_sink_label_map_starts_with_default_and_adds_extra_sinks():
    label_map = sink_label_map(["alsa_output.usb", RAOP_SINK], "pulse/alsa_output.hdmi", None, "default")
    assert list(label_map.items()) == [
        ("default", None),
        ("alsa_output.hdmi", "alsa_output.hdmi"),
        ("alsa_output.usb", "alsa_output.usb"),
        ("Sonos (192.168.86.226)", RAOP_SINK),
    ]


def test_sink_label_map_uses_sink_name_for_a_shared_label():
    first = "raop_sink.Sonos-AAA.local.10.0.0.5.7000"
    second = "raop_sink.Sonos-BBB.local.10.0.0.5.7001"
    label_map = sink_label_map([first, second])
    assert label_map["Sonos (10.0.0.5)"] == first
    assert label_map[second] == second


def test_parse_pulse_sinks():
    output = "1\talsa_output.usb\tmodule-alsa-card.c\ts16le 2ch 48000Hz\tSUSPENDED\n2\talsa_output.hdmi\tmodule\ts16le\tIDLE\nbroken line\n3\talsa_output.usb\tx\n"
    assert parse_pulse_sinks(output) == ["alsa_output.hdmi", "alsa_output.usb"]


def test_list_pulse_sinks_runs_pactl():
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="1\talsa_output.usb\tx\n")
    with patch("linux_voice_assistant.audio_sinks.subprocess.run", return_value=completed) as run:
        assert list_pulse_sinks() == ["alsa_output.usb"]
    assert run.call_args.args[0] == ["pactl", "list", "short", "sinks"]


def test_list_pulse_sinks_without_pactl(caplog):
    with patch("linux_voice_assistant.audio_sinks.subprocess.run", side_effect=FileNotFoundError):
        assert list_pulse_sinks() == []
    assert "pactl not found" in caplog.text


def test_list_pulse_sinks_on_error(caplog):
    with patch("linux_voice_assistant.audio_sinks.subprocess.run", side_effect=subprocess.TimeoutExpired("pactl", 3)):
        assert list_pulse_sinks() == []
    assert "Failed to list the PulseAudio/PipeWire sinks" in caplog.text
