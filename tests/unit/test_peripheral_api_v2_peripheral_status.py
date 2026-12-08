"""Unit tests for the status handshake in version 2 of the peripheral API: lva_status from LVA and peripheral_status from the peripheral."""

import json
import logging

from linux_voice_assistant.peripheral_api.v1 import LVAEvent
from linux_voice_assistant.peripheral_api.v2.api import PeripheralApiV2
from tests.unit.test_peripheral_api_v2 import FakeWebSocket, connect, make_server


def status_event(status: str) -> str:
    return json.dumps({"event": "peripheral_status", "data": {"status": status}})


class TestLvaStatus:
    async def test_starts_as_starting(self):
        server = PeripheralApiV2()
        assert server._lva_status == "starting"  # pylint: disable=protected-access

    async def test_new_client_gets_the_current_lva_status(self, tmp_path):
        server = make_server(tmp_path)
        await server.emit_event(LVAEvent.LVA_STATUS, {"status": "started"})
        ws = FakeWebSocket()
        await server.handle_client(ws)
        assert {"event": "lva_status", "data": {"status": "started"}} in ws.sent()

    async def test_follows_the_lva_status_event(self, tmp_path):
        server = make_server(tmp_path)
        await server.refresh_status()
        ws = connect(server)
        for status in ("disconnected", "connected"):
            await server.emit_event(LVAEvent.LVA_STATUS, {"status": status})
        assert [m for m in ws.sent() if m["event"] == "lva_status"] == [
            {"event": "lva_status", "data": {"status": "disconnected"}},
            {"event": "lva_status", "data": {"status": "connected"}},
        ]

    async def test_other_events_do_not_change_it(self, tmp_path):
        server = make_server(tmp_path)
        await server.refresh_status()
        ws = connect(server)
        await server.emit_event(LVAEvent.ZEROCONF, {"status": "getting_started"})
        assert "lva_status" not in [m["event"] for m in ws.sent()]


class TestPeripheralStatus:
    async def test_status_is_kept_per_client_and_logged(self, tmp_path, caplog):
        server = make_server(tmp_path)
        ws = FakeWebSocket()
        with caplog.at_level(logging.INFO):
            await server._dispatch_command(status_event("started"), ws)  # pylint: disable=protected-access
        assert server._peripheral_status[ws] == "started"  # pylint: disable=protected-access
        assert "Peripheral ('127.0.0.1', 1234) status (API v2): started (LVA status: connected)" in caplog.text

    async def test_unchanged_status_is_not_logged_again(self, tmp_path, caplog):
        server = make_server(tmp_path)
        ws = FakeWebSocket()
        await server._dispatch_command(status_event("connected"), ws)  # pylint: disable=protected-access
        caplog.clear()
        with caplog.at_level(logging.INFO):
            await server._dispatch_command(status_event("connected"), ws)  # pylint: disable=protected-access
        assert "status (API v2)" not in caplog.text

    async def test_invalid_status_is_ignored_with_warning(self, tmp_path, caplog):
        server = make_server(tmp_path)
        ws = FakeWebSocket()
        with caplog.at_level(logging.WARNING):
            await server._dispatch_command(status_event("ready"), ws)  # pylint: disable=protected-access
        assert ws not in server._peripheral_status  # pylint: disable=protected-access
        assert "invalid status in peripheral_status event" in caplog.text

    async def test_status_changes_nothing_else(self, tmp_path):
        server = make_server(tmp_path)
        await server.refresh_status()
        ws = connect(server)
        await server._dispatch_command(status_event("connected"), ws)  # pylint: disable=protected-access
        assert ws.sent() == []

    async def test_status_is_forgotten_when_the_client_disconnects(self, tmp_path):
        server = make_server(tmp_path)
        ws = FakeWebSocket([status_event("started"), status_event("connected")])
        await server.handle_client(ws)
        assert ws not in server._peripheral_status  # pylint: disable=protected-access
