"""The ring limit (--timer-max-ring-seconds) counts from the start of each ringing, so an earlier ring never cuts a later one short."""

from linux_voice_assistant.timers import TimerStatus, auto_stopped_timers

from .test_timers import FINISHED, NOW, _alarm, _alarm_event, _finished


def _finish(alarm, timer_id):
    alarm.handle_event(_alarm_event(FINISHED, timer_id=timer_id, seconds_left=0))


def test_a_ring_after_a_stopped_ring_gets_the_full_time(tmp_path):
    state, alarm, clock = _alarm(tmp_path)  # limit: 10 s
    _finish(alarm, "a")
    clock.now += 5
    alarm.stop_ringing()
    clock.now += 3
    _finish(alarm, "b")

    clock.now += 7  # 10 s after the first ring started, 7 s after the second
    alarm.tick()
    assert alarm.ringing

    clock.now += 3
    alarm.tick()
    assert not alarm.ringing
    assert state.alarm_player.stop.call_count == 2


def test_a_ring_that_starts_while_another_rings_is_not_stopped_with_it(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    _finish(alarm, "a")
    clock.now += 6
    _finish(alarm, "b")

    clock.now += 4  # the first ring reaches its limit
    alarm.tick()
    assert alarm.ringing
    assert state.timers.ringing_timers() == ("b",)

    clock.now += 6  # the second ring reaches its limit
    alarm.tick()
    assert not alarm.ringing


def test_a_limit_of_zero_never_stops_a_timer():
    timers = {"t1": _finished(ringing_since=NOW)}

    assert auto_stopped_timers(timers, NOW + 10_000_000, 0) == ()
    assert auto_stopped_timers(timers, NOW + 10_000_000, 900) == ("t1",)


def test_a_ring_without_limit_goes_on_until_it_is_stopped(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    state.timer_max_ring_seconds = 0.0
    _finish(alarm, "a")

    clock.now += 7 * 24 * 3600
    alarm.tick()

    assert alarm.ringing
    assert state.timers.timers["a"].status == TimerStatus.FINISHED
    state.alarm_player.stop.assert_not_called()
    assert alarm.stop_ringing()
    assert not alarm.ringing


def test_a_ring_without_limit_sends_no_auto_stop_event(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    state.timer_max_ring_seconds = 0.0
    _finish(alarm, "a")
    clock.now += 100_000
    alarm.tick()

    events = [call.args[0].value for call in state.peripheral_api.emit_event_sync.call_args_list]
    assert "timer_auto_stopped" not in events
