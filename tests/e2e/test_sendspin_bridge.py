"""The media player entity in front of a Sendspin player: state, commands, volume and "only one of them plays" (docs/behavior.md, "Sendspin player")."""

# pylint: disable=redefined-outer-name, unused-argument, duplicate-code

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator

import pytest
from aioesphomeapi import MediaPlayerCommand, MediaPlayerState

from .audio import FIRST_MUSIC_TONE_HZ, SpeakerRecorder
from .fake_ha import FakeHomeAssistant, FixtureServer
from .instances import home_assistant_of, running_lva
from .lva import LvaProcess
from .music import start_music, stop_music
from .sendspin_player_state import ControllableSendspinPlayer
from .waiting import wait_until

#: Longer than the 2 s in which LVA ignores the group volume after it set one itself
GUARD_SECONDS = 3.0


@dataclass
class Bridge:
    lva: LvaProcess
    player: ControllableSendspinPlayer
    ha: FakeHomeAssistant


@pytest.fixture
async def bridge(virtual_audio: object, tmp_path: Path) -> AsyncIterator[Bridge]:
    directory = tmp_path / "sendspin"
    directory.mkdir()
    player = ControllableSendspinPlayer(directory)
    player.start()
    try:
        with running_lva(tmp_path, "sendspin-bridge", ["--sendspin-control-dir", str(directory)]) as lva:
            async with home_assistant_of(lva) as ha:
                await wait_until(lambda: player.polled, timeout=10, description="LVA reading the status of the player")
                yield Bridge(lva, player, ha)
    finally:
        player.stop()


async def test_media_player_mirrors_and_controls_the_sendspin_player(bridge: Bridge) -> None:
    """The entity reports playing while Sendspin plays, and pause, play and stop from Home Assistant are sent to it."""
    ha, player = bridge.ha, bridge.player
    player.state = "playing"
    await ha.wait_for_media_state(MediaPlayerState.PLAYING)

    ha.media_player_command(command=MediaPlayerCommand.PAUSE)
    await wait_until(lambda: "pause" in player.commands(), description="pause sent")
    await ha.wait_for_media_state(MediaPlayerState.IDLE)

    ha.media_player_command(command=MediaPlayerCommand.PLAY)
    await wait_until(lambda: "play" in player.commands(), description="play sent")
    await ha.wait_for_media_state(MediaPlayerState.PLAYING)

    ha.media_player_command(command=MediaPlayerCommand.STOP)
    await wait_until(lambda: "stop" in player.commands(), description="stop sent")
    await ha.wait_for_media_state(MediaPlayerState.IDLE)


async def test_volume_and_mute_stay_in_sync(bridge: Bridge) -> None:
    """Volume and mute set on the entity go to the group, and changes of the group are taken over by the entity."""
    ha, player = bridge.ha, bridge.player
    entity = ha.entity_by_name("Media Player")
    ha.client.media_player_command(entity.key, volume=0.3)
    await wait_until(lambda: player.volume == 30, description="group volume set")
    ha.media_player_command(command=MediaPlayerCommand.MUTE)
    await wait_until(lambda: player.muted, description="group muted")
    ha.media_player_command(command=MediaPlayerCommand.UNMUTE)
    await wait_until(lambda: not player.muted, description="group unmuted")
    await asyncio.sleep(GUARD_SECONDS)

    player.volume = 55

    await wait_until(lambda: abs(ha.states[entity.key].volume - 0.55) < 0.01, description="group volume taken over")


async def test_only_one_of_lva_and_sendspin_plays(bridge: Bridge, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Music from Home Assistant stops a playing Sendspin player, and a Sendspin player that starts stops LVA's music."""
    ha, player = bridge.ha, bridge.player
    player.state = "playing"
    await ha.wait_for_media_state(MediaPlayerState.PLAYING)

    await start_music(ha, speaker, media_server)
    await wait_until(lambda: "stop" in player.commands(), description="Sendspin stopped for LVA's music")
    await asyncio.sleep(GUARD_SECONDS)

    player.state = "playing"
    await asyncio.sleep(2.5)
    assert not await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=1), "LVA's music kept playing"
    await stop_music_if_needed(ha, player)


async def test_sendspin_urls(bridge: Bridge) -> None:
    """sendspin://current resumes the player, any other sendspin:// URL is ignored with a warning."""
    ha, player = bridge.ha, bridge.player
    log = bridge.lva.log_mark()
    ha.media_player_command(url="sendspin://elsewhere:8927")
    await bridge.lva.wait_for_log_line("Ignoring sendspin://elsewhere:8927", log, timeout=5)
    assert not player.commands()

    ha.media_player_command(url="sendspin://current")

    await wait_until(lambda: player.commands() == ["play"], description="play sent")


async def test_disabled_bridge_leaves_the_player_alone(tmp_path: Path, virtual_audio: object) -> None:
    """With --enable-sendspin-bridge 0 LVA sends nothing to the player."""
    directory = tmp_path / "sendspin"
    directory.mkdir()
    player = ControllableSendspinPlayer(directory)
    player.state = "playing"
    player.start()
    try:
        with running_lva(tmp_path, "sendspin-off", ["--sendspin-control-dir", str(directory), "--enable-sendspin-bridge", "0"]) as lva:
            async with home_assistant_of(lva) as ha:
                ha.client.media_player_command(ha.entity_by_name("Media Player").key, volume=0.3)
                await asyncio.sleep(2.0)
                assert not player.polled and not player.commands()
    finally:
        player.stop()


async def stop_music_if_needed(ha: FakeHomeAssistant, player: ControllableSendspinPlayer) -> None:
    player.state = "stopped"
    await asyncio.sleep(1.5)
    await stop_music(ha)
