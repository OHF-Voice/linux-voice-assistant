"""
Makes Home Assistant read the wake word list again after names changed, and keeps its selection.

Home Assistant reads the list of wake words only when it connects. After a rename (the update that introduced plain phrases, or a download that turns
"Download from HA - Hey Jarvis" into "Hey Jarvis") it no longer finds the option it had selected and shows "No wake word". It restores its first wake word select
by id in a later handshake, but only if exactly one wake word is reported active. So after names changed LVA reconnects, and in the following handshake
reconnects once more and reports only the first active wake word. The functions here decide the steps; closing connections is up to the caller.

The same steps show the default wake words when Home Assistant sets the device up: its wake word selects register for the configuration only after the first
handshake, miss it and show "No wake word". So after LVA fell back to its default wake words the steps start the same way.
"""

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, List, Optional

_LOGGER = logging.getLogger(__name__)

RECONNECT_DELAY_SECONDS = 1.0


class WakeWordListReload(str, Enum):
    """Step of making Home Assistant read the wake word list again."""

    NONE = "none"
    NAMES_CHANGED = "names_changed"
    RESTORE_SELECTION = "restore_selection"


@dataclass(frozen=True)
class HandshakeAction:
    """What to do in a configuration handshake with Home Assistant."""

    next_step: WakeWordListReload
    reconnect: bool
    report_first_only: bool


def initial_step(wake_word_names_changed: bool, default_wake_words_pending: bool) -> WakeWordListReload:
    """
    Step to start with, from the stored preferences.
    :param wake_word_names_changed: The names of the wake words changed and Home Assistant has not restored its selection yet.
    :param default_wake_words_pending: LVA fell back to its default wake words and Home Assistant has not shown them in its wake word select yet.
    :return: `NAMES_CHANGED` if either is set, so Home Assistant reconnects after its next handshake; otherwise `NONE`.
    """
    if wake_word_names_changed:
        _LOGGER.debug("Wake word names changed: Home Assistant reconnects after its next configuration handshake to restore its selection")
        return WakeWordListReload.NAMES_CHANGED

    if default_wake_words_pending:
        _LOGGER.debug("Default wake words active: Home Assistant reconnects after its next configuration handshake, so its wake word select shows them")
        return WakeWordListReload.NAMES_CHANGED

    return WakeWordListReload.NONE


def handshake_action(step: WakeWordListReload) -> HandshakeAction:
    """
    Decides what a configuration handshake does in a step and which step follows.
    :param step: The current step.
    :return: The action. With `NAMES_CHANGED` Home Assistant reconnects once more after this handshake; with `RESTORE_SELECTION` only the first active wake word
        is reported, so Home Assistant restores its first select.
    """
    if step == WakeWordListReload.NAMES_CHANGED:
        _LOGGER.debug("Home Assistant has read the wake word list, reconnecting once more so its wake word select shows the active wake word")
        return HandshakeAction(next_step=WakeWordListReload.RESTORE_SELECTION, reconnect=True, report_first_only=False)

    if step == WakeWordListReload.RESTORE_SELECTION:
        _LOGGER.debug("Restoring the wake word selection of Home Assistant: reporting only the first active wake word")
        return HandshakeAction(next_step=WakeWordListReload.NONE, reconnect=False, report_first_only=True)

    return HandshakeAction(next_step=WakeWordListReload.NONE, reconnect=False, report_first_only=False)


def reported_active_wake_words(slot_ids: List[Optional[str]], active_ids: Iterable[str], report_first_only: bool) -> List[str]:
    """
    Active wake words reported to Home Assistant in a configuration handshake.
    :param slot_ids: Ids of the active wake words in slot order.
    :param active_ids: Ids of the wake words that are loaded and active.
    :param report_first_only: Report only the first active wake word, see `handshake_action()`.
    :return: The ids, in slot order. With `report_first_only` only the first one; each one left out is logged as a warning.
    """
    active = set(active_ids)
    reported = [wake_word_id for wake_word_id in slot_ids if wake_word_id is not None and wake_word_id in active]
    if not report_first_only:
        return reported

    first_reported = reported[:1]
    for wake_word_id in reported[1:]:
        _LOGGER.warning("Wake word '%s' is still active, but Home Assistant shows 'No wake word' for it in its second wake word select. Choose it again in Home Assistant.", wake_word_id)

    return first_reported
