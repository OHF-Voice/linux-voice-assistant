"""Tests for ducking.py: the duck volume reduction, the owners and the switch (with mocked players; the Sendspin player is in test_ducking_sendspin.py)."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from linux_voice_assistant.ducking import (
    Ducking,
    add_duck_owner,
    check_duck_owner,
    clamp_duck_volume_reduction,
    duck_factor,
    ducked_volume,
    owners_released_after_disconnect,
    remove_duck_owner,
    startup_duck_volume_reduction,
)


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


def test_known_owners_are_accepted():
    for owner in ("conversation", "timer", "announce", "media_announcement"):
        check_duck_owner(owner)


def test_unknown_owner_is_rejected():
    with pytest.raises(ValueError, match="Unknown duck owner 'music'"):
        check_duck_owner("music")


def test_first_owner_starts_the_ducking():
    owners, starts = add_duck_owner(frozenset(), "conversation")
    assert owners == {"conversation"}
    assert starts
    owners, starts = add_duck_owner(owners, "timer")
    assert owners == {"conversation", "timer"}
    assert not starts


def test_last_owner_ends_the_ducking():
    owners, ends = remove_duck_owner(frozenset({"conversation", "timer"}), "timer")
    assert owners == {"conversation"}
    assert not ends
    owners, ends = remove_duck_owner(owners, "conversation")
    assert owners == frozenset()
    assert ends


def test_owner_that_never_ducked_changes_nothing():
    owners = frozenset({"conversation"})
    assert remove_duck_owner(owners, "timer") == (owners, False)


@pytest.mark.parametrize(("volume", "factor", "ducked"), [(80, 0.5, 40), (80, 0.25, 20), (75, 0.5, 37), (60, 0.0, 0), (60, 1.0, 60), (90, 1.5, 100)])
def test_ducked_volume_is_the_part_that_is_left_within_range(volume, factor, ducked):
    assert ducked_volume(volume, factor) == ducked


def test_after_the_last_disconnect_every_owner_of_home_assistant_is_released():
    assert owners_released_after_disconnect(timer_ringing=False) == ("conversation", "timer", "announce")


def test_a_ringing_timer_keeps_its_ducking_after_the_last_disconnect():
    assert owners_released_after_disconnect(timer_ringing=True) == ("conversation", "announce")


def make_switch(music_duck_mode="duck", reduction=50, music_playing=True, music_paused=False):
    """The switch over mocked players, without a Sendspin player."""
    music_player = MagicMock(is_playing=music_playing, is_paused=music_paused)
    state = SimpleNamespace(
        music_player=music_player,
        alarm_player=MagicMock(),
        sendspin_player=None,
        sendspin_stream_ducker=None,
        duck_volume_reduction=reduction,
        music_duck_mode=music_duck_mode,
        sendspin_duck_mode="pulse",
    )
    return Ducking(state), state


class TestSwitchOwners:
    def test_stays_ducked_until_the_last_owner_unducks(self):
        ducking, state = make_switch()
        ducking.duck(owner="conversation")
        ducking.duck(owner="timer")

        ducking.unduck(owner="timer")
        state.music_player.restore_volume.assert_not_called()

        ducking.unduck(owner="conversation")
        state.music_player.restore_volume.assert_called_once_with()

    def test_same_owner_ducking_twice_restores_once(self):
        ducking, state = make_switch()
        ducking.duck(owner="conversation")
        ducking.duck(owner="conversation")
        ducking.unduck(owner="conversation")
        ducking.unduck(owner="conversation")

        state.music_player.lower_volume.assert_called_once_with(0.5)
        state.music_player.restore_volume.assert_called_once_with()

    def test_unduck_by_an_owner_that_never_ducked_restores_nothing(self):
        ducking, state = make_switch()
        ducking.duck(owner="conversation")
        ducking.unduck(owner="timer")
        state.music_player.restore_volume.assert_not_called()
        state.alarm_player.restore_volume.assert_not_called()

    def test_unknown_owner_is_rejected_before_anything_is_ducked(self):
        ducking, state = make_switch()
        with pytest.raises(ValueError, match="Unknown duck owner 'music'"):
            ducking.duck(owner="music")
        with pytest.raises(ValueError, match="Unknown duck owner 'music'"):
            ducking.unduck(owner="music")
        assert not state.music_player.mock_calls
        assert not state.alarm_player.mock_calls

    def test_logs_the_request_and_the_decisions(self, caplog):
        ducking, _ = make_switch()
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
            ducking.duck(owner="conversation")
            ducking.duck(owner="timer")
            ducking.unduck(owner="timer")
            ducking.unduck(owner="conversation")

        assert "Duck requested by conversation (reduction 50 %, factor 0.50)" in caplog.text
        assert "Music lowered to 0.50 of its volume (owners: ['conversation'])" in caplog.text
        assert "Alarm lowered to 0.50 of its volume (owners: ['conversation'])" in caplog.text
        assert "Music already ducked, the running ducking keeps its volume (owners: ['conversation', 'timer'])" in caplog.text
        assert "Unduck requested by timer" in caplog.text
        assert "Music stays ducked (owners: ['conversation'])" in caplog.text
        assert "Music ducking over, restoring its volume" in caplog.text
        assert "Alarm ducking over, restoring its volume" in caplog.text


class TestSwitchFactor:
    def test_reduction_of_the_state_is_used(self):
        ducking, state = make_switch(reduction=80)
        ducking.duck(owner="conversation")
        assert state.music_player.lower_volume.call_args.args[0] == pytest.approx(0.2)
        assert state.alarm_player.lower_volume.call_args.args[0] == pytest.approx(0.2)

    def test_running_ducking_keeps_its_factor_when_another_owner_joins(self):
        ducking, state = make_switch()
        ducking.duck(owner="conversation")
        state.duck_volume_reduction = 80
        ducking.duck(owner="timer")
        state.music_player.lower_volume.assert_called_once_with(0.5)

    def test_changed_reduction_applies_to_the_next_ducking(self):
        ducking, state = make_switch()
        ducking.duck(owner="conversation")
        state.duck_volume_reduction = 80
        ducking.unduck(owner="conversation")
        ducking.duck(owner="conversation")
        assert state.music_player.lower_volume.call_args.args[0] == pytest.approx(0.2)


class TestSwitchTargets:
    def test_timer_ducks_the_music_but_never_its_own_alarm(self):
        ducking, state = make_switch()
        ducking.duck(owner="timer")
        ducking.unduck(owner="timer")

        assert state.music_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]
        assert not state.alarm_player.mock_calls

    def test_conversation_and_announcements_duck_music_and_alarm(self):
        for owner in ("conversation", "announce", "media_announcement"):
            ducking, state = make_switch()
            ducking.duck(owner=owner)
            ducking.unduck(owner=owner)
            state.music_player.lower_volume.assert_called_once_with(0.5)
            assert state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]

    def test_alarm_ducked_by_the_conversation_stays_ducked_while_a_timer_rings(self):
        ducking, state = make_switch()
        ducking.duck(owner="timer")
        ducking.duck(owner="conversation")
        ducking.unduck(owner="conversation")

        assert state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]
        state.music_player.restore_volume.assert_not_called()

    def test_media_announcement_ducks_music_only_while_it_plays(self, caplog):
        for playing, paused in ((False, False), (True, True)):
            ducking, state = make_switch(music_playing=playing, music_paused=paused)
            with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
                ducking.duck(owner="media_announcement")
            ducking.unduck(owner="media_announcement")

            assert not state.music_player.lower_volume.called
            assert not state.music_player.restore_volume.called
            assert state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]
        assert "Music not ducked for media_announcement: it does not play (playing: True, paused: True)" in caplog.text

    def test_music_that_starts_during_a_media_announcement_is_not_ducked_by_it(self):
        ducking, state = make_switch(music_playing=False)
        ducking.duck(owner="media_announcement")
        state.music_player.is_playing = True
        ducking.unduck(owner="media_announcement")

        assert not state.music_player.lower_volume.called
        assert not state.music_player.restore_volume.called

    def test_without_sendspin_player_only_the_mpv_players_are_ducked(self):
        ducking, _ = make_switch()
        ducking.duck(owner="conversation")
        assert not ducking.is_sendspin_ducking
        ducking.refresh_sendspin()


class TestSwitchMusicPauseMode:
    def test_pause_mode_pauses_the_music_instead_of_lowering_it(self, caplog):
        ducking, state = make_switch(music_duck_mode="pause")
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
            ducking.duck(owner="conversation")
            ducking.unduck(owner="conversation")

        assert state.music_player.mock_calls == [call.pause_for_duck(), call.resume_after_duck()]
        assert state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]
        assert "Music ducked by pausing it (owners: ['conversation'])" in caplog.text
        assert "Music ducking over, resuming it if it was paused for ducking" in caplog.text

    def test_pause_mode_asks_on_every_duck_so_music_that_started_later_is_paused(self):
        ducking, state = make_switch(music_duck_mode="pause")
        ducking.duck(owner="conversation")
        ducking.duck(owner="timer")
        ducking.unduck(owner="timer")
        state.music_player.resume_after_duck.assert_not_called()

        ducking.unduck(owner="conversation")
        assert state.music_player.pause_for_duck.call_count == 2
        state.music_player.resume_after_duck.assert_called_once_with()
