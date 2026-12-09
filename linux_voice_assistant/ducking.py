"""
How much ducking lowers the music (issue #626).

The level is a reduction in percent of the volume that is set: 0 leaves the music as it is, 50 (the default) halves it, 100 silences it.
It is set with the number entity *Duck volume reduction* in Home Assistant and stored in the preferences; ``--duck-volume-reduction``
overrides the stored value on every start. One level applies to every reason for ducking and to every player that is lowered.
"""

import logging
from typing import Optional

_LOGGER = logging.getLogger(__name__)

MIN_DUCK_VOLUME_REDUCTION = 0
MAX_DUCK_VOLUME_REDUCTION = 100
# Used when neither --duck-volume-reduction is given nor a value is stored
DEFAULT_DUCK_VOLUME_REDUCTION = 50


def duck_factor(reduction: int) -> float:
    """
    The fraction of the volume that is left while ducked.
    :param reduction: Reduction in percent, 0 to 100. A value outside is clamped.
    :return: 1.0 for no reduction, 0.0 for full reduction.
    """
    return 1.0 - clamp_duck_volume_reduction(reduction) / 100.0


def clamp_duck_volume_reduction(reduction: float) -> int:
    """
    A reduction as whole percent within 0 to 100.
    :param reduction: Reduction in percent, as Home Assistant or the preferences file give it.
    """
    return max(MIN_DUCK_VOLUME_REDUCTION, min(MAX_DUCK_VOLUME_REDUCTION, int(round(reduction))))


def startup_duck_volume_reduction(stored: Optional[int], option: Optional[int]) -> int:
    """
    The reduction at startup.
    :param stored: The value stored in the preferences, None if none is stored yet.
    :param option: ``--duck-volume-reduction``, None if it is not given.
    :return: The option if given, otherwise the stored value, otherwise :data:`DEFAULT_DUCK_VOLUME_REDUCTION`, clamped to 0 to 100.

    The caller stores the result when the option was given or no value was stored yet.
    """
    if option is not None:
        reduction = clamp_duck_volume_reduction(option)
        _LOGGER.debug("Duck volume reduction set to %d %% by --duck-volume-reduction (stored: %s %%)", reduction, stored)
        return reduction

    if stored is None:
        _LOGGER.info("No duck volume reduction stored yet, using and storing %d %%", DEFAULT_DUCK_VOLUME_REDUCTION)
        return DEFAULT_DUCK_VOLUME_REDUCTION

    reduction = clamp_duck_volume_reduction(stored)
    if reduction != stored:
        _LOGGER.warning("Duck volume reduction %s %% in the preferences is out of range, using %d %%", stored, reduction)
    else:
        _LOGGER.debug("Duck volume reduction %d %% from the preferences", reduction)
    return reduction
