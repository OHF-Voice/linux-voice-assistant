import logging
import time
from abc import abstractmethod
from collections.abc import Iterable
from typing import Callable, List, Optional, Union

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    BinarySensorStateResponse,
    EventResponse,
    LightCommandRequest,
    LightStateResponse,
    ListEntitiesBinarySensorResponse,
    ListEntitiesEventResponse,
    ListEntitiesLightResponse,
    ListEntitiesMediaPlayerResponse,
    ListEntitiesNumberResponse,
    ListEntitiesRequest,
    ListEntitiesSelectResponse,
    ListEntitiesSwitchResponse,
    ListEntitiesTextSensorResponse,
    MediaPlayerCommandRequest,
    MediaPlayerStateResponse,
    NumberCommandRequest,
    NumberStateResponse,
    SelectCommandRequest,
    SelectStateResponse,
    SubscribeHomeAssistantStatesRequest,
    SwitchCommandRequest,
    SwitchStateResponse,
    TextSensorStateResponse,
)
from aioesphomeapi.model import (
    ColorMode,
    EntityCategory,
    MediaPlayerCommand,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    NumberMode,
)
from google.protobuf import message

from .api_server import APIServer
from .ducking import Ducking
from .mpv_player import MpvMediaPlayer
from .player.system_volume import SystemVolume, apply_volume
from .sendspin.player import SendspinPlayer, SendspinStatus
from .util import call_all

SENDSPIN_URI_PREFIX = "sendspin://"
# Seconds after LVA set the volume or stopped the Sendspin player in which its reported status is not taken over
_SENDSPIN_GUARD_SECONDS = 2.0
# Seconds after the last ducking in which the lowered group volume may still be reported (the stream or group is restored a moment later)
_SENDSPIN_DUCK_SETTLE_SECONDS = 2.0
# Seconds after the ducking in which a volume that LVA had during it, reported again by the group, is stale and not a change of the user
_SENDSPIN_STALE_SECONDS = 8.0
# Percent by which the reported group volume may differ from the ducked volume (rounding in LVA, in the sound server and in the player)
_SENDSPIN_DUCK_ROUNDING_PERCENT = 1

SUPPORTED_MEDIA_PLAYER_FEATURES = (
    MediaPlayerEntityFeature.PLAY
    | MediaPlayerEntityFeature.PAUSE
    | MediaPlayerEntityFeature.STOP
    | MediaPlayerEntityFeature.PLAY_MEDIA
    | MediaPlayerEntityFeature.VOLUME_SET
    | MediaPlayerEntityFeature.VOLUME_MUTE
    | MediaPlayerEntityFeature.MEDIA_ANNOUNCE
)


class ESPHomeEntity:
    def __init__(self, server: APIServer) -> None:
        self.server = server

    @abstractmethod
    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        pass


# -----------------------------------------------------------------------------


class MediaPlayerEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        music_player: MpvMediaPlayer,
        announce_player: MpvMediaPlayer,
        alarm_player: MpvMediaPlayer,
        ducking: Ducking,
        initial_volume: float = 1.0,
        on_volume_changed: Optional[Callable[[float], None]] = None,
        sendspin_player: Optional[SendspinPlayer] = None,
        system_volume: Optional[SystemVolume] = None,
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self.state = MediaPlayerState.IDLE
        self.volume = max(0.0, min(1.0, initial_volume))
        self.muted = False
        self.previous_volume = 1.0
        self.music_player = music_player
        self.announce_player = announce_player
        self.alarm_player = alarm_player
        self._ducking = ducking
        self.sendspin_player = sendspin_player
        self.system_volume = system_volume
        self._sendspin_state = "idle"
        self._sendspin_volume_guard_until = 0.0
        self._sendspin_ignore_until = 0.0
        self._sendspin_ducking_until = 0.0
        self._sendspin_episode_volumes: List[int] = []
        self._announcing = False
        self._announcement_id = 0
        self._on_volume_changed = on_volume_changed
        self.apply_volume_from_state(initial_volume)
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def _broadcast_state(self, msgs: Iterable[message.Message]) -> None:
        """Push an asynchronous state change to all connected clients.

        Playback-completion callbacks fire outside any request, so the update
        must reach every subscribed client rather than the single connection in
        ``self.server`` (which may belong to another client, or be closed).
        """
        state = getattr(self.server, "state", None)
        if state is not None:
            state.broadcast(msgs)
        else:  # pragma: no cover - no ServerState (e.g. a bare APIServer)
            self.server.send_messages(msgs)

    def play(
        self,
        url: Union[str, List[str]],
        announcement: bool = False,
        done_callback: Optional[Callable[[], None]] = None,
    ) -> Iterable[message.Message]:
        if announcement:
            self._log.debug("PLAY: announcement true")
            # The announce player is shared with the voice replies, which can replace the announcement
            self.announce_player.play(url, done_callback=self._begin_announcement(done_callback), done_on_supersede=True)
        else:
            self._log.debug("PLAY: announcement false")
            self._stop_sendspin_for_music()
            # Music
            self.music_player.play(
                url,
                done_callback=lambda: call_all(
                    lambda: self._broadcast_state([self._update_state(MediaPlayerState.IDLE)]),
                    done_callback,
                ),
            )

        yield self._update_state(MediaPlayerState.ANNOUNCING if announcement else MediaPlayerState.PLAYING)

    @property
    def announcing(self) -> bool:
        """True while a media player announcement plays."""
        return self._announcing

    def pause(self) -> MediaPlayerStateResponse:
        """Pause LVA's music, or the Sendspin player if it is what plays. Also used for peripheral commands."""
        self._log.debug("Executing PAUSE (Sendspin active: %s)", self._sendspin_is_active())
        if self._sendspin_is_active() and self.sendspin_player is not None:
            self.sendspin_player.pause_playback()
            self._sendspin_state = "idle"
            return self._update_state(MediaPlayerState.IDLE)

        self.music_player.pause()
        return self._update_state(MediaPlayerState.PAUSED)

    def resume(self) -> MediaPlayerStateResponse:
        """Resume LVA's music. If it has nothing to resume, play the Sendspin player. Also used for peripheral commands."""
        self._log.debug("Executing PLAY / RESUME (Sendspin: %s, own music playing: %s, paused: %s)", self.sendspin_player is not None, self.music_player.is_playing, self.music_player.is_paused)
        if self.sendspin_player is not None and not (self.music_player.is_playing or self.music_player.is_paused):
            # Nothing of LVA to resume, so PLAY goes to Sendspin like on ESPHome devices; the next status poll reports the result
            self.sendspin_player.play()
            return self._get_state_message()

        self.music_player.resume()
        return self._update_state(MediaPlayerState.PLAYING)

    def stop(self) -> MediaPlayerStateResponse:
        """Stop LVA's music, or the Sendspin player if it is what plays. Also used for peripheral commands."""
        self._log.debug("Executing STOP (Sendspin active: %s)", self._sendspin_is_active())
        if self._sendspin_is_active() and self.sendspin_player is not None:
            self.sendspin_player.stop()
            self._sendspin_state = "idle"
        else:
            self.music_player.stop()
        return self._update_state(MediaPlayerState.IDLE)

    def set_volume(self, volume: float) -> None:
        """
        Set the volume of the players, save it and send it to a Sendspin player as its group volume. Also used for peripheral commands.
        :param volume: Volume 0.0 to 1.0.

        With a system volume (``--enable-volume-hardware-sync 1``) nothing is sent to the Sendspin player, see :meth:`_syncs_sendspin_volume`.
        """
        if self.sendspin_player is not None and self._ducking.is_sendspin_ducking:
            self._remember_episode_volume(int(round(self.volume * 100)))
        self._apply_volume(volume, persist=True)
        if hasattr(self.server, "state") and getattr(self.server, "state", None) is not None:
            self._log.debug("Persisting volume to preferences")
            self.server.state.persist_volume(self.volume)
        else:
            self._log.warning("Cannot persist volume - server.state not available")
        if self._syncs_sendspin_volume():
            assert self.sendspin_player is not None
            self._sendspin_volume_guard_until = time.monotonic() + _SENDSPIN_GUARD_SECONDS
            self._ducking.set_sendspin_volume(int(round(self.volume * 100)))

    def on_system_volume_changed(self, volume: float) -> None:
        """
        Take over the volume of the sink that someone else changed (``--enable-volume-hardware-sync 1``), like a volume set in Home Assistant.
        Ends a mute. Called on the event loop.
        :param volume: Volume 0.0 to 1.0.
        """
        self._log.debug("Taking over sink volume %.3f (was %.3f, muted: %s)", volume, self.volume, self.muted)
        self.muted = False
        self.set_volume(volume)
        self._broadcast_state([self._get_state_message()])

    def on_sendspin_status(self, status: Optional[SendspinStatus]) -> None:
        """
        Mirror the Sendspin player into the entity. Called about once a second from the polling thread.
        :param status: Status of the Sendspin player, None if it is unreachable.
        """
        previous = self._sendspin_state
        self._sendspin_state = status.state if status is not None else "idle"
        if time.monotonic() < self._sendspin_ignore_until:
            self._sendspin_state = "idle"
        if self._sendspin_state != previous:
            self._log.debug("Sendspin state %s => %s (own music playing: %s, announcing: %s)", previous, self._sendspin_state, self.music_player.is_playing, self._announcing)

        changed = False
        if self._sendspin_state == "playing" and previous != "playing" and (self.music_player.is_playing or self.music_player.is_paused):
            # Like on ESPHome devices, a source that starts replaces the active one
            self._log.debug("Stopping LVA's music, Sendspin replaces it")
            self.music_player.stop()

        if not (self.music_player.is_playing or self.music_player.is_paused) and not self._announcing:
            new_state = MediaPlayerState.PLAYING if self._sendspin_state == "playing" else MediaPlayerState.IDLE
            changed = self._set_sendspin_playback_state(new_state)

        if status is not None and self._syncs_sendspin_volume() and self._sync_volume_from_sendspin(status):
            changed = True

        if changed:
            self._broadcast_state([self._get_state_message()])

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        self._log.debug("handle_message called with msg: %s", msg)

        if isinstance(msg, MediaPlayerCommandRequest) and (msg.key == self.key):
            self._log.debug("MediaPlayerCommandRequest matched for this key")

            if msg.has_media_url and msg.media_url.startswith(SENDSPIN_URI_PREFIX):
                self._play_sendspin_uri(msg.media_url)
                yield self._get_state_message()

            elif msg.has_media_url:
                self._log.debug("Executing PLAY")
                self._log.debug("Message has media URL: %s", msg.media_url)
                announcement = msg.has_announcement and msg.announcement
                yield from self.play(msg.media_url, announcement=announcement)

            elif msg.has_command:
                self._log.debug("Message has command: %s", msg.command)
                command = MediaPlayerCommand(msg.command)

                if msg.command == MediaPlayerCommand.PAUSE:
                    yield self.pause()

                elif msg.command == MediaPlayerCommand.PLAY:
                    yield self.resume()

                elif command == MediaPlayerCommand.STOP:
                    yield self.stop()

                elif command == MediaPlayerCommand.MUTE:
                    self._log.debug("Executing MUTE")
                    self._set_muted(True)
                    yield self._update_state(self.state)

                elif command == MediaPlayerCommand.UNMUTE:
                    self._log.debug("Executing UNMUTE")
                    self._set_muted(False)
                    yield self._update_state(self.state)

            elif msg.has_volume:
                self._log.debug("Message has volume: %.2f", msg.volume)
                self.set_volume(msg.volume)
                yield self._update_state(self.state)

        elif isinstance(msg, ListEntitiesRequest):
            self._log.debug("ListEntitiesRequest received")
            yield ListEntitiesMediaPlayerResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                supports_pause=True,
                feature_flags=SUPPORTED_MEDIA_PLAYER_FEATURES,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self._log.debug("SubscribeHomeAssistantStatesRequest received")
            yield self._get_state_message()

    def _update_state(self, new_state: MediaPlayerState) -> MediaPlayerStateResponse:
        self._log.debug("SET NEW STATE: %s => %s", self.state, new_state)
        self._log.debug("SET NEW STATE: %s => %s", self.state.name, new_state.name)
        self.state = new_state
        self._notify_peripherals()
        return self._get_state_message()

    def _notify_peripherals(self) -> None:
        """Tell the peripheral API that the media player state changed, which has no event of its own."""
        state = getattr(self.server, "state", None)
        api = getattr(state, "peripheral_api", None)
        if api is not None:
            api.refresh_status_sync()

    def _get_state_message(self) -> MediaPlayerStateResponse:
        return MediaPlayerStateResponse(
            key=self.key,
            state=self.state,
            volume=self.volume,
            muted=self.muted,
        )

    def apply_volume_from_state(self, volume: float) -> None:
        """Synchronize the local volume with the stored state without persisting."""

        clamped = max(0.0, min(1.0, float(volume)))

        if self.muted:
            self.previous_volume = clamped
            return

        self._apply_volume(clamped, persist=False)

    def set_volume_callback(self, callback: Optional[Callable[[float], None]]) -> None:
        """Update the callback invoked when the volume changes."""

        self._on_volume_changed = callback

    def _apply_volume(
        self,
        volume: float,
        *,
        persist: bool,
        remember: bool = True,
    ) -> None:
        normalized = max(0.0, min(1.0, float(volume)))
        self._set_output_volume(normalized)

        self.volume = normalized

        if remember:
            self.previous_volume = normalized

        if self._on_volume_changed and persist:
            self._on_volume_changed(normalized)

    def _syncs_sendspin_volume(self) -> bool:
        """
        Whether volume and mute are kept in step with the group of a Sendspin player. Not with a system volume: the player plays on the
        sink whose volume is LVA's volume, so its group volume would lower it a second time.
        """
        if self.sendspin_player is None:
            return False
        return self.system_volume is None

    def _set_output_volume(self, volume: float) -> None:
        apply_volume(volume, (self.music_player, self.announce_player, self.alarm_player), self.system_volume)

    def _begin_announcement(self, done_callback: Optional[Callable[[], None]]) -> Callable[[], None]:
        """
        Duck the music and the alarm while an announcement plays and report ``announcing``.
        :param done_callback: Callback of the announcement.
        :return: The callback, extended to restore the volume and the state when the announcement is over.
        """
        self._announcing = True
        self._announcement_id += 1
        announcement_id = self._announcement_id
        self._log.debug("Announcement starts (music playing: %s, paused: %s, Sendspin: %s)", self.music_player.is_playing, self.music_player.is_paused, self._sendspin_state)
        self._ducking.duck(owner="media_announcement")

        return lambda: call_all(lambda: self._announcement_finished(announcement_id), done_callback)

    def _announcement_finished(self, announcement_id: int) -> None:
        # A replaced announcement ends after the next one started, which owns the state now
        if not self._announcing or announcement_id != self._announcement_id:
            return

        self._announcing = False
        self._log.debug("Announcement over, ending its ducking")
        self._ducking.unduck(owner="media_announcement")

        if self.music_player.is_paused:
            new_state = MediaPlayerState.PAUSED
        elif self.music_player.is_playing or self._sendspin_state == "playing":
            new_state = MediaPlayerState.PLAYING
        else:
            new_state = MediaPlayerState.IDLE
        self._broadcast_state([self._update_state(new_state)])

    def _set_muted(self, muted: bool, forward: bool = True) -> None:
        """
        Mute or unmute the players. The volume before the mute is restored on unmute.
        :param muted: True to mute.
        :param forward: Also mute a Sendspin player. False when the change came from the Sendspin player.
        """
        if forward and self._syncs_sendspin_volume():
            assert self.sendspin_player is not None
            self._sendspin_volume_guard_until = time.monotonic() + _SENDSPIN_GUARD_SECONDS
            self.sendspin_player.set_muted(muted)

        if muted == self.muted:
            return

        if muted:
            self.previous_volume = self.volume
            self.volume = 0
        else:
            self.volume = self.previous_volume
        self._set_output_volume(self.volume)
        self.muted = muted
        if hasattr(self.server, "state") and getattr(self.server, "state", None) is not None:
            self.server.state.persist_volume(self.volume)

    def _sendspin_is_active(self) -> bool:
        """Whether Sendspin is what the entity currently plays: it plays and LVA's own music player does not."""
        return self._sendspin_state == "playing" and not (self.music_player.is_playing or self.music_player.is_paused)

    def _set_sendspin_playback_state(self, new_state: MediaPlayerState) -> bool:
        """
        Set the playback state that comes from the Sendspin player and tell the peripherals when playback starts.
        :param new_state: The new state.
        :return: True if the state changed.
        """
        if new_state == self.state:
            return False

        self._log.debug("Playback state from Sendspin: %s => %s", self.state.name, new_state.name)
        self.state = new_state
        self._notify_peripherals()
        satellite = getattr(getattr(self.server, "state", None), "satellite", None)
        if new_state == MediaPlayerState.PLAYING and satellite is not None:
            satellite.emit_media_playing()
        return True

    def _stop_sendspin_for_music(self) -> None:
        """Stop a playing Sendspin player, because music started from Home Assistant replaces it."""
        player = self.sendspin_player
        if player is None:
            return

        status = player.status()
        if status is not None and status.state == "playing":
            self._log.debug("Stopping the Sendspin player, music from Home Assistant replaces it")
            player.stop()
            self._sendspin_state = "idle"
            self._sendspin_ignore_until = time.monotonic() + _SENDSPIN_GUARD_SECONDS

    def _play_sendspin_uri(self, uri: str) -> None:
        """
        Handle a ``sendspin://`` media URL. Only ``sendspin://current`` is supported, it resumes the Sendspin player.
        :param uri: The media URL from Home Assistant.
        """
        if self.sendspin_player is None:
            self._log.warning("Ignoring %s: the Sendspin bridge is off (--enable-sendspin-bridge 0)", uri)
        elif uri == f"{SENDSPIN_URI_PREFIX}current":
            self._log.debug("Resuming the Sendspin player for %s", uri)
            self.sendspin_player.play()
        else:
            self._log.warning("Ignoring %s: connecting to a Sendspin server is not supported, the player announces itself", uri)

    def _sync_volume_from_sendspin(self, status: SendspinStatus) -> bool:
        """
        Take over the group volume and mute of the Sendspin player, also while the player is paused or stopped and while LVA ducks it (the assistant speaks, a timer rings),
        like a volume set on the ESPHome player. The music stays ducked at its share of the new volume (LVA's own music through its players, the Sendspin player through
        :meth:`SendspinPlayer.set_volume`) and is restored to it when ducking ends. While LVA lowers the group volume, the lowered volume that the ducking itself causes is not a change and is skipped. Skipped shortly after LVA set the volume.
        Not called with a system volume, see :meth:`_syncs_sendspin_volume`.
        :param status: Status of the Sendspin player.
        :return: True if the entity changed.
        """
        player = self.sendspin_player
        now = time.monotonic()
        if player is None or now < self._sendspin_volume_guard_until:
            return False

        lowered = self._ducking.lowers_sendspin_volume
        if lowered:
            self._sendspin_ducking_until = now + _SENDSPIN_DUCK_SETTLE_SECONDS

        changed = False
        if status.muted != self.muted:
            self._log.debug("Taking over mute %s from Sendspin", status.muted)
            self._set_muted(status.muted, forward=False)
            changed = True

        current = int(round(self.volume * 100))
        ducking = lowered or now < self._sendspin_ducking_until
        if ducking:
            self._remember_episode_volume(current)
        elif now >= self._sendspin_ducking_until + _SENDSPIN_STALE_SECONDS:
            self._sendspin_episode_volumes.clear()

        if status.volume is None or self.muted or status.volume == current:
            return changed

        if ducking and self._is_ducked_volume(status.volume, current, self._ducking.sendspin_duck_factor):
            return changed

        if self._is_stale_volume(status.volume, current, self._ducking.sendspin_duck_factor):
            # A synchronized group can report a volume of before the last change for a while, or lag behind the stream: LVA keeps its volume and sets it again
            self._log.debug("Ignoring group volume %d from Sendspin, a volume of before the last change (now %d, ducked: %s), setting %d again", status.volume, current, lowered, current)
            self._sendspin_volume_guard_until = now + _SENDSPIN_GUARD_SECONDS
            self._ducking.set_sendspin_volume(current)
            return changed

        self._log.debug("Taking over group volume %d from Sendspin (was %d, ducked: %s)", status.volume, current, lowered)
        if ducking:
            self._remember_episode_volume(current)
        self._apply_volume(status.volume / 100, persist=True)
        if hasattr(self.server, "state") and getattr(self.server, "state", None) is not None:
            self.server.state.persist_volume(self.volume)
        if lowered:
            # The Sendspin player stays ducked at its share of the new volume, and the new volume is what is restored when ducking ends
            self._ducking.set_sendspin_volume(status.volume)

        return True

    def _remember_episode_volume(self, percent: int) -> None:
        """Remember a volume that LVA had while it ducked the Sendspin player, to tell a stale report of it from a change of the user."""
        if percent not in self._sendspin_episode_volumes:
            self._sendspin_episode_volumes.append(percent)

    def _is_stale_volume(self, volume: int, current: int, factor: float) -> bool:
        """
        Whether a group volume is one that LVA had during the ducking before its current volume, or the ducked share of it.
        :param volume: Group volume 0-100 reported by the Sendspin player.
        :param current: Current volume 0-100 of the entity.
        :param factor: Fraction of the volume that ducking leaves, 0.0 to 1.0.
        """
        return any(volume == before or self._is_ducked_volume(volume, before, factor) for before in self._sendspin_episode_volumes if before != current)

    @staticmethod
    def _is_ducked_volume(volume: int, real_volume: int, factor: float) -> bool:
        """
        Whether a group volume is what LVA's ducking makes of the real volume.
        :param volume: Group volume 0-100 reported by the Sendspin player.
        :param real_volume: Volume 0-100 of the entity before ducking.
        :param factor: Fraction of the volume that ducking leaves, 0.0 to 1.0.
        """
        return abs(volume - int(round(real_volume * factor))) <= _SENDSPIN_DUCK_ROUNDING_PERCENT


# -----------------------------------------------------------------------------


class MuteSwitchEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_muted: Callable[[], bool],
        set_muted: Callable[[bool], None],
        remote_unmute_enabled: bool = True,
    ) -> None:
        """
        A Mute switch in Home Assistant, or a read-only Mute status when remote unmute is disabled.
        :param remote_unmute_enabled: Whether Home Assistant may change the mute. If False, the entity is a binary sensor and only a peripheral can unmute.
        """
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_muted = get_muted
        self._set_muted = set_muted
        self._remote_unmute_enabled = remote_unmute_enabled
        self._switch_state = self._get_muted()  # Sync internal state with actual muted value on init

    def update_set_muted(self, set_muted: Callable[[bool], None]) -> None:
        # Update the callback used to change the mute state.
        self._set_muted = set_muted

    def update_get_muted(self, get_muted: Callable[[], bool]) -> None:
        # Update the callback used to read the mute state.
        self._get_muted = get_muted

    def sync_with_state(self) -> None:
        # Sync internal switch state with the actual mute state.
        self._switch_state = self._get_muted()

    def state_message(self) -> Union[SwitchStateResponse, BinarySensorStateResponse]:
        """The current mute state, to send to Home Assistant."""
        if self._remote_unmute_enabled:
            return SwitchStateResponse(key=self.key, state=self._switch_state)
        return BinarySensorStateResponse(key=self.key, state=self._switch_state)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SwitchCommandRequest) and (msg.key == self.key) and self._remote_unmute_enabled:
            # User toggled the switch - update our internal state and trigger actions
            new_state = bool(msg.state)
            self._switch_state = new_state
            self._set_muted(new_state)
            # Return the new state immediately
            yield self.state_message()
        elif isinstance(msg, ListEntitiesRequest):
            if self._remote_unmute_enabled:
                yield ListEntitiesSwitchResponse(
                    object_id=self.object_id,
                    key=self.key,
                    name=self.name,
                    entity_category=EntityCategory.CONFIG,
                    icon="mdi:microphone-off",
                )
            else:
                yield ListEntitiesBinarySensorResponse(
                    object_id=self.object_id,
                    key=self.key,
                    name=self.name,
                    entity_category=EntityCategory.DIAGNOSTIC,
                    icon="mdi:microphone-off",
                )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            # Always return our internal switch state
            self.sync_with_state()
            yield self.state_message()


class ThinkingSoundEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_thinking_sound_enabled: Callable[[], bool],
        set_thinking_sound_enabled: Callable[[bool], None],
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_thinking_sound_enabled = get_thinking_sound_enabled
        self._set_thinking_sound_enabled = set_thinking_sound_enabled
        self._switch_state = self._get_thinking_sound_enabled()  # Sync internal state

    def update_get_thinking_sound_enabled(self, get_thinking_sound_enabled: Callable[[], bool]) -> None:
        # Update the callback used to read the thinking sound enabled state.
        self._get_thinking_sound_enabled = get_thinking_sound_enabled

    def update_set_thinking_sound_enabled(self, set_thinking_sound_enabled: Callable[[bool], None]) -> None:
        # Update the callback used to change the thinking sound enabled state.
        self._set_thinking_sound_enabled = set_thinking_sound_enabled

    def sync_with_state(self) -> None:
        # Sync internal switch state with the actual thinking sound enabled state.
        self._switch_state = self._get_thinking_sound_enabled()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SwitchCommandRequest) and (msg.key == self.key):
            # User toggled the switch - update our internal state and trigger actions
            new_state = bool(msg.state)
            self._switch_state = new_state
            self._set_thinking_sound_enabled(new_state)
            # Return the new state immediately
            yield SwitchStateResponse(key=self.key, state=self._switch_state)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesSwitchResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                icon="mdi:music-note",
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            # Always return our internal switch state
            self.sync_with_state()
            yield SwitchStateResponse(key=self.key, state=self._switch_state)


class TimerRingingSwitchEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_ringing: Callable[[], bool],
        set_ringing: Callable[[bool], None],
    ) -> None:
        """
        The "Timer ringing" switch in Home Assistant. It is on while a timer rings on the device. Turning it on adds a timer that is due
        now, turning it off stops the ringing.
        :param get_ringing: Returns whether a timer rings now.
        :param set_ringing: Adds the timer of the switch (True) or stops the ringing (False).
        """
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_ringing = get_ringing
        self._set_ringing = set_ringing
        self._switch_state = self._get_ringing()

    def update_get_ringing(self, get_ringing: Callable[[], bool]) -> None:
        # Update the callback used to read the ringing state.
        self._get_ringing = get_ringing

    def update_set_ringing(self, set_ringing: Callable[[bool], None]) -> None:
        # Update the callback used to start or stop the alarm.
        self._set_ringing = set_ringing

    def sync_with_state(self) -> None:
        # Sync internal switch state with the actual ringing state.
        self._switch_state = self._get_ringing()

    def state_message(self) -> SwitchStateResponse:
        """The current ringing state, to send to Home Assistant."""
        return SwitchStateResponse(key=self.key, state=self._switch_state)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SwitchCommandRequest) and (msg.key == self.key):
            self._set_ringing(bool(msg.state))
            # Report what the device does now, not what was asked: the alarm may have stopped on its own in the meantime.
            self.sync_with_state()
            yield self.state_message()
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesSwitchResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                icon="mdi:timer-alert",
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield self.state_message()


class VoicePipelineSelectEntity(ESPHomeEntity):
    """Select "Voice pipeline": which voice pipeline LVA uses (Standard, Second-verification), see ``pipeline/choice.py``."""

    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        options: List[str],
        get_choice: Callable[[], str],
        set_choice: Callable[[str], bool],
    ) -> None:
        """
        Create the entity.
        :param options: The names of the options, in the order Home Assistant shows them.
        :param get_choice: Reads the name of the chosen option.
        :param set_choice: Changes the choice to an option, returns False if the name is unknown.
        """
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self.options = options
        self._get_choice = get_choice
        self._set_choice = set_choice
        self._state = self._get_choice()

    def update_get_choice(self, get_choice: Callable[[], str]) -> None:
        """Replace the callback that reads the choice, after a reconnect."""
        self._get_choice = get_choice

    def update_set_choice(self, set_choice: Callable[[str], bool]) -> None:
        """Replace the callback that changes the choice, after a reconnect."""
        self._set_choice = set_choice

    def sync_with_state(self) -> None:
        """Take the state from the stored choice."""
        self._state = self._get_choice()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SelectCommandRequest) and (msg.key == self.key):
            self._set_choice(msg.state)
            self.sync_with_state()
            yield SelectStateResponse(key=self.key, state=self._state)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesSelectResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                options=self.options,
                entity_category=EntityCategory.CONFIG,
                icon="mdi:source-branch",
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield SelectStateResponse(key=self.key, state=self._state)


class ActiveVoicePipelineSensorEntity(ESPHomeEntity):
    """Text sensor "Active voice pipeline": the voice pipeline that runs, which can differ from the select "Voice pipeline"."""

    def __init__(self, server: APIServer, key: int, name: str, object_id: str, get_active: Callable[[], str]) -> None:
        """
        Create the entity.
        :param get_active: Reads the name of the pipeline that runs.
        """
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_active = get_active

    def update_get_active(self, get_active: Callable[[], str]) -> None:
        """Replace the callback that reads the running pipeline, after a reconnect."""
        self._get_active = get_active

    def state_message(self) -> TextSensorStateResponse:
        """The name of the pipeline that runs, to send to Home Assistant."""
        return TextSensorStateResponse(key=self.key, state=self._get_active())

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesTextSensorResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.DIAGNOSTIC,
                icon="mdi:source-branch",
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            yield self.state_message()


class MicSettingEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_value: Callable[[], Union[float, str]],
        set_value: Callable[[Union[float, str]], None],
        min_value: float = 0.0,
        max_value: float = 1.0,
        options: Optional[List[str]] = None,
        icon: str = "mdi:microphone",
    ) -> None:
        ESPHomeEntity.__init__(self, server)
        self.key = key
        self.name = name
        self.object_id = object_id
        self.options = options  # If present, this behaves as a Dropdown
        self.min_value = min_value
        self.max_value = max_value
        self._get_value = get_value
        self._set_value = set_value
        self._state = self._get_value()
        self.icon = icon

    def sync_with_state(self) -> None:
        """Sync internal state with the actual value."""
        self._state = self._get_value()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        # --- 1. HANDLE COMMANDS FROM HOME ASSISTANT ---
        if self.options:
            if isinstance(msg, SelectCommandRequest) and (msg.key == self.key):
                new_val = msg.state
                self._state = new_val
                self._set_value(new_val)
                yield SelectStateResponse(key=self.key, state=new_val)
        else:
            if isinstance(msg, NumberCommandRequest) and (msg.key == self.key):
                new_val = msg.state
                self._state = new_val
                self._set_value(new_val)
                yield NumberStateResponse(key=self.key, state=new_val)

        # --- 2. DISCOVERY (TELL HA WHAT TYPE TO SHOW) ---
        if isinstance(msg, ListEntitiesRequest):
            if self.options:
                yield ListEntitiesSelectResponse(
                    object_id=self.object_id,
                    key=self.key,
                    name=self.name,
                    options=self.options,
                    entity_category=EntityCategory.CONFIG,
                    icon=self.icon,
                )
            else:
                yield ListEntitiesNumberResponse(
                    object_id=self.object_id,
                    key=self.key,
                    name=self.name,
                    min_value=self.min_value,
                    max_value=self.max_value,
                    step=1.0,
                    entity_category=EntityCategory.CONFIG,
                    icon=self.icon,
                )

        # --- 3. INITIAL SYNC / STATE UPDATES ---
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            if self.options:
                yield SelectStateResponse(key=self.key, state=str(self._state))
            else:
                yield NumberStateResponse(key=self.key, state=float(self._state))

    def update_get_value(self, get_value: Callable[[], Union[float, str]]) -> None:
        self._get_value = get_value

    def update_set_value(self, set_value: Callable[[Union[float, str]], None]) -> None:
        self._set_value = set_value


# -----------------------------------------------------------------------------


class OutputDeviceSelectEntity(ESPHomeEntity):
    """Select of an output device of the players (Output Device Default, Output Device Music)."""

    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_value: Callable[[], str],
        set_value: Callable[[str], None],
        options: List[str],
        icon: str,
    ) -> None:
        """
        Create the select.
        :param get_value: Returns the active option.
        :param set_value: Switches to the given option.
        :param options: Options offered in Home Assistant, mpv device names.
        :param icon: Icon shown in Home Assistant.
        """
        ESPHomeEntity.__init__(self, server)
        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_value = get_value
        self._set_value = set_value
        self.options = options
        self.icon = icon
        self._state = self._get_value()

    def sync_with_state(self) -> None:
        """Sync internal state with the active device."""
        self._state = self._get_value()

    def update_options(self, options: List[str]) -> None:
        """Replace the devices offered. Home Assistant reads them when it lists the entities, usually on its next connection."""
        self.options = options

    def update_get_value(self, get_value: Callable[[], str]) -> None:
        self._get_value = get_value

    def update_set_value(self, set_value: Callable[[str], None]) -> None:
        self._set_value = set_value

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SelectCommandRequest) and msg.key == self.key:
            self._set_value(msg.state)
            self.sync_with_state()
            yield SelectStateResponse(key=self.key, state=self._state)

        if isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesSelectResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                options=self.options,
                entity_category=EntityCategory.CONFIG,
                icon=self.icon,
            )

        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield SelectStateResponse(key=self.key, state=self._state)


class WakeWord1SensitivityNumberEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_sensitivity: Callable[[], float],
        set_sensitivity: Callable[[float], None],
        initial_value: float = 0.5,
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_sensitivity = get_sensitivity
        self._set_sensitivity = set_sensitivity
        self.value = initial_value
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def update_get_sensitivity(self, get_sensitivity: Callable[[], float]) -> None:
        self._get_sensitivity = get_sensitivity

    def update_set_sensitivity(self, set_sensitivity: Callable[[float], None]) -> None:
        self._set_sensitivity = set_sensitivity

    def sync_with_state(self) -> None:
        old_value = self.value
        self.value = self._get_sensitivity()
        self._log.debug("Entity synchronized: old=%.3f new=%.3f", old_value, self.value)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, NumberCommandRequest) and (msg.key == self.key):
            new_value = float(msg.state)
            self._log.debug("Sensitivity value changed: %s => %s", self.value, new_value)
            self.value = new_value
            self._set_sensitivity(new_value)
            yield NumberStateResponse(key=self.key, state=self.value)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesNumberResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                min_value=0.0,
                max_value=1.0,
                step=0.001,
                mode=NumberMode.BOX,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield NumberStateResponse(key=self.key, state=self.value)


class WakeWord2SensitivityNumberEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_sensitivity: Callable[[], float],
        set_sensitivity: Callable[[float], None],
        initial_value: float = 0.5,
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_sensitivity = get_sensitivity
        self._set_sensitivity = set_sensitivity
        self.value = initial_value
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def update_get_sensitivity(self, get_sensitivity: Callable[[], float]) -> None:
        self._get_sensitivity = get_sensitivity

    def update_set_sensitivity(self, set_sensitivity: Callable[[float], None]) -> None:
        self._set_sensitivity = set_sensitivity

    def sync_with_state(self) -> None:
        old_value = self.value
        self.value = self._get_sensitivity()
        self._log.debug("Entity synchronized: old=%.3f new=%.3f", old_value, self.value)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, NumberCommandRequest) and (msg.key == self.key):
            new_value = float(msg.state)
            self._log.debug("Second wake word sensitivity value changed: %s => %s", self.value, new_value)
            self.value = new_value
            self._set_sensitivity(new_value)
            yield NumberStateResponse(key=self.key, state=self.value)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesNumberResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                min_value=0.0,
                max_value=1.0,
                step=0.001,
                mode=NumberMode.BOX,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield NumberStateResponse(key=self.key, state=self.value)


class StopWordSensitivityNumberEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_sensitivity: Callable[[], float],
        set_sensitivity: Callable[[float], None],
        initial_value: float = 0.5,
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_sensitivity = get_sensitivity
        self._set_sensitivity = set_sensitivity
        self.value = initial_value
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def update_get_sensitivity(self, get_sensitivity: Callable[[], float]) -> None:
        self._get_sensitivity = get_sensitivity

    def update_set_sensitivity(self, set_sensitivity: Callable[[float], None]) -> None:
        self._set_sensitivity = set_sensitivity

    def sync_with_state(self) -> None:
        old_value = self.value
        self.value = self._get_sensitivity()
        self._log.debug("Entity synchronized: old=%.3f new=%.3f", old_value, self.value)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, NumberCommandRequest) and (msg.key == self.key):
            new_value = float(msg.state)
            self._log.debug("Stop word sensitivity value changed: %s => %s", self.value, new_value)
            self.value = new_value
            self._set_sensitivity(new_value)
            yield NumberStateResponse(key=self.key, state=self.value)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesNumberResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                icon="mdi:hand-back-left",
                min_value=0.0,
                max_value=1.0,
                step=0.001,
                mode=NumberMode.BOX,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield NumberStateResponse(key=self.key, state=self.value)


class DuckVolumeReductionNumberEntity(ESPHomeEntity):
    """Number *Duck volume reduction*: by how many percent ducking lowers the music and the alarm, see ``ducking.py``."""

    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_value: Callable[[], int],
        set_value: Callable[[float], None],
    ) -> None:
        """
        :param server: The connection to Home Assistant.
        :param key: Key of the entity.
        :param name: Name shown in Home Assistant.
        :param object_id: Object id of the entity.
        :param get_value: Returns the reduction in effect, in percent.
        :param set_value: Sets and stores a reduction chosen in Home Assistant, in percent.
        """
        ESPHomeEntity.__init__(self, server)
        self.key = key
        self.name = name
        self.object_id = object_id
        self._get_value = get_value
        self._set_value = set_value
        self.value = get_value()
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def update_get_value(self, get_value: Callable[[], int]) -> None:
        self._get_value = get_value

    def update_set_value(self, set_value: Callable[[float], None]) -> None:
        self._set_value = set_value

    def sync_with_state(self) -> None:
        self.value = self._get_value()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, NumberCommandRequest) and (msg.key == self.key):
            self._log.debug("Duck volume reduction changed in Home Assistant: %s %% => %s %%", self.value, msg.state)
            self._set_value(float(msg.state))
            self.sync_with_state()
            yield NumberStateResponse(key=self.key, state=float(self.value))
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesNumberResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                icon="mdi:volume-low",
                min_value=0.0,
                max_value=100.0,
                step=1.0,
                unit_of_measurement="%",
                mode=NumberMode.SLIDER,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield NumberStateResponse(key=self.key, state=float(self.value))


class LEDLightEntity(ESPHomeEntity):
    """RGB Light entity for peripheral LEDs.

    The peripheral declares its capabilities (effects, RGB, brightness)
    via the register_light command. When Home Assistant changes the
    entity, on_changed fires so the peripheral API server can broadcast
    a light_command event back to the peripheral, which applies the
    new state to its hardware.
    """

    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        effects: Optional[List[str]] = None,
        supports_rgb: bool = True,
        supports_brightness: bool = True,
        on_changed: Optional[Callable[[], None]] = None,
        icon: str = "mdi:led-strip-variant",
    ) -> None:
        ESPHomeEntity.__init__(self, server)
        self.key = key
        self.name = name
        self.object_id = object_id
        self.icon = icon
        self._on_changed = on_changed
        self.effects_list: List[str] = list(effects) if effects else []
        self._supports_rgb = supports_rgb
        self._supports_brightness = supports_brightness

        # Off by default, matching the HA Voice PE LED Ring
        # (restore_mode RESTORE_DEFAULT_OFF): the resting LEDs stay dark
        # until the user turns the light on. Voice animations are driven
        # separately by the peripheral and play regardless.
        self.is_on: bool = False
        # Match the HA Voice PE LED Ring initial state: a light blue at 66%
        # brightness (red 9.4%, green 73.3%, blue 94.9%).
        self.brightness: float = 0.66
        self.red: float = 0.094
        self.green: float = 0.733
        self.blue: float = 0.949
        # Default effect: first declared, or empty if none.
        self.effect: str = self.effects_list[0] if self.effects_list else ""

    def update_on_changed(self, on_changed: Optional[Callable[[], None]]) -> None:
        self._on_changed = on_changed

    def _color_mode(self) -> ColorMode:
        if self._supports_rgb:
            return ColorMode.RGB
        if self._supports_brightness:
            return ColorMode.BRIGHTNESS
        return ColorMode.ON_OFF

    def state_dict(self) -> dict:
        """Payload for the light_command event.

        Includes object_id so a peripheral that registered more than one
        Light can route the event to the right hardware.
        """
        return {
            "object_id": self.object_id,
            "state": self.is_on,
            "brightness": self.brightness,
            "red": self.red,
            "green": self.green,
            "blue": self.blue,
            "effect": self.effect,
        }

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, LightCommandRequest) and msg.key == self.key:
            changed = False
            if msg.has_state:
                self.is_on = bool(msg.state)
                changed = True
            if msg.has_brightness and self._supports_brightness:
                self.brightness = max(0.0, min(1.0, float(msg.brightness)))
                changed = True
            if msg.has_rgb and self._supports_rgb:
                self.red = max(0.0, min(1.0, float(msg.red)))
                self.green = max(0.0, min(1.0, float(msg.green)))
                self.blue = max(0.0, min(1.0, float(msg.blue)))
                changed = True
            if msg.has_effect:
                requested = str(msg.effect)
                if requested in self.effects_list:
                    self.effect = requested
                    changed = True
            if changed and self._on_changed is not None:
                self._on_changed()
            yield self._state_response()
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesLightResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                supported_color_modes=[int(self._color_mode())],
                effects=self.effects_list,
                icon=self.icon,
                entity_category=EntityCategory.CONFIG,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            yield self._state_response()

    def _state_response(self) -> LightStateResponse:
        return LightStateResponse(
            key=self.key,
            state=self.is_on,
            brightness=self.brightness,
            color_mode=int(self._color_mode()),
            color_brightness=self.brightness,
            red=self.red,
            green=self.green,
            blue=self.blue,
            effect=self.effect,
        )


class ButtonEventSensorEntity(ESPHomeEntity):
    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
    ) -> None:
        ESPHomeEntity.__init__(self, server)

        self.key = key
        self.name = name
        self.object_id = object_id
        self.event_types = ["single_press", "double_press", "triple_press", "long_press"]
        self._current_event: Optional[str] = None
        self._log = logging.getLogger(f"{self.__class__.__name__}[{self.key}]")

    def update_state(self, event_type: str) -> None:
        """Update the event state with a button press event."""
        self._current_event = event_type
        self._log.debug("Button event state updated: %s", event_type)

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesEventResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                device_class="button",
                event_types=self.event_types,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            # Wait until a press fires: yielding with an empty
            # event_type makes HA reject the state and fail the
            # whole ESPHome config entry to load.
            if self._current_event:
                yield self._get_state_message()

    def _get_state_message(self) -> EventResponse:
        return EventResponse(
            key=self.key,
            event_type=self._current_event or "",
        )


class ButtonLockEntity(ESPHomeEntity):
    """Switch entity for disabling a peripheral's on-board buttons.

    Registered by a peripheral via register_button_lock, mirroring the
    opt-in pattern used by register_light. LVA only exposes the switch
    in Home Assistant and owns its state; it has no opinion on what
    "locked" means for the hardware. When Home Assistant changes the
    switch, on_changed fires so the peripheral API server can broadcast
    a button_lock_changed event back to the peripheral, which decides
    whether to keep executing button-triggered commands.
    """

    def __init__(
        self,
        server: APIServer,
        key: int,
        name: str,
        object_id: str,
        get_locked: Callable[[], bool],
        set_locked: Callable[[bool], None],
        icon: str = "mdi:button-pointer",
    ) -> None:
        ESPHomeEntity.__init__(self, server)
        self.key = key
        self.name = name
        self.object_id = object_id
        self.icon = icon
        self._get_locked = get_locked
        self._set_locked = set_locked
        self._switch_state = self._get_locked()  # Sync internal state with actual value on init

    def update_get_locked(self, get_locked: Callable[[], bool]) -> None:
        self._get_locked = get_locked

    def update_set_locked(self, set_locked: Callable[[bool], None]) -> None:
        self._set_locked = set_locked

    def sync_with_state(self) -> None:
        self._switch_state = self._get_locked()

    def handle_message(self, msg: message.Message) -> Iterable[message.Message]:
        if isinstance(msg, SwitchCommandRequest) and (msg.key == self.key):
            new_state = bool(msg.state)
            self._switch_state = new_state
            self._set_locked(new_state)
            yield SwitchStateResponse(key=self.key, state=self._switch_state)
        elif isinstance(msg, ListEntitiesRequest):
            yield ListEntitiesSwitchResponse(
                object_id=self.object_id,
                key=self.key,
                name=self.name,
                entity_category=EntityCategory.CONFIG,
                icon=self.icon,
            )
        elif isinstance(msg, SubscribeHomeAssistantStatesRequest):
            self.sync_with_state()
            yield SwitchStateResponse(key=self.key, state=self._switch_state)


# Backward compatibility export aliases
__all__ = [
    "ESPHomeEntity",
    "MediaPlayerEntity",
    "MuteSwitchEntity",
    "ThinkingSoundEntity",
    "TimerRingingSwitchEntity",
    "VoicePipelineSelectEntity",
    "ActiveVoicePipelineSensorEntity",
    "LEDLightEntity",
    "ButtonEventSensorEntity",
    "ButtonLockEntity",
    "WakeWord1SensitivityNumberEntity",
    "WakeWord2SensitivityNumberEntity",
    "StopWordSensitivityNumberEntity",
    "OutputDeviceSelectEntity",
    "DuckVolumeReductionNumberEntity",
    # Old class names for backward compatibility
    "WakeWordSensitivityNumberEntity",
    "SecondWakeWordSensitivityNumberEntity",
]

WakeWordSensitivityNumberEntity = WakeWord1SensitivityNumberEntity
SecondWakeWordSensitivityNumberEntity = WakeWord2SensitivityNumberEntity


# -----------------------------------------------------------------------------
