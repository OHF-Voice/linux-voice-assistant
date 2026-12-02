"""Losing Home Assistant, several clients, and what survives a restart (docs/behavior.md, "Connection to Home Assistant", "Mute" and "Volume")."""

# pylint: disable=unused-argument, duplicate-code

import asyncio
from pathlib import Path

from .audio import FIRST_MUSIC_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .fake_ha import FakeHomeAssistant, FixtureServer
from .instances import home_assistant_of, read_preferences, restart, running_lva, wait_for_preference
from .lva import LvaProcess
from .music import start_music, stop_music
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"


async def test_last_client_disconnect_stops_music(lva: LvaProcess, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """When the last Home Assistant client disconnects, the music stops."""
    async with home_assistant_of(lva) as ha:
        await start_music(ha, speaker, media_server)

    await asyncio.sleep(1.0)
    assert not await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=1.5), "the music kept playing"


async def test_last_client_disconnect_stops_a_spoken_reply(lva: LvaProcess, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """When the last Home Assistant client disconnects, a spoken reply stops."""
    async with home_assistant_of(lva) as ha:
        log = lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        ha.run_pipeline("tell me a story", "Once upon a time", f"{media_server.base_url}/tts_marker_long.wav")
        await lva.wait_for_log_line("Playing TTS response", log)
        assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5)

    await asyncio.sleep(1.0)
    assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1.5), "the reply kept playing"


async def test_second_client_disconnect_keeps_music(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """While another client stays connected, a disconnecting client does not stop the playback."""
    await start_music(ha, speaker, media_server)
    try:
        async with home_assistant_of(lva, settle=False):
            await asyncio.sleep(0.5)

        await asyncio.sleep(1.0)
        assert await speaker.wait_for_tone(speaker.mark(), FIRST_MUSIC_TONE_HZ, timeout=2), "the music stopped"
    finally:
        await stop_music(ha)


async def test_new_installation_creates_the_preferences_file(tmp_path: Path, fresh_lva: LvaProcess) -> None:
    """The preferences file exists right after the first start."""
    assert (tmp_path / "preferences.json").is_file()


async def test_volume_and_mute_survive_a_restart(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder) -> None:
    """Volume and mute are restored after a restart, without a mute sound, and a muted device ignores the wake word."""
    with running_lva(tmp_path, "restart-volume-mute") as lva:
        async with home_assistant_of(lva) as ha:
            ha.client.media_player_command(ha.entity_by_name("Media Player").key, volume=0.4)
            ha.client.switch_command(ha.entity_by_name("Mute").key, True)
            await wait_for_preference(tmp_path, "muted", 1)
            await wait_until(lambda: abs(read_preferences(tmp_path).get("volume", 0) - 0.4) < 0.01, description="stored volume")
            await asyncio.sleep(2.0)

        mark = speaker.mark()
        restart(lva)
        assert not await speaker.wait_for_sound(mark, timeout=2), "a sound was played at startup"
        async with home_assistant_of(lva) as ha:
            mute, player = ha.entity_by_name("Mute").key, ha.entity_by_name("Media Player").key
            await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="restored mute")
            await wait_until(lambda: player in ha.states and abs(ha.states[player].volume - 0.4) < 0.01, description="restored volume")
            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
            await asyncio.sleep(1.0)
            assert not ha.starts


async def test_entity_settings_survive_a_restart(tmp_path: Path, virtual_audio: object) -> None:
    """Thinking Sound and Mic Volume set in Home Assistant are restored after a restart."""
    with running_lva(tmp_path, "restart-settings") as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            ha.client.switch_command(ha.entity_by_name("Thinking Sound").key, True)
            ha.client.number_command(ha.entity_by_name("Mic Volume").key, 60)
            await wait_for_preference(tmp_path, "thinking_sound", 1)
            await wait_until(lambda: read_preferences(tmp_path).get("mic_volume") == 60, description="stored mic volume")

        restart(lva)
        async with home_assistant_of(lva, settle=False) as ha:
            thinking, mic = ha.entity_by_name("Thinking Sound").key, ha.entity_by_name("Mic Volume").key
            await wait_until(lambda: thinking in ha.states and ha.states[thinking].state is True, description="restored thinking sound")
            await wait_until(lambda: mic in ha.states and ha.states[mic].state == 60, description="restored mic volume")
