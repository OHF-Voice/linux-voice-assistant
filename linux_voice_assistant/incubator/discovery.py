"""mDNS announcement of the satellite, so the Voice Incubator app finds it."""

import logging
import socket

from zeroconf.asyncio import AsyncServiceInfo, AsyncZeroconf

from .protocol import PROTOCOL_VERSION, SERVICE_TYPE, normalize_mac

_LOGGER = logging.getLogger(__name__)


class IncubatorZeroconf:
    """Announces ``_voice-incubator._tcp`` with the TXT records ``mac`` and ``protocol`` the app looks for."""

    def __init__(self, name: str, mac_address: str, host_ip_address: str, port: int) -> None:
        """
        :param name: Node name of the satellite, the same as the name of its ESPHome device.
        :param mac_address: MAC address of the satellite.
        :param host_ip_address: IPv4 address the app should connect to.
        :param port: TCP port of the satellite.
        """
        self._name = name
        self._mac = normalize_mac(mac_address)
        self._host_ip_address = host_ip_address
        self._port = port
        self._aiozc = AsyncZeroconf()
        self._info = self._build_service_info()

    async def register(self) -> None:
        """Start the announcement."""
        await self._aiozc.async_register_service(self._info)
        _LOGGER.debug("Voice Incubator discovery enabled: %s", self._info)

    async def close(self) -> None:
        """End the announcement."""
        await self._aiozc.async_unregister_service(self._info)
        await self._aiozc.async_close()

    def _build_service_info(self) -> AsyncServiceInfo:
        return AsyncServiceInfo(
            SERVICE_TYPE,
            f"{self._name}.{SERVICE_TYPE}",
            addresses=[socket.inet_aton(self._host_ip_address)],
            port=self._port,
            properties={"mac": self._mac, "protocol": str(PROTOCOL_VERSION)},
            server=f"{self._name}.local.",
        )
