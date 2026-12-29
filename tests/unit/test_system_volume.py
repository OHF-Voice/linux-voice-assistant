"""Tests for setting LVA's volume on its sinks in PulseAudio/PipeWire (--enable-volume-hardware-sync 1)."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pulsectl
import pytest
from aioesphomeapi.api_pb2 import MediaPlayerCommandRequest  # type: ignore[attr-defined]
from aioesphomeapi.model import MediaPlayerCommand

from linux_voice_assistant.entity import MediaPlayerEntity
from linux_voice_assistant.player.system_volume import (
    SystemVolume,
    apply_startup_volume,
    apply_volume,
    changed_volume,
    create_system_volume,
    is_sound_server_device,
    output_sinks,
    sink_name_for_output_device,
    start_system_volume,
)

# ---------------------------------------------------------------------------
# Output device to sink
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("device", [None, "", "pulse", "pipewire", "pulse/alsa_output.usb", "pipewire/echo-cancel-sink"])
def test_pulse_and_pipewire_devices_play_through_the_sound_server(device):
    assert is_sound_server_device(device)


@pytest.mark.parametrize("device", ["alsa/default", "jack", "auto"])
def test_other_drivers_do_not_play_through_the_sound_server(device):
    assert not is_sound_server_device(device)


@pytest.mark.parametrize(
    ("device", "sink"),
    [
        ("pulse/alsa_output.usb-speaker", "alsa_output.usb-speaker"),
        ("pipewire/echo-cancel-sink", "echo-cancel-sink"),
        ("pulse", None),
        ("pulse/", None),
        (None, None),
        ("alsa/default", None),
    ],
)
def test_sink_name_comes_from_the_output_device(device, sink):
    assert sink_name_for_output_device(device) == sink


def test_output_sinks_are_distinct_in_order():
    assert output_sinks(["pulse/speaker", None, "pulse/speaker"]) == ("speaker", None)
    assert output_sinks(["pulse", "pulse/music"]) == (None, "music")


# ---------------------------------------------------------------------------
# changed_volume
# ---------------------------------------------------------------------------


def test_first_reported_volume_is_a_change():
    assert changed_volume(0.4, None) == 0.4


def test_volume_within_the_tolerance_is_no_change():
    assert changed_volume(0.402, 0.4) is None


def test_other_volume_is_a_change():
    assert changed_volume(0.6, 0.4) == 0.6


def test_volume_above_100_percent_counts_as_100_percent():
    assert changed_volume(1.5, 0.4) == 1.0
    assert changed_volume(1.5, 1.0) is None


# ---------------------------------------------------------------------------
# apply_volume / apply_startup_volume / create_system_volume
# ---------------------------------------------------------------------------


def test_players_get_the_volume_without_system_volume():
    players = (MagicMock(), MagicMock(), MagicMock())
    apply_volume(0.42, players, None)
    for player in players:
        player.set_volume.assert_called_once_with(42)


def test_sinks_get_the_volume_with_system_volume():
    players = (MagicMock(), MagicMock())
    system_volume = MagicMock()
    apply_volume(0.42, players, system_volume)
    system_volume.set_volume.assert_called_once_with(0.42)
    for player in players:
        player.set_volume.assert_not_called()


def test_startup_with_system_volume_sets_players_to_100_and_requests_the_sink_volume():
    players = (MagicMock(), MagicMock())
    system_volume = MagicMock()
    apply_startup_volume(0.3, players, system_volume)
    for player in players:
        player.set_volume.assert_called_once_with(100)
    system_volume.set_volume.assert_called_once_with(0.3)


def test_startup_without_system_volume_sets_the_stored_volume_on_the_players():
    players = (MagicMock(),)
    apply_startup_volume(0.3, players, None)
    players[0].set_volume.assert_called_once_with(30)


def test_disabled_sync_creates_no_system_volume():
    assert create_system_volume(False, ("pulse/speaker", None), sendspin_bridge=True) is None


def test_sync_uses_the_sinks_of_the_output_devices(caplog):
    caplog.set_level(logging.INFO)
    system_volume = create_system_volume(True, ("pulse/speaker", "pipewire/music"), sendspin_bridge=False)
    assert system_volume is not None
    assert system_volume.sinks == ("speaker", "music")
    assert "the volume is set on sink speaker, sink music" in caplog.text


def test_sync_warns_that_the_sendspin_volume_is_not_synced(caplog):
    create_system_volume(True, ("pulse",), sendspin_bridge=True)
    assert "volume and mute are not synced with the Sendspin group" in caplog.text


def test_sync_without_sendspin_does_not_warn_about_it(caplog):
    create_system_volume(True, ("pulse",), sendspin_bridge=False)
    assert "Sendspin" not in caplog.text


def test_sync_warns_for_a_device_outside_the_sound_server(caplog):
    system_volume = create_system_volume(True, ("alsa/default", None), sendspin_bridge=False)
    assert system_volume is not None
    assert system_volume.sinks == (None,)
    assert "Output device alsa/default does not play through PulseAudio/PipeWire" in caplog.text


# ---------------------------------------------------------------------------
# start_system_volume
# ---------------------------------------------------------------------------


def test_start_without_system_volume_starts_nothing():
    assert start_system_volume(SimpleNamespace(system_volume=None)) is None


def test_change_goes_through_the_media_player_entity():
    system_volume = MagicMock()
    state = SimpleNamespace(system_volume=system_volume, media_player_entity=MagicMock(), persist_volume=MagicMock())
    start_system_volume(state)
    take_over = system_volume.start.call_args.args[0]
    take_over(0.7)
    state.media_player_entity.on_system_volume_changed.assert_called_once_with(0.7)
    state.persist_volume.assert_not_called()


def test_change_without_entity_is_stored():
    system_volume = MagicMock()
    state = SimpleNamespace(system_volume=system_volume, media_player_entity=None, persist_volume=MagicMock())
    start_system_volume(state)
    system_volume.start.call_args.args[0](0.7)
    state.persist_volume.assert_called_once_with(0.7)


# ---------------------------------------------------------------------------
# SystemVolume with a fake sound server
# ---------------------------------------------------------------------------


def _sink(name, volume):
    return SimpleNamespace(name=name, volume=SimpleNamespace(value_flat=volume))


def _pulse(sinks, default="speaker"):
    pulse = MagicMock()
    pulse.server_info = AsyncMock(return_value=SimpleNamespace(default_sink_name=default))

    async def get_sink_by_name(name):
        if name not in sinks:
            raise pulsectl.PulseOperationFailed(0)
        return sinks[name]

    pulse.get_sink_by_name = AsyncMock(side_effect=get_sink_by_name)

    async def volume_set_all_chans(sink, volume):
        sink.volume.value_flat = volume

    pulse.volume_set_all_chans = AsyncMock(side_effect=volume_set_all_chans)
    return pulse


async def test_requested_volume_is_set_on_every_sink(caplog):
    caplog.set_level(logging.DEBUG)
    sinks = {"speaker": _sink("speaker", 1.0), "music": _sink("music", 0.8)}
    pulse = _pulse(sinks)
    system_volume = SystemVolume([None, "music"])
    system_volume.set_volume(0.5)
    await system_volume._apply(pulse)  # pylint: disable=protected-access
    assert sinks["speaker"].volume.value_flat == 0.5
    assert sinks["music"].volume.value_flat == 0.5
    assert "Sink speaker: volume 1.000 -> 0.500" in caplog.text


async def test_own_volume_is_not_reported_as_a_change():
    sinks = {"speaker": _sink("speaker", 1.0)}
    pulse = _pulse(sinks)
    on_changed = MagicMock()
    system_volume = SystemVolume([None])
    system_volume._on_changed = on_changed  # pylint: disable=protected-access
    system_volume.set_volume(0.5)
    await system_volume._apply(pulse)  # pylint: disable=protected-access
    await system_volume._check(pulse)  # pylint: disable=protected-access
    on_changed.assert_not_called()


async def test_change_by_someone_else_is_reported_once(caplog):
    caplog.set_level(logging.DEBUG)
    sinks = {"speaker": _sink("speaker", 1.0)}
    pulse = _pulse(sinks)
    on_changed = MagicMock()
    system_volume = SystemVolume([None])
    system_volume._on_changed = on_changed  # pylint: disable=protected-access
    system_volume.set_volume(0.5)
    await system_volume._apply(pulse)  # pylint: disable=protected-access
    sinks["speaker"].volume.value_flat = 0.3
    await system_volume._check(pulse)  # pylint: disable=protected-access
    await system_volume._check(pulse)  # pylint: disable=protected-access
    on_changed.assert_called_once_with(0.3)
    assert "Sink speaker changed by someone else: volume 0.500 -> 0.300, taking it over" in caplog.text


async def test_first_check_takes_over_the_sink_volume():
    pulse = _pulse({"speaker": _sink("speaker", 0.6)})
    on_changed = MagicMock()
    system_volume = SystemVolume([None])
    system_volume._on_changed = on_changed  # pylint: disable=protected-access
    await system_volume._check(pulse)  # pylint: disable=protected-access
    on_changed.assert_called_once_with(0.6)


async def test_pending_request_wins_over_a_reported_change():
    pulse = _pulse({"speaker": _sink("speaker", 0.6)})
    on_changed = MagicMock()
    system_volume = SystemVolume([None])
    system_volume._on_changed = on_changed  # pylint: disable=protected-access
    system_volume.set_volume(0.2)
    await system_volume._check(pulse)  # pylint: disable=protected-access
    on_changed.assert_not_called()


async def test_missing_sink_is_logged_and_skipped(caplog):
    sinks = {"speaker": _sink("speaker", 1.0)}
    pulse = _pulse(sinks)
    system_volume = SystemVolume(["gone", None])
    system_volume.set_volume(0.5)
    await system_volume._apply(pulse)  # pylint: disable=protected-access
    assert sinks["speaker"].volume.value_flat == 0.5
    assert "Cannot set the volume: sink gone not found in the sound server" in caplog.text


async def test_follow_sets_the_request_and_takes_over_a_reported_change():
    sinks = {"speaker": _sink("speaker", 0.6)}
    pulse = _pulse(sinks)
    on_changed = MagicMock()
    system_volume = SystemVolume([None])
    system_volume._on_changed = on_changed  # pylint: disable=protected-access
    system_volume._wake = asyncio.Event()  # pylint: disable=protected-access
    system_volume.set_volume(0.5)

    async def subscribe_events(*masks):
        assert masks == ("sink", "server")
        await asyncio.sleep(0)
        sinks["speaker"].volume.value_flat = 0.25
        yield SimpleNamespace(t="change", index=1)
        await asyncio.sleep(0.05)

    pulse.subscribe_events = subscribe_events
    await asyncio.wait_for(system_volume._follow(pulse), timeout=2)  # pylint: disable=protected-access
    on_changed.assert_called_once_with(0.25)


async def test_unreachable_sound_server_is_reported_once(monkeypatch, caplog):
    pulse_async = MagicMock()
    pulse_async.return_value.__aenter__ = AsyncMock(side_effect=pulsectl.PulseError("no server"))
    pulse_async.return_value.__aexit__ = AsyncMock(return_value=False)
    sleep = AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
    monkeypatch.setattr("linux_voice_assistant.player.system_volume.pulsectl_asyncio.PulseAsync", pulse_async)
    monkeypatch.setattr("linux_voice_assistant.player.system_volume.asyncio.sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await SystemVolume([None]).run()
    assert caplog.text.count("the sound server is not reachable") == 1
    assert [call.args[0] for call in sleep.await_args_list] == [1.0, 2.0, 4.0]


# ---------------------------------------------------------------------------
# MediaPlayerEntity with a system volume
# ---------------------------------------------------------------------------


def _media_player(system_volume, sendspin_player=None):
    server = MagicMock()
    players = (MagicMock(), MagicMock(), MagicMock())
    entity = MediaPlayerEntity(
        server=server,
        key=1,
        name="Media Player",
        object_id="test_media_player",
        music_player=players[0],
        announce_player=players[1],
        alarm_player=players[2],
        ducking=MagicMock(is_sendspin_ducking=False),
        initial_volume=0.5,
        sendspin_player=sendspin_player,
        system_volume=system_volume,
    )
    return entity, server, players


def test_entity_sets_the_volume_on_the_sink_not_on_the_players():
    system_volume = MagicMock()
    entity, server, players = _media_player(system_volume)
    system_volume.set_volume.reset_mock()
    entity.set_volume(0.3)
    system_volume.set_volume.assert_called_once_with(0.3)
    for player in players:
        player.set_volume.assert_not_called()
    server.state.persist_volume.assert_called_with(0.3)


def test_entity_mute_sets_the_sink_to_zero_and_unmute_restores_it():
    system_volume = MagicMock()
    entity, _server, players = _media_player(system_volume)
    list(entity.handle_message(MediaPlayerCommandRequest(key=1, has_command=True, command=MediaPlayerCommand.MUTE)))
    assert system_volume.set_volume.call_args.args[0] == 0
    list(entity.handle_message(MediaPlayerCommandRequest(key=1, has_command=True, command=MediaPlayerCommand.UNMUTE)))
    assert system_volume.set_volume.call_args.args[0] == 0.5
    for player in players:
        player.set_volume.assert_not_called()


def test_entity_takes_over_a_sink_change_and_ends_a_mute():
    system_volume = MagicMock()
    entity, server, _players = _media_player(system_volume)
    entity.muted = True
    entity.on_system_volume_changed(0.8)
    assert entity.volume == 0.8
    assert not entity.muted
    server.state.persist_volume.assert_called_with(0.8)
    server.state.broadcast.assert_called_once()
    assert server.state.broadcast.call_args.args[0][0].volume == pytest.approx(0.8)


def test_entity_with_system_volume_sends_no_volume_or_mute_to_sendspin():
    sendspin = MagicMock()
    entity, _server, _players = _media_player(MagicMock(), sendspin_player=sendspin)
    entity.set_volume(0.3)
    list(entity.handle_message(MediaPlayerCommandRequest(key=1, has_command=True, command=MediaPlayerCommand.MUTE)))
    sendspin.set_volume.assert_not_called()
    sendspin.set_muted.assert_not_called()


def test_entity_with_system_volume_does_not_take_over_the_sendspin_group_volume():
    entity, _server, _players = _media_player(MagicMock(), sendspin_player=MagicMock())
    with patch.object(entity, "_sync_volume_from_sendspin") as sync:
        entity.on_sendspin_status(SimpleNamespace(state="idle", volume=20, muted=True))
    sync.assert_not_called()
    assert entity.volume == 0.5
    assert not entity.muted


def test_entity_without_system_volume_still_sends_the_volume_to_sendspin():
    sendspin = MagicMock()
    entity, _server, _players = _media_player(None, sendspin_player=sendspin)
    entity.set_volume(0.3)
    entity._ducking.set_sendspin_volume.assert_called_once_with(30)  # pylint: disable=protected-access


def test_new_output_devices_get_the_last_volume(caplog):
    system_volume = SystemVolume((None,))
    system_volume._known = 0.4
    caplog.set_level(logging.INFO)

    system_volume.set_output_devices(("pulse/usb", "pulse/usb"))

    assert system_volume.sinks == ("usb",)
    assert system_volume._requested == 0.4
    assert "the volume is now set on sink usb" in caplog.text


def test_new_output_devices_keep_a_pending_volume():
    system_volume = SystemVolume((None,))
    system_volume._known = 0.4
    system_volume.set_volume(0.7)

    system_volume.set_output_devices(("pulse/usb",))

    assert system_volume._requested == 0.7


def test_same_sinks_request_no_volume(caplog):
    system_volume = SystemVolume(("usb",))
    system_volume._known = 0.4
    caplog.set_level(logging.DEBUG)

    system_volume.set_output_devices(("pulse/usb",))

    assert system_volume._requested is None
    assert "the volume stays on sink usb" in caplog.text
