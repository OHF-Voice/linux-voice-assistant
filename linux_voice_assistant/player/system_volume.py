"""
Sets LVA's volume on its output device in PulseAudio/PipeWire instead of in its own players (``--enable-volume-hardware-sync 1``).

With this, the volume of the output device (the sink) is LVA's volume: a volume set in Home Assistant or by a peripheral is set on the
sink, and a change of the sink volume by someone else (a USB speaker with its own volume buttons, ``pactl``, a desktop mixer) is taken
over as LVA's volume. The mpv players then stay at 100 %; ducking still lowers them. The sink is found from the active output device of
the assistant sounds (and of the music, if it is another sink), and follows a device chosen in Home Assistant.
"""

import asyncio
import logging
import os
import threading
from typing import TYPE_CHECKING, Any, Callable, Iterable, List, Optional, Sequence, Tuple

import pulsectl
import pulsectl_asyncio

if TYPE_CHECKING:
    from ..models import ServerState
    from ..mpv_player import MpvMediaPlayer

_LOGGER = logging.getLogger(__name__)

_SOUND_SERVER_DEVICE_PREFIXES = ("pulse", "pipewire")
_VOLUME_TOLERANCE = 0.005
_RETRY_MIN_SECONDS = 1.0
_RETRY_MAX_SECONDS = 60.0


def is_sound_server_device(device: Optional[str]) -> bool:
    """
    Whether an mpv output device plays through PulseAudio/PipeWire, so that its sink can be found.
    :param device: mpv name of the output device (``pulse``, ``pulse/<sink>``, ``pipewire/<sink>``), None for the default of mpv.
    """
    if not device:
        return True
    return device.split("/", 1)[0] in _SOUND_SERVER_DEVICE_PREFIXES


def sink_name_for_output_device(device: Optional[str]) -> Optional[str]:
    """
    The sink that an mpv output device plays to.
    :param device: mpv name of the output device, see :func:`is_sound_server_device`.
    :return: Name of the sink, None for the default sink (also for a device that does not play through PulseAudio/PipeWire).
    """
    if not is_sound_server_device(device) or not device or "/" not in device:
        return None
    return device.split("/", 1)[1] or None


def output_sinks(devices: Iterable[Optional[str]]) -> Tuple[Optional[str], ...]:
    """
    The distinct sinks of LVA's output devices, in the given order.
    :param devices: mpv names of the output devices (assistant sounds, music), None for the default of mpv.
    :return: Sink names, None stands for the default sink.
    """
    sinks: List[Optional[str]] = []
    for device in devices:
        sink = sink_name_for_output_device(device)
        if sink not in sinks:
            sinks.append(sink)
    return tuple(sinks)


def changed_volume(reported: float, known: Optional[float]) -> Optional[float]:
    """
    Decide whether a volume reported by the sound server is a change.
    :param reported: Volume of the sink, 1.0 is 100 %. Above 100 % counts as 100 %.
    :param known: The volume LVA set or took over last, None if there is none yet.
    :return: The new volume 0.0 to 1.0, None if it did not change.
    """
    volume = max(0.0, min(1.0, reported))
    if known is not None and abs(volume - known) < _VOLUME_TOLERANCE:
        return None
    return volume


def apply_volume(volume: float, players: "Sequence[MpvMediaPlayer]", system_volume: "Optional[SystemVolume]") -> None:
    """
    Set the volume LVA plays at.
    :param volume: Volume 0.0 to 1.0.
    :param players: The mpv players. Get the volume when there is no system volume.
    :param system_volume: The volume of the sinks, None when the players get the volume (``--enable-volume-hardware-sync 0``).
    """
    if system_volume is not None:
        system_volume.set_volume(volume)
        return
    volume_percent = int(round(volume * 100))
    for player in players:
        player.set_volume(volume_percent)


def apply_startup_volume(volume: float, players: "Sequence[MpvMediaPlayer]", system_volume: "Optional[SystemVolume]") -> None:
    """
    Set the stored volume at start. With a system volume the players play at 100 % and the sinks get the stored volume once the sound
    server is reachable.
    :param volume: The stored volume 0.0 to 1.0.
    :param players: The mpv players.
    :param system_volume: The volume of the sinks, None when the players get the volume.
    """
    if system_volume is not None:
        _LOGGER.debug("Players play at 100 %%, the sinks get the volume")
        for player in players:
            player.set_volume(100)
    apply_volume(volume, players, system_volume)


def create_system_volume(enabled: bool, devices: Sequence[Optional[str]], sendspin_bridge: bool) -> "Optional[SystemVolume]":
    """
    Create the volume of the sinks for ``--enable-volume-hardware-sync``.
    :param enabled: Whether the sinks get the volume. If not, the players get it.
    :param devices: Active output devices of the assistant sounds and of the music.
    :param sendspin_bridge: Whether the Sendspin bridge is on. When enabled, its volume and mute are no longer synced, which is logged as a warning.
    :return: The volume of the sinks, None when not enabled.
    """
    if not enabled:
        _LOGGER.debug("Volume hardware sync off: the mpv players get the volume")
        return None
    if sendspin_bridge:
        _LOGGER.warning(
            "Volume hardware sync: volume and mute are not synced with the Sendspin group, because a Sendspin player on the same sink would be lowered twice. Ducking of the Sendspin player is not affected"
        )
    for device in devices:
        if not is_sound_server_device(device):
            _LOGGER.warning("Output device %s does not play through PulseAudio/PipeWire, the volume is set on the default sink instead", device)
    sinks = output_sinks(devices)
    _LOGGER.info("Volume hardware sync: the volume is set on %s", _describe_sinks(sinks))
    return SystemVolume(sinks)


def start_system_volume(state: "ServerState") -> "Optional[asyncio.Task[None]]":
    """
    Start following the sinks. A change by someone else goes through the media player entity, like a volume set in Home Assistant, or is
    only stored when there is no entity yet. Must be called on the event loop.
    :param state: The server state.
    :return: The task, to be cancelled on shutdown, None when the players get the volume.
    """
    system_volume = state.system_volume
    if system_volume is None:
        return None

    def take_over(volume: float) -> None:
        entity = state.media_player_entity
        if entity is not None:
            entity.on_system_volume_changed(volume)
        else:
            state.persist_volume(volume)

    return system_volume.start(take_over)


class SystemVolume:
    """
    Keeps the volume of LVA's sinks in the sound server and reports changes made by others.

    :meth:`set_volume` is thread-safe and only notes the request. :meth:`run` does the work on the event loop: it connects to the sound
    server (``PULSE_SERVER``), sets a requested volume on every sink and follows the sinks. It never raises: without a sound server the
    request waits until it is reachable.
    """

    def __init__(self, sinks: Sequence[Optional[str]]) -> None:
        """
        :param sinks: Names of the sinks, None for the default sink. See :func:`output_sinks`.
        """
        self._sinks = tuple(sinks)
        self._lock = threading.Lock()
        self._requested: Optional[float] = None
        self._known: Optional[float] = None
        self._on_changed: Optional[Callable[[float], None]] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None

    @property
    def sinks(self) -> Tuple[Optional[str], ...]:
        """Names of the sinks, None stands for the default sink."""
        return self._sinks

    def set_output_devices(self, devices: Iterable[Optional[str]]) -> None:
        """
        Move the volume to the sinks of other output devices. The new sinks get LVA's volume, the old ones keep theirs. Thread-safe.
        :param devices: Active output devices of the assistant sounds and of the music.
        """
        sinks = output_sinks(devices)
        with self._lock:
            if sinks == self._sinks:
                _LOGGER.debug("Output devices changed, the volume stays on %s", _describe_sinks(sinks))
                return
            _LOGGER.info("Volume hardware sync: the volume is now set on %s (was %s)", _describe_sinks(sinks), _describe_sinks(self._sinks))
            self._sinks = sinks
            if self._requested is None:
                self._requested = self._known
        self._wake_up()

    def start(self, on_changed: Callable[[float], None]) -> "asyncio.Task[None]":
        """
        Start :meth:`run` as a task. Must be called on the event loop.
        :param on_changed: Called on the event loop with the new volume (0.0 to 1.0) when someone else changed the volume of a sink.
        :return: The task, to be cancelled on shutdown.
        """
        self._on_changed = on_changed
        return asyncio.get_running_loop().create_task(self.run())

    def set_volume(self, volume: float) -> None:
        """
        Set the volume of the sinks.
        :param volume: Volume 0.0 to 1.0.
        """
        with self._lock:
            self._requested = max(0.0, min(1.0, volume))
        _LOGGER.debug("Sink volume %.3f requested for %s", volume, _describe_sinks(self._sinks))
        self._wake_up()

    async def run(self) -> None:
        """Connect to the sound server and keep the sinks at LVA's volume. Runs until cancelled."""
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        retry = _RETRY_MIN_SECONDS
        reported = False
        while True:
            try:
                async with pulsectl_asyncio.PulseAsync("linux-voice-assistant-volume") as pulse:
                    _LOGGER.info("Connected to the sound server, LVA's volume is the volume of %s", _describe_sinks(self._sinks))
                    _LOGGER.debug("Sound server for the volume: PULSE_SERVER=%s", os.environ.get("PULSE_SERVER", "(not set, the default of libpulse)"))
                    retry = _RETRY_MIN_SECONDS
                    reported = False
                    await self._follow(pulse)
            except Exception as err:  # pylint: disable=broad-exception-caught
                if not reported:
                    _LOGGER.warning("Cannot set the volume of %s, the sound server is not reachable (%s). Retrying", _describe_sinks(self._sinks), err)
                    reported = True
                else:
                    _LOGGER.debug("Sound server still not reachable for the volume (%s), retrying in %.0f s", err, retry)
            await asyncio.sleep(retry)
            retry = min(retry * 2, _RETRY_MAX_SECONDS)

    def _wake_up(self) -> None:
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _follow(self, pulse: Any) -> None:
        """Set a requested volume now and whenever one is requested, and check the sinks whenever the sound server reports a change."""
        assert self._wake is not None
        changes: "asyncio.Queue[None]" = asyncio.Queue()
        events = asyncio.create_task(self._note_sink_changes(pulse, changes))
        try:
            await self._check(pulse)
            while True:
                self._wake.clear()
                await self._apply(pulse)
                wake = asyncio.create_task(self._wake.wait())
                change = asyncio.create_task(changes.get())
                done, pending = await asyncio.wait({wake, change, events}, return_when=asyncio.FIRST_COMPLETED)
                for task in pending - {events}:
                    task.cancel()
                if events in done:
                    events.result()
                    return
                if change in done:
                    await self._check(pulse)
        finally:
            events.cancel()

    async def _note_sink_changes(self, pulse: Any, changes: "asyncio.Queue[None]") -> None:
        async for event in pulse.subscribe_events("sink", "server"):
            if event.t in ("change", "new"):
                changes.put_nowait(None)

    async def _apply(self, pulse: Any) -> None:
        with self._lock:
            requested = self._requested
            self._requested = None
        if requested is None:
            return
        self._known = requested
        for name in self._sinks:
            sink = await self._find_sink(pulse, name)
            if sink is None:
                continue
            _LOGGER.debug("Sink %s: volume %.3f -> %.3f", sink.name, sink.volume.value_flat, requested)
            await pulse.volume_set_all_chans(sink, requested)

    async def _check(self, pulse: Any) -> None:
        """Take over the volume of a sink that someone else changed. A pending request wins, it is set right after."""
        with self._lock:
            if self._requested is not None:
                return
        for name in self._sinks:
            sink = await self._find_sink(pulse, name)
            if sink is None:
                continue
            volume = changed_volume(sink.volume.value_flat, self._known)
            if volume is None:
                continue
            _LOGGER.debug("Sink %s changed by someone else: volume %s -> %.3f, taking it over", sink.name, _describe_volume(self._known), volume)
            self._known = volume
            if self._on_changed is not None:
                self._on_changed(volume)
            return

    async def _find_sink(self, pulse: Any, name: Optional[str]) -> Any:
        try:
            if name is None:
                return await pulse.get_sink_by_name((await pulse.server_info()).default_sink_name)
            return await pulse.get_sink_by_name(name)
        except pulsectl.PulseOperationFailed:
            _LOGGER.error("Cannot set the volume: sink %s not found in the sound server", name or "(default sink)")
            return None


def _describe_sinks(sinks: Sequence[Optional[str]]) -> str:
    return ", ".join(f"sink {name}" if name else "the default sink" for name in sinks)


def _describe_volume(volume: Optional[float]) -> str:
    return "unknown" if volume is None else f"{volume:.3f}"
