"""Tests for the pipeline start requests in linux_voice_assistant/satellite.py (audio settings sent to Home Assistant)."""

from unittest.mock import MagicMock

from tests.unit.conftest import make_satellite

# Without explicit audio settings Home Assistant multiplies the audio by 0.0


def _sent_request(sat):
    return sat.send_messages.call_args.args[0][0]


def test_streaming_start_sends_volume_multiplier_one(tmp_path):
    sat = make_satellite(tmp_path)
    sat.send_messages = MagicMock()

    sat._start_audio_streaming("Hey Jarvis")

    assert _sent_request(sat).audio_settings.volume_multiplier == 1.0


def test_start_after_wake_sound_sends_volume_multiplier_one(tmp_path):
    sat = make_satellite(tmp_path)
    sat.send_messages = MagicMock()

    sat._on_wakeup_sound_finished("Hey Jarvis")

    assert _sent_request(sat).audio_settings.volume_multiplier == 1.0


def test_start_after_button_sends_volume_multiplier_one(tmp_path):
    sat = make_satellite(tmp_path)
    sat.send_messages = MagicMock()

    sat._on_start_listening_sound_finished()

    assert _sent_request(sat).audio_settings.volume_multiplier == 1.0
