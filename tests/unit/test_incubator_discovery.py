"""Unit tests for the mDNS announcement of the Voice Incubator satellite."""

import socket
from unittest.mock import AsyncMock, MagicMock, patch

from linux_voice_assistant.incubator.discovery import IncubatorZeroconf


def make_discovery(**kwargs):
    options = dict(name="lva-test", mac_address="AA:BB:CC:DD:EE:FF", host_ip_address="192.168.1.20", port=6055)
    options.update(kwargs)
    with patch("linux_voice_assistant.incubator.discovery.AsyncZeroconf") as zeroconf_class:
        zeroconf = MagicMock()
        zeroconf.async_register_service = AsyncMock()
        zeroconf.async_unregister_service = AsyncMock()
        zeroconf.async_close = AsyncMock()
        zeroconf_class.return_value = zeroconf
        return IncubatorZeroconf(**options), zeroconf


class TestServiceInfo:
    def test_the_service_is_the_one_the_app_browses_for(self):
        discovery, _ = make_discovery()
        info = discovery._info
        assert info.type == "_voice-incubator._tcp.local."
        assert info.name == "lva-test._voice-incubator._tcp.local."
        assert info.server == "lva-test.local."

    def test_address_and_port(self):
        discovery, _ = make_discovery(host_ip_address="10.0.0.7", port=6060)
        assert discovery._info.port == 6060
        assert discovery._info.addresses == [socket.inet_aton("10.0.0.7")]

    def test_the_mac_is_published_the_way_the_hello_says_it(self):
        discovery, _ = make_discovery(mac_address="AA:BB:CC:DD:EE:FF")
        assert discovery._info.decoded_properties["mac"] == "aabbccddeeff"

    def test_the_protocol_is_published(self):
        discovery, _ = make_discovery()
        assert discovery._info.decoded_properties["protocol"] == "3"


class TestLifecycle:
    async def test_register_announces_the_service(self):
        discovery, zeroconf = make_discovery()
        await discovery.register()
        zeroconf.async_register_service.assert_awaited_once_with(discovery._info)

    async def test_close_withdraws_the_service_and_closes_zeroconf(self):
        discovery, zeroconf = make_discovery()
        await discovery.close()
        zeroconf.async_unregister_service.assert_awaited_once_with(discovery._info)
        zeroconf.async_close.assert_awaited_once()
