"""Tests for ducking a Sendspin player through the switch in ducking.py, with a real SendspinPlayer on a fake control socket."""

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from linux_voice_assistant.ducking import Ducking
from linux_voice_assistant.sendspin.player import SendspinPlayer

from .test_sendspin_player import FakePlayer, connected_player


@pytest.fixture(name="fake")
def fixture_fake(tmp_path):
    player = FakePlayer(tmp_path / "control.sock")
    yield player
    player.close()


def make_ducking(player, mode, stream_ducker=None, reduction=50):
    """The switch with a Sendspin player in ``mode``, mocked mpv players and the state it reads."""
    state = SimpleNamespace(
        music_player=MagicMock(),
        alarm_player=MagicMock(),
        sendspin_player=player,
        sendspin_stream_ducker=stream_ducker,
        duck_volume_reduction=reduction,
        music_duck_mode="duck",
        sendspin_duck_mode=mode,
    )
    return Ducking(state), state


def reconnect(path: Path, state: str = "playing", volume: str = "80") -> FakePlayer:
    """Start a new fake player on the socket path of one that was closed."""
    path.unlink(missing_ok=True)
    return FakePlayer(path, state=state, volume=volume)


def test_duck_mode_lowers_and_restores_group_volume(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck")
    ducking.duck(owner="conversation")
    ducking.duck(owner="timer")
    assert ducking.is_sendspin_ducking

    ducking.unduck(owner="conversation")
    assert fake.commands() == ["vol 40"]

    ducking.unduck(owner="timer")
    assert fake.commands() == ["vol 40", "vol 80"]
    assert not ducking.is_sendspin_ducking


def test_duck_mode_lowers_the_group_volume_by_the_reduction(tmp_path, fake, caplog):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck", reduction=75)
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.sendspin.player"):
        ducking.duck(owner="conversation")
    ducking.unduck(owner="conversation")

    assert fake.commands() == ["vol 20", "vol 80"]
    assert "Sendspin group volume ducked from 80 to 20, factor 0.25" in caplog.text


def test_duck_mode_keeps_the_factor_of_a_running_ducking(tmp_path, fake):
    player = connected_player(tmp_path / "control.sock")
    ducking, state = make_ducking(player, "duck")
    ducking.duck(owner="conversation")
    state.duck_volume_reduction = 75
    player.set_volume(60)
    ducking.unduck(owner="conversation")
    ducking.duck(owner="conversation")

    assert fake.commands() == ["vol 40", "vol 30", "vol 60", "vol 20"]


def test_duck_mode_skips_player_that_does_not_play(tmp_path, fake):
    fake.state = "paused"
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck")
    ducking.duck(owner="conversation")
    ducking.unduck(owner="conversation")

    assert fake.commands() == []


def test_stop_mode_stops_and_starts_the_player(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "stop")
    ducking.duck(owner="conversation")
    assert ducking.is_sendspin_ducking
    ducking.unduck(owner="conversation")

    assert fake.commands() == ["stop", "play"]
    assert not ducking.is_sendspin_ducking


def test_stop_mode_leaves_player_alone_that_does_not_play(tmp_path, fake):
    fake.state = "paused"
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "stop")
    ducking.duck(owner="conversation")
    ducking.unduck(owner="conversation")

    assert fake.commands() == []


def test_pulse_mode_ducks_the_stream_and_not_the_group(tmp_path, fake):
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker)
    ducking.duck(owner="conversation")
    ducking.duck(owner="timer")
    stream_ducker.duck.assert_called_once_with(0.5)
    assert ducking.is_sendspin_ducking

    ducking.unduck(owner="conversation")
    stream_ducker.unduck.assert_not_called()
    ducking.unduck(owner="timer")
    stream_ducker.unduck.assert_called_once_with()

    assert fake.commands() == []
    assert not ducking.is_sendspin_ducking


@pytest.mark.usefixtures("fake")
def test_pulse_mode_passes_the_reduction_on_to_the_stream_ducker(tmp_path):
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker, reduction=70)
    ducking.duck(owner="conversation")
    assert stream_ducker.duck.call_args.args[0] == pytest.approx(0.3)


def test_pulse_mode_leaves_a_player_alone_that_does_not_play(tmp_path, fake, caplog):
    fake.state = "paused"
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker)
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
        ducking.duck(owner="conversation")
    ducking.unduck(owner="conversation")

    assert "Sendspin not ducked now: the player does not play" in caplog.text
    stream_ducker.duck.assert_not_called()
    stream_ducker.unduck.assert_not_called()


@pytest.mark.usefixtures("fake")
def test_unduck_of_an_owner_that_did_not_duck_changes_nothing(tmp_path):
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker)
    ducking.duck(owner="conversation")
    ducking.unduck(owner="timer")

    stream_ducker.unduck.assert_not_called()


def test_refresh_ducks_playback_that_started_later(tmp_path, fake):
    fake.state = "paused"
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "stop")
    ducking.duck(owner="conversation")
    fake.state = "playing"
    ducking.refresh_sendspin()

    assert fake.commands() == ["stop"]


def test_pulse_mode_logs_asking_and_restoring_the_stream(tmp_path, fake, caplog):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", MagicMock())
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
        ducking.duck(owner="conversation")
        ducking.unduck(owner="conversation")

    assert "Sendspin plays, asking the sound server to lower its stream to 0.50 (owners: ['conversation'])" in caplog.text
    assert "Asking the sound server to restore the stream of the Sendspin player" in caplog.text
    assert fake.commands() == []


def test_duck_without_socket_logs_why_nothing_happens(tmp_path, caplog):
    ducking, _ = make_ducking(SendspinPlayer(tmp_path / "missing.sock"), "pulse", MagicMock())
    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.ducking"):
        ducking.duck(owner="conversation")

    assert f"Sendspin not ducked now: the control socket {tmp_path / 'missing.sock'} is not connected" in caplog.text


def test_duck_requested_while_not_connected_is_applied_once_connected(tmp_path):
    path = tmp_path / "control.sock"
    player = SendspinPlayer(path)
    ducking, _ = make_ducking(player, "stop")
    ducking.duck(owner="conversation")
    fake = FakePlayer(path)
    try:
        player.status()
        ducking.refresh_sendspin()
        assert fake.commands() == ["stop"]
    finally:
        fake.close()


def test_stop_mode_starts_the_player_again_once_connected(tmp_path, fake, caplog):
    path = tmp_path / "control.sock"
    player = connected_player(path)
    ducking, _ = make_ducking(player, "stop")
    ducking.duck(owner="conversation")
    fake.close()
    player.status()
    with caplog.at_level(logging.ERROR, logger="linux_voice_assistant.ducking"):
        ducking.unduck(owner="conversation")

    assert ducking.is_sendspin_ducking
    assert f"Sendspin ducking not ended yet: the control socket {path} is not connected" in caplog.text

    fake = reconnect(path, state="idle")
    try:
        player.status()
        ducking.refresh_sendspin()
        assert fake.commands() == ["play"]
        assert not ducking.is_sendspin_ducking
    finally:
        fake.close()


def test_duck_mode_restores_the_group_volume_once_connected(tmp_path, fake):
    path = tmp_path / "control.sock"
    saved = MagicMock()
    player = connected_player(path)
    player.set_duck_persistence(saved, (None, None))
    ducking, _ = make_ducking(player, "duck")
    ducking.duck(owner="conversation")
    saved.assert_called_once_with(80, 40)
    fake.close()
    player.status()
    ducking.unduck(owner="conversation")
    assert ducking.is_sendspin_ducking

    fake = reconnect(path, volume="40")
    try:
        player.status()
        ducking.refresh_sendspin()
        assert fake.commands() == ["vol 80"]
        saved.assert_called_with(None, None)
        assert not ducking.is_sendspin_ducking
    finally:
        fake.close()


def test_refresh_leaves_a_requested_ducking_alone(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "stop")
    ducking.duck(owner="conversation")
    ducking.refresh_sendspin()

    assert fake.commands() == ["stop"]
    assert ducking.is_sendspin_ducking


def test_volume_set_while_the_group_is_ducked_stays_ducked_and_is_restored(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck")
    ducking.duck(owner="conversation")
    ducking.set_sendspin_volume(60)
    ducking.unduck(owner="conversation")

    assert fake.commands() == ["vol 40", "vol 30", "vol 60"]


def test_volume_set_while_not_ducked_goes_to_the_group(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck")
    ducking.set_sendspin_volume(60)

    assert fake.commands() == ["vol 60"]


def test_pulse_mode_volume_set_while_the_stream_is_ducked_goes_to_the_stream_ducker(tmp_path, fake):
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker)
    ducking.duck(owner="conversation")

    ducking.set_sendspin_volume(60)
    stream_ducker.set_volume.assert_called_once_with(0.6)
    assert fake.commands() == []

    ducking.unduck(owner="conversation")
    ducking.set_sendspin_volume(70)
    stream_ducker.set_volume.assert_called_once_with(0.6)
    assert fake.commands() == ["vol 70"]


def test_pulse_mode_volume_set_while_the_player_does_not_play_goes_to_the_group(tmp_path, fake):
    fake.state = "paused"
    stream_ducker = MagicMock()
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", stream_ducker)
    ducking.duck(owner="conversation")
    ducking.set_sendspin_volume(60)

    stream_ducker.set_volume.assert_not_called()
    assert fake.commands() == ["vol 60"]


def test_set_sendspin_volume_without_a_player_changes_nothing():
    ducking, _ = make_ducking(None, "duck")
    ducking.set_sendspin_volume(60)


def test_the_group_volume_is_lowered_while_the_group_or_the_stream_is_ducked(tmp_path, fake):
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "pulse", MagicMock())
    assert not ducking.lowers_sendspin_volume
    assert ducking.sendspin_duck_factor == 1.0
    ducking.duck(owner="conversation")
    assert ducking.lowers_sendspin_volume
    assert ducking.sendspin_duck_factor == 0.5
    ducking.unduck(owner="conversation")
    assert not ducking.lowers_sendspin_volume

    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck", reduction=75)
    ducking.duck(owner="conversation")
    assert ducking.lowers_sendspin_volume
    assert ducking.sendspin_duck_factor == 0.25
    ducking.unduck(owner="conversation")
    assert not ducking.lowers_sendspin_volume

    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "stop")
    ducking.duck(owner="conversation")
    assert ducking.is_sendspin_ducking
    assert not ducking.lowers_sendspin_volume
    assert fake.commands()[-1] == "stop"


def test_the_group_volume_is_not_lowered_for_a_player_that_does_not_play(tmp_path, fake):
    fake.state = "paused"
    ducking, _ = make_ducking(connected_player(tmp_path / "control.sock"), "duck")
    ducking.duck(owner="conversation")

    assert ducking.is_sendspin_ducking
    assert not ducking.lowers_sendspin_volume
