"""Spoken replies in combination: a reply streamed before the run is complete, and the wake word while a reply plays."""

import asyncio
from pathlib import Path
from typing import AsyncIterator

import pytest
from aioesphomeapi import VoiceAssistantEventType

from .audio import TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .conftest import SETTLE_SECONDS
from .fake_ha import FakeHomeAssistant, FixtureServer
from .lva import LvaProcess

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class StreamingReplyHomeAssistant(FakeHomeAssistant):
    """A fake Home Assistant that announces the reply URL when the run starts, as Home Assistant does for a streamed reply."""

    def __init__(self, tts_url: str) -> None:
        super().__init__()
        self.tts_url = tts_url

    def start_run(self) -> None:
        self.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START, {"url": self.tts_url})
        self.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_START, None)
        self.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START, None)


@pytest.fixture
async def streaming_ha(lva: LvaProcess, media_server: FixtureServer) -> AsyncIterator[StreamingReplyHomeAssistant]:
    home_assistant = StreamingReplyHomeAssistant(f"{media_server.base_url}/tts_marker_long.wav")
    await home_assistant.connect(lva.api_port)
    await asyncio.sleep(SETTLE_SECONDS)
    yield home_assistant
    await home_assistant.disconnect()


async def test_stop_word_ends_streamed_reply(lva: LvaProcess, streaming_ha: StreamingReplyHomeAssistant, speaker: SpeakerRecorder) -> None:
    """A reply streamed before the intent has finished plays once, and the stop word cuts it off."""
    log = lva.log_mark()
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    await streaming_ha.wait_for_start(1, timeout=10)

    streaming_ha.stop_streaming()
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": "tell me a story"})
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START)
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_PROGRESS, {"tts_start_streaming": "1"})

    await lva.wait_for_log_line("Playing TTS response", log)
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5), "the streamed reply was not played"

    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END)
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_TTS_START, {"text": "Once upon a time"})
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": streaming_ha.tts_url})
    _send(streaming_ha, VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

    await play_into_mic(FIXTURES_DIR / "stop.wav")

    await lva.wait_for_log_line("Stop word detected", log, timeout=8)
    await lva.wait_for_log_line("TTS response finished", log, timeout=8)
    await asyncio.sleep(0.5)
    assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1.5), "the streamed reply kept playing after the stop word"
    assert lva.log_since(log).count("Playing TTS response") == 1, "the streamed reply was started a second time when the run ended"


async def test_wake_word_is_ignored_while_reply_plays(lva: LvaProcess, ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """The wake word said during a spoken reply starts nothing and does not interrupt the reply. After the reply it works again."""
    log = lva.log_mark()
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    await ha.wait_for_start(1, timeout=10)
    ha.run_pipeline("read the news", "Here are the news", f"{media_server.base_url}/tts_marker_long.wav")
    await lva.wait_for_log_line("Playing TTS response", log)
    reply_log = lva.log_mark()
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5), "the reply was not played"

    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    await asyncio.sleep(1.0)

    assert len(ha.starts) == 1, "the wake word started a voice request while the reply played"
    assert "Detected wake word" not in lva.log_since(reply_log)
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=2), "the reply stopped after the wake word"

    await play_into_mic(FIXTURES_DIR / "stop.wav")
    await lva.wait_for_log_line("TTS response finished", log, timeout=8)
    await asyncio.sleep(2.5)
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    await ha.wait_for_start(2, timeout=10)
    ha.run_pipeline("never mind", None, None)
    await lva.wait_for_log_line("Playing pipeline ended sound", log)


def _send(home_assistant: FakeHomeAssistant, event_type: VoiceAssistantEventType, data: dict[str, str] | None = None) -> None:
    home_assistant.client.send_voice_assistant_event(event_type, data)
