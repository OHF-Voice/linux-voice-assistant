"""Decisions in the life of a call with the Voice Incubator app. Nothing here touches a socket, a clock or a thread."""

from enum import Enum
from typing import Collection, Optional

from .protocol import Hangup


class Refusal(Enum):
    """Why a wake word or a button does not open a call."""

    NO_APP = "no Voice Incubator app is connected"
    IN_CALL = "a call is already open"
    MUTED = "the microphone is muted"


def refusal_to_start(connected: bool, in_call: bool, muted: bool) -> Optional[Refusal]:
    """
    Whether a call can be opened now.
    :param connected: The app is connected.
    :param in_call: A call is open.
    :param muted: The microphone is muted.
    :return: What stands in the way, None if the call can start.
    """
    if in_call:
        return Refusal.IN_CALL
    if muted:
        return Refusal.MUTED
    if not connected:
        return Refusal.NO_APP
    return None


def reopens_microphone(hangup: Hangup, muted: bool) -> bool:
    """
    Whether a ``HANGUP`` is followed by a call without a wake word, for the answer to a question of the app.
    :param hangup: The hang-up.
    :param muted: The microphone is muted.
    """
    return hangup.listen and not muted


def accepted_output_rate(requested: int, offered: Collection[int]) -> bool:
    """
    Whether ``AUDIO_OUT`` may be switched to a rate the app asked for with ``CONFIG``.
    :param requested: The rate the app asked for.
    :param offered: The rates the satellite offered in its ``HELLO``.
    """
    return requested in offered
