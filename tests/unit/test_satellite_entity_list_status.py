"""Unit tests for what the satellite reports for the status handshake of peripheral API version 1: LVA status events and the entity list read by Home Assistant."""

from unittest.mock import MagicMock, call

from tests.unit.conftest import make_satellite

# ---------------------------------------------------------------------------
# LVA status for the peripherals (status handshake of peripheral API version 1)
# ---------------------------------------------------------------------------


class TestLvaStatusEvents:
    def test_connecting_reports_connected(self, tmp_path):
        from aioesphomeapi.api_pb2 import AuthenticationRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module

        from linux_voice_assistant.peripheral_api.v1 import LVAEvent
        from linux_voice_assistant.satellite import PROTO_TO_MESSAGE_TYPE

        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()
        sat.process_packet(PROTO_TO_MESSAGE_TYPE[AuthenticationRequest], AuthenticationRequest().SerializeToString())
        sat.state.peripheral_api.emit_event_sync.assert_any_call(LVAEvent.LVA_STATUS, {"status": "connected"})

    def test_losing_the_last_connection_reports_disconnected(self, tmp_path):
        from linux_voice_assistant.peripheral_api.v1 import LVAEvent

        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()
        sat.connection_lost(None)
        sat.state.peripheral_api.emit_event_sync.assert_any_call(LVAEvent.LVA_STATUS, {"status": "disconnected"})

    def test_losing_one_of_several_connections_keeps_the_status(self, tmp_path):
        from linux_voice_assistant.peripheral_api.v1 import LVAEvent

        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()
        sat.state.connections.append(MagicMock())
        sat.connection_lost(None)
        assert call(LVAEvent.LVA_STATUS, {"status": "disconnected"}) not in sat.state.peripheral_api.emit_event_sync.call_args_list


def test_reading_the_entity_list_is_counted(tmp_path):
    from aioesphomeapi.api_pb2 import ListEntitiesRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module

    sat = make_satellite(tmp_path)
    sat.state.entities_read_by_home_assistant = 0
    list(sat.handle_message(ListEntitiesRequest()))
    assert sat.state.entities_read_by_home_assistant == len(sat.state.entities) > 0
