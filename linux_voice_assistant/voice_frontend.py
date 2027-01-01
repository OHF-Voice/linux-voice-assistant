"""What the audio thread hands the microphone to: the voice pipeline of Home Assistant, or the Voice Incubator satellite."""

from typing import TYPE_CHECKING, Optional, Protocol, Union

if TYPE_CHECKING:
    from pymicro_wakeword import MicroWakeWord
    from pyopen_wakeword import OpenWakeWord

    from .models import DetectionResult, ServerState


class VoiceFrontend(Protocol):
    """The part of a voice pipeline that ``process_audio()`` in the audio thread uses."""

    @property
    def active(self) -> bool:
        """True while the wake words are not listened for."""

    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:
        """
        Take a chunk of microphone audio, before the wake words look at it.
        :param audio_chunk: Channel 0 after LVA's processing.
        :param audio_chunk_2: Channel 0 before any processing.
        """

    def wakeup(self, wake_word: "Union[MicroWakeWord, OpenWakeWord]", detection: "Optional[DetectionResult]" = None) -> None:
        """
        A wake word was detected.
        :param wake_word: The wake word model that fired.
        :param detection: Slot and score of the detection.
        """


def voice_frontend(state: "ServerState") -> Optional[VoiceFrontend]:
    """
    The one that takes the microphone audio right now.
    :param state: Shared server state.
    :return: The Voice Incubator satellite when that mode runs, otherwise the voice pipeline of the connection to Home Assistant, None without one.
    """
    if state.incubator is not None:
        return state.incubator
    # A satellite still in its __init__ has no pipeline yet
    return getattr(state.satellite, "pipeline", None)
