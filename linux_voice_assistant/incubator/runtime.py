"""Runs LVA as a Voice Incubator satellite: the replacement of the ESPHome server of ``main()`` in this mode."""

import asyncio
import errno
import logging
import sys
import threading
from typing import TYPE_CHECKING, Awaitable, Callable, Optional, Tuple

from ..peripheral_api import LVAEvent
from ..player.system_volume import start_system_volume
from ..sendspin.bridge import start_sendspin_bridge
from ..zeroconf import start_discovery
from .controls import IncubatorControls
from .discovery import IncubatorZeroconf
from .home_assistant import HomeAssistantLink
from .satellite import IncubatorSatellite, IncubatorSettings

if TYPE_CHECKING:
    from ..models import ServerState
    from ..peripheral_api import PeripheralAPIServer
    from ..zeroconf import HomeAssistantZeroconf

_LOGGER = logging.getLogger(__name__)

BIND_ATTEMPTS = 15
BIND_RETRY_SECONDS = 1.0


async def bind_with_retries(start: Callable[[], Awaitable[None]], port: int, attempts: int = BIND_ATTEMPTS, delay: float = BIND_RETRY_SECONDS) -> bool:
    """
    Start listening. A port that is still in use (the previous instance is not gone yet) is tried again.
    :param start: Starts the listener, raises OSError if it cannot.
    :param port: The port, for the log.
    :param attempts: How often to try.
    :param delay: Seconds between two attempts.
    :return: False if every attempt failed.
    """
    for attempt in range(1, attempts + 1):
        try:
            await start()
            return True
        except OSError as err:
            message = "address already in use" if err.errno == errno.EADDRINUSE else (err.strerror or str(err))
            if attempt == attempts:
                _LOGGER.error("All %d attempts to listen on port %d failed: %s", attempts, port, message)
                return False
            _LOGGER.warning("Attempt %d/%d to listen on port %d failed: %s. Retrying in %s s...", attempt, attempts, port, message, delay)
            await asyncio.sleep(delay)
    return False


async def run_incubator(
    state: "ServerState",
    settings: IncubatorSettings,
    esphome_port: int,
    discovery_enabled: bool,
    peripheral_api: "Optional[PeripheralAPIServer]",
    start_audio: "Callable[[], Tuple[Optional[threading.Thread], Optional[asyncio.Task]]]",
) -> None:
    """
    Serve the Voice Incubator app and Home Assistant until the task is cancelled. Exits the process with status 1 if a port cannot be used.
    :param state: Shared server state, ``state.incubator`` and ``state.satellite`` (the controls for the peripheral API) are set here.
    :param settings: The options of the mode. ``settings.host`` is the address of both servers.
    :param esphome_port: Port of the ESPHome API, where Home Assistant connects for the media player, microphone and audio settings.
    :param discovery_enabled: Announce both servers via mDNS (``--enable-zeroconf``).
    :param peripheral_api: The peripheral API, None if it is disabled.
    :param start_audio: Starts the audio thread and its watchdog, returns both (None without a microphone).
    """
    loop = asyncio.get_running_loop()
    satellite = IncubatorSatellite(state, settings)
    state.incubator = satellite
    # What the peripheral API calls on the connection to Home Assistant in the normal mode
    state.satellite = IncubatorControls(state)
    discovery: Optional[IncubatorZeroconf] = None
    esphome_server: Optional[asyncio.Server] = None
    esphome_discovery: "Optional[HomeAssistantZeroconf]" = None
    tasks = []
    watchdog: Optional[asyncio.Task] = None
    try:
        if peripheral_api is not None:
            await peripheral_api.start()
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "starting"})

        async def listen_esphome() -> None:
            nonlocal esphome_server
            esphome_server = await loop.create_server(lambda: HomeAssistantLink(state), host=settings.host, port=esphome_port)

        if not await bind_with_retries(listen_esphome, esphome_port) or not await bind_with_retries(satellite.start, settings.port):
            sys.exit(1)

        _, watchdog = start_audio()
        esphome_discovery = await start_discovery(
            enabled=discovery_enabled,
            port=esphome_port,
            name=state.name,
            mac_address=state.mac_address,
            host_ip_address=settings.host,
            encrypted=state.noise_psk is not None,
        )
        if discovery_enabled:
            discovery = IncubatorZeroconf(state.name, state.mac_address, settings.host, settings.port)
            await discovery.register()
        else:
            _LOGGER.info("mDNS is off, add the satellite in the Voice Incubator app by its address %s:%s", settings.host, settings.port)

        for task in (start_sendspin_bridge(state), start_system_volume(state)):
            if task is not None:
                tasks.append(task)

        _LOGGER.info("Voice Incubator satellite started (host=%s, port=%s), ESPHome API for Home Assistant on port %s", settings.host, settings.port, esphome_port)
        if peripheral_api is not None:
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "started"})
        await asyncio.Event().wait()
    finally:
        if watchdog is not None:
            watchdog.cancel()
        for task in tasks:
            task.cancel()
        state.satellite = None
        await satellite.stop()
        state.incubator = None
        if esphome_server is not None:
            esphome_server.close()
        if esphome_discovery is not None:
            await esphome_discovery.close()
        if discovery is not None:
            await discovery.close()
        if peripheral_api is not None:
            await peripheral_api.stop()
