"""Voice announcements (Assist satellite announce) in combination: over music, cut off by the stop word, and with a conversation afterwards."""

import asyncio
from pathlib import Path

from .audio import TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .fake_ha import FakeHomeAssistant, FixtureServer
from .lva import LvaProcess
from .music import DUCKED_SHARE, RESTORED_SHARE, music_amplitude, start_music, stop_music

FIXTURES_DIR = Path(__file__).parent / "fixtures"


async def test_announcement_ducks_music_and_restores_it(ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Music is lowered while a voice announcement plays and returns to full volume when it has ended."""
    normal = await start_music(ha, speaker, media_server)
    try:
        mark = speaker.mark()
        announcement = asyncio.create_task(ha.announce(f"{media_server.base_url}/tts_marker.wav", "Dinner is ready"))
        assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the announcement was not played"
        await asyncio.sleep(0.5)
        ducked = music_amplitude(speaker)

        assert await announcement is not None, "LVA did not confirm the announcement"
        await asyncio.sleep(1.5)
        restored = music_amplitude(speaker)
    finally:
        await stop_music(ha)

    assert ducked < normal * DUCKED_SHARE, f"music not ducked by the announcement: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored after the announcement: {normal:.0f} -> {restored:.0f}"


async def test_stop_word_ends_announcement(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """The stop word cuts off a voice announcement, and LVA still confirms to Home Assistant that it finished."""
    log = lva.log_mark()
    announcement = asyncio.create_task(ha.announce(f"{media_server.base_url}/tts_marker_long.wav", "A long announcement"))
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5), "the announcement was not played"

    await play_into_mic(FIXTURES_DIR / "stop.wav")

    await lva.wait_for_log_line("Stop word detected", log, timeout=8)
    assert await asyncio.wait_for(announcement, timeout=5) is not None, "LVA did not confirm the announcement it cut off"
    await asyncio.sleep(0.5)
    assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1.5), "the announcement kept playing after the stop word"


async def test_announcement_with_conversation_listens_for_the_answer(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """After an announcement that starts a conversation, LVA listens without a wake word, and the music stays ducked until the conversation ends."""
    log = lva.log_mark()
    normal = await start_music(ha, speaker, media_server)
    try:
        finished = await ha.client.send_voice_assistant_announcement_await_response(f"{media_server.base_url}/tts_marker.wav", 20.0, "Should I turn off the light?", start_conversation=True)
        assert finished is not None, "LVA did not confirm the announcement"

        start = await ha.wait_for_start(1, timeout=10)
        assert not start.wake_word_phrase, "a conversation after an announcement has no wake word, so the first pipeline is used"
        await asyncio.sleep(1.0)
        ducked = music_amplitude(speaker)

        ha.run_pipeline("no", None, None)
        await lva.wait_for_log_line("Playing pipeline ended sound", log)
        await asyncio.sleep(2.0)
        restored = music_amplitude(speaker)
    finally:
        await stop_music(ha)

    assert ducked < normal * DUCKED_SHARE, f"music not ducked while listening for the answer: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored after the conversation: {normal:.0f} -> {restored:.0f}"
