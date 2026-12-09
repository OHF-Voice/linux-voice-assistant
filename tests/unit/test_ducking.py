"""Tests for the duck volume reduction (ducking.py)."""

import logging

import pytest

from linux_voice_assistant.ducking import clamp_duck_volume_reduction, duck_factor, startup_duck_volume_reduction


@pytest.mark.parametrize(("reduction", "factor"), [(0, 1.0), (50, 0.5), (80, 0.2), (100, 0.0), (-10, 1.0), (150, 0.0)])
def test_duck_factor_is_the_part_of_the_volume_that_is_left(reduction, factor):
    assert duck_factor(reduction) == pytest.approx(factor)


@pytest.mark.parametrize(("reduction", "clamped"), [(42.4, 42), (42.6, 43), (-1, 0), (101, 100)])
def test_clamp_rounds_to_whole_percent_within_range(reduction, clamped):
    assert clamp_duck_volume_reduction(reduction) == clamped


def test_option_overrides_the_stored_value(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
        assert startup_duck_volume_reduction(stored=30, option=70) == 70
    assert "Duck volume reduction set to 70 % by --duck-volume-reduction (stored: 30 %)" in caplog.text


def test_option_zero_counts_as_given():
    assert startup_duck_volume_reduction(stored=50, option=0) == 0


def test_without_option_the_stored_value_is_used(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
        assert startup_duck_volume_reduction(stored=30, option=None) == 30
    assert "Duck volume reduction 30 % from the preferences" in caplog.text


def test_stored_value_out_of_range_is_clamped_with_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="linux_voice_assistant.ducking"):
        assert startup_duck_volume_reduction(stored=250, option=None) == 100
    assert "Duck volume reduction 250 % in the preferences is out of range, using 100 %" in caplog.text


def test_without_option_and_stored_value_the_default_is_used(caplog):
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.ducking"):
        assert startup_duck_volume_reduction(stored=None, option=None) == 50
    assert "No duck volume reduction stored yet, using and storing 50 %" in caplog.text


def test_option_wins_over_a_missing_stored_value():
    assert startup_duck_volume_reduction(stored=None, option=20) == 20
