"""Tests for linux_voice_assistant/pipeline_stop.py (what stopping the pipeline does in its phase)."""

import logging

from linux_voice_assistant.pipeline_stop import PipelineStop, pipeline_stop


def test_open_run_without_reply_is_aborted():
    assert pipeline_stop(run_requested=True, reply_started=False, follow_up_pending=False, listening_pending=False) == PipelineStop.ABORT_RUN


def test_open_run_with_a_reply_stops_the_playback():
    assert pipeline_stop(run_requested=True, reply_started=True, follow_up_pending=False, listening_pending=False) == PipelineStop.STOP_PLAYBACK


def test_pause_before_a_follow_up_skips_it():
    assert pipeline_stop(run_requested=False, reply_started=False, follow_up_pending=True, listening_pending=False) == PipelineStop.SKIP_FOLLOW_UP


def test_sound_before_listening_skips_listening():
    assert pipeline_stop(run_requested=False, reply_started=False, follow_up_pending=False, listening_pending=True) == PipelineStop.SKIP_LISTENING


def test_without_run_or_follow_up_the_playback_is_stopped():
    assert pipeline_stop(run_requested=False, reply_started=False, follow_up_pending=False, listening_pending=False) == PipelineStop.STOP_PLAYBACK


def test_decision_is_logged(caplog):
    with caplog.at_level(logging.DEBUG):
        pipeline_stop(run_requested=True, reply_started=False, follow_up_pending=False, listening_pending=False)

    assert "Stopping the pipeline: abort_run (run requested: True, reply started: False, follow-up pending: False, listening pending: False)" in caplog.text
