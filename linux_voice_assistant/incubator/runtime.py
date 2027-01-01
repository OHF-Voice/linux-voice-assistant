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
from .discovery import IncubatorZeroconf
from .satellite import IncubatorSatellite, IncubatorSettings

if TYPE_CHECKING:
    from ..models import ServerState
    from ..peripheral_api import PeripheralAPIServer
    from ..sendspin.pulse_stream_ducker import PulseStreamDucker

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
    discovery_enabled: bool,
    peripheral_api: "Optional[PeripheralAPIServer]",
    sendspin_stream_ducker: "Optional[PulseStreamDucker]",
    start_audio: "Callable[[], Tuple[Optional[threading.Thread], Optional[asyncio.Task]]]",
) -> None:
    """
    Serve the Voice Incubator app until the task is cancelled. Exits the process with status 1 if the port cannot be used.
    :param state: Shared server state, ``state.incubator`` is set here.
    :param settings: The options of the mode.
    :param discovery_enabled: Announce the satellite via mDNS (``--enable-zeroconf``).
    :param peripheral_api: The peripheral API, None if it is disabled.
    :param sendspin_stream_ducker: The ducker of the Sendspin sound stream, None outside its ``pulse`` mode.
    :param start_audio: Starts the audio thread and its watchdog, returns both (None without a microphone).
    """
    satellite = IncubatorSatellite(state, settings)
    state.incubator = satellite
    discovery: Optional[IncubatorZeroconf] = None
    tasks = []
    watchdog: Optional[asyncio.Task] = None
    try:
        if peripheral_api is not None:
            await peripheral_api.start()
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "starting"})

        if not await bind_with_retries(satellite.start, settings.port):
            sys.exit(1)

        _, watchdog = start_audio()
        if discovery_enabled:
            discovery = IncubatorZeroconf(state.name, state.mac_address, settings.host, settings.port)
            await discovery.register()
        else:
            _LOGGER.info("mDNS is off, add the satellite in the Voice Incubator app by its address %s:%s", settings.host, settings.port)

        for task in (start_sendspin_bridge(state, sendspin_stream_ducker), start_system_volume(state)):
            if task is not None:
                tasks.append(task)

        _LOGGER.info("Voice Incubator satellite started (host=%s, port=%s)", settings.host, settings.port)
        if peripheral_api is not None:
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "started"})
        await asyncio.Event().wait()
    finally:
        if watchdog is not None:
            watchdog.cancel()
        for task in tasks:
            task.cancel()
        await satellite.stop()
        state.incubator = None
        if discovery is not None:
            await discovery.close()
        if peripheral_api is not None:
            await peripheral_api.stop()
