"""
Choose the sound of an action that a button triggered.

Each such action has a normal sound, which a configured button sound replaces. The same action triggered by the wake word,
the stop word or Home Assistant keeps the normal sound, so the choice is made where the button is handled.
"""

import logging

_LOGGER = logging.getLogger(__name__)


def button_sound(replacement: str, normal: str) -> str:
    """
    Sound to play for an action that a button triggered.
    :param replacement: Configured button sound of the action, empty to keep the normal sound.
    :param normal: Sound the action plays without a button, empty if it plays none.
    :return: The button sound, or the normal sound if there is no button sound or nothing to replace.
    """
    if not replacement or not normal:
        return normal
    _LOGGER.debug("Button sound '%s' replaces '%s'", replacement, normal)
    return replacement
