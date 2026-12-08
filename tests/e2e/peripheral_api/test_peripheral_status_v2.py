"""The status handshake of version 2 of the peripheral API, see docs/peripheral_api/v2.md#status-handshake.

LVA reports its status with ``lva_status`` (starting, started, connected, disconnected), a peripheral reports its own with the
event ``peripheral_status``, which LVA logs. Each test uses a fresh LVA, so Home Assistant has not connected before.
"""

from ..fake_ha import FakeHomeAssistant
from ..lva import LvaProcess
from .v2_client import V2Client


async def test_lva_status_before_during_and_after_home_assistant(fresh_lva: LvaProcess) -> None:
    """lva_status is started before Home Assistant connected the first time, then connected, then disconnected."""
    peripheral = V2Client()
    await peripheral.connect(fresh_lva.peripheral_port)
    try:
        await peripheral.wait_for("lva_status", 0, status="started", timeout=5)

        mark = peripheral.mark()
        ha = FakeHomeAssistant()
        await ha.connect(fresh_lva.api_port)
        await peripheral.wait_for("lva_status", mark, status="connected")

        mark = peripheral.mark()
        await ha.disconnect()
        await peripheral.wait_for("lva_status", mark, status="disconnected")
    finally:
        await peripheral.disconnect()


async def test_peripheral_status_is_logged(fresh_lva: LvaProcess) -> None:
    """LVA logs the status a version 2 peripheral reports and keeps the connection open."""
    peripheral = V2Client()
    await peripheral.connect(fresh_lva.peripheral_port)
    try:
        mark = fresh_lva.log_mark()
        await peripheral.event("peripheral_status", {"status": "started"})
        await fresh_lva.wait_for_log_line("status (API v2): started (LVA status: started)", mark)
        await peripheral.event("peripheral_status", {"status": "connected"})
        await fresh_lva.wait_for_log_line("status (API v2): connected (LVA status: started)", mark)

        # The connection is still open: LVA still answers with its status
        mark = peripheral.mark()
        ha = FakeHomeAssistant()
        await ha.connect(fresh_lva.api_port)
        await peripheral.wait_for("lva_status", mark, status="connected")
        await ha.disconnect()
    finally:
        await peripheral.disconnect()
