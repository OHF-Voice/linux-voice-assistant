"""Tests for linux_voice_assistant/button_sounds.py (the sound of an action that a button triggered)."""

import logging
from unittest.mock import MagicMock

import pytest

from linux_voice_assistant.button_sounds import button_sound
from linux_voice_assistant.peripheral_api.v2.api import PeripheralApiV2

from .conftest import make_satellite, make_state


def test_button_sound_replaces_the_normal_sound(caplog):
    with caplog.at_level(logging.DEBUG):
        assert button_sound("button.flac", "normal.flac") == "button.flac"
    assert "Button sound 'button.flac' replaces 'normal.flac'" in caplog.text


@pytest.mark.parametrize("replacement, normal", [("", "normal.flac"), ("button.flac", ""), ("", "")])
def test_normal_sound_is_kept_without_a_replacement_or_a_sound_to_replace(replacement, normal):
    assert button_sound(replacement, normal) == normal


BUTTON_SOUNDS = {
    "button_wakeup_sound": "/sounds/button_wake.flac",
    "button_pipeline_ended_sound": "/sounds/button_ended.flac",
    "button_mute_sound": "/sounds/button_mute.flac",
    "button_unmute_sound": "/sounds/button_unmute.flac",
}


def _satellite(tmp_path):
    satellite = make_satellite(tmp_path, {**BUTTON_SOUNDS, "pipeline_ended_sound": "/sounds/ended.flac"})
    satellite.state.wake_words = {"okay_nabu": MagicMock()}
    satellite.state.active_wake_words = {"okay_nabu"}
    return satellite


def _played(satellite):
    return satellite.state.tts_player.play.call_args.args[0]


def test_button_start_plays_the_button_wake_sound(tmp_path):
    satellite = _satellite(tmp_path)
    satellite.pipeline.start_listening()
    assert _played(satellite) == BUTTON_SOUNDS["button_wakeup_sound"]


@pytest.mark.parametrize("by_button, sound", [(True, "/sounds/button_ended.flac"), (False, "/sounds/ended.flac")])
def test_only_a_button_stop_plays_the_button_ended_sound(tmp_path, by_button, sound):
    satellite = _satellite(tmp_path)
    satellite.pipeline.start_listening()
    satellite.pipeline.stop_listening(by_button=by_button)
    assert _played(satellite) == sound


@pytest.mark.parametrize(
    "muted, by_button, sound",
    [(True, True, "/sounds/button_mute.flac"), (True, False, "/sounds/mute.flac"), (False, True, "/sounds/button_unmute.flac"), (False, False, "/sounds/unmute.flac")],
)
def test_only_a_button_mute_plays_the_button_sounds(tmp_path, muted, by_button, sound):
    satellite = _satellite(tmp_path)
    satellite.state.unmute_sound = "/sounds/unmute.flac"
    satellite._set_muted(muted, by_button=by_button)  # pylint: disable=protected-access
    assert _played(satellite) == sound


@pytest.mark.parametrize("volume, sound", [(0.5, "/sounds/button_step.wav"), (1.0, "/sounds/button_limit.wav")])
def test_volume_buttons_play_the_button_sounds(tmp_path, volume, sound):
    state = make_state(tmp_path, volume=volume, button_volume_step_sound="/sounds/button_step.wav", button_volume_limit_sound="/sounds/button_limit.wav")
    PeripheralApiV2()._change_volume(state, None, 0.1)  # pylint: disable=protected-access
    state.tts_player.play.assert_called_once_with(sound)
