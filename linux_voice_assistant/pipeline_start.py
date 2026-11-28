"""
Request that starts a voice pipeline in Home Assistant.

Home Assistant applies the audio settings of the request to the microphone audio it receives
(noise suppression, auto gain and a volume multiplier on every sample). An unset field arrives as
the protobuf default, which for the volume multiplier is 0.0 and makes Home Assistant mute the audio.
LVA does its own audio processing (Mic Volume, WebRTC), so it asks for no processing on the server.
"""

from aioesphomeapi.api_pb2 import VoiceAssistantAudioSettings, VoiceAssistantRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module

NOISE_SUPPRESSION_LEVEL = 0
AUTO_GAIN_DBFS = 0
VOLUME_MULTIPLIER = 1.0


def pipeline_start_request(wake_word_phrase: str) -> VoiceAssistantRequest:
    """
    Build the request that starts a voice pipeline, with audio settings that leave the audio unchanged.
    :param wake_word_phrase: Name of the wake word that started the pipeline, empty if none did (button, peripheral).
    """
    audio_settings = VoiceAssistantAudioSettings(
        noise_suppression_level=NOISE_SUPPRESSION_LEVEL,
        auto_gain=AUTO_GAIN_DBFS,
        volume_multiplier=VOLUME_MULTIPLIER,
    )
    return VoiceAssistantRequest(start=True, wake_word_phrase=wake_word_phrase, audio_settings=audio_settings)
