"""What the events of the Voice Incubator app mean for the peripherals of LVA (LEDs, screens)."""

from typing import Any, Dict, List, Optional, Tuple

from ..peripheral_api import LVAEvent
from .protocol import AppEvent

PeripheralEvent = Tuple[LVAEvent, Optional[Dict[str, Any]]]


def peripheral_events(event: AppEvent) -> List[PeripheralEvent]:
    """
    The peripheral events for an ``EVENT`` of the app.
    :param event: The event as the app sent it.
    :return: What to emit, in order. Empty for events LVA has no peripheral event for yet (timers, announcements, night mode, ...).

    The satellite itself emits ``wake_word_detected`` when it starts the call, ``tts_speaking`` and ``tts_finished`` around the audio of
    the reply and ``idle`` when the call ends, because it sees these first hand. ``wake_rejected`` only says why the call is about to end:
    the app always ends it with a ``HANGUP``, so the call does not end here.
    """
    data = event.data
    if event.type == "listening":
        return [(LVAEvent.LISTENING, None)]
    if event.type == "processing":
        return [(LVAEvent.THINKING, None)]
    if event.type in ("recognized", "not_recognized"):
        text = _text(data.get("text") if event.type == "recognized" else data.get("heard"))
        return [(LVAEvent.STT_TEXT, {"text": text})] if text else []
    if event.type == "responding":
        text = _text(data.get("text"))
        return [(LVAEvent.TTS_TEXT, {"text": text})] if text else []
    if event.type == "result":
        return [] if data.get("ok") is not False else [(LVAEvent.PIPELINE_ERROR, None)]
    if event.type == "wake_rejected":
        return [(LVAEvent.WAKE_WORD_REJECTED, None)]
    return []


def _text(value: Any) -> str:
    """The text of an event field, empty if there is none."""
    return value.strip() if isinstance(value, str) else ""
