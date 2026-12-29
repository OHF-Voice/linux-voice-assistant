# mpv_player.py
import logging
import threading
from typing import Callable, List, Optional, Union

from .player.libmpv import LibMpvPlayer
from .player.state import PlayerState


class MpvMediaPlayer:
    """
    Linux Voice Assistant MediaPlayer implementation based on libmpv.

    This class provides the MediaPlayer interface expected by LVA and
    delegates all playback logic to LibMpvPlayer.
    """

    def __init__(self, device: str | None = None, name: str = "mpv") -> None:
        """
        :param device: mpv audio device name, None for the default.
        :param name: Name of the player in the log, for example ``music`` or ``tts``.
        """
        self._log = logging.getLogger(f"{self.__class__.__name__}[{name}]")
        self._player = LibMpvPlayer(device=device, name=name)
        self._done_callback: Optional[Callable[[], None]] = None
        self._done_on_supersede = False
        self._playlist: List[str] = []
        self._duck_lock = threading.Lock()
        self._paused_by_duck = False

        self._log.debug("MpvMediaPlayer initialized (device=%s)", device)

    def play(
        self,
        url: Union[str, List[str]],
        done_callback: Optional[Callable[[], None]] = None,
        stop_first: bool = False,
        done_on_supersede: bool = False,
    ) -> None:
        """
        Play a media URL.
        :param url: Media URL or list of URLs for sequential playback.
        :param done_callback: Optional callback invoked when playback finishes.
        :param stop_first: Kept for API compatibility.
        :param done_on_supersede: Also invoke ``done_callback`` when a later ``play()`` replaces this playback.
            By default a replaced playback drops its callback. That includes a playback that already ended
            and only waits for its audio to drain.
        """
        # Handle single URL vs list
        if isinstance(url, str):
            urls = [url]
        else:
            urls = list(url)  # Copy the list

        if not urls:
            self._log.warning("play() called with empty URL list")
            return

        # Track is changing - stop if needed
        superseded: Optional[Callable[[], None]] = None
        if self._done_callback is not None:
            if self._player.state() != PlayerState.IDLE:
                self._log.debug("Stopping active playback before starting new media")
                self._player.stop(for_replacement=True)
            if self._done_on_supersede:
                superseded = self._done_callback
            self._done_callback = None

        self._log.info("Playing %d URL(s): %s", len(urls), urls[0])
        self._release_pause_by_duck()

        # Store playlist and callback
        self._playlist = urls
        self._done_callback = done_callback
        self._done_on_supersede = done_on_supersede

        # Start playing first URL
        next_url = self._playlist.pop(0)
        self._player.play(next_url, done_callback=self._on_track_finished, stop_first=stop_first)

        if superseded is not None:
            self._log.debug("Invoking done_callback of the replaced playback")
            try:
                superseded()
            except Exception as e:
                self._log.exception("Error in done_callback: %s", e)

    def _on_track_finished(self) -> None:
        """Called when a track finishes - plays next or invokes done callback."""
        if self._playlist:
            # More tracks to play
            next_url = self._playlist.pop(0)
            self._log.debug("Playing next URL from playlist: %s", next_url)
            self._player.play(next_url, done_callback=self._on_track_finished, stop_first=False)
        else:
            # Playlist finished
            callback = self._done_callback
            self._done_callback = None

            if callback:
                self._log.debug("Playlist finished, invoking done_callback")
                try:
                    callback()
                except Exception as e:
                    self._log.exception("Error in done_callback: %s", e)

    def pause(self) -> None:
        """Pause playback."""
        self._log.debug("pause() called")
        self._release_pause_by_duck()
        self._player.pause()

    def resume(self) -> None:
        """Resume playback."""
        self._log.debug("resume() called")
        self._release_pause_by_duck()
        self._player.resume()

    def set_audio_device(self, device: str) -> None:
        """
        Switch the audio output device. What is playing moves to the new device and keeps playing.
        :param device: mpv device name, empty for mpv's automatic output.
        """
        self._player.set_audio_device(device)

    def stop(self) -> None:
        """Stop playback and invoke the done callback if present."""
        self._log.debug("stop() called")
        self._release_pause_by_duck()

        self._player.stop()

        if self._done_callback:
            self._log.debug("Invoking done_callback due to stop()")
            try:
                self._done_callback()
            finally:
                self._done_callback = None

    @property
    def is_playing(self) -> bool:
        """Check if the player is currently playing or paused."""
        state = self._player.state()
        return state in (PlayerState.PLAYING, PlayerState.PAUSED, PlayerState.LOADING)

    @property
    def is_paused(self) -> bool:
        """Check if the player is currently paused. A pause that only serves ducking does not count."""
        return self._player.state() == PlayerState.PAUSED and not self._paused_by_duck

    def set_volume(self, volume: float) -> None:
        """
        Set playback volume.
        :param volume: Volume in percent (0.0-100.0).
        """
        self._player.set_volume(volume)

    def lower_volume(self, factor: float) -> None:
        """
        Lower the volume for a ducking until :meth:`restore_volume`. The set volume stays, see :meth:`set_volume`.
        :param factor: Fraction of the volume that is left, 0.0 (silent) to 1.0 (unchanged).
        """
        self._log.debug("Lowering the volume to %.2f for ducking", factor)
        self._player.duck(factor)

    def restore_volume(self) -> None:
        """Give the volume back that :meth:`lower_volume` lowered."""
        self._log.debug("Restoring the volume after ducking")
        self._player.unduck()

    def pause_for_duck(self) -> None:
        """Pause playback for a ducking if it plays, to be resumed with :meth:`resume_after_duck`. Such a pause does not count for :attr:`is_paused`."""
        with self._duck_lock:
            if self._player.state() == PlayerState.PLAYING and not self._paused_by_duck:
                self._log.debug("Pausing for ducking")
                self._paused_by_duck = True
                self._player.pause()

    def resume_after_duck(self) -> None:
        """Resume playback that :meth:`pause_for_duck` paused. A pause, play, resume or stop from outside in between takes the pause over, then nothing happens."""
        with self._duck_lock:
            if not self._paused_by_duck:
                return
            self._paused_by_duck = False
            if self._player.state() == PlayerState.PAUSED:
                self._log.debug("Resuming playback paused for ducking")
                self._player.resume()

    def _release_pause_by_duck(self) -> None:
        """A command from outside takes over a pause that only served ducking, so the unduck does not undo it."""
        with self._duck_lock:
            self._paused_by_duck = False
