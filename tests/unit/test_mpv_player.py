"""Unit tests for MpvMediaPlayer."""

import logging
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_player(device=None, duck_mode=None):
    """Return an MpvMediaPlayer with the internal LibMpvPlayer mocked out."""
    from linux_voice_assistant.player.state import PlayerState

    mock_lib_player = MagicMock()
    mock_lib_player.state.return_value = PlayerState.IDLE

    with patch("linux_voice_assistant.mpv_player.LibMpvPlayer", return_value=mock_lib_player):
        from linux_voice_assistant.mpv_player import MpvMediaPlayer

        player = MpvMediaPlayer(device=device) if duck_mode is None else MpvMediaPlayer(device=device, duck_mode=duck_mode)
        player._mock = mock_lib_player
        return player


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------


class TestInit:
    def test_player_initialized_with_device(self):
        with patch("linux_voice_assistant.mpv_player.LibMpvPlayer") as mock_cls:
            mock_cls.return_value = MagicMock()
            from linux_voice_assistant.mpv_player import MpvMediaPlayer

            MpvMediaPlayer(device="hw:1,0")
            mock_cls.assert_called_once_with(device="hw:1,0", name="mpv")

    def test_player_initialized_with_none_device(self):
        with patch("linux_voice_assistant.mpv_player.LibMpvPlayer") as mock_cls:
            mock_cls.return_value = MagicMock()
            from linux_voice_assistant.mpv_player import MpvMediaPlayer

            MpvMediaPlayer(device=None)
            mock_cls.assert_called_once_with(device=None, name="mpv")

    def test_name_is_passed_to_player_and_logger(self):
        with patch("linux_voice_assistant.mpv_player.LibMpvPlayer") as mock_cls:
            mock_cls.return_value = MagicMock()
            from linux_voice_assistant.mpv_player import MpvMediaPlayer

            player = MpvMediaPlayer(device=None, name="music")
            mock_cls.assert_called_once_with(device=None, name="music")
            assert player._log.name == "MpvMediaPlayer[music]"

    def test_done_callback_starts_none(self):
        player = make_player()
        assert player._done_callback is None

    def test_playlist_starts_empty(self):
        player = make_player()
        assert player._playlist == []


# ---------------------------------------------------------------------------
# play()
# ---------------------------------------------------------------------------


class TestPlay:
    def test_dropped_callback_is_logged(self, caplog):
        player = make_player()

        def _tts_finished():
            pass

        player.play("http://example.com/one.mp3", done_callback=_tts_finished)
        with caplog.at_level(logging.INFO):
            player.play("http://example.com/two.mp3")
        assert "Dropping done_callback _tts_finished of the replaced playback" in caplog.text

    def test_play_single_url_calls_lib_player(self):
        player = make_player()
        player.play("http://example.com/audio.mp3")
        player._mock.play.assert_called_once()

    def test_play_single_url_passes_correct_url(self):
        player = make_player()
        player.play("http://example.com/audio.mp3")
        args, kwargs = player._mock.play.call_args
        assert args[0] == "http://example.com/audio.mp3"

    def test_play_list_plays_first_url(self):
        player = make_player()
        player.play(["http://a.com/1.mp3", "http://a.com/2.mp3"])
        args, kwargs = player._mock.play.call_args
        assert args[0] == "http://a.com/1.mp3"

    def test_play_list_stores_remaining_in_playlist(self):
        player = make_player()
        player.play(["http://a.com/1.mp3", "http://a.com/2.mp3", "http://a.com/3.mp3"])
        assert player._playlist == ["http://a.com/2.mp3", "http://a.com/3.mp3"]

    def test_play_single_url_playlist_is_empty(self):
        player = make_player()
        player.play("http://example.com/audio.mp3")
        assert player._playlist == []

    def test_play_stores_done_callback(self):
        player = make_player()
        cb = MagicMock()
        player.play("http://example.com/audio.mp3", done_callback=cb)
        assert player._done_callback is cb

    def test_play_empty_list_does_not_call_lib_player(self):
        player = make_player()
        player.play([])
        player._mock.play.assert_not_called()

    def test_play_while_active_stops_previous(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._done_callback = MagicMock()  # simulate active playback
        player._mock.state.return_value = PlayerState.PLAYING

        player.play("http://example.com/new.mp3")
        player._mock.stop.assert_called_once()

    def test_play_while_idle_does_not_stop(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.IDLE
        player._done_callback = None

        player.play("http://example.com/new.mp3")
        player._mock.stop.assert_not_called()

    def test_superseded_playback_drops_its_callback_by_default(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        first = MagicMock()
        player.play("http://example.com/one.mp3", done_callback=first)
        player._mock.state.return_value = PlayerState.PLAYING

        player.play("http://example.com/two.mp3")
        first.assert_not_called()

    @pytest.mark.parametrize("state_name", ["PLAYING", "PAUSED", "LOADING", "IDLE"])
    def test_superseded_playback_calls_its_callback_when_asked(self, state_name):
        # A playback that ended but still drains its audio is PLAYING in LibMpvPlayer
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        first = MagicMock()
        player.play("http://example.com/one.mp3", done_callback=first, done_on_supersede=True)
        player._mock.state.return_value = PlayerState[state_name]

        second = MagicMock()
        player.play("http://example.com/two.mp3", done_callback=second)

        first.assert_called_once()
        second.assert_not_called()
        assert player._done_callback is second

    def test_superseded_callback_runs_after_the_new_playback_started(self):
        player = make_player()
        order = []
        player._mock.play.side_effect = lambda *a, **k: order.append("play")
        player.play("http://example.com/one.mp3", done_callback=lambda: order.append("first done"), done_on_supersede=True)
        order.clear()

        player.play("http://example.com/two.mp3")

        assert order == ["play", "first done"]

    def test_done_on_supersede_applies_only_to_its_own_playback(self):
        player = make_player()
        player.play("http://example.com/one.mp3", done_callback=MagicMock(), done_on_supersede=True)
        second = MagicMock()
        player.play("http://example.com/two.mp3", done_callback=second)

        player.play("http://example.com/three.mp3")
        second.assert_not_called()

    def test_finished_playback_is_not_called_again_on_supersede(self):
        player = make_player()
        first = MagicMock()
        player.play("http://example.com/one.mp3", done_callback=first, done_on_supersede=True)
        player._on_track_finished()

        player.play("http://example.com/two.mp3")
        first.assert_called_once()

    def test_stop_calls_the_callback_once_with_done_on_supersede(self):
        player = make_player()
        first = MagicMock()
        player.play("http://example.com/one.mp3", done_callback=first, done_on_supersede=True)
        player.stop()

        player.play("http://example.com/two.mp3")
        first.assert_called_once()


# ---------------------------------------------------------------------------
# _on_track_finished()
# ---------------------------------------------------------------------------


class TestOnTrackFinished:
    def test_plays_next_url_when_playlist_has_items(self):
        player = make_player()
        player._playlist = ["http://a.com/2.mp3"]
        player._on_track_finished()
        args, _ = player._mock.play.call_args
        assert args[0] == "http://a.com/2.mp3"

    def test_invokes_done_callback_when_playlist_empty(self):
        player = make_player()
        cb = MagicMock()
        player._done_callback = cb
        player._playlist = []
        player._on_track_finished()
        cb.assert_called_once()

    def test_clears_done_callback_after_invoking(self):
        player = make_player()
        player._done_callback = MagicMock()
        player._playlist = []
        player._on_track_finished()
        assert player._done_callback is None

    def test_no_error_when_done_callback_is_none(self):
        player = make_player()
        player._done_callback = None
        player._playlist = []
        player._on_track_finished()  # should not raise


# ---------------------------------------------------------------------------
# pause() / resume() / stop()
# ---------------------------------------------------------------------------


class TestPauseResumeStop:
    def test_pause_delegates_to_lib_player(self):
        player = make_player()
        player.pause()
        player._mock.pause.assert_called_once()

    def test_resume_delegates_to_lib_player(self):
        player = make_player()
        player.resume()
        player._mock.resume.assert_called_once()

    def test_stop_delegates_to_lib_player(self):
        player = make_player()
        player.stop()
        player._mock.stop.assert_called_once()

    def test_stop_invokes_done_callback(self):
        player = make_player()
        cb = MagicMock()
        player._done_callback = cb
        player.stop()
        cb.assert_called_once()

    def test_stop_clears_done_callback(self):
        player = make_player()
        player._done_callback = MagicMock()
        player.stop()
        assert player._done_callback is None

    def test_stop_no_error_when_no_callback(self):
        player = make_player()
        player._done_callback = None
        player.stop()  # should not raise


# ---------------------------------------------------------------------------
# is_playing
# ---------------------------------------------------------------------------


class TestIsPlaying:
    def test_true_when_playing(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.PLAYING
        assert player.is_playing is True

    def test_true_when_paused(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.PAUSED
        assert player.is_playing is True

    def test_true_when_loading(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.LOADING
        assert player.is_playing is True

    def test_false_when_idle(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.IDLE
        assert player.is_playing is False


# ---------------------------------------------------------------------------
# set_volume() / duck() / unduck()
# ---------------------------------------------------------------------------


class TestVolume:
    def test_set_volume_delegates_to_lib_player(self):
        player = make_player()
        player.set_volume(75.0)
        player._mock.set_volume.assert_called_once_with(75.0)

    def test_duck_delegates_to_lib_player(self):
        player = make_player()
        player.duck(owner="conversation", factor=0.3)
        player._mock.duck.assert_called_once_with(0.3)

    def test_duck_default_factor(self):
        player = make_player()
        player.duck(owner="conversation")
        player._mock.duck.assert_called_once_with(0.5)

    def test_unduck_delegates_to_lib_player(self):
        player = make_player()
        player.duck(owner="conversation")
        player.unduck(owner="conversation")
        player._mock.unduck.assert_called_once()


class TestDuckOwners:
    def test_stays_ducked_until_last_owner_unducks(self):
        player = make_player()
        player.duck(owner="conversation")
        player.duck(owner="timer")

        player.unduck(owner="timer")
        player._mock.unduck.assert_not_called()

        player.unduck(owner="conversation")
        player._mock.unduck.assert_called_once()

    def test_unduck_order_does_not_matter(self):
        player = make_player()
        player.duck(owner="conversation")
        player.duck(owner="timer")

        player.unduck(owner="conversation")
        player._mock.unduck.assert_not_called()

        player.unduck(owner="timer")
        player._mock.unduck.assert_called_once()

    def test_same_owner_ducking_twice_unducks_once(self):
        player = make_player()
        player.duck(owner="conversation")
        player.duck(owner="conversation")
        player.unduck(owner="conversation")
        player._mock.unduck.assert_called_once()

    def test_unduck_by_owner_that_never_ducked_is_harmless(self):
        player = make_player()
        player.duck(owner="conversation")
        player.unduck(owner="timer")
        player._mock.unduck.assert_not_called()

    def test_media_announcement_is_a_known_owner(self):
        player = make_player()
        player.duck(owner="media_announcement")
        player.unduck(owner="media_announcement")
        player._mock.unduck.assert_called_once()

    def test_unknown_owner_is_rejected(self):
        player = make_player()
        with pytest.raises(ValueError, match="Unknown duck owner 'music'"):
            player.duck(owner="music")
        with pytest.raises(ValueError, match="Unknown duck owner 'music'"):
            player.unduck(owner="music")
        player._mock.duck.assert_not_called()
        player._mock.unduck.assert_not_called()

    def test_duck_logs_owners(self, caplog):
        player = make_player()
        with caplog.at_level("DEBUG"):
            player.duck(owner="conversation")
            player.duck(owner="timer")
            player.unduck(owner="timer")
            player.unduck(owner="conversation")

        assert "Duck requested by timer, factor 0.50 (owners: ['conversation', 'timer'])" in caplog.text
        assert "Unduck by timer, stays ducked for ['conversation']" in caplog.text
        assert "Unduck by conversation, no owner left" in caplog.text


class TestDuckModePause:
    @staticmethod
    def _pause_player(state):
        player = make_player(duck_mode="pause")
        player._mock.state.return_value = state
        return player

    def test_unknown_duck_mode_is_rejected(self):
        with pytest.raises(ValueError, match="Unknown duck mode 'mute'"):
            make_player(duck_mode="mute")

    def test_duck_pauses_playing_music_instead_of_lowering(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")

        player._mock.pause.assert_called_once()
        player._mock.duck.assert_not_called()

    def test_duck_leaves_music_that_does_not_play_alone(self):
        from linux_voice_assistant.player.state import PlayerState

        for state in (PlayerState.PAUSED, PlayerState.IDLE):
            player = self._pause_player(state)
            player.duck(owner="conversation")
            player._mock.pause.assert_not_called()

    def test_unduck_resumes_music_it_paused(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")
        player._mock.state.return_value = PlayerState.PAUSED
        player.unduck(owner="conversation")

        player._mock.resume.assert_called_once()
        player._mock.unduck.assert_not_called()

    def test_unduck_keeps_music_paused_that_was_paused_before(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PAUSED)
        player.duck(owner="conversation")
        player.unduck(owner="conversation")

        player._mock.resume.assert_not_called()

    def test_resumes_only_after_the_last_owner(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")
        player._mock.state.return_value = PlayerState.PAUSED
        player.duck(owner="timer")
        player.unduck(owner="timer")
        player._mock.resume.assert_not_called()

        player.unduck(owner="conversation")
        player._mock.resume.assert_called_once()
        assert player._mock.pause.call_count == 1

    def test_pause_for_ducking_does_not_count_as_paused(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")
        player._mock.state.return_value = PlayerState.PAUSED

        assert player.is_paused is False
        assert player.is_playing is True

    def test_user_pause_during_ducking_is_not_undone(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")
        player._mock.state.return_value = PlayerState.PAUSED
        player.pause()

        assert player.is_paused is True
        player.unduck(owner="conversation")
        player._mock.resume.assert_not_called()

    def test_stop_during_ducking_is_not_undone(self):
        from linux_voice_assistant.player.state import PlayerState

        player = self._pause_player(PlayerState.PLAYING)
        player.duck(owner="conversation")
        player._mock.state.return_value = PlayerState.PAUSED
        player.stop()
        player._mock.state.return_value = PlayerState.IDLE
        player.unduck(owner="conversation")

        player._mock.resume.assert_not_called()

    def test_duck_mode_is_logged(self, caplog):
        with caplog.at_level("DEBUG"):
            make_player(duck_mode="pause")

        assert "duck mode=pause" in caplog.text

    def test_duck_mode_is_the_default(self):
        player = make_player()
        player.duck(owner="conversation")
        player._mock.duck.assert_called_once_with(0.5)


# ---------------------------------------------------------------------------
# is_paused
# ---------------------------------------------------------------------------


class TestIsPaused:
    def test_true_when_paused(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.PAUSED
        assert player.is_paused is True

    def test_false_when_playing(self):
        from linux_voice_assistant.player.state import PlayerState

        player = make_player()
        player._mock.state.return_value = PlayerState.PLAYING
        assert player.is_paused is False
