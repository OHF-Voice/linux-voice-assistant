"""
Decide what stopping the voice pipeline has to do in its current phase.

A stop (stop word, ``stop_pipeline`` of the peripheral API version 1, ``listening_stop`` of version 2) can arrive in every phase
of a conversation. While a reply or a sound plays, stopping the assistant player is enough, because its done callback finishes
the conversation. While LVA listens or Home Assistant is thinking nothing plays with a callback, so the run in Home Assistant has
to be aborted and the conversation finished by the caller. The same applies to the pause before a follow-up question and to a
sound that plays before listening starts. The caller finishes these stops with the pipeline ended sound.
"""

import logging
from enum import Enum

_LOGGER = logging.getLogger(__name__)


class PipelineStop(str, Enum):
    """What stopping the pipeline does."""

    ABORT_RUN = "abort_run"
    """A run in Home Assistant is open and has no spoken reply yet: abort it and finish the conversation."""

    SKIP_FOLLOW_UP = "skip_follow_up"
    """The pause before listening for the answer to a follow-up question: skip the follow-up and finish the conversation."""

    SKIP_LISTENING = "skip_listening"
    """A sound plays before listening starts (wake or follow-up sound): do not listen and finish the conversation."""

    STOP_PLAYBACK = "stop_playback"
    """Anything else: stop the assistant player, whose done callback finishes the conversation."""


def pipeline_stop(run_requested: bool, reply_started: bool, follow_up_pending: bool, listening_pending: bool) -> PipelineStop:
    """
    Choose what stopping the pipeline does in the current phase.
    :param run_requested: LVA asked Home Assistant to start a run and the run has not ended yet.
    :param reply_started: The spoken reply of that run is already playing.
    :param follow_up_pending: LVA waits before listening for the answer to a follow-up question.
    :param listening_pending: A sound plays and listening starts when it has finished.
    """
    if run_requested and not reply_started:
        stop = PipelineStop.ABORT_RUN
    elif follow_up_pending:
        stop = PipelineStop.SKIP_FOLLOW_UP
    elif listening_pending:
        stop = PipelineStop.SKIP_LISTENING
    else:
        stop = PipelineStop.STOP_PLAYBACK
    _LOGGER.debug(
        "Stopping the pipeline: %s (run requested: %s, reply started: %s, follow-up pending: %s, listening pending: %s)",
        stop.value,
        run_requested,
        reply_started,
        follow_up_pending,
        listening_pending,
    )
    return stop
