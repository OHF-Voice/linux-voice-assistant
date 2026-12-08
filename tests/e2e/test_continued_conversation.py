"""Continued conversation in combination: several follow-ups, and the stop word or the Mute switch during a follow-up question."""

import asyncio
from pathlib import Path

from .audio import TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .fake_ha import FakeHomeAssistant, FixtureServer
from .lva import LvaProcess
from .music import DUCKED_SHARE, RESTORED_SHARE, music_amplitude, start_music, stop_music
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"


async def test_several_follow_ups_keep_music_ducked_until_the_last_turn(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Two follow-up questions in a row keep LVA listening and the music ducked. A reply without a follow-up ends the conversation and restores the music."""
    log = lva.log_mark()
    reply_url = f"{media_server.base_url}/tts_marker.wav"
    normal = await start_music(ha, speaker, media_server)
    try:
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        ha.run_pipeline("start a timer", "For how long?", reply_url, continue_conversation=True)

        await ha.wait_for_start(2, timeout=15)
        await asyncio.sleep(0.5)
        ducked_second_turn = music_amplitude(speaker)
        ha.run_pipeline("five minutes", "Which name?", reply_url, continue_conversation=True)

        await ha.wait_for_start(3, timeout=15)
        await asyncio.sleep(0.5)
        ducked_third_turn = music_amplitude(speaker)
        ha.run_pipeline("pasta", "Timer pasta started", reply_url)

        await wait_until(lambda: lva.log_since(log).count("TTS response finished") >= 3, timeout=15, description="the third reply to finish")
        await asyncio.sleep(1.5)
        restored = music_amplitude(speaker)
        assert len(ha.starts) == 3, "LVA listened again after a reply without a follow-up question"
    finally:
        await stop_music(ha)

    assert ducked_second_turn < normal * DUCKED_SHARE, f"music not ducked in the second turn: {normal:.0f} -> {ducked_second_turn:.0f}"
    assert ducked_third_turn < normal * DUCKED_SHARE, f"music not ducked in the third turn: {normal:.0f} -> {ducked_third_turn:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored after the conversation: {normal:.0f} -> {restored:.0f}"


async def test_stop_word_during_follow_up_question_still_listens(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """The stop word cuts off a reply that asks a follow-up question, and LVA still listens for the answer."""
    log = lva.log_mark()
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    first = await ha.wait_for_start(1, timeout=10)
    ha.run_pipeline("start a timer", "For how long?", f"{media_server.base_url}/tts_marker_long.wav", continue_conversation=True)
    await lva.wait_for_log_line("Playing TTS response", log)
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5)

    await play_into_mic(FIXTURES_DIR / "stop.wav")

    await lva.wait_for_log_line("Stop word detected", log, timeout=8)
    follow_up = await ha.wait_for_start(2, timeout=10)
    assert follow_up.wake_word_phrase == first.wake_word_phrase
    assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1.5), "the reply kept playing after the stop word"
    ha.run_pipeline("never mind", None, None)
    await lva.wait_for_log_line("Playing pipeline ended sound", log)


async def test_mute_during_follow_up_question_skips_listening(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Switching Mute on while a reply asks a follow-up question stops the reply, skips the follow-up and restores the music."""
    log = lva.log_mark()
    mute = ha.entity_by_name("Mute")
    normal = await start_music(ha, speaker, media_server)
    try:
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        ha.run_pipeline("start a timer", "For how long?", f"{media_server.base_url}/tts_marker_long.wav", continue_conversation=True)
        await lva.wait_for_log_line("Playing TTS response", log)
        assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5)

        ha.client.switch_command(mute.key, True)

        await lva.wait_for_log_line("Skipping continued conversation: muted", log, timeout=5)
        await asyncio.sleep(1.5)
        restored = music_amplitude(speaker)
        assert len(ha.starts) == 1, "LVA listened for the answer although it was muted"
        assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1), "the reply kept playing after mute"
    finally:
        ha.client.switch_command(mute.key, False)
        await wait_until(lambda: mute.key in ha.states and ha.states[mute.key].state is False, description="mute switch off")
        await stop_music(ha)

    assert restored > normal * RESTORED_SHARE, f"music not restored after the skipped follow-up: {normal:.0f} -> {restored:.0f}"
