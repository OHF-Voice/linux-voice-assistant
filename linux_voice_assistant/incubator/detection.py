"""How a wake word detection of LVA is told to the Voice Incubator app in ``CALL_START``."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Dict, Optional

if TYPE_CHECKING:
    from ..models import AvailableWakeWord, DetectionResult

MANUAL = "manual"
"""``CALL_START`` wake word of a call that a button started."""

FOLLOW_UP = "follow_up"
"""``CALL_START`` wake word of the call that listens for the answer to a question of the app."""

_VERSION_SUFFIX = re.compile(r"_v\d+(\.\d+)*$")


@dataclass(frozen=True)
class CallStart:
    """What ``CALL_START`` says about the detection that opened the call."""

    wake_word: str
    probability: int
    max_probability: int
    cutoff: int


def call_start_for_detection(detection: "Optional[DetectionResult]", available_wake_words: "Dict[str, AvailableWakeWord]", fallback: str) -> CallStart:
    """
    Describe a detection for ``CALL_START``.
    :param detection: Wake word, score and threshold of the detection, None when unknown.
    :param available_wake_words: Wake words on disk, by id.
    :param fallback: The name to use when nothing is known about the detection, for example the phrase of the model.
    """
    if detection is None:
        return CallStart(fallback, 0, 0, 0)
    score = _scale(detection.score)
    return CallStart(_wake_word_name(detection.wake_word_id, available_wake_words) or fallback, score, score, _scale(detection.threshold))


def _wake_word_name(wake_word_id: str, available_wake_words: "Dict[str, AvailableWakeWord]") -> str:
    """
    The name the app knows a wake word by: the name of its model file without the version of an openWakeWord model (``hey_jarvis_v0.1``).
    :param wake_word_id: Id of the detected wake word.
    :param available_wake_words: Wake words on disk, by id.
    """
    wake_word = available_wake_words.get(wake_word_id)
    if wake_word is None:
        return wake_word_id
    return _VERSION_SUFFIX.sub("", wake_word.file_id or wake_word.id)


def _scale(value: Optional[float]) -> int:
    """A score or threshold from 0.0 to 1.0 as the 0 to 255 of the protocol, 0 when it is not known."""
    if value is None:
        return 0
    return max(0, min(255, round(value * 255)))
