"""
Interface of the voice pipelines: what every variant offers its satellite. This module is not a variant itself.

A voice pipeline runs a conversation with Home Assistant from its start (wake word, button, announcement) to the end (reply played,
follow-up question, stop) and calls everything around it: players, ducking, stop word, timers and peripheral events. The satellite
only passes the messages of Home Assistant and the audio on to it.

Each variant (for example the standard pipeline in ``standard.py``) is a complete pipeline in its own module, so variants can
behave differently without affecting each other. Every variant implements :class:`VoicePipeline`; the satellite only uses these
members.
"""

from typing import TYPE_CHECKING, Dict, Iterable, Optional, Protocol, Union

from aioesphomeapi.model import VoiceAssistantEventType

if TYPE_CHECKING:
    from aioesphomeapi.api_pb2 import VoiceAssistantAnnounceRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
    from google.protobuf import message
    from pymicro_wakeword import MicroWakeWord
    from pyopen_wakeword import OpenWakeWord

    from ..models import DetectionResult


class MessageSender(Protocol):  # pylint: disable=too-few-public-methods
    """The connection to Home Assistant a pipeline sends its requests and audio through."""

    def send_messages(self, msgs: Iterable["message.Message"]) -> None:
        """Send messages to Home Assistant, from any thread."""


class VoicePipeline(Protocol):
    """A voice pipeline as the satellite uses it."""

    @property
    def active(self) -> bool:
        """True while a conversation runs, so wake words are ignored."""

    @property
    def announcing(self) -> bool:
        """True while a voice announcement of Home Assistant plays."""

    def wakeup(self, wake_word: Union["MicroWakeWord", "OpenWakeWord"], detection: Optional["DetectionResult"] = None) -> None:
        """
        Start a conversation after a wake word detection.
        :param wake_word: The detected wake word model.
        :param detection: Slot and score of the detection, None when unknown.
        """

    def start_listening(self) -> None:
        """Start a conversation without a wake word (button, peripheral)."""

    def stop_listening(self, by_button: bool = False) -> None:
        """End the conversation in any phase (stop word, peripherals). Ringing timers are not touched."""

    def handle_voice_event(self, event_type: VoiceAssistantEventType, data: Dict[str, str]) -> None:
        """
        Handle an event of the run in Home Assistant.
        :param event_type: Type of the event.
        :param data: Arguments of the event.
        """

    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:
        """
        Stream a chunk of microphone audio to Home Assistant while the pipeline listens.
        :param audio_chunk: Channel 0 after LVA's processing.
        :param audio_chunk_2: Channel 0 before LVA's processing, None if not available.
        """

    def announce(self, msg: "VoiceAssistantAnnounceRequest") -> None:
        """
        Play a voice announcement of Home Assistant, optionally followed by a conversation.
        :param msg: The announcement request.
        """

    def duck(self, owner: str = "conversation") -> None:
        """
        Duck the music and the timer alarm until every owner has called :meth:`unduck`.
        :param owner: Who ducks.
        """

    def unduck(self, owner: str = "conversation") -> None:
        """
        End the ducking of an owner.
        :param owner: The owner that called :meth:`duck`.
        """

    def mute(self) -> None:
        """Stop streaming and playback because the microphone was muted."""

    def reset(self) -> None:
        """Forget the conversation because the connection to Home Assistant was lost."""

    def end_after_last_disconnect(self, timer_ringing: bool) -> None:
        """
        Release ducking and stop playback after the last connection to Home Assistant was lost.
        :param timer_ringing: A timer rings and keeps its own ducking.
        """
