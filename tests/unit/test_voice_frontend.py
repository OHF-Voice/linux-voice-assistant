"""Unit tests for voice_frontend(), which decides who takes the microphone audio."""

from unittest.mock import MagicMock

from linux_voice_assistant.voice_frontend import voice_frontend
from tests.unit.conftest import make_state


class TestVoiceFrontend:
    def test_without_a_satellite_there_is_nobody(self, tmp_path):
        state = make_state(tmp_path)
        assert state.satellite is None and state.incubator is None
        assert voice_frontend(state) is None

    def test_the_pipeline_of_the_connection_to_home_assistant(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        assert voice_frontend(state) is state.satellite.pipeline

    def test_a_satellite_that_has_no_pipeline_yet_is_nobody(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock(spec=[])
        assert voice_frontend(state) is None

    def test_the_pipeline_is_looked_up_on_every_call(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        first = state.satellite.pipeline
        state.satellite.pipeline = MagicMock()
        assert voice_frontend(state) is not first

    def test_the_incubator_satellite_when_that_mode_runs(self, tmp_path):
        state = make_state(tmp_path)
        state.incubator = MagicMock()
        assert voice_frontend(state) is state.incubator

    def test_the_incubator_wins_over_a_satellite(self, tmp_path):
        state = make_state(tmp_path)
        state.satellite = MagicMock()
        state.incubator = MagicMock()
        assert voice_frontend(state) is state.incubator
