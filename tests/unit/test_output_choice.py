"""Tests for the choice of the audio output device in Home Assistant."""

from linux_voice_assistant.player.output_choice import (
    FOLLOW_AUDIO_OUTPUT,
    music_player_device,
    offered_music_output_devices,
    offered_output_devices,
    output_device_to_switch_to,
    startup_music_output_device,
    startup_output_device,
)

DEVICES = [
    {"name": "auto", "description": "Autoselect device"},
    {"name": "pulse/alsa_output.hdmi", "description": "HDMI"},
    {"name": "pulse/alsa_output.usb", "description": "USB"},
    {"name": "alsa", "description": "Default (alsa)"},
    {"name": "alsa/sysdefault", "description": "Default Audio Device"},
    {"name": "pipewire/alsa_output.usb", "description": "USB"},
    {"name": "jack", "description": "Default (jack)"},
]


def test_offered_devices_are_the_sound_server_drivers_and_their_devices():
    assert offered_output_devices(DEVICES) == ["pulse", "pulse/alsa_output.hdmi", "pulse/alsa_output.usb", "pipewire", "pipewire/alsa_output.usb"]


def test_offered_devices_add_devices_mpv_does_not_report():
    assert offered_output_devices(DEVICES[:2], "pulse", "alsa/sysdefault", None, "pulse/alsa_output.hdmi") == ["pulse", "pulse/alsa_output.hdmi", "alsa/sysdefault"]


def test_offered_devices_without_a_device_list():
    assert offered_output_devices(None, "pulse", "pulse/alsa_output.usb") == ["pulse", "pulse/alsa_output.usb"]


def test_startup_configured_device_name_wins_over_the_stored_choice(caplog):
    caplog.set_level("DEBUG")
    assert startup_output_device("pulse/alsa_output.hdmi", "pulse/alsa_output.usb", DEVICES) == "pulse/alsa_output.hdmi"
    assert "--audio-output-device 'pulse/alsa_output.hdmi' names a device, stored choice 'pulse/alsa_output.usb' not used" in caplog.text


def test_startup_stored_choice_wins_over_a_bare_driver(caplog):
    caplog.set_level("DEBUG")
    assert startup_output_device("pulse", "pulse/alsa_output.usb", DEVICES) == "pulse/alsa_output.usb"
    assert "'pulse/alsa_output.usb' chosen in Home Assistant (--audio-output-device 'pulse')" in caplog.text


def test_startup_without_a_stored_choice_uses_the_configured_device(caplog):
    caplog.set_level("DEBUG")
    assert startup_output_device("pulse", None, DEVICES) == "pulse"
    assert "nothing chosen in Home Assistant" in caplog.text


def test_startup_stored_device_not_reported_uses_the_configured_device(caplog):
    assert startup_output_device("pulse", "pulse/bluez_sink.gone", DEVICES) == "pulse"
    assert "Output device 'pulse/bluez_sink.gone' chosen in Home Assistant not found, using --audio-output-device 'pulse'" in caplog.text


def test_startup_stored_choice_is_used_without_a_device_list():
    assert startup_output_device("pulse", "pulse/bluez_sink.gone", None) == "pulse/bluez_sink.gone"


def test_switch_to_an_offered_device():
    assert output_device_to_switch_to("pulse/alsa_output.usb", ["pulse", "pulse/alsa_output.usb"], "pulse") == "pulse/alsa_output.usb"


def test_no_switch_to_a_device_not_offered(caplog):
    assert output_device_to_switch_to("alsa/sysdefault", ["pulse"], "pulse") is None
    assert "Output device 'alsa/sysdefault' not offered, keeping 'pulse'" in caplog.text


def test_no_switch_to_the_active_device(caplog):
    caplog.set_level("DEBUG")
    assert output_device_to_switch_to("pulse", ["pulse"], "pulse") is None
    assert "Output device 'pulse' is already active" in caplog.text


def test_offered_music_devices_start_with_the_audio_output():
    assert offered_music_output_devices(DEVICES[:3], None, FOLLOW_AUDIO_OUTPUT) == [FOLLOW_AUDIO_OUTPUT, "pulse", "pulse/alsa_output.hdmi", "pulse/alsa_output.usb"]


def test_offered_music_devices_add_the_configured_and_active_device():
    assert offered_music_output_devices(None, "alsa/sysdefault", "pulse/gone") == [FOLLOW_AUDIO_OUTPUT, "alsa/sysdefault", "pulse/gone"]


def test_startup_music_follows_without_option_or_choice():
    assert startup_music_output_device(None, None, DEVICES) == FOLLOW_AUDIO_OUTPUT


def test_startup_music_uses_a_bare_configured_driver_without_choice():
    assert startup_music_output_device("pulse", None, DEVICES) == "pulse"


def test_startup_music_stored_follow_wins_over_a_bare_driver(caplog):
    caplog.set_level("DEBUG")
    assert startup_music_output_device("pulse", FOLLOW_AUDIO_OUTPUT, DEVICES) == FOLLOW_AUDIO_OUTPUT
    assert "music follows the audio output, chosen in Home Assistant" in caplog.text


def test_startup_music_configured_device_name_wins_over_the_stored_choice():
    assert startup_music_output_device("pulse/alsa_output.hdmi", FOLLOW_AUDIO_OUTPUT, DEVICES) == "pulse/alsa_output.hdmi"
    assert startup_music_output_device("pulse/alsa_output.hdmi", "pulse/alsa_output.usb", DEVICES) == "pulse/alsa_output.hdmi"


def test_startup_music_stored_device():
    assert startup_music_output_device(None, "pulse/alsa_output.usb", DEVICES) == "pulse/alsa_output.usb"


def test_startup_music_stored_device_not_reported_follows_the_audio_output(caplog):
    assert startup_music_output_device(None, "pulse/bluez_sink.gone", DEVICES) == FOLLOW_AUDIO_OUTPUT
    assert f"Output device 'pulse/bluez_sink.gone' chosen in Home Assistant not found, using --music-output-device '{FOLLOW_AUDIO_OUTPUT}'" in caplog.text


def test_music_player_device():
    assert music_player_device(FOLLOW_AUDIO_OUTPUT, "pulse/a") == "pulse/a"
    assert music_player_device("pulse/b", "pulse/a") == "pulse/b"
