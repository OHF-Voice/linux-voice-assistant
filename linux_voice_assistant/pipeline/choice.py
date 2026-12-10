"""
Choice of the voice pipeline: what the select "Voice pipeline" in Home Assistant and ``--voice-pipeline`` offer, and which
pipeline runs for a choice.

The choice is stored in the preferences. The pipeline that runs can differ from it: Second-verification needs Home Assistant to
ask for wake word audio, and Incubator is a placeholder. In both cases the standard pipeline runs. The satellite calls these
functions and changes the pipeline only between conversations.
"""

import logging
from enum import Enum
from typing import List, Optional

_LOGGER = logging.getLogger(__name__)


class PipelineChoice(str, Enum):
    """A voice pipeline that can be chosen. The value is used in ``--voice-pipeline``, ``VOICE_PIPELINE`` and the preferences."""

    STANDARD = "standard"
    """The standard pipeline (``standard.py``)."""

    SECOND_VERIFICATION = "second_verification"
    """Wake word verification by Home Assistant (``wake_word_verification.py``), while Home Assistant asks for wake word audio."""

    INCUBATOR = "incubator"
    """The voice incubator (``voice_incubator.py``), a placeholder: the standard pipeline runs instead."""

    @property
    def display_name(self) -> str:
        """Name of the option in the select "Voice pipeline" in Home Assistant."""
        return _DISPLAY_NAMES[self]


FALLBACK_LABEL = "ERROR (fallback to standard enabled)"
"""State of the sensor "Active voice pipeline" while the chosen pipeline cannot run and the standard pipeline runs instead."""

_DISPLAY_NAMES = {
    PipelineChoice.STANDARD: "Standard",
    PipelineChoice.SECOND_VERIFICATION: "Second-verification",
    PipelineChoice.INCUBATOR: "Incubator",
}


def pipeline_options() -> List[str]:
    """The options of the select "Voice pipeline", in the order Home Assistant shows them. The Incubator placeholder is not offered."""
    return [choice.display_name for choice in PipelineChoice if choice != PipelineChoice.INCUBATOR]


def pipeline_choice_from_name(name: str) -> Optional[PipelineChoice]:
    """
    The choice for an option of the select or a value of ``--voice-pipeline``.
    :param name: Display name (``Second-verification``) or value (``second_verification``).
    :return: The choice, None if the name is unknown.
    """
    for choice in PipelineChoice:
        if name in (choice.value, choice.display_name):
            return choice
    return None


def stored_pipeline_choice(stored: str, option: Optional[str]) -> PipelineChoice:
    """
    The choice at startup.
    :param stored: The value stored in the preferences.
    :param option: ``--voice-pipeline``, None if it is not given.
    :return: The option if given, otherwise the stored value; ``standard`` if the stored value is unknown or the choice is ``incubator``.
    """
    if option is not None:
        choice = PipelineChoice(option)
        _LOGGER.debug("Voice pipeline set to %s by --voice-pipeline (stored: %s)", choice.value, stored)
    else:
        found = pipeline_choice_from_name(stored)
        if found is None:
            _LOGGER.warning("Unknown voice pipeline '%s' in the preferences, using %s", stored, PipelineChoice.STANDARD.value)
            found = PipelineChoice.STANDARD
        choice = found
    warn_if_placeholder(choice)
    # The select does not offer the placeholder, so it must not be the stored choice
    return PipelineChoice.STANDARD if choice == PipelineChoice.INCUBATOR else choice


def running_pipeline(choice: PipelineChoice, wake_word_audio_requested: bool, output_only: bool) -> PipelineChoice:
    """
    The pipeline that runs for a choice: Second-verification or the standard pipeline, never Incubator.
    :param choice: The chosen pipeline.
    :param wake_word_audio_requested: Home Assistant asks this connection for wake word audio (``WAKE_WORD_AUDIO`` flag).
    :param output_only: LVA runs with ``--output-only`` and never streams the microphone.

    Called for every audio block, so it does not log; the satellite logs when the pipeline changes.
    """
    if choice == PipelineChoice.SECOND_VERIFICATION and wake_word_audio_requested and not output_only:
        return PipelineChoice.SECOND_VERIFICATION
    return PipelineChoice.STANDARD


def active_pipeline_label(chosen: PipelineChoice, in_use: PipelineChoice, subscription_flags_known: bool, wake_word_audio_requested: bool, output_only: bool) -> str:
    """
    State of the sensor "Active voice pipeline".
    :param chosen: The pipeline chosen in the select "Voice pipeline".
    :param in_use: The pipeline the connection uses right now (Standard or Second-verification).
    :param subscription_flags_known: Home Assistant has subscribed to the voice assistant on this connection, so it is known whether it
        asks for wake word audio.
    :param wake_word_audio_requested: Home Assistant asks this connection for wake word audio (``WAKE_WORD_AUDIO`` flag).
    :param output_only: LVA runs with ``--output-only`` and never streams the microphone.
    :return: The display name of the pipeline in use, or :data:`FALLBACK_LABEL` while the chosen pipeline cannot run: Incubator (a
        placeholder) always, Second-verification while Home Assistant does not ask for wake word audio (or LVA runs with ``--output-only``).
    """
    if in_use == PipelineChoice.SECOND_VERIFICATION:
        return in_use.display_name
    if chosen == PipelineChoice.INCUBATOR:
        return FALLBACK_LABEL
    if chosen == PipelineChoice.SECOND_VERIFICATION and subscription_flags_known and running_pipeline(chosen, wake_word_audio_requested, output_only) != chosen:
        return FALLBACK_LABEL
    return PipelineChoice.STANDARD.display_name


def warn_if_placeholder(choice: PipelineChoice) -> None:
    """
    Log a warning if the choice is a placeholder that runs as the standard pipeline.
    :param choice: The chosen pipeline.
    """
    if choice == PipelineChoice.INCUBATOR:
        _LOGGER.warning("Voice pipeline 'incubator' is not implemented yet, the standard pipeline runs instead")
