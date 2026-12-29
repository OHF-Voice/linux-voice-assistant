"""Unit tests for LibMpvPlayer."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from linux_voice_assistant.player.state import PlayerState


@pytest.fixture
def player():
    """Return a LibMpvPlayer with mpv.MPV mocked out."""
    with patch("linux_voice_assistant.player.libmpv.mpv.MPV", return_value=MagicMock()):
        from linux_voice_assistant.player.libmpv import LibMpvPlayer

        yield LibMpvPlayer()


def _end_file_event(reason: int) -> SimpleNamespace:
    return SimpleNamespace(data=SimpleNamespace(reason=reason))


def _wait_for_timer(player) -> None:
    timer = player._eof_timer
    assert timer is not None
    timer.join(timeout=5)


class TestInit:
    def test_demuxer_cache_is_limited_to_16_mib(self):
        with patch("linux_voice_assistant.player.libmpv.mpv.MPV", return_value=MagicMock()) as mock_mpv:
            from linux_voice_assistant.player.libmpv import LibMpvPlayer

            LibMpvPlayer()

        assert mock_mpv.call_args.kwargs["demuxer_max_bytes"] == "16MiB"

    def test_video_and_subtitles_are_disabled(self):
        with patch("linux_voice_assistant.player.libmpv.mpv.MPV", return_value=MagicMock()) as mock_mpv:
            from linux_voice_assistant.player.libmpv import LibMpvPlayer

            LibMpvPlayer()

        assert mock_mpv.call_args.kwargs["video"] is False
        assert mock_mpv.call_args.kwargs["sub"] is False
        assert mock_mpv.call_args.kwargs["audio_display"] is False

    def test_no_silence_is_played_before_a_sound(self):
        with patch("linux_voice_assistant.player.libmpv.mpv.MPV", return_value=MagicMock()) as mock_mpv:
            from linux_voice_assistant.player.libmpv import LibMpvPlayer

            LibMpvPlayer()

        options = [call.args[0] for call in mock_mpv.return_value.__setitem__.call_args_list]
        assert "audio-stream-silence" not in options
        assert "audio_stream_silence" not in mock_mpv.call_args.kwargs


class TestVolumeLog:
    def test_logger_name_contains_player_name(self):
        with patch("linux_voice_assistant.player.libmpv.mpv.MPV", return_value=MagicMock()):
            from linux_voice_assistant.player.libmpv import LibMpvPlayer

            assert LibMpvPlayer(name="tts")._log.name == "LibMpvPlayer[tts]"

    def test_duck_logs_effective_volume(self, player, caplog):
        player.set_volume(80)
        with caplog.at_level("DEBUG"):
            player.duck(0.5)

        assert "Volume (duck): set 80 x duck 0.50 = 40" in caplog.text
        assert player._mpv.volume == 40

    def test_unduck_logs_effective_volume(self, player, caplog):
        player.set_volume(80)
        player.duck(0.5)
        with caplog.at_level("DEBUG"):
            player.unduck()

        assert "Volume (unduck): set 80 x duck 1.00 = 80" in caplog.text
        assert player._mpv.volume == 80

    def test_set_volume_logs_effective_volume(self, player, caplog):
        with caplog.at_level("DEBUG"):
            player.set_volume(30)

        assert "Volume (set_volume): set 30 x duck 1.00 = 30" in caplog.text


class TestOnEndFile:
    def test_eof_invokes_done_callback_after_drain_delay(self, player):
        cb = MagicMock()
        player._done_callback = cb
        player._set_state(PlayerState.PLAYING)

        with patch("linux_voice_assistant.player.libmpv._EOF_DRAIN_DELAY_SECS", 0.01):
            player._on_end_file(_end_file_event(0))
            cb.assert_not_called()
            _wait_for_timer(player)

        cb.assert_called_once()
        assert player.state() == PlayerState.IDLE
        assert player._done_callback is None

    def test_error_invokes_done_callback_without_drain_delay(self, player):
        """Empty/0-length TTS often ends as ERROR (reason=4); must still complete."""
        cb = MagicMock()
        player._done_callback = cb
        player._set_state(PlayerState.PLAYING)

        with patch("linux_voice_assistant.player.libmpv._EOF_DRAIN_DELAY_SECS", 60):
            player._on_end_file(_end_file_event(4))
            _wait_for_timer(player)

        cb.assert_called_once()
        assert player.state() == PlayerState.IDLE
        assert player._done_callback is None

    @pytest.mark.parametrize("reason", [1, 2, 3])
    def test_interruptions_do_not_invoke_done_callback(self, player, reason):
        cb = MagicMock()
        player._done_callback = cb
        player._set_state(PlayerState.PLAYING)

        player._on_end_file(_end_file_event(reason))

        assert player._eof_timer is None
        cb.assert_not_called()
        assert player._done_callback is cb

    def test_eof_waits_for_the_rest_of_the_file(self, player):
        player._on_start_file(None)
        player._on_duration("duration", 0.3)
        with patch("linux_voice_assistant.player.libmpv.time.monotonic", return_value=99.8):
            player._on_position("playback-time", 0.0)

        with patch("linux_voice_assistant.player.libmpv.threading.Timer") as timer, patch("linux_voice_assistant.player.libmpv.time.monotonic", return_value=100.0):
            player._on_end_file(_end_file_event(0))

        assert timer.call_args.args[0] == pytest.approx(0.2)

    def test_eof_without_duration_uses_the_fallback_delay(self, player):
        player._on_start_file(None)

        with patch("linux_voice_assistant.player.libmpv.threading.Timer") as timer, patch("linux_voice_assistant.player.libmpv.time.monotonic", return_value=100.0):
            player._on_end_file(_end_file_event(0))

        assert timer.call_args.args[0] == pytest.approx(0.9)

    def test_unloaded_file_keeps_the_last_duration_and_position(self, player):
        player._on_start_file(None)
        player._on_duration("duration", 3.0)
        with patch("linux_voice_assistant.player.libmpv.time.monotonic", return_value=100.0):
            player._on_position("playback-time", 2.0)
        player._on_duration("duration", None)
        player._on_position("playback-time", None)

        with patch("linux_voice_assistant.player.libmpv.threading.Timer") as timer, patch("linux_voice_assistant.player.libmpv.time.monotonic", return_value=100.0):
            player._on_end_file(_end_file_event(0))

        assert timer.call_args.args[0] == pytest.approx(1.1)

    def test_start_file_forgets_the_previous_file(self, player):
        player._on_start_file(None)
        player._on_duration("duration", 3.0)
        player._on_position("playback-time", 2.0)

        player._on_start_file(None)

        assert player._duration is None
        assert player._position is None

    def test_eof_with_no_callback_sets_idle(self, player):
        player._done_callback = None
        player._set_state(PlayerState.PLAYING)

        with patch("linux_voice_assistant.player.libmpv._EOF_DRAIN_DELAY_SECS", 0.01):
            player._on_end_file(_end_file_event(0))
            _wait_for_timer(player)

        assert player.state() == PlayerState.IDLE

    def test_volume_set_while_ducked_stays_ducked_and_is_restored_afterwards(self, player):
        player.set_volume(80)
        player.duck(0.5)

        player.set_volume(60)
        assert player._mpv.volume == 30

        player.unduck()
        assert player._mpv.volume == 60


class TestSetAudioDevice:
    def test_sets_the_device(self, player):
        player.set_audio_device("pulse/alsa_output.usb")
        player._mpv.__setitem__.assert_called_with("audio-device", "pulse/alsa_output.usb")

    def test_empty_means_automatic_output(self, player):
        player.set_audio_device("")
        player._mpv.__setitem__.assert_called_with("audio-device", "auto")
