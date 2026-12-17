"""Tests for the timer list (linux_voice_assistant/timers.py)."""

import asyncio
import json
import logging
import threading
from datetime import datetime, timezone
from unittest.mock import MagicMock, call, patch

import pytest
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    HomeassistantActionRequest,
    HomeassistantActionResponse,
    SubscribeHomeassistantServicesRequest,
)
from aioesphomeapi.model import VoiceAssistantTimerEventType

from linux_voice_assistant.models import Preferences
from linux_voice_assistant.peripheral_api import LVAEvent
from linux_voice_assistant.timers import (
    ARCHIVE_SECONDS,
    GET_TIMERS_ACTION,
    SOUND_PAUSE_SECONDS,
    Timer,
    TimerAlarm,
    TimerEvent,
    TimerList,
    TimerStatus,
    TimerSync,
    apply_timer_event,
    auto_stopped_timers,
    cleanup_timers,
    display_timer,
    due_timers,
    merge_timers,
    restart_ringing,
    ringing_timers,
    start_ringing,
    stop_ringing,
    timers_from_dicts,
    timers_to_dicts,
)

from .conftest import make_satellite, make_state

STARTED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_STARTED
UPDATED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_UPDATED
CANCELLED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED
FINISHED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED

NOW = 1_000_000.0


def _event(event_type, *, timer_id="t1", seconds_left=60, is_active=True):
    return TimerEvent(event_type, timer_id, "pasta", 60, seconds_left, is_active)


def _active(timer_id="t1", finishes_at=NOW + 60, name="pasta", total_seconds=60, changed_at=NOW):
    return Timer(timer_id, name, total_seconds, TimerStatus.ACTIVE, changed_at, finishes_at=finishes_at)


def _paused(timer_id="t1", remaining=30.0, changed_at=NOW, name="pasta", total_seconds=60):
    return Timer(timer_id, name, total_seconds, TimerStatus.PAUSED, changed_at, paused_remaining=remaining)


def _finished(timer_id="t1", ended_at=NOW, ringing_since=None):
    return Timer(timer_id, "pasta", 60, TimerStatus.FINISHED, ended_at, ended_at=ended_at, ringing_since=ringing_since)


def _cancelled(timer_id="t1", ended_at=NOW):
    return Timer(timer_id, "pasta", 60, TimerStatus.CANCELLED, ended_at, ended_at=ended_at)


# ---------------------------------------------------------------- events


def test_started_adds_an_active_timer():
    timers = apply_timer_event({}, _event(STARTED, seconds_left=60), NOW)
    assert timers == {"t1": _active(finishes_at=NOW + 60)}


def test_started_is_logged(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        apply_timer_event({}, _event(STARTED, seconds_left=60), NOW)
    assert "Timer 't1' (pasta) started, finishes in 60 s" in caplog.text


def test_updated_running_sets_the_end_time():
    timers = apply_timer_event({"t1": _active()}, _event(UPDATED, seconds_left=120), NOW + 10)
    assert timers["t1"].finishes_at == NOW + 130
    assert timers["t1"].status == TimerStatus.ACTIVE


def test_updated_adds_an_unknown_timer():
    timers = apply_timer_event({}, _event(UPDATED, seconds_left=40), NOW)
    assert timers["t1"].status == TimerStatus.ACTIVE
    assert timers["t1"].finishes_at == NOW + 40


def test_updated_not_active_pauses_the_timer():
    timers = apply_timer_event({"t1": _active()}, _event(UPDATED, seconds_left=25, is_active=False), NOW)
    assert timers["t1"] == _paused(remaining=25.0)
    assert timers["t1"].finishes_at is None


def test_resume_after_pause_counts_from_now():
    timers = apply_timer_event({"t1": _paused(remaining=25.0)}, _event(UPDATED, seconds_left=25), NOW + 500)
    assert timers["t1"].status == TimerStatus.ACTIVE
    assert timers["t1"].finishes_at == NOW + 525
    assert timers["t1"].paused_remaining is None


def test_cancelled_cancels_only_that_timer():
    timers = {"t1": _active(), "t2": _active("t2")}
    updated = apply_timer_event(timers, _event(CANCELLED), NOW + 5)
    assert updated["t1"].status == TimerStatus.CANCELLED
    assert updated["t1"].ended_at == NOW + 5
    assert updated["t1"].finishes_at is None
    assert updated["t2"] == timers["t2"]


def test_cancelled_stops_the_ringing_of_that_timer():
    timers = {"t1": _finished(ringing_since=NOW), "t2": _finished("t2", ringing_since=NOW)}
    updated = apply_timer_event(timers, _event(CANCELLED), NOW + 5)
    assert not updated["t1"].ringing
    assert updated["t2"].ringing


def test_cancelled_unknown_timer_is_ignored(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert not apply_timer_event({}, _event(CANCELLED), NOW)
    assert "Timer 't1' cancelled, but it is not in the list" in caplog.text


def test_finished_makes_an_active_timer_due_now():
    timers = apply_timer_event({"t1": _active(finishes_at=NOW + 3)}, _event(FINISHED, seconds_left=0), NOW)
    assert timers["t1"].finishes_at == NOW
    assert due_timers(timers, NOW) == ("t1",)


def test_finished_adds_an_unknown_timer_that_is_due_now():
    timers = apply_timer_event({}, _event(FINISHED, seconds_left=0), NOW)
    assert due_timers(timers, NOW) == ("t1",)


def test_finished_does_nothing_for_a_ringing_timer(caplog):
    timers = {"t1": _finished(ringing_since=NOW)}
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert apply_timer_event(timers, _event(FINISHED), NOW + 1) == timers
    assert "Timer 't1' (pasta) finished, but it rings already" in caplog.text


def test_finished_does_nothing_for_a_timer_that_finished_already(caplog):
    timers = {"t1": _finished()}
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert apply_timer_event(timers, _event(FINISHED), NOW + 1) == timers
    assert due_timers(timers, NOW + 1) == ()
    assert "Timer 't1' (pasta) finished, but it finished already, it does not ring again" in caplog.text


# ---------------------------------------------------------------- countdown and ringing


def test_due_timers_are_the_active_ones_that_passed_their_end_earliest_first():
    timers = {"t1": _active(finishes_at=NOW - 1), "t2": _active("t2", finishes_at=NOW - 5), "t3": _active("t3", finishes_at=NOW + 1), "t4": _paused("t4")}
    assert due_timers(timers, NOW) == ("t2", "t1")


def test_paused_timer_is_never_due():
    assert not due_timers({"t1": _paused()}, NOW + 10 * ARCHIVE_SECONDS)


def test_start_ringing_sets_finished_and_ringing_since():
    timers = start_ringing({"t1": _active(finishes_at=NOW)}, ["t1", "unknown"], NOW + 1)
    assert timers["t1"].status == TimerStatus.FINISHED
    assert timers["t1"].ringing_since == NOW + 1
    assert timers["t1"].ended_at == NOW + 1
    assert timers["t1"].finishes_at is None
    assert "unknown" not in timers
    assert not due_timers(timers, NOW + 2)


def test_ringing_timers_longest_ringing_first():
    timers = {"t1": _finished(ringing_since=NOW + 2), "t2": _finished("t2", ringing_since=NOW), "t3": _finished("t3")}
    assert ringing_timers(timers) == ("t2", "t1")


def test_stop_ringing_keeps_the_timer_finished(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        timers = stop_ringing({"t1": _finished(ringing_since=NOW)}, ["t1"], NOW + 4)
    assert timers["t1"].status == TimerStatus.FINISHED
    assert not timers["t1"].ringing
    assert "Timer 't1' (pasta) stops ringing after 4.0 s" in caplog.text


def test_stop_ringing_skips_timers_that_do_not_ring():
    timers = {"t1": _active()}
    assert stop_ringing(timers, ["t1", "unknown"], NOW) == timers


def test_auto_stopped_timers_counts_from_the_start_of_the_ringing(caplog):
    timers = {"t1": _finished(ringing_since=NOW), "t2": _finished("t2", ringing_since=NOW + 5)}
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert auto_stopped_timers(timers, NOW + 10, max_ring_seconds=10) == ("t1",)
    assert "Timer 't1' rang for 10.0 s, stopping it on its own (limit 10.0 s)" in caplog.text


def test_restart_ringing_rings_again_for_the_full_time():
    timers = restart_ringing({"t1": _finished(ringing_since=NOW), "t2": _finished("t2")}, NOW + 100)
    assert timers["t1"].ringing_since == NOW + 100
    assert not timers["t2"].ringing
    assert not auto_stopped_timers(timers, NOW + 100, max_ring_seconds=10)


# ---------------------------------------------------------------- merge with Home Assistant


def test_merge_takes_over_active_or_paused_timer_unknown_locally():
    merged = merge_timers({}, [_active(changed_at=0.0), _paused("t2", changed_at=0.0)], NOW)
    assert merged["t1"] == _active()
    assert merged["t2"] == _paused("t2")


def test_merge_takes_the_values_of_home_assistant_when_they_differ():
    merged = merge_timers({"t1": _active(finishes_at=NOW + 60)}, [_paused(remaining=12.0)], NOW + 1)
    assert merged["t1"] == _paused(remaining=12.0, changed_at=NOW + 1)


def test_merge_finished_in_home_assistant_makes_a_running_timer_due():
    merged = merge_timers({"t1": _active(finishes_at=NOW + 60)}, [_finished(ended_at=NOW - 3)], NOW)
    assert merged["t1"].status == TimerStatus.ACTIVE
    assert merged["t1"].finishes_at == NOW - 3
    assert due_timers(merged, NOW) == ("t1",)


def test_merge_finished_in_home_assistant_makes_a_paused_timer_due():
    merged = merge_timers({"t1": _paused()}, [_finished(ended_at=NOW - 3)], NOW)
    assert due_timers(merged, NOW) == ("t1",)


def test_merge_cancelled_in_home_assistant_cancels_and_stops_ringing():
    merged = merge_timers({"t1": _finished(ringing_since=NOW)}, [_cancelled()], NOW + 1)
    assert merged["t1"].status == TimerStatus.CANCELLED
    assert not merged["t1"].ringing


def test_merge_ignores_ended_timers_unknown_locally():
    assert not merge_timers({}, [_finished(), _cancelled("t2")], NOW)


def test_merge_keeps_equal_timers_unchanged():
    timers = {"t1": _active(changed_at=NOW - 50)}
    assert merge_timers(timers, [_active(changed_at=NOW)], NOW) == timers


def test_merge_keeps_local_timers_missing_in_home_assistant():
    timers = {"t1": _active()}
    assert merge_timers(timers, [], NOW) == timers


def test_merge_is_logged(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        merge_timers({}, [_active()], NOW)
    assert "Timer 't1' (pasta) merged from Home Assistant: active" in caplog.text


# ---------------------------------------------------------------- cleanup


def test_cleanup_deletes_ended_timers_after_seven_days(caplog):
    timers = {"old": _finished("old", ended_at=NOW - ARCHIVE_SECONDS - 1), "new": _cancelled("new", ended_at=NOW - ARCHIVE_SECONDS + 1)}
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert set(cleanup_timers(timers, NOW, None)) == {"new"}
    assert "Timer 'old' (pasta) deleted, it ended" in caplog.text


def test_cleanup_keeps_ringing_timers():
    timers = {"t1": _finished(ended_at=NOW - ARCHIVE_SECONDS - 1, ringing_since=NOW)}
    assert cleanup_timers(timers, NOW, None) == timers


def test_cleanup_deletes_paused_timers_unknown_to_home_assistant(caplog):
    timers = {"t1": _paused(changed_at=NOW - ARCHIVE_SECONDS - 1)}
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.timers"):
        assert not cleanup_timers(timers, NOW, {"other"})
    assert "Paused timer 't1' (pasta) deleted, Home Assistant does not know it" in caplog.text


def test_cleanup_keeps_paused_timers_known_to_home_assistant():
    timers = {"t1": _paused(changed_at=NOW - ARCHIVE_SECONDS - 1)}
    assert cleanup_timers(timers, NOW, {"t1"}) == timers


def test_cleanup_keeps_recent_paused_timers_without_a_list_of_home_assistant():
    timers = {"t1": _paused(changed_at=NOW - 10)}
    assert cleanup_timers(timers, NOW, None) == timers


# ---------------------------------------------------------------- display


def test_display_prefers_a_ringing_timer():
    timers = {"t1": _active(finishes_at=NOW + 1), "t2": _finished("t2", ringing_since=NOW)}
    assert display_timer(timers).timer_id == "t2"


def test_display_takes_the_active_timer_that_ends_first():
    timers = {"t1": _active(finishes_at=NOW + 60), "t2": _active("t2", finishes_at=NOW + 10), "t3": _paused("t3", remaining=1.0)}
    assert display_timer(timers).timer_id == "t2"


def test_display_takes_the_paused_timer_with_the_least_time_left():
    timers = {"t1": _paused(remaining=30.0), "t2": _paused("t2", remaining=5.0), "t3": _cancelled("t3")}
    assert display_timer(timers).timer_id == "t2"


def test_display_is_none_without_a_running_timer():
    assert display_timer({"t1": _finished(), "t2": _cancelled("t2")}) is None


# ---------------------------------------------------------------- storage


def test_round_trip_through_dicts_and_json():
    timers = {"t1": _active(), "t2": _paused("t2"), "t3": _finished("t3", ringing_since=NOW)}
    assert timers_from_dicts(json.loads(json.dumps(timers_to_dicts(timers)))) == timers


def test_stored_status_is_the_spec_value():
    assert timers_to_dicts({"t1": _paused()})[0]["status"] == "paused"


def test_unreadable_stored_timer_is_skipped(caplog):
    with caplog.at_level(logging.WARNING, logger="linux_voice_assistant.timers"):
        timers = timers_from_dicts([{"timer_id": "t1"}, {**timers_to_dicts({"t2": _active("t2")})[0]}, {**timers_to_dicts({"t3": _active("t3")})[0], "status": "ringing"}])
    assert set(timers) == {"t2"}
    assert caplog.text.count("Ignoring stored timer that cannot be read") == 2


def test_preferences_default_to_an_empty_timer_list():
    assert not Preferences().timers
    assert Preferences.from_dict({"timers": [{"timer_id": "t1"}]}).timers == [{"timer_id": "t1"}]


def test_persist_timers_stores_the_list(tmp_path):
    state = make_state(tmp_path, preferences_path=tmp_path / "preferences.json")
    state.timers.apply_event(_event(STARTED), NOW)
    state.persist_timers()
    stored = json.loads((tmp_path / "preferences.json").read_text(encoding="utf-8"))
    assert TimerList.from_dicts(stored["timers"]).timers == state.timers.timers


# ---------------------------------------------------------------- TimerList


def test_timer_list_reports_whether_it_changed():
    timer_list = TimerList()
    assert timer_list.apply_event(_event(STARTED), NOW)
    assert not timer_list.apply_event(_event(STARTED), NOW)
    assert not timer_list.apply_event(_event(CANCELLED, timer_id="unknown"), NOW)


def test_timer_list_life_of_a_timer():
    timer_list = TimerList()
    timer_list.apply_event(_event(STARTED, seconds_left=10), NOW)
    assert not timer_list.due_timers(NOW + 9)
    assert timer_list.due_timers(NOW + 10) == ("t1",)

    assert timer_list.start_ringing(timer_list.due_timers(NOW + 10), NOW + 10)
    assert timer_list.ringing_timers() == ("t1",)
    assert timer_list.display_timer().timer_id == "t1"
    assert timer_list.auto_stopped_timers(NOW + 20, max_ring_seconds=10) == ("t1",)

    assert timer_list.stop_ringing(NOW + 20, timer_list.auto_stopped_timers(NOW + 20, max_ring_seconds=10))
    assert not timer_list.ringing_timers()
    assert timer_list.display_timer() is None

    assert timer_list.cleanup(NOW + 20 + ARCHIVE_SECONDS + 1, None)
    assert not timer_list.timers


def test_timer_list_stop_ringing_without_ids_stops_all():
    timer_list = TimerList({"t1": _finished(ringing_since=NOW), "t2": _finished("t2", ringing_since=NOW)})
    assert timer_list.stop_ringing(NOW + 1)
    assert not timer_list.ringing_timers()
    assert not timer_list.stop_ringing(NOW + 2)


def test_timer_list_restart_and_merge():
    timer_list = TimerList.from_dicts(timers_to_dicts({"t1": _finished(ringing_since=NOW)}))
    assert timer_list.restart_ringing(NOW + 50)
    assert timer_list.timers["t1"].ringing_since == NOW + 50
    assert timer_list.merge([_active("t2")], NOW + 50)
    assert set(timer_list.timers) == {"t1", "t2"}


def test_timer_list_timers_is_a_copy():
    timer_list = TimerList({"t1": _active()})
    timer_list.timers.clear()
    assert timer_list.timers


def test_timer_list_from_several_threads():
    timer_list = TimerList()
    threads = [threading.Thread(target=timer_list.apply_event, args=(_event(STARTED, timer_id=f"t{index}"), NOW)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(timer_list.timers) == 20


# ---------------------------------------------------------------------------
# TimerAlarm
# ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def _alarm(tmp_path, **state_overrides):
    clock = Clock()
    state = make_state(tmp_path, timer_max_ring_seconds=10.0, **state_overrides)
    state.peripheral_api = MagicMock()
    state.timer_alarm = TimerAlarm(state, clock=clock)
    return state, state.timer_alarm, clock


def _alarm_event(event_type, timer_id="t1", seconds_left=60, is_active=True):
    return TimerEvent(event_type, timer_id, "pasta", 60, seconds_left, is_active)


def _emitted(state):
    return [c.args for c in state.peripheral_api.emit_event_sync.call_args_list]


def _data(timer_id="t1", seconds_left=60):
    return {"id": timer_id, "name": "pasta", "total_seconds": 60, "seconds_left": seconds_left}


# ---------------------------------------------------------------- events


def test_started_reports_the_countdown_and_stores_the_list(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED))

    assert _emitted(state) == [(LVAEvent.TIMER_TICKING, _data())]
    stored = json.loads(state.preferences_path.read_text(encoding="utf-8"))
    assert [timer["timer_id"] for timer in stored["timers"]] == ["t1"]
    assert not alarm.ringing


def test_updated_reports_the_new_time(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED))
    alarm.handle_event(_alarm_event(UPDATED, seconds_left=30, is_active=False))

    assert _emitted(state)[-1] == (LVAEvent.TIMER_UPDATED, _data(seconds_left=30))
    assert state.timers.timers["t1"].status == TimerStatus.PAUSED


def test_finished_rings_at_once(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))

    assert alarm.ringing
    assert state.stop_word_requests.active
    state.music_player.duck.assert_called_once_with(owner="timer")
    state.alarm_player.play.assert_called_once()
    assert state.alarm_player.play.call_args.args == (state.timer_finished_sound,)
    state.tts_player.play.assert_not_called()
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, _data(seconds_left=0))]


def test_cancelled_reports_zero_and_idle_when_no_timer_is_left(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED))
    alarm.handle_event(_alarm_event(CANCELLED, seconds_left=42))

    assert _emitted(state)[1:] == [(LVAEvent.TIMER_UPDATED, _data(seconds_left=0)), (LVAEvent.IDLE, None)]


def test_cancelled_shows_the_timer_that_still_runs(tmp_path, caplog):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED, timer_id="t1"))
    alarm.handle_event(_alarm_event(STARTED, timer_id="t2", seconds_left=30))
    clock.now += 10
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        alarm.handle_event(_alarm_event(CANCELLED, timer_id="t1"))

    assert _emitted(state)[2:] == [(LVAEvent.TIMER_UPDATED, _data(seconds_left=0)), (LVAEvent.TIMER_TICKING, _data("t2", seconds_left=20))]
    assert "Timer 't1' cancelled, timer 't2' still runs" in caplog.text


def test_cancelling_the_ringing_timer_stops_the_ringing(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    alarm.handle_event(_alarm_event(CANCELLED))

    assert not alarm.ringing
    state.music_player.unduck.assert_called_once_with(owner="timer")
    assert _emitted(state)[1:] == [(LVAEvent.TIMER_UPDATED, _data(seconds_left=0)), (LVAEvent.IDLE, None)]


def test_cancelling_a_timer_while_another_rings_keeps_the_ringing(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED, timer_id="t2"))
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    alarm.handle_event(_alarm_event(CANCELLED, timer_id="t2"))

    assert alarm.ringing
    assert _emitted(state)[-1] == (LVAEvent.TIMER_UPDATED, _data("t2", seconds_left=0))


# ---------------------------------------------------------------- countdown


def test_countdown_rings_a_timer_when_its_time_is_up(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(STARTED, seconds_left=10))
    clock.now += 9
    alarm.tick()
    assert not alarm.ringing

    clock.now += 1
    alarm.tick()
    assert alarm.ringing
    assert _emitted(state)[-1] == (LVAEvent.TIMER_RINGING, _data(seconds_left=0))


def test_a_second_timer_rings_with_the_same_sound(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, timer_id="t1", seconds_left=0))
    alarm.handle_event(_alarm_event(FINISHED, timer_id="t2", seconds_left=0))

    state.alarm_player.play.assert_called_once()
    state.music_player.duck.assert_called_once_with(owner="timer")
    assert [event for event, _ in _emitted(state)] == [LVAEvent.TIMER_RINGING, LVAEvent.TIMER_RINGING]


def test_auto_stop_reports_how_long_it_rang_then_idle(tmp_path, caplog):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    clock.now += 10
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.timers"):
        alarm.tick()

    assert not alarm.ringing
    assert _emitted(state)[1:] == [(LVAEvent.TIMER_AUTO_STOPPED, {"seconds": 10}), (LVAEvent.IDLE, None)]
    assert "Timer auto-stopped after 10 seconds (max=10)" in caplog.text
    assert not state.stop_word_requests.active
    state.music_player.unduck.assert_called_once_with(owner="timer")


def test_auto_stop_counts_for_each_timer(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, timer_id="t1", seconds_left=0))
    clock.now += 5
    alarm.handle_event(_alarm_event(FINISHED, timer_id="t2", seconds_left=0))
    clock.now += 5
    alarm.tick()

    assert alarm.ringing
    assert _emitted(state)[-1] == (LVAEvent.TIMER_AUTO_STOPPED, {"seconds": 10})


def test_ringing_goes_on_before_the_limit(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    clock.now += 9
    alarm.tick()

    assert alarm.ringing
    assert len(_emitted(state)) == 1


def test_a_finished_timer_does_not_ring_again_on_a_new_finished_event(tmp_path):
    _, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    alarm.stop_ringing()
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))

    assert not alarm.ringing


# ---------------------------------------------------------------- stop


def test_stop_ringing_restores_everything(tmp_path, caplog):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert alarm.stop_ringing()

    assert not alarm.ringing
    assert not state.stop_word_requests.active
    state.alarm_player.stop.assert_called_once()
    state.tts_player.stop.assert_not_called()
    state.music_player.unduck.assert_called_once_with(owner="timer")
    assert _emitted(state)[-1] == (LVAEvent.IDLE, None)
    assert "Stopping timer finished sound" in caplog.text
    assert state.timers.timers["t1"].status == TimerStatus.FINISHED
    assert not state.timers.timers["t1"].ringing


def test_stop_ringing_without_idle(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    assert alarm.stop_ringing(report_idle=False)
    assert (LVAEvent.IDLE, None) not in _emitted(state)


def test_stop_ringing_without_a_ringing_timer_does_nothing(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    assert not alarm.stop_ringing()
    state.alarm_player.stop.assert_not_called()
    state.music_player.unduck.assert_not_called()


# ---------------------------------------------------------------- sound


def test_sound_repeats_after_a_pause(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    with patch("linux_voice_assistant.timers.threading.Timer") as timer:
        state.alarm_player.play.call_args.kwargs["done_callback"]()
    assert timer.call_args.args[0] == SOUND_PAUSE_SECONDS

    repeat, args = timer.call_args.args[1], timer.call_args.kwargs["args"]
    repeat(*args)
    assert state.alarm_player.play.call_count == 2


def test_pending_repeat_does_not_play_after_the_ringing_ended(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    with patch("linux_voice_assistant.timers.threading.Timer") as timer:
        state.alarm_player.play.call_args.kwargs["done_callback"]()
    alarm.stop_ringing()
    alarm.handle_event(_alarm_event(FINISHED, timer_id="t2", seconds_left=0))
    assert state.alarm_player.play.call_count == 2

    repeat, args = timer.call_args.args[1], timer.call_args.kwargs["args"]
    repeat(*args)
    assert state.alarm_player.play.call_count == 2


# ---------------------------------------------------------------- restart


def test_restore_rings_a_timer_that_rang_before_the_restart(tmp_path):
    timers = {"t1": Timer("t1", "pasta", 60, TimerStatus.FINISHED, NOW - 100, ended_at=NOW - 100, ringing_since=NOW - 100)}
    state, alarm, _ = _alarm(tmp_path, timers=TimerList(timers))
    alarm.restore()

    assert alarm.ringing
    assert state.timers.timers["t1"].ringing_since == NOW
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, _data(seconds_left=0))]


def test_restore_without_a_ringing_timer_does_nothing(tmp_path):
    state, alarm, _ = _alarm(tmp_path, timers=TimerList({"t1": Timer("t1", "pasta", 60, TimerStatus.ACTIVE, NOW, finishes_at=NOW + 50)}))
    alarm.restore()

    assert not alarm.ringing
    state.alarm_player.play.assert_not_called()


async def test_countdown_restores_then_rings_overdue_timers(tmp_path):
    state, alarm, _ = _alarm(tmp_path, timers=TimerList({"t1": Timer("t1", "pasta", 60, TimerStatus.ACTIVE, NOW - 100, finishes_at=NOW - 30)}))
    with patch("linux_voice_assistant.timers.asyncio.sleep", side_effect=asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            await alarm.run_countdown()

    assert alarm.ringing
    assert call(LVAEvent.TIMER_RINGING, _data(seconds_left=0)) in state.peripheral_api.emit_event_sync.call_args_list


async def test_countdown_goes_on_after_an_error(tmp_path, caplog):
    _, alarm, _ = _alarm(tmp_path)
    with (
        patch.object(alarm, "tick", side_effect=[RuntimeError("boom"), None]) as tick,
        patch("linux_voice_assistant.timers.asyncio.sleep", side_effect=[None, asyncio.CancelledError]),
        caplog.at_level(logging.ERROR, logger="linux_voice_assistant.timers"),
    ):
        with pytest.raises(asyncio.CancelledError):
            await alarm.run_countdown()

    assert tick.call_count == 2
    assert "Unexpected error in the timer countdown" in caplog.text


def test_without_peripheral_api(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    state.peripheral_api = None
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    assert alarm.stop_ringing()


# ---------------------------------------------------------------------------
# TimerSync: the timer list of Home Assistant
# ---------------------------------------------------------------------------


HA_NOW = 1_800_000_000.0
NOW_ISO = "2027-01-15T08:00:00+00:00"


def _item(**overrides):
    item = {"timer_id": "t1", "name": "pasta", "status": "active", "total_duration": 300, "finishes_at": HA_NOW + 60}
    item.update(overrides)
    return item


def _response(*items):
    return json.dumps({"timer_list.kitchen_satellite_timers": {"timers": list(items)}}).encode()


# ---------------------------------------------------------------- request


def test_request_asks_for_the_timer_list_with_a_response():
    request = TimerSync.get_timers_request(7)
    assert isinstance(request, HomeassistantActionRequest)
    assert (request.service, request.wants_response, request.call_id) == (GET_TIMERS_ACTION, True, 7)


# ---------------------------------------------------------------- times and durations


def test_times_are_read_as_epoch_seconds():
    reference = datetime(2027, 1, 15, 8, 0, tzinfo=timezone.utc).timestamp()
    assert TimerSync.parse_time(HA_NOW) == HA_NOW
    assert TimerSync.parse_time(int(HA_NOW)) == HA_NOW
    for text in ("2027-01-15T08:00:00+00:00", "2027-01-15T09:00:00+01:00", "2027-01-15T08:00:00Z", "2027-01-15T08:00:00"):
        assert TimerSync.parse_time(text) == reference, text


@pytest.mark.parametrize("value", [None, "", "soon", True, [1]])
def test_unreadable_times_are_none(value):
    assert TimerSync.parse_time(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [(90, 90.0), (12.5, 12.5), ("0:05:00", 300.0), ("01:00:30.5", 3630.5), ("1 day, 2:00:00", 93600.0), ("2 days, 0:00:01", 172801.0), ("45", 45.0), ({"minutes": 5, "seconds": 3}, 303.0)],
)
def test_durations_are_read_as_seconds(value, expected):
    assert TimerSync.parse_duration(value) == pytest.approx(expected)


@pytest.mark.parametrize("value", [None, "five minutes", False, {"minutes": "x"}, [5]])
def test_unreadable_durations_are_none(value):
    assert TimerSync.parse_duration(value) is None


# ---------------------------------------------------------------- items


def test_active_item():
    assert TimerSync.timer_from_item(_item(), HA_NOW) == Timer("t1", "pasta", 300, TimerStatus.ACTIVE, HA_NOW, finishes_at=HA_NOW + 60)


def test_paused_item_with_paused_remaining_or_remaining():
    expected = Timer("t1", "pasta", 300, TimerStatus.PAUSED, HA_NOW, paused_remaining=42.0)
    assert TimerSync.timer_from_item(_item(status="paused", finishes_at=None, paused_remaining="0:00:42"), HA_NOW) == expected
    assert TimerSync.timer_from_item(_item(status="paused", finishes_at=None, remaining=42), HA_NOW) == expected


@pytest.mark.parametrize("status", ["finished", "cancelled"])
def test_ended_item_keeps_only_its_end(status):
    timer = TimerSync.timer_from_item(_item(status=status, ended_at=NOW_ISO), HA_NOW)
    assert timer is not None
    assert (timer.status.value, timer.finishes_at, timer.ended_at) == (status, None, TimerSync.parse_time(NOW_ISO))


def test_created_duration_is_used_without_total_duration():
    assert TimerSync.timer_from_item(_item(total_duration=None, created_duration="0:01:00"), HA_NOW).total_seconds == 60


@pytest.mark.parametrize(
    "item",
    [_item(status="ringing"), _item(timer_id=""), _item(status="active", finishes_at=None), _item(status="paused", finishes_at=None)],
)
def test_unreadable_items_are_none(item):
    assert TimerSync.timer_from_item(item, HA_NOW) is None


# ---------------------------------------------------------------- answer


def test_timers_are_found_wherever_they_are_nested():
    assert [timer.timer_id for timer in TimerSync.parse_timer_list(_response(_item(), _item(timer_id="t2")), HA_NOW)] == ["t1", "t2"]
    assert [timer.timer_id for timer in TimerSync.parse_timer_list(json.dumps([_item()]).encode(), HA_NOW)] == ["t1"]


def test_empty_answer_is_an_empty_list():
    assert TimerSync.parse_timer_list(b"", HA_NOW) == []
    assert TimerSync.parse_timer_list(_response(), HA_NOW) == []


def test_answer_that_is_not_json_is_none(caplog):
    with caplog.at_level(logging.WARNING, logger="linux_voice_assistant.timers"):
        assert TimerSync.parse_timer_list(b"<html>", HA_NOW) is None
    assert "Ignoring the timer list of Home Assistant, it is not JSON" in caplog.text


def test_unreadable_item_is_skipped(caplog):
    with caplog.at_level(logging.WARNING, logger="linux_voice_assistant.timers"):
        timers = TimerSync.parse_timer_list(_response(_item(), _item(timer_id="t2", status="ringing")), HA_NOW)
    assert [timer.timer_id for timer in timers] == ["t1"]
    assert "Ignoring a timer of Home Assistant that cannot be read" in caplog.text


# ---------------------------------------------------------------- TimerSync


def test_answer_to_the_open_request_returns_the_timers_and_their_ids():
    sync = TimerSync()
    call_id = sync.start_request()
    timers = sync.handle_response(call_id, True, "", _response(_item()), HA_NOW)
    assert [timer.timer_id for timer in timers] == ["t1"]
    assert sync.known_timer_ids == {"t1"}


def test_answer_to_an_old_request_is_ignored():
    sync = TimerSync()
    old = sync.start_request()
    new = sync.start_request()
    assert new != old
    assert sync.handle_response(old, True, "", _response(_item()), HA_NOW) is None
    assert sync.known_timer_ids is None


def test_failure_logs_a_hint_once(caplog):
    sync = TimerSync()
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert sync.handle_response(sync.start_request(), False, "Service not found", b"", HA_NOW) is None
        assert sync.handle_response(sync.start_request(), False, "Service not found", b"", HA_NOW) is None
    infos = [record for record in caplog.records if record.levelno == logging.INFO]
    assert len(infos) == 1
    assert "Home Assistant could not perform timer_list.get_timers: Service not found. LVA keeps its own timer list" in infos[0].getMessage()


def test_no_answer_in_time_logs_a_hint(caplog):
    sync = TimerSync()
    call_id = sync.start_request()
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.timers"):
        sync.give_up(call_id)
    assert "Home Assistant did not answer timer_list.get_timers within 10 s" in caplog.text
    assert sync.handle_response(call_id, True, "", _response(_item()), HA_NOW) is None


def test_give_up_after_the_answer_does_nothing(caplog):
    sync = TimerSync()
    call_id = sync.start_request()
    sync.handle_response(call_id, True, "", _response(), HA_NOW)
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.timers"):
        sync.give_up(call_id)
    assert not caplog.records


# ---------------------------------------------------------------- merge through the timer alarm


def _ha_alarm(tmp_path, timers=None):
    state = make_state(tmp_path, timers=TimerList(timers or {}))
    state.peripheral_api = MagicMock()
    state.timer_alarm = TimerAlarm(state, clock=lambda: HA_NOW)
    return state, state.timer_alarm


def test_merge_takes_over_a_new_timer_and_tells_the_peripherals(tmp_path):
    state, alarm = _ha_alarm(tmp_path)
    alarm.merge([Timer("t1", "pasta", 300, TimerStatus.ACTIVE, HA_NOW, finishes_at=HA_NOW + 60)])

    assert "t1" in state.timers.timers
    assert json.loads(state.preferences_path.read_text(encoding="utf-8"))["timers"]
    state.peripheral_api.emit_event_sync.assert_called_once_with(LVAEvent.TIMER_TICKING, {"id": "t1", "name": "pasta", "total_seconds": 300, "seconds_left": 60})
    state.peripheral_api.refresh_status_sync.assert_called_once()


def test_merge_rings_a_timer_that_finished_in_home_assistant(tmp_path):
    state, alarm = _ha_alarm(tmp_path, {"t1": Timer("t1", "pasta", 300, TimerStatus.ACTIVE, HA_NOW, finishes_at=HA_NOW + 60)})
    alarm.merge([Timer("t1", "pasta", 300, TimerStatus.FINISHED, HA_NOW, ended_at=HA_NOW - 5)])

    assert alarm.ringing
    assert state.peripheral_api.emit_event_sync.call_args_list[0].args[0] == LVAEvent.TIMER_RINGING


def test_merge_stops_a_timer_cancelled_in_home_assistant(tmp_path):
    state, alarm = _ha_alarm(tmp_path)
    alarm.merge([Timer("t1", "pasta", 300, TimerStatus.ACTIVE, HA_NOW, finishes_at=HA_NOW)])
    assert alarm.ringing

    alarm.merge([Timer("t1", "pasta", 300, TimerStatus.CANCELLED, HA_NOW, ended_at=HA_NOW)])
    assert not alarm.ringing
    assert state.peripheral_api.emit_event_sync.call_args_list[-1].args == (LVAEvent.IDLE, None)


def test_merge_without_change_tells_nobody(tmp_path):
    timer = Timer("t1", "pasta", 300, TimerStatus.ACTIVE, HA_NOW, finishes_at=HA_NOW + 60)
    state, alarm = _ha_alarm(tmp_path, {"t1": timer})
    alarm.merge([timer])

    state.peripheral_api.emit_event_sync.assert_not_called()
    state.peripheral_api.refresh_status_sync.assert_not_called()


def test_cleanup_keeps_paused_timers_that_home_assistant_knows(tmp_path):
    old = HA_NOW - 8 * 24 * 3600
    paused = {"t1": Timer("t1", "pasta", 300, TimerStatus.PAUSED, old, paused_remaining=30.0), "t2": Timer("t2", "rice", 300, TimerStatus.PAUSED, old, paused_remaining=30.0)}
    state, alarm = _ha_alarm(tmp_path, paused)
    state.timer_sync.known_timer_ids = {"t1"}
    alarm.tick()

    assert set(state.timers.timers) == {"t1"}


# ---------------------------------------------------------------- satellite


def test_satellite_asks_for_the_timer_list_once_actions_are_subscribed(tmp_path):
    sat = make_satellite(tmp_path)
    sat.send_messages = MagicMock()
    list(sat.handle_message(SubscribeHomeassistantServicesRequest()))

    request = sat.send_messages.call_args.args[0][0]
    assert isinstance(request, HomeassistantActionRequest)
    assert request.service == GET_TIMERS_ACTION


def test_satellite_merges_the_answer(tmp_path):
    sat = make_satellite(tmp_path)
    sat.send_messages = MagicMock()
    sat.state.timer_alarm = TimerAlarm(sat.state, clock=lambda: HA_NOW)
    list(sat.handle_message(SubscribeHomeassistantServicesRequest()))
    call_id = sat.send_messages.call_args.args[0][0].call_id

    list(sat.handle_message(HomeassistantActionResponse(call_id=call_id, success=True, response_data=_response(_item()))))

    assert sat.state.timers.timers["t1"].finishes_at == HA_NOW + 60
