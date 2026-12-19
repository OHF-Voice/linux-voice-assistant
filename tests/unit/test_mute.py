"""Tests for linux_voice_assistant/mute.py."""

import pytest

from linux_voice_assistant.mute import displayed_mute, hardware_mute_locks, mute_change_allowed


class TestDisplayedMute:
    @pytest.mark.parametrize(
        "muted,hardware_muted,expected",
        [
            (False, None, False),
            (False, False, False),
            (True, None, True),
            (True, False, True),
            (False, True, True),
            (True, True, True),
        ],
    )
    def test_on_if_either_mute_is_on(self, muted, hardware_muted, expected):
        assert displayed_mute(muted, hardware_muted) is expected


class TestHardwareMuteLocks:
    @pytest.mark.parametrize("hardware_muted,expected", [(None, False), (False, False), (True, True)])
    def test_locks_only_while_the_hardware_mute_is_on(self, hardware_muted, expected):
        assert hardware_mute_locks(hardware_muted) is expected


class TestMuteChangeAllowed:
    @pytest.mark.parametrize("remote_mute_enabled", [True, False])
    def test_nothing_may_change_it_while_the_hardware_mute_is_on(self, remote_mute_enabled):
        assert mute_change_allowed(True, remote_mute_enabled) is False

    @pytest.mark.parametrize("hardware_muted", [None, False])
    def test_it_may_be_changed_with_remote_mute_while_the_hardware_mute_is_off(self, hardware_muted):
        assert mute_change_allowed(hardware_muted, True) is True

    @pytest.mark.parametrize("hardware_muted", [None, False])
    def test_it_may_not_be_changed_without_remote_mute(self, hardware_muted):
        assert mute_change_allowed(hardware_muted, False) is False
