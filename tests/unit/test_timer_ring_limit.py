"""The ring limit (--timer-max-ring-seconds) counts from the start of each ringing, so an earlier ring never cuts a later one short."""

from .test_timers import FINISHED, _alarm, _alarm_event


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
