"""
Connection state of the Sendspin control socket, as the status loop of :class:`~.player.SendspinPlayer` sees it.

Only the status loop checks the socket and updates this state. The commands (duck, play, volume, ...) read it first and
do not try the socket while it is not connected. Kept apart from the player so the decisions (state transition, poll
interval) are plain functions without sockets or threads.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

POLL_INTERVAL_SECONDS = 1.0
# (unreachable for at least this many seconds, poll interval in seconds), longest first
UNREACHABLE_POLL_STEPS = ((600.0, 60.0), (120.0, 30.0), (30.0, 5.0))


class ConnectionChange(Enum):
    """What a check of the control socket changed."""

    NONE = "none"
    """Reachable as before."""

    CONNECTED = "connected"
    """Reachable for the first time or again."""

    LOST = "lost"
    """Not reachable for the first time (also at startup) or no longer."""

    STILL_LOST = "still_lost"
    """Not reachable as before."""


@dataclass(frozen=True)
class SendspinConnection:
    """
    Connection state of the control socket.
    :param connected: True after the last check reached the socket, False after it did not, None before the first check.
    :param unreachable_since: Monotonic time of the first failed check in a row, None while connected or not checked yet.
    """

    connected: Optional[bool] = None
    unreachable_since: Optional[float] = None


def update_connection(connection: SendspinConnection, reachable: bool, now: float) -> Tuple[SendspinConnection, ConnectionChange]:
    """
    Apply the result of one check of the control socket.
    :param connection: The state before the check.
    :param reachable: Whether the check reached the socket.
    :param now: Monotonic time of the check.
    :return: The new state and what changed, so the caller logs only the transitions.
    """
    if reachable:
        change = ConnectionChange.NONE if connection.connected else ConnectionChange.CONNECTED
        return SendspinConnection(connected=True), change

    if connection.connected is False:
        return connection, ConnectionChange.STILL_LOST

    return SendspinConnection(connected=False, unreachable_since=now), ConnectionChange.LOST


def poll_interval(connection: SendspinConnection, now: float) -> float:
    """
    Seconds until the next check: the longer the socket is unreachable, the less often it is tried.
    :param connection: The current state.
    :param now: Monotonic time.
    """
    if connection.unreachable_since is None:
        return POLL_INTERVAL_SECONDS

    unreachable_for = now - connection.unreachable_since
    for threshold, interval in UNREACHABLE_POLL_STEPS:
        if unreachable_for >= threshold:
            return interval

    return POLL_INTERVAL_SECONDS
