"""Status handshake of version 1 of the peripheral API (issue #522).

LVA and every peripheral tell each other their status: ``starting``, ``started``, ``connected`` or ``disconnected``.
For LVA, ``connected`` means Home Assistant is connected. For a peripheral it means it is connected to LVA and has sent
all its ``register_*`` commands. With these statuses LVA decides whether Home Assistant has to read the entity list
again, instead of waiting a fixed time at startup for peripherals that may never come.
"""

from typing import Any, Optional

STATUSES = ("starting", "started", "connected", "disconnected")


def parse_status(data: Any) -> Optional[str]:
    """
    Read the status from the data of a ``peripheral_status`` command.
    :param data: The ``data`` of the command.
    :return: The status, None if it is missing or not one of ``STATUSES``.
    """
    if not isinstance(data, dict):
        return None
    status = data.get("status")
    return status if status in STATUSES else None


def unseen_entity_count(entity_count: int, read_by_home_assistant: int) -> int:
    """
    Count the entities Home Assistant has not read yet.
    :param entity_count: Number of entities of LVA now. Entities are only ever appended.
    :param read_by_home_assistant: Number of entities in the entity list Home Assistant read last.
    :return: How many entities were added since, 0 if none.
    """
    return max(0, entity_count - read_by_home_assistant)


def needs_home_assistant_reconnect(home_assistant_connected: bool, unseen: int) -> bool:
    """
    Decide whether Home Assistant has to reconnect to read the entity list again.
    :param home_assistant_connected: Whether Home Assistant is connected.
    :param unseen: Number of entities Home Assistant has not read yet.
    :return: True when Home Assistant is connected and misses entities. Before Home Assistant is connected nothing is
    needed: it reads all entities when it connects.
    """
    return home_assistant_connected and unseen > 0
