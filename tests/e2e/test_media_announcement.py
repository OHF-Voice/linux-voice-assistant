"""Media player announcements, media player mute, the end of a track and pause mode (docs/behavior.md, "Music and media playback" and "Announcements")."""

# pylint: disable=unused-argument, duplicate-code

import asyncio
from pathlib import Path

from aioesphomeapi import MediaPlayerCommand, MediaPlayerState

from .audio import FIRST_MUSIC_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .fake_ha import FakeHomeAssistant, FixtureServer
from .instances import home_assistant_of, running_lva
from .lva import LvaProcess
from .music import DUCKED_SHARE, RESTORED_SHARE, music_amplitude, start_music, stop_music
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"


async def test_announcement_ducks_playing_music_and_reports_announcing(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """A media player announcement over music ducks it, the media player reports announcing and playing afterwards."""
    normal = await start_music(ha, speaker, media_server)
    try:
        ha.media_player_command(url=f"{media_server.base_url}/tts_marker_long.wav", announcement=True)
        await ha.wait_for_media_state(MediaPlayerState.ANNOUNCING)
        assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5), "the announcement was not played"
        await asyncio.sleep(0.8)
        ducked = music_amplitude(speaker)

        await ha.wait_for_media_state(MediaPlayerState.PLAYING, timeout=20)
        await asyncio.sleep(1.5)
        restored = music_amplitude(speaker)
    finally:
        await stop_music(ha)

    assert ducked < normal * DUCKED_SHARE, f"music not ducked: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored: {normal:.0f} -> {restored:.0f}"


async def test_announcement_keeps_paused_music_paused(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Music that is paused stays paused during and after a media player announcement."""
    await start_music(ha, speaker, media_server)
    try:
        ha.media_player_command(command=MediaPlayerCommand.PAUSE)
        await ha.wait_for_media_state(MediaPlayerState.PAUSED)

        ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav", announcement=True)
        await ha.wait_for_media_state(MediaPlayerState.ANNOUNCING)
        await ha.wait_for_media_state(MediaPlayerState.PAUSED, timeout=15)
        await asyncio.sleep(0.5)
        assert not await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=1), "the paused music plays"
    finally:
        await stop_music(ha)


async def test_announcement_without_music_returns_to_idle(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Without music the media player reports announcing during the announcement and idle afterwards."""
    mark = speaker.mark()
    ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav", announcement=True)

    await ha.wait_for_media_state(MediaPlayerState.ANNOUNCING)
    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the announcement was not played"
    await ha.wait_for_media_state(MediaPlayerState.IDLE, timeout=15)


async def test_end_of_track_reports_idle(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """When a track ends, the media player reports idle."""
    ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav")

    await ha.wait_for_media_state(MediaPlayerState.PLAYING)
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=8)
    await ha.wait_for_media_state(MediaPlayerState.IDLE, timeout=20)


async def test_media_player_mute_silences_and_unmute_restores(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """The media player mute sets the volume to 0, and unmute brings the previous volume back."""
    key = ha.entity_by_name("Media Player").key
    normal = await start_music(ha, speaker, media_server)
    try:
        ha.media_player_command(command=MediaPlayerCommand.MUTE)
        await wait_until(lambda: ha.states[key].muted and ha.states[key].volume == 0, description="media player muted")
        await asyncio.sleep(1.0)
        muted = music_amplitude(speaker)

        ha.media_player_command(command=MediaPlayerCommand.UNMUTE)
        await wait_until(lambda: not ha.states[key].muted and abs(ha.states[key].volume - 1.0) < 0.01, description="media player unmuted")
        await asyncio.sleep(1.0)
        restored = music_amplitude(speaker)
    finally:
        await stop_music(ha)

    assert muted < normal * 0.05, f"music audible while muted: {muted:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored: {normal:.0f} -> {restored:.0f}"


async def test_paused_music_stays_paused_after_a_conversation(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Music the user paused is not resumed at the end of a conversation."""
    await start_music(ha, speaker, media_server)
    try:
        ha.media_player_command(command=MediaPlayerCommand.PAUSE)
        await ha.wait_for_media_state(MediaPlayerState.PAUSED)
        log = lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        ha.run_pipeline("never mind", None, None)
        await lva.wait_for_log_line("TTS response finished", log)
        await asyncio.sleep(2.0)

        assert not await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=1), "the music was resumed"
        await ha.wait_for_media_state(MediaPlayerState.PAUSED)
    finally:
        await stop_music(ha)


async def test_pause_duck_mode_pauses_music_during_a_conversation(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """With --mpv-player-duck-mode pause the music is paused instead of lowered, still reports playing, and resumes afterwards."""
    with running_lva(tmp_path, "duck-mode-pause", ["--mpv-player-duck-mode", "pause"]) as lva:
        async with home_assistant_of(lva) as ha:
            normal = await start_music(ha, speaker, media_server)
            log = lva.log_mark()
            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
            await ha.wait_for_start(1, timeout=10)
            await asyncio.sleep(1.5)
            during = music_amplitude(speaker)
            await ha.wait_for_media_state(MediaPlayerState.PLAYING)

            ha.run_pipeline("never mind", None, None)
            await lva.wait_for_log_line("TTS response finished", log)
            await asyncio.sleep(2.0)
            restored = music_amplitude(speaker)
            await stop_music(ha)

    assert during < normal * 0.05, f"music not paused: {normal:.0f} -> {during:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not resumed: {normal:.0f} -> {restored:.0f}"
