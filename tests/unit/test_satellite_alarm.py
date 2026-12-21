"""Tests for the timer alarm player in the satellite (linux_voice_assistant/satellite.py)."""

from unittest.mock import MagicMock, call

from linux_voice_assistant.timers import TimerEvent

from .conftest import make_satellite
from .test_timers import FINISHED


def _idle_satellite(tmp_path):
    """Build a satellite and forget the calls its media player made while it was created (the initial volume)."""
    sat = make_satellite(tmp_path)
    for player in (sat.state.music_player, sat.state.tts_player, sat.state.alarm_player):
        player.reset_mock()
    sat.state.ducking.calls.reset_mock()
    return sat


def _ringing_satellite(tmp_path, **state_overrides):
    """Build a satellite with a ringing timer and forget the calls that started the ringing."""
    sat = make_satellite(tmp_path, state_overrides)
    sat.state.peripheral_api = MagicMock()
    sat.state.timer_alarm.handle_event(TimerEvent(FINISHED, "ringing", "tea", 60, 0, True))
    assert sat.state.timer_alarm.ringing
    for player in (sat.state.music_player, sat.state.tts_player, sat.state.alarm_player):
        player.reset_mock()
    sat.state.ducking.calls.reset_mock()
    return sat


def _start_tts(sat):
    """Start a spoken reply and return the callback that ends it."""
    sat.pipeline._tts_url = "http://ha/tts.mp3"
    sat.pipeline.duck()
    sat.pipeline.play_tts()
    return sat.state.tts_player.play.call_args.kwargs["done_callback"]


class TestTimerRingsOnAlarmPlayer:
    def test_timer_sound_plays_on_the_alarm_player_not_the_voice_player(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()

        sat.state.timer_alarm.handle_event(TimerEvent(FINISHED, "ringing", "tea", 60, 0, True))

        sat.state.alarm_player.play.assert_called_once()
        assert sat.state.alarm_player.play.call_args.args == (sat.state.timer_finished_sound,)
        sat.state.tts_player.play.assert_not_called()

    def test_ringing_ducks_the_music_but_not_the_alarm_itself(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()

        sat.state.timer_alarm.handle_event(TimerEvent(FINISHED, "ringing", "tea", 60, 0, True))

        sat.state.ducking.duck.assert_called_once_with(owner="timer")
        sat.state.alarm_player.duck.assert_not_called()


class TestAlarmDucking:
    def test_the_assistant_ducks_music_and_alarm(self, tmp_path):
        sat = make_satellite(tmp_path)

        sat.pipeline.duck()

        sat.state.ducking.duck.assert_called_once_with(owner="conversation")
        sat.state.music_player.lower_volume.assert_called_once_with(0.5)
        sat.state.alarm_player.lower_volume.assert_called_once_with(0.5)

    def test_the_assistant_restores_music_and_alarm(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.pipeline.duck()

        sat.pipeline.unduck()

        sat.state.ducking.unduck.assert_called_once_with(owner="conversation")
        sat.state.music_player.restore_volume.assert_called_once_with()
        sat.state.alarm_player.restore_volume.assert_called_once_with()

    def test_announcements_duck_the_alarm_too(self, tmp_path):
        sat = _idle_satellite(tmp_path)

        sat.pipeline.duck(owner="announce")
        sat.pipeline.unduck(owner="announce")

        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]

    def test_the_timer_owner_never_touches_the_alarm_player(self, tmp_path):
        sat = _idle_satellite(tmp_path)

        sat.pipeline.duck(owner="timer")
        sat.pipeline.unduck(owner="timer")

        assert sat.state.alarm_player.mock_calls == []
        assert sat.state.ducking.calls.mock_calls == [call.duck(owner="timer"), call.unduck(owner="timer")]

    def test_spoken_reply_over_a_ringing_timer_lowers_both_and_restores_both_afterwards(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        finished = _start_tts(sat)

        assert sat.state.ducking.calls.mock_calls == [call.duck(owner="conversation")]
        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5)]

        finished()

        assert sat.state.ducking.calls.mock_calls == [call.duck(owner="conversation"), call.unduck(owner="conversation")]
        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5), call.restore_volume()]
        assert sat.state.timer_alarm.ringing


class TestStopWordWhileTimerRings:
    def test_stop_word_stays_active_when_a_reply_ends_while_a_timer_rings(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        _start_tts(sat)()

        assert sat.state.stop_word_requests.active

    def test_stop_word_is_removed_when_a_reply_ends_without_a_ringing_timer(self, tmp_path):
        sat = make_satellite(tmp_path)

        _start_tts(sat)()

        assert not sat.state.stop_word_requests.active


class TestStopWordStopsTheAlarmAndTheReply:
    def test_stop_word_silences_the_alarm_and_the_reply_at_once(self, tmp_path):
        sat = _ringing_satellite(tmp_path)
        _start_tts(sat)

        sat.state.stop_word_requests.handle_detection()

        sat.state.alarm_player.stop.assert_called_once_with()
        sat.state.tts_player.stop.assert_called_once_with()
        assert not sat.state.timer_alarm.ringing
        assert not sat.state.stop_word_requests.active

    def test_stop_listening_silences_the_reply_and_leaves_the_alarm_ringing(self, tmp_path):
        sat = _ringing_satellite(tmp_path)
        _start_tts(sat)

        sat.pipeline.stop_listening()

        sat.state.tts_player.stop.assert_called_once_with()
        sat.state.alarm_player.stop.assert_not_called()
        assert sat.state.timer_alarm.ringing
        assert sat.state.stop_word_requests.active

    def test_stop_word_while_only_a_timer_rings_stops_the_alarm_and_leaves_the_voice_player_alone(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        sat.state.stop_word_requests.handle_detection()

        sat.state.alarm_player.stop.assert_called_once_with()
        assert not sat.state.timer_alarm.ringing
        sat.state.ducking.unduck.assert_called_once_with(owner="timer")

    def test_stop_listening_without_a_timer_does_not_touch_the_alarm_player(self, tmp_path):
        sat = make_satellite(tmp_path)

        sat.pipeline.stop_listening()

        sat.state.alarm_player.stop.assert_not_called()
        sat.state.tts_player.stop.assert_called_once_with()


class TestWakeWordSilencesTheAlarm:
    def test_wake_word_ducks_then_stops_the_alarm(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        sat.pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5), call.stop()]
        assert not sat.state.timer_alarm.ringing

    def test_button_ducks_then_stops_the_alarm(self, tmp_path):
        sat = _ringing_satellite(tmp_path)
        sat.state.wake_words = {"okay_nabu": MagicMock()}
        sat.state.active_wake_words.add("okay_nabu")

        sat.pipeline.start_listening()

        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5), call.stop()]
        assert not sat.state.timer_alarm.ringing

    def test_wake_word_without_a_timer_does_not_stop_the_alarm_player(self, tmp_path):
        sat = _idle_satellite(tmp_path)

        sat.pipeline.wakeup(MagicMock(wake_word="Hey Jarvis"))

        assert sat.state.alarm_player.mock_calls == [call.lower_volume(0.5)]


class TestConnectionLostKeepsTheAlarm:
    def test_ringing_timer_keeps_ringing_while_the_reply_is_stopped(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        sat.connection_lost(None)

        sat.state.alarm_player.stop.assert_not_called()
        sat.state.tts_player.stop.assert_called_once_with()
        assert sat.state.timer_alarm.ringing
        assert sat.state.stop_word_requests.active

    def test_ringing_timer_keeps_its_music_ducking(self, tmp_path):
        sat = _ringing_satellite(tmp_path)

        sat.connection_lost(None)

        owners = [c.kwargs["owner"] for c in sat.state.ducking.unduck.call_args_list]
        assert "timer" not in owners
        assert set(owners) == {"conversation", "announce"}

    def test_alarm_ducked_by_the_conversation_is_restored_and_the_timer_owner_does_not_touch_it(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.pipeline.duck()
        sat.state.alarm_player.reset_mock()

        sat.connection_lost(None)

        owners = [c.kwargs["owner"] for c in sat.state.ducking.unduck.call_args_list]
        assert set(owners) == {"conversation", "timer", "announce"}
        assert sat.state.alarm_player.mock_calls == [call.restore_volume()]
