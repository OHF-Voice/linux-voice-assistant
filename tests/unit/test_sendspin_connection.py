"""Tests for the connection state of the Sendspin control socket."""

from linux_voice_assistant.sendspin.connection import ConnectionChange, SendspinConnection, poll_interval, update_connection


def test_first_check_that_reaches_the_socket_connects():
    connection, change = update_connection(SendspinConnection(), reachable=True, now=5.0)
    assert connection == SendspinConnection(connected=True)
    assert change == ConnectionChange.CONNECTED


def test_first_check_that_fails_is_lost():
    connection, change = update_connection(SendspinConnection(), reachable=False, now=5.0)
    assert connection == SendspinConnection(connected=False, unreachable_since=5.0)
    assert change == ConnectionChange.LOST


def test_connected_socket_stays_connected():
    _, change = update_connection(SendspinConnection(connected=True), reachable=True, now=5.0)
    assert change == ConnectionChange.NONE


def test_connected_socket_that_fails_is_lost():
    connection, change = update_connection(SendspinConnection(connected=True), reachable=False, now=7.0)
    assert connection == SendspinConnection(connected=False, unreachable_since=7.0)
    assert change == ConnectionChange.LOST


def test_lost_socket_keeps_the_time_of_the_first_failure():
    lost = SendspinConnection(connected=False, unreachable_since=7.0)
    connection, change = update_connection(lost, reachable=False, now=20.0)
    assert connection == lost
    assert change == ConnectionChange.STILL_LOST


def test_lost_socket_that_answers_again_connects():
    connection, change = update_connection(SendspinConnection(connected=False, unreachable_since=7.0), reachable=True, now=20.0)
    assert connection == SendspinConnection(connected=True)
    assert change == ConnectionChange.CONNECTED


def test_poll_interval_is_one_second_while_connected_or_unchecked():
    assert poll_interval(SendspinConnection(), now=1000.0) == 1.0
    assert poll_interval(SendspinConnection(connected=True), now=1000.0) == 1.0


def test_poll_interval_slows_down_while_unreachable():
    lost = SendspinConnection(connected=False, unreachable_since=1000.0)
    for elapsed, interval in ((10, 1.0), (30, 5.0), (120, 30.0), (600, 60.0), (5000, 60.0)):
        assert poll_interval(lost, now=1000.0 + elapsed) == interval
