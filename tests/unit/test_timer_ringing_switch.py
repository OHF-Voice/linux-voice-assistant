"""Tests for the "Timer ringing" switch: the entity, the timer it adds and the wiring in the satellite."""

import logging
from unittest.mock import MagicMock, patch

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    ListEntitiesRequest,
    ListEntitiesSwitchResponse,
    SubscribeHomeAssistantStatesRequest,
    SwitchCommandRequest,
    SwitchStateResponse,
)

from linux_voice_assistant.entity import TimerRingingSwitchEntity
from linux_voice_assistant.peripheral_api import LVAEvent
from linux_voice_assistant.peripheral_api.v2.timers import summarize_timers
from linux_voice_assistant.timers import SWITCH_TIMER_ID, Timer, TimerAlarm, TimerList, TimerStatus, add_switch_timer, due_timers

from .conftest import make_satellite
from .test_timers import FINISHED, _alarm, _alarm_event, _emitted

SWITCH_DATA = {"id": SWITCH_TIMER_ID, "name": "", "total_seconds": 0, "seconds_left": 0}


def _ring(sat):
    """Let a timer ring through the event of Home Assistant."""
    msg = MagicMock(timer_id="ringing", total_seconds=300, seconds_left=0, is_active=True)
    msg.name = "pasta"
    sat.handle_timer_event(FINISHED, msg)


def make_server():
    server = MagicMock()
    server.state = MagicMock()
    return server


# ---------------------------------------------------------------------------
# TimerRingingSwitchEntity
# ---------------------------------------------------------------------------


def make_timer_ringing_switch(server=None, key=7, ringing=False):
    server = server or make_server()
    get_ringing = MagicMock(return_value=ringing)
    set_ringing = MagicMock()
    entity = TimerRingingSwitchEntity(
        server=server,
        key=key,
        name="Timer ringing",
        object_id="timer_ringing",
        get_ringing=get_ringing,
        set_ringing=set_ringing,
    )
    entity._get_ringing = get_ringing
    entity._set_ringing = set_ringing
    return entity


class TestTimerRingingSwitchEntity:
    def test_initial_state_synced_from_get_ringing(self):
        assert make_timer_ringing_switch(ringing=True)._switch_state is True

    def test_list_entities_names_the_switch_and_gives_it_an_icon(self):
        msgs = list(make_timer_ringing_switch(key=7).handle_message(ListEntitiesRequest()))
        assert len(msgs) == 1
        assert isinstance(msgs[0], ListEntitiesSwitchResponse)
        assert (msgs[0].key, msgs[0].name, msgs[0].object_id, msgs[0].icon) == (7, "Timer ringing", "timer_ringing", "mdi:timer-alert")

    def test_list_entities_is_not_internal_and_not_a_config_entity(self):
        msg = next(iter(make_timer_ringing_switch().handle_message(ListEntitiesRequest())))
        assert not msg.disabled_by_default
        assert msg.entity_category == 0

    def test_switch_command_calls_set_ringing(self):
        entity = make_timer_ringing_switch(key=7)
        list(entity.handle_message(SwitchCommandRequest(key=7, state=True)))
        entity._set_ringing.assert_called_once_with(True)

    def test_switch_command_off_calls_set_ringing_false(self):
        entity = make_timer_ringing_switch(key=7, ringing=True)
        list(entity.handle_message(SwitchCommandRequest(key=7, state=False)))
        entity._set_ringing.assert_called_once_with(False)

    def test_switch_command_for_another_key_is_ignored(self):
        entity = make_timer_ringing_switch(key=7)
        assert not list(entity.handle_message(SwitchCommandRequest(key=99, state=True)))
        entity._set_ringing.assert_not_called()

    def test_switch_command_answers_with_the_actual_state(self):
        entity = make_timer_ringing_switch(key=7, ringing=False)
        entity._get_ringing.return_value = False  # the alarm did not start, for example because it stopped again at once
        msgs = list(entity.handle_message(SwitchCommandRequest(key=7, state=True)))
        assert [(m.key, m.state) for m in msgs] == [(7, False)]

    def test_switch_command_answers_on_when_the_alarm_rings(self):
        entity = make_timer_ringing_switch(key=7, ringing=False)
        entity._set_ringing.side_effect = lambda _state: setattr(entity._get_ringing, "return_value", True)
        msgs = list(entity.handle_message(SwitchCommandRequest(key=7, state=True)))
        assert [(m.key, m.state) for m in msgs] == [(7, True)]

    def test_subscribe_states_reports_the_current_ringing_state(self):
        entity = make_timer_ringing_switch(key=7, ringing=False)
        entity._get_ringing.return_value = True
        msgs = list(entity.handle_message(SubscribeHomeAssistantStatesRequest()))
        assert [(type(m), m.key, m.state) for m in msgs] == [(SwitchStateResponse, 7, True)]

    def test_update_callbacks_replace_the_old_ones(self):
        entity = make_timer_ringing_switch(key=7)
        new_get, new_set = MagicMock(return_value=True), MagicMock()
        entity.update_get_ringing(new_get)
        entity.update_set_ringing(new_set)
        entity.sync_with_state()
        assert entity._switch_state is True
        list(entity.handle_message(SwitchCommandRequest(key=7, state=False)))
        new_set.assert_called_once_with(False)


# ---------------------------------------------------------------------------
# The timer of the switch
# ---------------------------------------------------------------------------


def _ringing_entity(state):
    entity = MagicMock()
    entity.state_message.return_value = "switch-state"
    state.timer_ringing_entity = entity
    return entity


def test_add_switch_timer_adds_a_timer_that_is_due_now():
    timers = add_switch_timer({}, 100.0)

    assert timers == {SWITCH_TIMER_ID: Timer(SWITCH_TIMER_ID, "", 0, TimerStatus.ACTIVE, 100.0, finishes_at=100.0)}
    assert due_timers(timers, 100.0) == (SWITCH_TIMER_ID,)


def test_add_switch_timer_replaces_an_earlier_switch_timer_and_keeps_the_others():
    old = Timer(SWITCH_TIMER_ID, "", 0, TimerStatus.FINISHED, 10.0, ended_at=10.0)
    other = Timer("t1", "pasta", 60, TimerStatus.ACTIVE, 50.0, finishes_at=110.0)

    timers = add_switch_timer({SWITCH_TIMER_ID: old, "t1": other}, 100.0)

    assert timers[SWITCH_TIMER_ID].status == TimerStatus.ACTIVE
    assert timers[SWITCH_TIMER_ID].finishes_at == 100.0
    assert timers["t1"] is other


def test_add_switch_timer_logs_the_timer(caplog):
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        add_switch_timer({}, 100.0)
    assert "Timer '0' added by the Timer ringing switch, it is due now" in caplog.text


def test_the_switch_timer_rings_like_a_finished_timer(tmp_path):
    state, alarm, _ = _alarm(tmp_path)

    assert alarm.add_switch_timer() is True

    assert alarm.ringing
    assert state.timers.ringing_timers() == (SWITCH_TIMER_ID,)
    assert state.stop_word_requests.active
    state.ducking.duck.assert_called_once_with(owner="timer")
    state.alarm_player.play.assert_called_once()
    assert state.alarm_player.play.call_args.args == (state.timer_finished_sound,)
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, SWITCH_DATA)]


def test_the_switch_timer_is_stored(tmp_path):
    state, alarm, _ = _alarm(tmp_path)

    alarm.add_switch_timer()

    assert [item["timer_id"] for item in state.preferences.timers] == [SWITCH_TIMER_ID]


def test_the_switch_timer_is_not_added_while_a_timer_rings(tmp_path, caplog):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))

    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.timers"):
        assert alarm.add_switch_timer() is False

    assert SWITCH_TIMER_ID not in state.timers.timers
    state.alarm_player.play.assert_called_once()
    assert "Timer ringing switch turned on, but a timer rings already" in caplog.text


def test_stop_ringing_ends_the_switch_timer(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.add_switch_timer()

    assert alarm.stop_ringing() is True
    clock.now += 5
    alarm.tick()

    assert not alarm.ringing
    assert not state.stop_word_requests.active
    state.alarm_player.stop.assert_called_once()
    state.ducking.unduck.assert_called_once_with(owner="timer")
    assert state.timers.timers[SWITCH_TIMER_ID].status == TimerStatus.FINISHED
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, SWITCH_DATA), (LVAEvent.IDLE, None)]


def test_the_stop_word_ends_the_switch_timer(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.add_switch_timer()

    state.stop_word_requests.handle_detection()

    assert not alarm.ringing


def test_the_switch_timer_stops_on_its_own_after_the_ring_limit(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.add_switch_timer()

    clock.now += state.timer_max_ring_seconds
    alarm.tick()

    assert not alarm.ringing
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, SWITCH_DATA), (LVAEvent.TIMER_AUTO_STOPPED, {"seconds": 10}), (LVAEvent.IDLE, None)]


def test_the_switch_timer_rings_again_after_a_restart(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.add_switch_timer()

    state.timers = TimerList.from_dicts(state.preferences.timers)
    clock.now += 60
    restarted = TimerAlarm(state, clock=clock)
    restarted.restore()

    assert restarted.ringing
    assert state.timers.ringing_timers() == (SWITCH_TIMER_ID,)


def test_the_switch_timer_is_shown_as_ringing_in_api_v2(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.add_switch_timer()

    summary = summarize_timers(state.timers.timers, clock.now)

    assert (summary.status, summary.remaining_time, summary.remaining_percentage) == ("ringing", 0, 0)
    assert [entry.id for entry in summary.timers] == [SWITCH_TIMER_ID]


def test_the_switch_state_is_sent_when_the_switch_timer_starts_and_ends(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    entity = _ringing_entity(state)
    state.broadcast = MagicMock()

    alarm.add_switch_timer()
    state.broadcast.assert_called_once_with(["switch-state"])
    entity.sync_with_state.assert_called()

    state.broadcast.reset_mock()
    alarm.stop_ringing()
    state.broadcast.assert_called_once_with(["switch-state"])


def test_the_switch_state_is_sent_when_a_timer_rings_and_when_it_stops(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    _ringing_entity(state)
    state.broadcast = MagicMock()

    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    assert state.broadcast.call_count == 1

    alarm.stop_ringing()
    assert state.broadcast.call_count == 2


def test_the_switch_state_is_sent_when_a_timer_stops_ringing_on_its_own(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    _ringing_entity(state)
    state.broadcast = MagicMock()

    clock.now += 10
    alarm.tick()

    assert not alarm.ringing
    state.broadcast.assert_called_once_with(["switch-state"])


def test_no_switch_state_is_sent_without_the_entity(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    state.broadcast = MagicMock()

    alarm.add_switch_timer()
    alarm.stop_ringing()

    state.broadcast.assert_not_called()


# ---------------------------------------------------------------------------
# Satellite
# ---------------------------------------------------------------------------


class TestTimerRingingSwitch:
    def test_the_switch_is_added_to_the_entities_with_name_and_icon(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        assert entity is not None and entity in sat.state.entities
        listed = next(iter(entity.handle_message(ListEntitiesRequest())))
        assert (listed.name, listed.object_id, listed.icon) == ("Timer ringing", "timer_ringing", "mdi:timer-alert")

    def test_the_switch_comes_after_the_other_entities_so_their_keys_stay(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        # Only entities added after the switch may follow it
        assert sat.state.entities[-2:] == [entity, sat.state.duck_volume_reduction_entity]
        assert entity.key == len(sat.state.entities) - 2

    def test_a_new_connection_reuses_the_switch(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        count = len(sat.state.entities)
        sensitivity_entities = ("WakeWord1SensitivityNumberEntity", "WakeWord2SensitivityNumberEntity", "StopWordSensitivityNumberEntity")
        with patch.multiple("linux_voice_assistant.satellite", **{name: MagicMock() for name in sensitivity_entities}):
            from linux_voice_assistant.satellite import VoiceSatelliteProtocol

            second = VoiceSatelliteProtocol(sat.state)
        assert sat.state.timer_ringing_entity is entity
        assert len(sat.state.entities) == count
        assert entity.server is second

    def test_the_switch_is_off_while_nothing_rings(self, tmp_path):
        sat = make_satellite(tmp_path)
        msgs = list(sat.state.timer_ringing_entity.handle_message(SubscribeHomeAssistantStatesRequest()))
        assert [m.state for m in msgs] == [False]

    def test_the_switch_is_on_while_a_timer_rings(self, tmp_path):
        sat = make_satellite(tmp_path)
        _ring(sat)
        msgs = list(sat.state.timer_ringing_entity.handle_message(SubscribeHomeAssistantStatesRequest()))
        assert [m.state for m in msgs] == [True]

    def test_turning_it_on_rings_the_switch_timer(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        msgs = list(sat.handle_message(SwitchCommandRequest(key=entity.key, state=True)))
        assert sat.timer_ringing is True
        assert sat.state.timers.ringing_timers() == (SWITCH_TIMER_ID,)
        assert [m.state for m in msgs] == [True]
        sat.state.alarm_player.play.assert_called_once()

    def test_turning_it_off_stops_the_ringing(self, tmp_path):
        sat = make_satellite(tmp_path)
        _ring(sat)
        entity = sat.state.timer_ringing_entity
        msgs = list(sat.handle_message(SwitchCommandRequest(key=entity.key, state=False)))
        assert sat.timer_ringing is False
        assert [m.state for m in msgs] == [False]

    def test_the_stop_word_turns_it_off(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.timer_alarm.add_switch_timer()
        sat.state.stop_word_requests.handle_detection()
        assert sat.timer_ringing is False
        assert sat.state.timer_ringing_entity._switch_state is False

    def test_the_stop_command_of_a_peripheral_turns_it_off(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.timer_alarm.add_switch_timer()
        sat.state.timer_alarm.stop_ringing()
        assert sat.state.timer_ringing_entity._switch_state is False

    def test_a_change_of_the_ringing_reaches_every_connection(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.connections.append(sat)
        sat.send_messages = MagicMock()
        sat.state.timer_alarm.add_switch_timer()
        sent = sat.send_messages.call_args.args[0]
        assert [(m.key, m.state) for m in sent] == [(sat.state.timer_ringing_entity.key, True)]
        sat.send_messages.reset_mock()
        sat.state.timer_alarm.stop_ringing()
        sent = sat.send_messages.call_args.args[0]
        assert [(m.key, m.state) for m in sent] == [(sat.state.timer_ringing_entity.key, False)]
