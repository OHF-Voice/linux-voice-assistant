"""Decisions about the Mute switch: what it shows and who may change it, with and without a hardware mute."""

from typing import Optional


def displayed_mute(muted: bool, hardware_muted: Optional[bool]) -> bool:
    """
    The state of the Mute switch in Home Assistant: on if LVA is muted or the hardware of the microphone is muted.
    :param muted: LVA's own (software) mute.
    :param hardware_muted: The hardware mute as a version 2 peripheral reported it, None if it never did.
    """
    return bool(muted) or bool(hardware_muted)


def hardware_mute_locks(hardware_muted: Optional[bool]) -> bool:
    """
    Whether the hardware mute is on, so that nothing may change the software mute until the hardware is switched back.
    :param hardware_muted: The hardware mute as a version 2 peripheral reported it, None if it never did.
    """
    return bool(hardware_muted)


def mute_change_allowed(hardware_muted: Optional[bool], remote_mute_enabled: bool) -> bool:
    """
    Whether Home Assistant (the Mute switch) or a version 2 peripheral (``muted_on`` / ``muted_off``) may change the software mute now.

    It needs ``--enable-remote-mute`` and the hardware mute must be off.
    :param hardware_muted: The hardware mute as a version 2 peripheral reported it, None if it never did.
    :param remote_mute_enabled: The value of ``--enable-remote-mute``.
    """
    return remote_mute_enabled and not hardware_mute_locks(hardware_muted)
