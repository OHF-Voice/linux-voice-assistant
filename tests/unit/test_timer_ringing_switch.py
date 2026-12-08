"""Tests for the "Timer ringing" switch: the entity, the alarm started by hand and the wiring in the satellite."""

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

from .conftest import make_satellite
from .test_timers import CANCELLED, FINISHED, _alarm, _alarm_event, _data, _emitted

MANUAL_DATA = {"id": "", "name": "", "total_seconds": 0, "seconds_left": 0}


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
# TimerAlarm: ringing by hand
# ---------------------------------------------------------------------------


def _ringing_entity(state):
    entity = MagicMock()
    entity.state_message.return_value = "switch-state"
    state.timer_ringing_entity = entity
    return entity


def test_ringing_by_hand_rings_without_a_timer(tmp_path):
    state, alarm, _ = _alarm(tmp_path)

    assert alarm.start_ringing_manually() is True

    assert alarm.ringing
    assert not state.timers.ringing_timers()
    assert state.stop_word_requests.active
    state.music_player.duck.assert_called_once_with(owner="timer")
    state.alarm_player.play.assert_called_once()
    assert state.alarm_player.play.call_args.args == (state.timer_finished_sound,)


def test_ringing_by_hand_while_ringing_does_nothing(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))

    assert alarm.start_ringing_manually() is False

    state.alarm_player.play.assert_called_once()
    state.music_player.duck.assert_called_once_with(owner="timer")


def test_ringing_by_hand_survives_the_countdown(tmp_path):
    _, alarm, clock = _alarm(tmp_path)
    alarm.start_ringing_manually()
    clock.now += 5
    alarm.tick()

    assert alarm.ringing


def test_stop_ringing_ends_the_ringing_by_hand(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.start_ringing_manually()

    assert alarm.stop_ringing() is True

    assert not alarm.ringing
    assert not state.stop_word_requests.active
    state.alarm_player.stop.assert_called_once()
    state.music_player.unduck.assert_called_once_with(owner="timer")
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, MANUAL_DATA), (LVAEvent.IDLE, None)]


def test_the_stop_word_ends_the_ringing_by_hand(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.start_ringing_manually()

    state.stop_word_requests.handle_detection()

    assert not alarm.ringing


def test_ringing_by_hand_does_not_ring_again_after_it_was_stopped(tmp_path):
    _, alarm, clock = _alarm(tmp_path)
    alarm.start_ringing_manually()
    alarm.stop_ringing()
    clock.now += 5
    alarm.tick()

    assert not alarm.ringing


def test_ringing_by_hand_stops_on_its_own_after_the_maximum_time(tmp_path, caplog):
    state, alarm, clock = _alarm(tmp_path)
    alarm.start_ringing_manually()
    clock.now += 9
    alarm.tick()
    assert alarm.ringing

    clock.now += 1
    with caplog.at_level(logging.INFO, logger="linux_voice_assistant.timers"):
        alarm.tick()

    assert not alarm.ringing
    assert "Alarm started by hand auto-stopped after 10 seconds (max=10)" in caplog.text
    state.music_player.unduck.assert_called_once_with(owner="timer")
    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, MANUAL_DATA), (LVAEvent.IDLE, None)]


def test_a_timer_that_finishes_while_ringing_by_hand_rings_without_a_second_sound(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.start_ringing_manually()
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))

    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, MANUAL_DATA), (LVAEvent.TIMER_RINGING, _data(seconds_left=0))]
    state.alarm_player.play.assert_called_once()
    alarm.stop_ringing()
    assert not alarm.ringing
    assert not state.timers.ringing_timers()


def test_the_ringing_by_hand_goes_on_when_the_timer_stops_ringing(tmp_path):
    _, alarm, _ = _alarm(tmp_path)
    alarm.start_ringing_manually()
    alarm.handle_event(_alarm_event(FINISHED, seconds_left=0))
    alarm.handle_event(_alarm_event(CANCELLED))

    assert alarm.ringing


def test_the_switch_state_is_sent_when_the_ringing_starts_and_ends(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    entity = _ringing_entity(state)
    state.broadcast = MagicMock()

    alarm.start_ringing_manually()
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


def test_the_switch_state_is_sent_when_the_ringing_stops_on_its_own(tmp_path):
    state, alarm, clock = _alarm(tmp_path)
    _ringing_entity(state)
    alarm.start_ringing_manually()
    state.broadcast = MagicMock()

    clock.now += 10
    alarm.tick()

    state.broadcast.assert_called_once_with(["switch-state"])


def test_no_switch_state_is_sent_without_the_entity(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    state.broadcast = MagicMock()

    alarm.start_ringing_manually()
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
        assert sat.state.entities[-1] is entity
        assert entity.key == len(sat.state.entities) - 1

    def test_a_new_connection_reuses_the_switch(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        count = len(sat.state.entities)
        with (
            patch("linux_voice_assistant.satellite.WakeWord1SensitivityNumberEntity", MagicMock()),
            patch("linux_voice_assistant.satellite.WakeWord2SensitivityNumberEntity", MagicMock()),
            patch("linux_voice_assistant.satellite.StopWordSensitivityNumberEntity", MagicMock()),
        ):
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

    def test_turning_it_on_rings_without_a_finished_timer(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.timer_ringing_entity
        msgs = list(sat.handle_message(SwitchCommandRequest(key=entity.key, state=True)))
        assert sat.timer_ringing is True
        assert not sat.state.timers.ringing_timers()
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
        sat.state.timer_alarm.start_ringing_manually()
        sat.state.stop_word_requests.handle_detection()
        assert sat.timer_ringing is False
        assert sat.state.timer_ringing_entity._switch_state is False

    def test_the_stop_command_of_a_peripheral_turns_it_off(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.timer_alarm.start_ringing_manually()
        sat.state.timer_alarm.stop_ringing()
        assert sat.state.timer_ringing_entity._switch_state is False

    def test_a_change_of_the_ringing_reaches_every_connection(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.connections.append(sat)
        sat.send_messages = MagicMock()
        sat.state.timer_alarm.start_ringing_manually()
        sent = sat.send_messages.call_args.args[0]
        assert [(m.key, m.state) for m in sent] == [(sat.state.timer_ringing_entity.key, True)]
        sat.send_messages.reset_mock()
        sat.state.timer_alarm.stop_ringing()
        sent = sat.send_messages.call_args.args[0]
        assert [(m.key, m.state) for m in sent] == [(sat.state.timer_ringing_entity.key, False)]


def test_ringing_by_hand_sends_timer_ringing_to_the_peripherals(tmp_path):
    state, alarm, _ = _alarm(tmp_path)

    alarm.start_ringing_manually()

    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, MANUAL_DATA)]


def test_ringing_by_hand_while_ringing_sends_no_second_event(tmp_path):
    state, alarm, _ = _alarm(tmp_path)
    alarm.start_ringing_manually()
    alarm.start_ringing_manually()

    assert _emitted(state) == [(LVAEvent.TIMER_RINGING, MANUAL_DATA)]
