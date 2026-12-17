"""Unit tests for the voice pipelines in the satellite: feature flag, subscription, select "Voice pipeline", sensor and the running pipeline."""

import logging
from typing import Optional
from unittest.mock import MagicMock, patch

from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    ListEntitiesRequest,
    ListEntitiesSelectResponse,
    ListEntitiesTextSensorResponse,
    SelectCommandRequest,
    SelectStateResponse,
    SubscribeHomeAssistantStatesRequest,
    SubscribeVoiceAssistantRequest,
    TextSensorStateResponse,
    VoiceAssistantEventResponse,
    VoiceAssistantRequest,
)
from aioesphomeapi.model import EntityCategory, VoiceAssistantEventType, VoiceAssistantFeature, VoiceAssistantSubscriptionFlag

from linux_voice_assistant.models import DetectionResult
from linux_voice_assistant.pipeline import StandardPipeline
from linux_voice_assistant.pipeline.wake_word_verification import WakeWordVerificationPipeline
from tests.unit.conftest import make_satellite

WAKE_WORD_AUDIO_FLAGS = VoiceAssistantSubscriptionFlag.API_AUDIO | VoiceAssistantSubscriptionFlag.WAKE_WORD_AUDIO


def verifying_satellite(tmp_path, flags: Optional[int] = WAKE_WORD_AUDIO_FLAGS, choice: str = "second_verification"):
    sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": choice})
    sat.send_messages = MagicMock()
    list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=flags is not None, flags=flags or 0)))
    return sat


def voice_event(sat, event_type: VoiceAssistantEventType) -> None:
    list(sat.handle_message(VoiceAssistantEventResponse(event_type=event_type)))


def choose(sat, name: str) -> list:
    entity = sat.state.voice_pipeline_entity
    return list(entity.handle_message(SelectCommandRequest(key=entity.key, state=name)))


class TestFeatureFlag:
    def test_wake_word_audio_is_reported(self, tmp_path):
        sat = make_satellite(tmp_path)
        assert sat.supported_features & VoiceAssistantFeature.WAKE_WORD_AUDIO

    def test_not_reported_output_only(self, tmp_path):
        sat = make_satellite(tmp_path, state_overrides={"output_only": True})
        assert not sat.supported_features & VoiceAssistantFeature.WAKE_WORD_AUDIO


class TestSubscription:
    def test_flag_activates_second_verification(self, tmp_path):
        assert verifying_satellite(tmp_path).wake_word_audio_active

    def test_without_flag_it_is_off(self, tmp_path):
        assert not verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO).wake_word_audio_active

    def test_not_subscribed_it_is_off(self, tmp_path):
        assert not make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification"}).wake_word_audio_active

    def test_unsubscribe_ends_it(self, tmp_path):
        sat = verifying_satellite(tmp_path)

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=False)))

        assert not sat.wake_word_audio_active

    def test_subscribing_again_without_flag_ends_it(self, tmp_path):
        sat = verifying_satellite(tmp_path)

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)))

        assert not sat.wake_word_audio_active

    def test_standard_chosen_it_is_off(self, tmp_path):
        assert not verifying_satellite(tmp_path, choice="standard").wake_word_audio_active

    def test_output_only_it_is_off(self, tmp_path):
        sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification", "output_only": True})

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=WAKE_WORD_AUDIO_FLAGS)))

        assert not sat.wake_word_audio_active

    def test_disconnect_ends_it(self, tmp_path):
        sat = verifying_satellite(tmp_path)

        sat.connection_lost(None)

        assert not sat.wake_word_audio_active

    def test_subscription_is_logged(self, tmp_path, caplog):
        with caplog.at_level(logging.DEBUG):
            verifying_satellite(tmp_path)

        assert "Home Assistant subscribed to the voice assistant (flags 12, wake word audio requested)" in caplog.text


class TestSupportAppearsAtRuntime:
    def test_wake_word_audio_is_sent_after_home_assistant_subscribed_again(self, tmp_path):
        """Home Assistant unsubscribes and subscribes again with the flag when the Voice support app gets ready, without reconnecting."""
        sat = verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)
        sat.pipeline.handle_audio(b"\x01\x00" * 1024, b"\x02\x00" * 1024)

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=False)))
        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=WAKE_WORD_AUDIO_FLAGS)))
        for _ in range(50):
            sat.pipeline.handle_audio(b"\x01\x00" * 1024, b"\x02\x00" * 1024)
        detection = DetectionResult("okay_nabu", 0, 0.9, 0.5)
        with patch("linux_voice_assistant.pipeline.wake_word_verification.threading.Timer", MagicMock()):
            sat.pipeline.wakeup(MagicMock(wake_word="Okay Nabu"), detection)

        sent = [message for call in sat.send_messages.call_args_list for message in call.args[0]]
        start = next(message for message in sent if isinstance(message, VoiceAssistantRequest))
        assert isinstance(sat.pipeline, WakeWordVerificationPipeline)
        assert start.wake_word_id == "okay_nabu"
        assert start.wake_word_audio_bytes == 48000
        assert start.wake_word_audio_bytes2 == 48000


class TestPipelineSelection:
    def test_standard_pipeline_by_default(self, tmp_path):
        sat = make_satellite(tmp_path)

        assert sat.state.voice_pipeline == "standard"
        assert isinstance(sat.pipeline, StandardPipeline)

    def test_second_verification_while_requested(self, tmp_path):
        assert isinstance(verifying_satellite(tmp_path).pipeline, WakeWordVerificationPipeline)

    def test_second_verification_without_request_runs_standard(self, tmp_path):
        assert isinstance(verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO).pipeline, StandardPipeline)

    def test_incubator_runs_standard(self, tmp_path):
        assert isinstance(verifying_satellite(tmp_path, choice="incubator").pipeline, StandardPipeline)

    def test_choosing_standard_changes_the_pipeline(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        assert isinstance(sat.pipeline, WakeWordVerificationPipeline)

        choose(sat, "Standard")

        assert isinstance(sat.pipeline, StandardPipeline)

    def test_kept_while_a_conversation_runs(self, tmp_path):
        sat = verifying_satellite(tmp_path, choice="standard")
        sat.pipeline._pipeline_active = True

        choose(sat, "Second-verification")

        assert isinstance(sat.pipeline, StandardPipeline)

    def test_changed_when_the_conversation_ended(self, tmp_path):
        sat = verifying_satellite(tmp_path, choice="standard")
        standard = sat.pipeline
        standard._pipeline_active = True
        choose(sat, "Second-verification")

        standard._pipeline_active = False

        assert isinstance(sat.pipeline, WakeWordVerificationPipeline)

    def test_kept_while_a_run_is_open(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        verification = sat.pipeline
        voice_event(sat, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        verification._pipeline_active = False

        choose(sat, "Standard")

        assert sat.pipeline is verification

    def test_changed_after_the_run_ended(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        verification = sat.pipeline
        voice_event(sat, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        choose(sat, "Standard")

        # The run was rejected: the pipeline is idle, Home Assistant still ends the run
        verification._pipeline_active = False
        verification._run_aborted = True
        voice_event(sat, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

        assert isinstance(sat.pipeline, StandardPipeline)
        sat.state.tts_player.play.assert_not_called()

    def test_new_pipeline_starts_empty(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        verification = sat.pipeline
        verification.handle_audio(b"\x01\x00" * 160, b"\x02\x00" * 160)
        choose(sat, "Standard")
        assert isinstance(sat.pipeline, StandardPipeline)

        choose(sat, "Second-verification")

        assert sat.pipeline is verification
        assert verification._wake_word_audio == ()

    def test_disconnect_selects_the_standard_pipeline(self, tmp_path):
        sat = verifying_satellite(tmp_path)

        sat.connection_lost(None)

        assert isinstance(sat.pipeline, StandardPipeline)

    def test_pipeline_set_by_a_test_is_kept(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        replacement = MagicMock(active=False)

        sat.pipeline = replacement

        assert sat.pipeline is replacement

    def test_change_is_logged(self, tmp_path, caplog):
        with caplog.at_level(logging.DEBUG):
            verifying_satellite(tmp_path).pipeline  # pylint: disable=expression-not-assigned

        assert "Voice pipeline changed to Second-verification (chosen: second_verification)" in caplog.text


class TestVoicePipelineSelect:
    def test_select_is_created(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.voice_pipeline_entity

        listed = list(entity.handle_message(ListEntitiesRequest()))

        assert entity in sat.state.entities
        assert isinstance(listed[0], ListEntitiesSelectResponse)
        assert listed[0].name == "Voice pipeline"
        assert list(listed[0].options) == ["Standard", "Second-verification", "Incubator"]
        assert listed[0].entity_category == EntityCategory.CONFIG

    def test_shows_the_stored_choice(self, tmp_path):
        sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification"})
        entity = sat.state.voice_pipeline_entity

        assert list(entity.handle_message(SubscribeHomeAssistantStatesRequest())) == [SelectStateResponse(key=entity.key, state="Second-verification")]

    def test_choice_is_stored(self, tmp_path):
        sat = make_satellite(tmp_path)

        choose(sat, "Second-verification")

        assert sat.state.voice_pipeline == "second_verification"
        assert sat.state.preferences.voice_pipeline == "second_verification"
        assert sat.state.preferences_path.exists()

    def test_unknown_option_is_ignored(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)
        entity = sat.state.voice_pipeline_entity

        with caplog.at_level(logging.WARNING):
            answer = choose(sat, "Turbo")

        assert sat.state.voice_pipeline == "standard"
        assert answer == [SelectStateResponse(key=entity.key, state="Standard")]
        assert "Unknown voice pipeline 'Turbo' chosen in Home Assistant, keeping standard" in caplog.text

    def test_choosing_incubator_warns(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)

        with caplog.at_level(logging.WARNING):
            choose(sat, "Incubator")

        assert sat.state.voice_pipeline == "incubator"
        assert "Voice pipeline 'incubator' is not implemented yet, the standard pipeline runs instead" in caplog.text

    def test_reconnect_reuses_the_entities(self, tmp_path):
        sat = make_satellite(tmp_path)
        select = sat.state.voice_pipeline_entity
        sensor = sat.state.active_voice_pipeline_entity

        from linux_voice_assistant.satellite import VoiceSatelliteProtocol

        with (
            patch("linux_voice_assistant.satellite.WakeWord1SensitivityNumberEntity", MagicMock()),
            patch("linux_voice_assistant.satellite.WakeWord2SensitivityNumberEntity", MagicMock()),
            patch("linux_voice_assistant.satellite.StopWordSensitivityNumberEntity", MagicMock()),
        ):
            second = VoiceSatelliteProtocol(sat.state)

        assert second.state.voice_pipeline_entity is select
        assert second.state.active_voice_pipeline_entity is sensor
        assert sat.state.entities.count(select) == 1
        assert sat.state.entities.count(sensor) == 1
        assert select.server is second
        assert sensor.server is second


class TestActiveVoicePipelineSensor:
    def test_sensor_is_a_diagnostic_text_sensor(self, tmp_path):
        sat = make_satellite(tmp_path)
        entity = sat.state.active_voice_pipeline_entity

        listed = list(entity.handle_message(ListEntitiesRequest()))

        assert entity in sat.state.entities
        assert isinstance(listed[0], ListEntitiesTextSensorResponse)
        assert listed[0].name == "Active voice pipeline"
        assert listed[0].entity_category == EntityCategory.DIAGNOSTIC

    def test_shows_the_running_pipeline(self, tmp_path):
        sat = verifying_satellite(tmp_path)
        entity = sat.state.active_voice_pipeline_entity

        assert list(entity.handle_message(SubscribeHomeAssistantStatesRequest())) == [TextSensorStateResponse(key=entity.key, state="Second-verification")]

    def test_shows_the_error_for_the_incubator(self, tmp_path):
        sat = verifying_satellite(tmp_path, choice="incubator")
        entity = sat.state.active_voice_pipeline_entity

        assert entity.state_message() == TextSensorStateResponse(key=entity.key, state="ERROR (fallback to standard enabled)")
        assert isinstance(sat.pipeline, StandardPipeline)

    def test_choosing_incubator_sends_the_error(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.broadcast = MagicMock()

        choose(sat, "Incubator")

        entity = sat.state.active_voice_pipeline_entity
        sat.state.broadcast.assert_called_with([TextSensorStateResponse(key=entity.key, state="ERROR (fallback to standard enabled)")])

    def test_change_is_sent_to_home_assistant(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.broadcast = MagicMock()
        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=WAKE_WORD_AUDIO_FLAGS)))

        choose(sat, "Second-verification")

        entity = sat.state.active_voice_pipeline_entity
        sat.state.broadcast.assert_called_with([TextSensorStateResponse(key=entity.key, state="Second-verification")])

    def test_error_while_home_assistant_does_not_ask(self, tmp_path, caplog):
        with caplog.at_level(logging.WARNING):
            sat = verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)
        entity = sat.state.active_voice_pipeline_entity

        assert entity.state_message() == TextSensorStateResponse(key=entity.key, state="ERROR (fallback to standard enabled)")
        assert isinstance(sat.pipeline, StandardPipeline)
        assert "Voice pipeline second_verification is chosen, but Home Assistant does not ask for wake word audio (flags 4, output only False): the standard pipeline runs" in caplog.text

    def test_error_is_sent_and_logged_once(self, tmp_path, caplog):
        sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification"})
        sat.state.broadcast = MagicMock()

        with caplog.at_level(logging.WARNING):
            list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)))
            sat.pipeline  # pylint: disable=pointless-statement
            sat.pipeline  # pylint: disable=pointless-statement

        entity = sat.state.active_voice_pipeline_entity
        sat.state.broadcast.assert_called_once_with([TextSensorStateResponse(key=entity.key, state="ERROR (fallback to standard enabled)")])
        assert caplog.text.count("does not ask for wake word audio") == 1

    def test_error_ends_when_standard_is_chosen(self, tmp_path):
        sat = verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)
        sat.state.broadcast = MagicMock()

        choose(sat, "Standard")

        entity = sat.state.active_voice_pipeline_entity
        sat.state.broadcast.assert_called_with([TextSensorStateResponse(key=entity.key, state="Standard")])

    def test_error_ends_when_home_assistant_asks(self, tmp_path):
        sat = verifying_satellite(tmp_path, flags=VoiceAssistantSubscriptionFlag.API_AUDIO)

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=WAKE_WORD_AUDIO_FLAGS)))

        entity = sat.state.active_voice_pipeline_entity
        assert entity.state_message() == TextSensorStateResponse(key=entity.key, state="Second-verification")

    def test_error_output_only(self, tmp_path):
        sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification", "output_only": True})

        list(sat.handle_message(SubscribeVoiceAssistantRequest(subscribe=True, flags=WAKE_WORD_AUDIO_FLAGS)))

        entity = sat.state.active_voice_pipeline_entity
        assert entity.state_message() == TextSensorStateResponse(key=entity.key, state="ERROR (fallback to standard enabled)")

    def test_standard_before_home_assistant_subscribed(self, tmp_path):
        sat = make_satellite(tmp_path, state_overrides={"voice_pipeline": "second_verification"})
        entity = sat.state.active_voice_pipeline_entity

        assert entity.state_message() == TextSensorStateResponse(key=entity.key, state="Standard")
