"""Music helpers of the end-to-end tests that check how music is ducked and restored."""

import asyncio

from aioesphomeapi import MediaPlayerCommand, MediaPlayerState

from .audio import FIRST_MUSIC_TONE_HZ, SpeakerRecorder
from .fake_ha import FakeHomeAssistant, FixtureServer

#: Ducked music must be below this share of its normal amplitude, restored music above the second one
DUCKED_SHARE = 0.75
RESTORED_SHARE = 0.85


async def start_music(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> float:
    """
    Play ``music_first.wav`` (30 s) on LVA's media player and wait until it plays at full volume.
    :return: Amplitude of the music at full volume, the reference for :func:`music_amplitude`.
    """
    ha.media_player_command(url=f"{media_server.base_url}/music_first.wav")
    assert await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=8), "the music was not played"
    await asyncio.sleep(1.0)
    normal = speaker.recent_amplitude(FIRST_MUSIC_TONE_HZ)
    assert normal > 1000, f"the music is too quiet to measure ducking: {normal:.0f}"
    return normal


def music_amplitude(speaker: SpeakerRecorder) -> float:
    """Amplitude of the music in the last half second."""
    return speaker.recent_amplitude(FIRST_MUSIC_TONE_HZ)


async def stop_music(ha: FakeHomeAssistant) -> None:
    """Stop the music, so the next test starts without it."""
    ha.media_player_command(command=MediaPlayerCommand.STOP)
    await ha.wait_for_media_state(MediaPlayerState.IDLE)
