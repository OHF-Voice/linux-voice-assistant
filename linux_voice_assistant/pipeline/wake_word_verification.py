"""
Voice pipeline with wake word verification by Home Assistant (Voice support app, PR #549).

On a detection it sends the audio before the wake word with the start request, so Home Assistant can accept or reject
the wake word, and it ducks only once the wake word is accepted.

Placeholder: not implemented and not used yet. The satellite will use it while Home Assistant asks for the wake word audio and the switch "Wake word verification" is on,
changed only between conversations. When it is built, this module becomes a complete copy of
``standard.py`` with its own changes (see ``interface.py``); until then every member raises :class:`NotImplementedError`.
"""

from typing import TYPE_CHECKING, Dict, Optional, Union

from aioesphomeapi.model import VoiceAssistantEventType

from .interface import MessageSender

if TYPE_CHECKING:
    from aioesphomeapi.api_pb2 import VoiceAssistantAnnounceRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    from pymicro_wakeword import MicroWakeWord
    from pyopen_wakeword import OpenWakeWord

    from ..models import DetectionResult, ServerState

_NOT_IMPLEMENTED = "The wake word verification pipeline is not implemented yet"


class WakeWordVerificationPipeline:
    """The wake word verification pipeline, a placeholder that implements :class:`VoicePipeline` without behavior."""

    def __init__(self, state: "ServerState", connection: MessageSender) -> None:
        """
        Create the pipeline of one connection to Home Assistant.
        :param state: State of LVA, shared by all connections.
        :param connection: The connection the pipeline sends its requests and audio through.
        """
        self.state = state
        self._connection = connection

    @property
    def active(self) -> bool:
        """True while a conversation runs, so wake words are ignored."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    @property
    def announcing(self) -> bool:
        """True while a voice announcement of Home Assistant plays."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def wakeup(self, wake_word: Union["MicroWakeWord", "OpenWakeWord"], detection: Optional["DetectionResult"] = None) -> None:
        """
        Start a conversation after a wake word detection.
        :param wake_word: The detected wake word model.
        :param detection: Slot and score of the detection, None when unknown.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def start_listening(self) -> None:
        """Start a conversation without a wake word (button, peripheral)."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def stop_listening(self) -> None:
        """End the conversation in any phase. Ringing timers are not touched."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def handle_voice_event(self, event_type: VoiceAssistantEventType, data: Dict[str, str]) -> None:
        """
        Handle an event of the run in Home Assistant.
        :param event_type: Type of the event.
        :param data: Arguments of the event.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:
        """
        Stream a chunk of microphone audio to Home Assistant while the pipeline listens.
        :param audio_chunk: Channel 0 after LVA's processing.
        :param audio_chunk_2: Channel 0 before LVA's processing, None if not available.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def announce(self, msg: "VoiceAssistantAnnounceRequest") -> None:
        """
        Play a voice announcement of Home Assistant, optionally followed by a conversation.
        :param msg: The announcement request.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def duck(self, owner: str = "conversation") -> None:
        """
        Duck the music and the timer alarm until every owner has called :meth:`unduck`.
        :param owner: Who ducks.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def unduck(self, owner: str = "conversation") -> None:
        """
        End the ducking of an owner.
        :param owner: The owner that called :meth:`duck`.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def mute(self) -> None:
        """Stop streaming and playback because the microphone was muted."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def reset(self) -> None:
        """Forget the conversation because the connection to Home Assistant was lost."""
        raise NotImplementedError(_NOT_IMPLEMENTED)

    def end_after_last_disconnect(self, timer_ringing: bool) -> None:
        """
        Release ducking and stop playback after the last connection to Home Assistant was lost.
        :param timer_ringing: A timer rings and keeps its own ducking.
        """
        raise NotImplementedError(_NOT_IMPLEMENTED)
