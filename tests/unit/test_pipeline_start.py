"""Tests for the request that starts a voice pipeline."""

from aioesphomeapi.model import VoiceAssistantAudioSettings, VoiceAssistantCommand

from linux_voice_assistant.pipeline_start import pipeline_start_request


def test_request_starts_a_pipeline_with_the_wake_word_phrase():
    request = pipeline_start_request("Okay Nabu")

    assert request.start
    assert request.wake_word_phrase == "Okay Nabu"


def test_request_has_an_empty_phrase_without_a_wake_word():
    assert pipeline_start_request("").wake_word_phrase == ""


def test_audio_settings_are_sent_explicitly():
    # Unset audio settings arrive as volume multiplier 0.0, which makes Home Assistant mute the audio
    request = pipeline_start_request("Okay Nabu")

    assert request.HasField("audio_settings")
    assert request.audio_settings.volume_multiplier == 1.0
    assert request.audio_settings.noise_suppression_level == 0
    assert request.audio_settings.auto_gain == 0


def test_home_assistant_receives_audio_settings_that_leave_the_audio_unchanged():
    # Home Assistant reads the request through aioesphomeapi
    command = VoiceAssistantCommand.from_pb(pipeline_start_request("Okay Nabu"))

    assert command.audio_settings == VoiceAssistantAudioSettings(noise_suppression_level=0, auto_gain=0, volume_multiplier=1.0)
