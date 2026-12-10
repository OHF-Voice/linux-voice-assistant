"""Unit tests for the choice of the voice pipeline (pipeline/choice.py)."""

import logging

import pytest

from linux_voice_assistant.pipeline.choice import (
    FALLBACK_LABEL,
    PipelineChoice,
    active_pipeline_label,
    pipeline_choice_from_name,
    pipeline_options,
    running_pipeline,
    stored_pipeline_choice,
    warn_if_placeholder,
)


class TestOptions:
    def test_options_in_order(self):
        assert pipeline_options() == ["Standard", "Second-verification"]

    def test_values(self):
        assert [choice.value for choice in PipelineChoice] == ["standard", "second_verification", "incubator"]


class TestChoiceFromName:
    @pytest.mark.parametrize("name", ["second_verification", "Second-verification"])
    def test_value_and_display_name(self, name):
        assert pipeline_choice_from_name(name) == PipelineChoice.SECOND_VERIFICATION

    def test_unknown_name(self):
        assert pipeline_choice_from_name("Turbo") is None


class TestStoredChoice:
    def test_stored_value_without_option(self):
        assert stored_pipeline_choice("second_verification", None) == PipelineChoice.SECOND_VERIFICATION

    def test_option_overrides_the_stored_value(self, caplog):
        with caplog.at_level(logging.DEBUG):
            choice = stored_pipeline_choice("second_verification", "standard")

        assert choice == PipelineChoice.STANDARD
        assert "Voice pipeline set to standard by --voice-pipeline (stored: second_verification)" in caplog.text

    def test_unknown_stored_value_falls_back_to_standard(self, caplog):
        with caplog.at_level(logging.WARNING):
            choice = stored_pipeline_choice("turbo", None)

        assert choice == PipelineChoice.STANDARD
        assert "Unknown voice pipeline 'turbo' in the preferences, using standard" in caplog.text

    @pytest.mark.parametrize("stored, option", [("standard", "incubator"), ("incubator", None)])
    def test_incubator_warns_and_becomes_standard(self, caplog, stored, option):
        with caplog.at_level(logging.WARNING):
            choice = stored_pipeline_choice(stored, option)

        assert choice == PipelineChoice.STANDARD
        assert "Voice pipeline 'incubator' is not implemented yet, the standard pipeline runs instead" in caplog.text


class TestRunningPipeline:
    def test_second_verification_while_requested(self):
        assert running_pipeline(PipelineChoice.SECOND_VERIFICATION, wake_word_audio_requested=True, output_only=False) == PipelineChoice.SECOND_VERIFICATION

    def test_second_verification_without_request_runs_standard(self):
        assert running_pipeline(PipelineChoice.SECOND_VERIFICATION, wake_word_audio_requested=False, output_only=False) == PipelineChoice.STANDARD

    def test_second_verification_output_only_runs_standard(self):
        assert running_pipeline(PipelineChoice.SECOND_VERIFICATION, wake_word_audio_requested=True, output_only=True) == PipelineChoice.STANDARD

    @pytest.mark.parametrize("choice", [PipelineChoice.STANDARD, PipelineChoice.INCUBATOR])
    def test_others_run_standard(self, choice):
        assert running_pipeline(choice, wake_word_audio_requested=True, output_only=False) == PipelineChoice.STANDARD


SV = PipelineChoice.SECOND_VERIFICATION
STD = PipelineChoice.STANDARD


class TestActivePipelineLabel:
    def test_second_verification_in_use(self):
        assert active_pipeline_label(SV, SV, subscription_flags_known=True, wake_word_audio_requested=True, output_only=False) == "Second-verification"

    def test_standard_chosen(self):
        assert active_pipeline_label(STD, STD, subscription_flags_known=True, wake_word_audio_requested=False, output_only=False) == "Standard"

    def test_error_while_home_assistant_does_not_ask(self):
        assert active_pipeline_label(SV, STD, subscription_flags_known=True, wake_word_audio_requested=False, output_only=False) == FALLBACK_LABEL
        assert FALLBACK_LABEL == "ERROR (fallback to standard enabled)"

    def test_error_output_only(self):
        assert active_pipeline_label(SV, STD, subscription_flags_known=True, wake_word_audio_requested=True, output_only=True) == FALLBACK_LABEL

    def test_standard_before_home_assistant_subscribed(self):
        assert active_pipeline_label(SV, STD, subscription_flags_known=False, wake_word_audio_requested=False, output_only=False) == "Standard"

    def test_standard_while_the_change_waits_for_the_conversation(self):
        assert active_pipeline_label(SV, STD, subscription_flags_known=True, wake_word_audio_requested=True, output_only=False) == "Standard"

    @pytest.mark.parametrize("known", [True, False])
    def test_error_for_the_incubator(self, known):
        assert active_pipeline_label(PipelineChoice.INCUBATOR, STD, subscription_flags_known=known, wake_word_audio_requested=True, output_only=False) == FALLBACK_LABEL


class TestPlaceholderWarning:
    def test_no_warning_for_implemented_pipelines(self, caplog):
        with caplog.at_level(logging.WARNING):
            warn_if_placeholder(PipelineChoice.STANDARD)
            warn_if_placeholder(PipelineChoice.SECOND_VERIFICATION)

        assert caplog.text == ""
