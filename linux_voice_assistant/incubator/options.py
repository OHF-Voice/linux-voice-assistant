"""Command line options of the Voice Incubator mode, checked before anything starts."""

import logging
from typing import Optional, Tuple

from .protocol import SAMPLE_RATE
from .satellite import IncubatorSettings

_LOGGER = logging.getLogger(__name__)

MAX_PREROLL_MS = 5000
RECOMMENDED_PREROLL_MS = 1500
"""The app checks the wake word in the last 1.4 s before the detection, a shorter pre-roll leaves it less than that."""

MIN_OUTPUT_RATE = 8000
MAX_OUTPUT_RATE = 96000


def parse_output_rates(text: str) -> Tuple[int, ...]:
    """
    The sample rates the satellite offers for the audio of the app, from ``--incubator-output-rates``.
    :param text: Rates in Hz separated by commas, for example ``16000,48000``.
    :raises ValueError: if a rate is not a number or is out of range.
    :return: The rates, 16000 Hz first, without duplicates.
    """
    rates = [SAMPLE_RATE]
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        try:
            rate = int(part)
        except ValueError as err:
            raise ValueError(f"--incubator-output-rates: {part!r} is not a sample rate") from err
        if not MIN_OUTPUT_RATE <= rate <= MAX_OUTPUT_RATE:
            raise ValueError(f"--incubator-output-rates: {rate} Hz is not between {MIN_OUTPUT_RATE} and {MAX_OUTPUT_RATE} Hz")
        if rate not in rates:
            rates.append(rate)
    return tuple(rates)


def check_ports(incubator_port: int, peripheral_port: int, esphome_port: int, peripheral_api_enabled: bool = True) -> None:
    """
    Check that the servers of the Voice Incubator mode listen on different ports: the satellite for the app, the ESPHome API for Home Assistant
    and the peripheral API.
    :param incubator_port: ``--incubator-port``.
    :param peripheral_port: ``--incubator-peripheral-port``, the port of the peripheral API in this mode.
    :param esphome_port: ``--port``.
    :param peripheral_api_enabled: False with ``--disable-peripheral-api``, then its port is not used.
    :raises ValueError: with a message for the log if two servers would use the same port, or the peripheral port is not a port.
    """
    if peripheral_api_enabled and not 1 <= peripheral_port <= 65535:
        raise ValueError(f"--incubator-peripheral-port: {peripheral_port} is not a port")
    if incubator_port == esphome_port:
        raise ValueError(f"--incubator-port and --port are both {incubator_port}, they need different ports")
    if peripheral_api_enabled and peripheral_port == incubator_port:
        raise ValueError(f"--incubator-peripheral-port and --incubator-port are both {incubator_port}, they need different ports")
    if peripheral_api_enabled and peripheral_port == esphome_port:
        raise ValueError(f"--incubator-peripheral-port and --port are both {esphome_port}, they need different ports")


def incubator_settings(
    port: int,
    preroll_ms: int,
    output_rates: str,
    call_timeout_seconds: float,
    host: str = "0.0.0.0",
    output_device: Optional[str] = None,
) -> IncubatorSettings:
    """
    Check the options of the Voice Incubator mode.
    :param port: ``--incubator-port``.
    :param preroll_ms: ``--incubator-preroll-ms``.
    :param output_rates: ``--incubator-output-rates``.
    :param call_timeout_seconds: ``--incubator-call-timeout``.
    :param host: Address to listen on.
    :param output_device: ``--audio-output-device``.
    :raises ValueError: with a message for the log if an option is out of range.
    """
    if not 1 <= port <= 65535:
        raise ValueError(f"--incubator-port: {port} is not a port")
    if not 0 <= preroll_ms <= MAX_PREROLL_MS:
        raise ValueError(f"--incubator-preroll-ms: {preroll_ms} is not between 0 and {MAX_PREROLL_MS}")
    if call_timeout_seconds < 0:
        raise ValueError(f"--incubator-call-timeout: {call_timeout_seconds} is negative, use 0 for no limit")
    if preroll_ms < RECOMMENDED_PREROLL_MS:
        _LOGGER.warning("--incubator-preroll-ms %d is below %d, the app may not be able to check the wake word", preroll_ms, RECOMMENDED_PREROLL_MS)
    return IncubatorSettings(
        port=port,
        host=host,
        preroll_ms=preroll_ms,
        output_sample_rates=parse_output_rates(output_rates),
        call_timeout_seconds=call_timeout_seconds,
        output_device=output_device,
    )
