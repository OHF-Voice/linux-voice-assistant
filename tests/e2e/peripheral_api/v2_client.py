"""A client of version 2 of the peripheral API (docs/peripheral_api/v2.md)."""

import asyncio
import json
from typing import Any, Dict, List, Optional

import websockets

from ..waiting import wait_until


class V2Client:
    """Collects the messages LVA sends to ``/v2`` and lets tests wait for them."""

    #: Events a new client gets after ``hello``, in this order
    FIRST_STATUS = ["lva_status", "timer_status", "timer_remaining_time", "timer_remaining_percentage", "timer_full_data_set", "state", "mute_status", "volume_status", "media_player_status"]

    def __init__(self) -> None:
        self.messages: List[Dict[str, Any]] = []
        self._connection: Any = None
        self._task: Optional[asyncio.Task] = None

    async def connect(self, port: int) -> None:
        self._connection = await websockets.connect(f"ws://127.0.0.1:{port}/v2")
        self._task = asyncio.create_task(self._collect())
        await wait_until(lambda: len(self.messages) >= 1 + len(self.FIRST_STATUS), 5.0, "the status of a new client")

    async def disconnect(self) -> None:
        if self._task is not None:
            self._task.cancel()
        if self._connection is not None:
            await self._connection.close()

    def mark(self) -> int:
        return len(self.messages)

    async def command(self, name: str, data: Optional[Dict[str, Any]] = None) -> None:
        await self._send({"command": name, **({"data": data} if data else {})})

    async def event(self, name: str, data: Dict[str, Any]) -> None:
        await self._send({"event": name, "data": data})

    async def send_raw(self, text: str) -> None:
        await self._connection.send(text)

    async def wait_for(self, name: str, since: int, timeout: float = 15.0, **expected: Any) -> Dict[str, Any]:
        """
        Wait for an event after the mark and return its data.
        :param name: Event name, for example ``state``.
        :param since: Position from :meth:`mark`.
        :param timeout: Seconds to wait.
        :param expected: Values the data must have.
        """
        found: List[Dict[str, Any]] = []

        def _search() -> bool:
            found.extend(m.get("data", {}) for m in self.messages[since:] if m.get("event") == name and all(m.get("data", {}).get(key) == value for key, value in expected.items()))
            return bool(found)

        try:
            await wait_until(_search, timeout, f"{name} {expected}")
        except TimeoutError as error:
            raise TimeoutError(f"{error}, got {self.messages[since:]}") from error
        return found[0]

    def values(self, name: str, key: str, since: int) -> List[Any]:
        return [m["data"][key] for m in self.messages[since:] if m.get("event") == name]

    async def _send(self, message: Dict[str, Any]) -> None:
        await self._connection.send(json.dumps(message))

    async def _collect(self) -> None:
        async for message in self._connection:
            self.messages.append(json.loads(message))
