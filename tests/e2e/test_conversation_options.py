"""Sounds and options around a conversation: thinking sound, listening during the wake sound, follow-up sound and the pipeline ended sound (docs/behavior.md, "Talking to the assistant")."""

# pylint: disable=redefined-outer-name, unused-argument, duplicate-code

import asyncio
from pathlib import Path
from typing import Iterator, Tuple

import pytest
from aioesphomeapi import VoiceAssistantEventType

from .audio import SECOND_MUSIC_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .fake_ha import FixtureServer
from .instances import home_assistant_of, running_lva
from .lva import LvaProcess

FIXTURES_DIR = Path(__file__).parent / "fixtures"
#: Marker tones as sounds, so the speaker recording tells which sound was played
THINKING_TONE_HZ = SECOND_MUSIC_TONE_HZ
FOLLOW_UP_TONE_HZ = TTS_TONE_HZ


@pytest.fixture(scope="module")
def sounds_lva(virtual_audio: object, tmp_path_factory: pytest.TempPathFactory) -> Iterator[LvaProcess]:
    """An LVA with marker tones as thinking and follow-up sound, and the follow-up sound switched on."""
    args = [
        "--processing-sound",
        str(FIXTURES_DIR / "music_second.wav"),
        "--enable-continue-conversation-sound",
        "1",
        "--continue-conversation-sound",
        str(FIXTURES_DIR / "tts_marker.wav"),
        "--pipeline-ended-sound",
        str(FIXTURES_DIR / "probe_tone.wav"),
    ]
    with running_lva(tmp_path_factory.mktemp("lva-sounds"), "sounds", args) as process:
        yield process


@pytest.mark.xfail(strict=True, reason="Bug: satellite.py sets stop_word.is_active for the thinking sound, but does not add the stop word to active_wake_words, so it is not listened for")
async def test_thinking_sound_plays_and_the_stop_word_ends_it(sounds_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """With the Thinking Sound switch on a sound plays while Home Assistant thinks, and the stop word cuts it off."""
    async with home_assistant_of(sounds_lva) as ha:
        switch = ha.entity_by_name("Thinking Sound").key
        ha.client.switch_command(switch, True)
        try:
            log = sounds_lva.log_mark()
            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
            await ha.wait_for_start(1, timeout=10)
            mark = speaker.mark()
            ha.stop_streaming()
            ha.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START, None)

            assert await speaker.wait_for_tone(mark, THINKING_TONE_HZ, timeout=5), "the thinking sound was not played"
            await play_into_mic(FIXTURES_DIR / "stop.wav")
            await sounds_lva.wait_for_log_line("Stop word detected", log, timeout=8)
            await asyncio.sleep(0.5)
            assert not await speaker.wait_for_tone(speaker.mark(), THINKING_TONE_HZ, timeout=1.5), "the thinking sound kept playing"
        finally:
            ha.client.switch_command(switch, False)
            await asyncio.sleep(0.5)


async def test_follow_up_sound_plays_before_listening(sounds_lva: LvaProcess, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """With --enable-continue-conversation-sound 1 a sound plays when LVA listens for the answer to a follow-up question."""
    async with home_assistant_of(sounds_lva) as ha:
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        mark = speaker.mark()
        ha.run_pipeline("start a timer", "For how long?", f"{media_server.base_url}/hey_jarvis.wav", continue_conversation=True)

        await ha.wait_for_start(2, timeout=15)

        assert await speaker.wait_for_tone(mark, FOLLOW_UP_TONE_HZ, timeout=3), "the follow-up sound was not played"
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(2.0)


@pytest.mark.parametrize(
    "run_events",
    [
        pytest.param(((VoiceAssistantEventType.VOICE_ASSISTANT_ERROR, {"code": "duplicate_wake_up_detected", "message": "taken"}),), id="duplicate-wake-up"),
        pytest.param(((VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": "yes"}),), id="stt-only-run"),
    ],
)
async def test_no_pipeline_ended_sound_when_someone_else_handles_the_run(sounds_lva: LvaProcess, run_events: Tuple) -> None:
    """The pipeline ended sound is not played when another satellite got the run, or the run ends right after speech recognition."""
    async with home_assistant_of(sounds_lva) as ha:
        log = sounds_lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        for event_type, data in run_events:
            ha.client.send_voice_assistant_event(event_type, data)
        ha.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, None)

        await sounds_lva.wait_for_log_line("TTS response finished", log)
        await asyncio.sleep(1.0)
        assert "Playing pipeline ended sound" not in sounds_lva.log_since(log)


async def test_listen_during_wake_sound_starts_the_request_at_once(tmp_path: Path, virtual_audio: object) -> None:
    """With --listen-during-wake-sound the voice request starts while the wake sound still plays."""
    args = ["--listen-during-wake-sound", "--wakeup-sound", str(FIXTURES_DIR / "music_second.wav")]
    with running_lva(tmp_path, "listen-during-wake-sound", args) as lva:
        async with home_assistant_of(lva) as ha:
            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")

            # The wake sound is 30 s long, so a request after it would miss this time
            await ha.wait_for_start(1, timeout=5)
            ha.run_pipeline("never mind", None, None)
