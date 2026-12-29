"""
How much ducking lowers the music (issue #626).

The level is a reduction in percent of the volume that is set: 0 leaves the music as it is, 50 (the default) halves it, 100 silences it.
It is set with the number entity *Duck volume reduction* in Home Assistant and stored in the preferences; ``--duck-volume-reduction``
overrides the stored value on every start. One level applies to every reason for ducking and to every player that is lowered.

Every reason to duck (an *owner*: conversation, ringing timer, voice announcement, media player announcement) calls
``state.ducking.duck(owner)`` and ``state.ducking.unduck(owner)``. :class:`Ducking` is the switch behind it: it decides which target is
ducked for which owner and which command lowers it, from the configuration (``--mpv-player-duck-mode``, ``--sendspin-player-duck-mode``)
and the state of the players, and passes the duck volume reduction on. The targets are LVA's music player, its alarm player and a Sendspin
player (its sound stream in PulseAudio/PipeWire, the player itself or its group volume). A target stays ducked until its last owner is
gone. The players only carry out the commands.
"""

import logging
import threading
from typing import TYPE_CHECKING, FrozenSet, Optional, Tuple

if TYPE_CHECKING:
    from .models import ServerState

_LOGGER = logging.getLogger(__name__)

MIN_DUCK_VOLUME_REDUCTION = 0
MAX_DUCK_VOLUME_REDUCTION = 100
# Used when neither --duck-volume-reduction is given nor a value is stored
DEFAULT_DUCK_VOLUME_REDUCTION = 50

# Who may ask for a ducking: a conversation, a ringing timer, a voice announcement and a media player announcement
DUCK_OWNERS = ("conversation", "timer", "announce", "media_announcement")

# --mpv-player-duck-mode: what ducking does to LVA's music
MUSIC_DUCK_MODE_DUCK = "duck"
MUSIC_DUCK_MODE_PAUSE = "pause"

# --sendspin-player-duck-mode: what ducking does to a Sendspin player
SENDSPIN_DUCK_MODE_PULSE = "pulse"
SENDSPIN_DUCK_MODE_STOP = "stop"
SENDSPIN_DUCK_MODE_DUCK = "duck"


def duck_factor(reduction: int) -> float:
    """
    The fraction of the volume that is left while ducked.
    :param reduction: Reduction in percent, 0 to 100. A value outside is clamped.
    :return: 1.0 for no reduction, 0.0 for full reduction.
    """
    return 1.0 - clamp_duck_volume_reduction(reduction) / 100.0


def clamp_duck_volume_reduction(reduction: float) -> int:
    """
    A reduction as whole percent within 0 to 100.
    :param reduction: Reduction in percent, as Home Assistant or the preferences file give it.
    """
    return max(MIN_DUCK_VOLUME_REDUCTION, min(MAX_DUCK_VOLUME_REDUCTION, int(round(reduction))))


def startup_duck_volume_reduction(stored: Optional[int], option: Optional[int]) -> int:
    """
    The reduction at startup.
    :param stored: The value stored in the preferences, None if none is stored yet.
    :param option: ``--duck-volume-reduction``, None if it is not given.
    :return: The option if given, otherwise the stored value, otherwise :data:`DEFAULT_DUCK_VOLUME_REDUCTION`, clamped to 0 to 100.

    The caller stores the result when the option was given or no value was stored yet.
    """
    if option is not None:
        reduction = clamp_duck_volume_reduction(option)
        _LOGGER.debug("Duck volume reduction set to %d %% by --duck-volume-reduction (stored: %s %%)", reduction, stored)
        return reduction

    if stored is None:
        _LOGGER.info("No duck volume reduction stored yet, using and storing %d %%", DEFAULT_DUCK_VOLUME_REDUCTION)
        return DEFAULT_DUCK_VOLUME_REDUCTION

    reduction = clamp_duck_volume_reduction(stored)
    if reduction != stored:
        _LOGGER.warning("Duck volume reduction %s %% in the preferences is out of range, using %d %%", stored, reduction)
    else:
        _LOGGER.debug("Duck volume reduction %d %% from the preferences", reduction)
    return reduction


def check_duck_owner(owner: str) -> None:
    """
    Reject an owner that is not one of :data:`DUCK_OWNERS`.
    :param owner: The owner that asks for a ducking or ends it.
    :raises ValueError: If the owner is not a known one.
    """
    if owner not in DUCK_OWNERS:
        raise ValueError(f"Unknown duck owner {owner!r}, expected one of {DUCK_OWNERS}")


def add_duck_owner(owners: FrozenSet[str], owner: str) -> Tuple[FrozenSet[str], bool]:
    """
    An owner asks for the ducking of a target.
    :param owners: The owners that want the target ducked so far.
    :param owner: The owner that asks, see :func:`check_duck_owner`.
    :return: The new owners, and whether the ducking starts now (no owner wanted it before).
    """
    return owners | {owner}, not owners


def remove_duck_owner(owners: FrozenSet[str], owner: str) -> Tuple[FrozenSet[str], bool]:
    """
    An owner ends its ducking of a target.
    :param owners: The owners that want the target ducked so far.
    :param owner: The owner that called :func:`add_duck_owner`. An owner that never asked changes nothing.
    :return: The new owners, and whether the ducking ends now (the owner was the last one).
    """
    if owner not in owners:
        return owners, False
    remaining = owners - {owner}
    return remaining, not remaining


def ducked_volume(volume: int, factor: float) -> int:
    """
    A volume in percent while ducked, for example the group volume of a Sendspin player.
    :param volume: The volume 0 to 100 that is set.
    :param factor: Fraction that is left, see :func:`duck_factor`.
    :return: ``volume`` times ``factor``, rounded down, within 0 to 100.
    """
    return max(0, min(100, int(volume * factor)))


def owners_released_after_disconnect(timer_ringing: bool) -> Tuple[str, ...]:
    """
    The owners whose ducking ends when the last connection to Home Assistant is lost.
    :param timer_ringing: Whether a timer rings. It keeps ringing without Home Assistant, so it keeps its ducking (owner ``timer``).
    :return: ``conversation`` and ``announce``, and ``timer`` unless a timer rings. ``media_announcement`` is not among them,
        the media player entity ends it when its announcement is over.
    """
    if timer_ringing:
        return ("conversation", "announce")
    return ("conversation", "timer", "announce")


class Ducking:
    """
    The switch between the owners that duck and the targets that are ducked. Lives in ``state.ducking``.

    Targets and the rules for them:

    - **Music** (LVA's music player): every owner, a media player announcement only if the music plays and is not paused.
      ``--mpv-player-duck-mode duck`` lowers the volume, ``pause`` pauses the music.
    - **Alarm** (the alarm player): every owner except ``timer``, so a ringing timer never ducks its own sound. Always lowered.
    - **Sendspin** (if the bridge is on): every owner, only while the player plays. ``--sendspin-player-duck-mode pulse`` lowers its sound
      stream, ``stop`` stops the player, ``duck`` lowers its group volume. A player that starts playing later, or a restore that needs the
      control socket while it is not connected, is caught up by :meth:`refresh_sendspin`.

    The factor of a ducking is taken from ``state.duck_volume_reduction`` when it starts; a ducking that runs keeps it. Thread-safe.
    """

    def __init__(self, state: "ServerState") -> None:
        """
        :param state: The server state with the players, the duck modes and the duck volume reduction.
        """
        self._state = state
        self._lock = threading.Lock()
        self._music_owners: FrozenSet[str] = frozenset()
        self._alarm_owners: FrozenSet[str] = frozenset()
        self._sendspin_owners: FrozenSet[str] = frozenset()
        # Whether the Sendspin player is ducked and still has to be restored
        self._sendspin_ducked = False
        # Fraction of the volume that the running ducking of the Sendspin player leaves
        self._sendspin_factor = 1.0

    @property
    def is_sendspin_ducking(self) -> bool:
        """
        Whether ducking of the Sendspin player is requested or still in effect. Its group volume is then not the real volume: LVA lowered it
        (``duck``), stopped the player (``stop``), or the player passed the lowered stream on to its group (``pulse``).
        """
        with self._lock:
            return bool(self._sendspin_owners) or self._sendspin_ducked

    @property
    def lowers_sendspin_volume(self) -> bool:
        """
        Whether LVA's ducking lowers the group volume of the Sendspin player right now (``duck`` mode, or its stream in ``pulse`` mode), so the group
        reports a lowered volume. In ``stop`` mode the volume stays as it is.
        """
        with self._lock:
            return self._sendspin_ducked and self._state.sendspin_duck_mode != SENDSPIN_DUCK_MODE_STOP

    @property
    def sendspin_duck_factor(self) -> float:
        """Fraction of the group volume that the running ducking of the Sendspin player leaves, 1.0 while it is not ducked."""
        with self._lock:
            return self._sendspin_factor if self._sendspin_ducked else 1.0

    def duck(self, owner: str) -> None:
        """
        Duck every target this owner ducks. A target stays ducked until every owner that ducked it has called :meth:`unduck`.
        :param owner: Who asks, one of :data:`DUCK_OWNERS`.
        :raises ValueError: If the owner is not a known one.
        """
        check_duck_owner(owner)
        reduction = self._state.duck_volume_reduction
        factor = duck_factor(reduction)
        with self._lock:
            _LOGGER.debug("Duck requested by %s (reduction %d %%, factor %.2f)", owner, reduction, factor)
            self._duck_music(owner, factor)
            self._duck_alarm(owner, factor)
            self._duck_sendspin(owner, factor)

    def unduck(self, owner: str) -> None:
        """
        End the ducking of an owner. A target is restored when its last owner is gone.
        :param owner: The owner that called :meth:`duck`. An owner that did not duck a target changes nothing there.
        :raises ValueError: If the owner is not a known one.
        """
        check_duck_owner(owner)
        with self._lock:
            _LOGGER.debug("Unduck requested by %s", owner)
            self._unduck_music(owner)
            self._unduck_alarm(owner)
            self._unduck_sendspin(owner)

    def set_sendspin_volume(self, volume: int) -> None:
        """
        Set the group volume of the Sendspin player. While it is ducked, ``volume`` is the real volume that is restored afterwards and the
        player stays ducked at its share of it: its stream in ``pulse`` mode, its group volume in ``duck`` mode.
        :param volume: Volume 0-100.
        """
        player = self._state.sendspin_player
        if player is None:
            return

        with self._lock:
            stream_ducker = self._state.sendspin_stream_ducker
            if self._sendspin_ducked and self._state.sendspin_duck_mode == SENDSPIN_DUCK_MODE_PULSE and stream_ducker is not None:
                _LOGGER.debug("Sendspin volume %d set while its stream is ducked, the stream gets the ducked volume of it", volume)
                stream_ducker.set_volume(volume / 100)
                return

            player.set_volume(volume)

    def refresh_sendspin(self) -> None:
        """
        Catch up on the Sendspin player: duck it if ducking is requested and it plays now, or end a ducking whose last owner left while the
        control socket was not connected. Called by the status loop of the Sendspin player while the socket is connected.
        """
        with self._lock:
            if self._sendspin_owners:
                self._apply_sendspin(duck_factor(self._state.duck_volume_reduction))
            else:
                self._restore_sendspin()

    def _duck_music(self, owner: str, factor: float) -> None:
        music = self._state.music_player
        if owner == "media_announcement" and not (music.is_playing and not music.is_paused):
            _LOGGER.debug("Music not ducked for %s: it does not play (playing: %s, paused: %s)", owner, music.is_playing, music.is_paused)
            return

        self._music_owners, starts = add_duck_owner(self._music_owners, owner)
        if self._state.music_duck_mode == MUSIC_DUCK_MODE_PAUSE:
            _LOGGER.debug("Music ducked by pausing it (owners: %s)", sorted(self._music_owners))
            music.pause_for_duck()
        elif starts:
            _LOGGER.debug("Music lowered to %.2f of its volume (owners: %s)", factor, sorted(self._music_owners))
            music.lower_volume(factor)
        else:
            _LOGGER.debug("Music already ducked, the running ducking keeps its volume (owners: %s)", sorted(self._music_owners))

    def _unduck_music(self, owner: str) -> None:
        self._music_owners, ends = remove_duck_owner(self._music_owners, owner)
        if not ends:
            _LOGGER.debug("Music stays ducked (owners: %s)", sorted(self._music_owners))
            return

        music = self._state.music_player
        if self._state.music_duck_mode == MUSIC_DUCK_MODE_PAUSE:
            _LOGGER.debug("Music ducking over, resuming it if it was paused for ducking")
            music.resume_after_duck()
        else:
            _LOGGER.debug("Music ducking over, restoring its volume")
            music.restore_volume()

    def _duck_alarm(self, owner: str, factor: float) -> None:
        if owner == "timer":
            return

        self._alarm_owners, starts = add_duck_owner(self._alarm_owners, owner)
        if starts:
            _LOGGER.debug("Alarm lowered to %.2f of its volume (owners: %s)", factor, sorted(self._alarm_owners))
            self._state.alarm_player.lower_volume(factor)

    def _unduck_alarm(self, owner: str) -> None:
        self._alarm_owners, ends = remove_duck_owner(self._alarm_owners, owner)
        if ends:
            _LOGGER.debug("Alarm ducking over, restoring its volume")
            self._state.alarm_player.restore_volume()

    def _duck_sendspin(self, owner: str, factor: float) -> None:
        player = self._state.sendspin_player
        if player is None:
            return

        self._sendspin_owners, _ = add_duck_owner(self._sendspin_owners, owner)
        _LOGGER.debug("Sendspin duck requested by %s (mode %s, owners: %s)", owner, self._state.sendspin_duck_mode, sorted(self._sendspin_owners))
        if not player.is_connected:
            _LOGGER.error(
                "Sendspin not ducked now: the control socket %s is not connected. It is ducked if it connects and plays while ducking is still requested",
                player.socket_path,
            )
            return

        skipped = self._apply_sendspin(factor)
        if skipped is not None:
            _LOGGER.debug("Sendspin not ducked now: %s", skipped)

    def _unduck_sendspin(self, owner: str) -> None:
        if self._state.sendspin_player is None or owner not in self._sendspin_owners:
            return

        self._sendspin_owners, ends = remove_duck_owner(self._sendspin_owners, owner)
        _LOGGER.debug("Sendspin duck released by %s (mode %s, owners left: %s)", owner, self._state.sendspin_duck_mode, sorted(self._sendspin_owners))
        if ends:
            self._restore_sendspin()

    def _apply_sendspin(self, factor: float) -> Optional[str]:
        """
        Duck the Sendspin player by its duck mode if it plays. Expects the lock to be held.
        :return: Why nothing was done, None if it was done or tried.
        """
        player = self._state.sendspin_player
        if player is None:
            return "no Sendspin player"
        if self._sendspin_ducked:
            return "already ducked"

        status = player.current_status()
        if status is None:
            return "the status could not be read, so it is unknown whether the player plays"
        if status.state != "playing":
            return "the player does not play"

        mode = self._state.sendspin_duck_mode
        if mode == SENDSPIN_DUCK_MODE_PULSE:
            stream_ducker = self._state.sendspin_stream_ducker
            if stream_ducker is None:
                return "no stream ducker"
            _LOGGER.debug("Sendspin plays, asking the sound server to lower its stream to %.2f (owners: %s)", factor, sorted(self._sendspin_owners))
            stream_ducker.duck(factor)
            self._sendspin_factor = factor
            self._sendspin_ducked = True
            return None

        if mode == SENDSPIN_DUCK_MODE_STOP:
            if player.stop_for_duck():
                _LOGGER.debug("Sendspin stopped for ducking (owners: %s)", sorted(self._sendspin_owners))
                self._sendspin_factor = factor
                self._sendspin_ducked = True
            return None

        if status.volume is None:
            return "the group volume is unknown"
        if player.lower_group_volume(status.volume, factor):
            _LOGGER.debug("Sendspin group volume lowered (owners: %s)", sorted(self._sendspin_owners))
            self._sendspin_factor = factor
            self._sendspin_ducked = True
        return None

    def _restore_sendspin(self) -> None:
        """
        End the ducking of the Sendspin player: restore the stream, start the player again or restore the group volume. Expects the lock to be held.

        Restoring the stream needs no control socket. The other two wait while the socket is not connected, :meth:`refresh_sendspin` ends them once it is.
        """
        player = self._state.sendspin_player
        if player is None or not self._sendspin_ducked:
            return

        mode = self._state.sendspin_duck_mode
        if mode == SENDSPIN_DUCK_MODE_PULSE:
            _LOGGER.debug("Asking the sound server to restore the stream of the Sendspin player")
            self._sendspin_ducked = False
            if self._state.sendspin_stream_ducker is not None:
                self._state.sendspin_stream_ducker.unduck()
            return

        if not player.is_connected:
            _LOGGER.error("Sendspin ducking not ended yet: the control socket %s is not connected. It is ended once it is connected again", player.socket_path)
            return

        self._sendspin_ducked = False
        if mode == SENDSPIN_DUCK_MODE_STOP:
            _LOGGER.debug("Sendspin started again after ducking")
            player.start_after_duck()
        else:
            player.restore_group_volume()
