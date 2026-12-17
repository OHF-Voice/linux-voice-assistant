"""Unit tests for several Home Assistant connections at once: counting, the satellite slot, peripherals and the log."""

import logging
from unittest.mock import MagicMock, call

from linux_voice_assistant.peripheral_api import LVAEvent
from tests.unit.conftest import make_extra_connection, make_satellite


class TestSeveralConnections:
    def test_connection_lost_hands_slot_to_remaining_connection(self, tmp_path):
        """A secondary client dropping must not clear the satellite slot.

        state.satellite gates wake word detection in __main__, so
        clearing it while another client is still connected silently stops
        wake word detection until a new connection happens to arrive.
        """
        sat = make_satellite(tmp_path)
        sat.connection_made(MagicMock())

        extra = make_extra_connection(sat.state)
        extra.connection_made(MagicMock())
        assert sat.state.satellite is extra

        extra.connection_lost(None)

        assert sat.state.satellite is sat
        assert sat.state.connections == [sat]

    def test_connection_lost_clears_slot_when_last_connection(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.connection_made(MagicMock())

        sat.connection_lost(None)

        assert sat.state.satellite is None
        assert sat.state.connections == []

    def test_new_connection_keeps_home_assistant_connected(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.connection_made(MagicMock())
        sat.state.connected = True

        make_extra_connection(sat.state).connection_made(MagicMock())

        assert sat.state.connected is True

    def test_secondary_connection_lost_does_not_tell_peripherals_about_a_disconnect(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()
        sat.connection_made(MagicMock())
        sat.state.connected = True
        extra = make_extra_connection(sat.state)
        extra.connection_made(MagicMock())

        extra.connection_lost(None)

        assert sat.state.connected is True
        assert call(LVAEvent.DISCONNECTED, None) not in sat.state.peripheral_api.emit_event_sync.call_args_list

    def test_last_connection_lost_tells_peripherals_about_the_disconnect(self, tmp_path):
        sat = make_satellite(tmp_path)
        sat.state.peripheral_api = MagicMock()
        sat.connection_made(MagicMock())

        sat.connection_lost(None)

        sat.state.peripheral_api.emit_event_sync.assert_any_call(LVAEvent.DISCONNECTED, None)


def _transport(host, port):
    transport = MagicMock()
    transport.get_extra_info.side_effect = lambda name: (host, port) if name == "peername" else None
    return transport


class TestConnectionLog:
    def test_new_connection_is_logged_with_peer_and_count(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.satellite"):
            sat.connection_made(_transport("10.0.0.5", 41000))
        assert "Client 10.0.0.5:41000 connected, it now starts the voice pipelines (1 connection(s) open)" in caplog.text

    def test_lost_connection_is_logged_with_reason_and_count(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)
        sat.connection_made(_transport("10.0.0.5", 41000))
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.satellite"):
            sat.connection_lost(ConnectionResetError("reset by peer"))
        assert "Client 10.0.0.5:41000 disconnected (reset by peer), 0 connection(s) left" in caplog.text
        assert "No client left to start a voice pipeline, the wake word is not listened for" in caplog.text
        assert "Disconnected from Home Assistant; waiting for reconnection" in caplog.text

    def test_closed_connection_is_logged_as_closed(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)
        sat.connection_made(_transport("10.0.0.5", 41000))
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.satellite"):
            sat.connection_lost(None)
        assert "Client 10.0.0.5:41000 disconnected (closed), 0 connection(s) left" in caplog.text

    def test_handover_to_remaining_connection_is_logged(self, tmp_path, caplog):
        sat = make_satellite(tmp_path)
        sat.connection_made(_transport("10.0.0.5", 41000))
        extra = make_extra_connection(sat.state)
        extra.connection_made(_transport("10.0.0.6", 42000))
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.satellite"):
            extra.connection_lost(None)
        assert "Client 10.0.0.5:41000 took over the voice pipelines from 10.0.0.6:42000" in caplog.text
        assert "1 other connection(s) still open, peripherals are not told about a disconnect" in caplog.text
        assert "Disconnected from Home Assistant" not in caplog.text

    def test_authentication_is_logged_with_peer_and_count(self, tmp_path, caplog):
        from aioesphomeapi.api_pb2 import AuthenticationRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module

        from linux_voice_assistant.satellite import PROTO_TO_MESSAGE_TYPE

        sat = make_satellite(tmp_path)
        sat.connection_made(_transport("10.0.0.5", 41000))
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.satellite"):
            sat.process_packet(PROTO_TO_MESSAGE_TYPE[AuthenticationRequest], b"")
        assert "Authentication successful, connected to Home Assistant over 10.0.0.5:41000 (1 connection(s) open)" in caplog.text
