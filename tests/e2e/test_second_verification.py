"""The Second-verification pipeline: wake word audio for Home Assistant, its verdict, the fallback to the standard pipeline and the sensor (docs/behavior.md, "Voice pipelines" and "Wake word verification by Home Assistant")."""

# pylint: disable=redefined-outer-name, unused-argument

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Iterator, Optional

import pytest

from .audio import PROBE_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, play_into_mic
from .conftest import SETTLE_SECONDS
from .fake_ha import FixtureServer
from .instances import running_lva, wait_for_preference
from .lva import LvaProcess
from .verifying_ha import VerifyingHomeAssistant
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"
#: The wake sound is a marker tone, so the speaker recording tells whether it was played
WAKE_SOUND_TONE_HZ = PROBE_TONE_HZ
#: 1.5 s of 16 bit mono audio at 16 kHz, the most LVA sends before a wake word
FULL_WAKE_WORD_AUDIO_BYTES = 48000
FALLBACK_LABEL = "ERROR (fallback to standard enabled)"


@pytest.fixture(scope="module")
def verification_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Directory of the preferences file of ``verification_lva``."""
    return tmp_path_factory.mktemp("lva-second-verification")


@pytest.fixture(scope="module")
def verification_lva(virtual_audio: object, verification_dir: Path) -> Iterator[LvaProcess]:
    """An LVA started with --voice-pipeline second_verification and a marker tone as wake sound."""
    args = ["--voice-pipeline", "second_verification", "--wakeup-sound", str(FIXTURES_DIR / "probe_tone.wav")]
    with running_lva(verification_dir, "second-verification", args) as process:
        yield process


@asynccontextmanager
async def verifying_home_assistant(process: LvaProcess, wake_word_audio: bool = True) -> AsyncIterator[VerifyingHomeAssistant]:
    """
    Connect a fake Home Assistant that verifies wake words for the duration of the block.
    :param process: The LVA to connect to.
    :param wake_word_audio: Whether it asks for wake word audio from the start.
    """
    ha = VerifyingHomeAssistant()
    await ha.connect(process.api_port, wake_word_audio=wake_word_audio)
    try:
        await asyncio.sleep(SETTLE_SECONDS)
        yield ha
    finally:
        await ha.disconnect()


def active_pipeline(ha: VerifyingHomeAssistant) -> Optional[str]:
    """State of the sensor "Active voice pipeline" as Home Assistant last received it."""
    key = ha.entity_by_name("Active voice pipeline").key
    state = ha.states.get(key)
    return None if state is None else state.state


async def wait_for_active_pipeline(ha: VerifyingHomeAssistant, label: str) -> None:
    await wait_until(lambda: active_pipeline(ha) == label, 10.0, f"sensor Active voice pipeline = {label!r}")


async def test_wake_word_audio_is_sent_without_wake_sound(verification_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """While Home Assistant asks for it, a wake word starts the run at once with the 1.5 s of audio before it and without wake sound."""
    async with verifying_home_assistant(verification_lva) as ha:
        await wait_for_active_pipeline(ha, "Second-verification")
        mark = speaker.mark()

        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        start = await ha.wait_for_start(1, timeout=10)

        audio = ha.wake_word_audios[0]
        assert audio is not None, "the start request had no wake word audio"
        assert audio.wake_word_id
        assert "Okay Nabu" in (start.wake_word_phrase or "")
        assert FULL_WAKE_WORD_AUDIO_BYTES * 0.8 <= audio.audio_bytes <= FULL_WAKE_WORD_AUDIO_BYTES
        assert FULL_WAKE_WORD_AUDIO_BYTES * 0.8 <= audio.audio_bytes2 <= FULL_WAKE_WORD_AUDIO_BYTES
        await wait_until(lambda: len(ha.audio) >= audio.audio_bytes, 5.0, "the audio before the wake word arrived")
        assert not await speaker.wait_for_tone(mark, WAKE_SOUND_TONE_HZ, timeout=2.0), "the wake sound was played"

        ha.accept_wake_word()
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(1.0)


async def test_accepted_wake_word_runs_the_conversation(verification_lva: LvaProcess, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """After Home Assistant accepts the wake word, the run continues and the spoken reply is played."""
    async with verifying_home_assistant(verification_lva) as ha:
        await wait_for_active_pipeline(ha, "Second-verification")
        log = verification_lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        mark = speaker.mark()

        ha.accept_wake_word()
        await verification_lva.wait_for_log_line("Wake word verification ended: accepted", log)
        ha.run_pipeline("turn on the light", "The light is on", f"{media_server.base_url}/tts_marker.wav")

        assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=10), "the reply audio was not played"
        await verification_lva.wait_for_log_line("TTS response finished", log)


async def test_rejected_wake_word_ends_quietly(verification_lva: LvaProcess) -> None:
    """A rejected wake word ends the run without any sound, and the next wake word starts a new run."""
    async with verifying_home_assistant(verification_lva) as ha:
        await wait_for_active_pipeline(ha, "Second-verification")
        log = verification_lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)

        ha.reject_wake_word()

        await verification_lva.wait_for_log_line("Wake word verification ended: rejected", log)
        await asyncio.sleep(1.0)
        rest = verification_lva.log_since(log)
        assert "Playing pipeline ended sound" not in rest
        assert "Playing TTS response" not in rest

        await asyncio.sleep(SETTLE_SECONDS)
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(2, timeout=10)
        assert ha.wake_word_audios[1] is not None
        ha.accept_wake_word()
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(1.0)


async def test_missing_verdict_aborts_the_run(verification_lva: LvaProcess) -> None:
    """Without an answer within 2 s LVA aborts the run in Home Assistant and logs the timeout, and the next wake word works again."""
    async with verifying_home_assistant(verification_lva) as ha:
        await wait_for_active_pipeline(ha, "Second-verification")
        log = verification_lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)

        await verification_lva.wait_for_log_line("wake-word-verification-timeout", log, timeout=6)
        await wait_until(lambda: ha.stops >= 1, 5.0, "the run was aborted in Home Assistant")
        assert "Playing pipeline ended sound" not in verification_lva.log_since(log)

        await asyncio.sleep(SETTLE_SECONDS)
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(2, timeout=10)
        ha.accept_wake_word()
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(1.0)


async def test_fallback_to_standard_while_home_assistant_does_not_ask(verification_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """Second-verification chosen, Home Assistant does not ask for wake word audio: the sensor shows the error, and the standard pipeline runs with wake sound."""
    async with verifying_home_assistant(verification_lva, wake_word_audio=False) as ha:
        await wait_for_active_pipeline(ha, FALLBACK_LABEL)
        assert "does not ask for wake word audio" in verification_lva.full_log()
        log = verification_lva.log_mark()
        mark = speaker.mark()

        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)

        assert await speaker.wait_for_tone(mark, WAKE_SOUND_TONE_HZ, timeout=5), "the wake sound was not played"
        ha.run_pipeline("never mind", None, None)
        await verification_lva.wait_for_log_line("TTS response finished", log)


async def test_support_appearing_at_runtime_starts_second_verification(verification_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """When Home Assistant subscribes again with wake word audio, without reconnecting, the next wake word is verified."""
    async with verifying_home_assistant(verification_lva, wake_word_audio=False) as ha:
        await wait_for_active_pipeline(ha, FALLBACK_LABEL)

        ha.subscribe_again(wake_word_audio=True)
        await wait_for_active_pipeline(ha, "Second-verification")
        await asyncio.sleep(2.0)
        mark = speaker.mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)

        assert ha.wake_word_audios and ha.wake_word_audios[0] is not None, "the start request had no wake word audio"
        assert not await speaker.wait_for_tone(mark, WAKE_SOUND_TONE_HZ, timeout=2.0), "the wake sound was played"
        ha.accept_wake_word()
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(1.0)


async def test_choosing_standard_in_the_select(verification_lva: LvaProcess, verification_dir: Path, speaker: SpeakerRecorder) -> None:
    """Choosing Standard in the select "Voice pipeline" is stored and runs the standard pipeline, although Home Assistant asks for wake word audio."""
    async with verifying_home_assistant(verification_lva) as ha:
        await wait_for_active_pipeline(ha, "Second-verification")
        select = ha.entity_by_name("Voice pipeline").key
        ha.client.select_command(select, "Standard")
        try:
            await wait_for_active_pipeline(ha, "Standard")
            await wait_for_preference(verification_dir, "voice_pipeline", "standard")
            mark = speaker.mark()

            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
            await ha.wait_for_start(1, timeout=10)

            assert ha.wake_word_audios == [None], "the standard pipeline sent wake word audio"
            assert await speaker.wait_for_tone(mark, WAKE_SOUND_TONE_HZ, timeout=5), "the wake sound was not played"
            ha.run_pipeline("never mind", None, None)
            await asyncio.sleep(1.0)
        finally:
            ha.client.select_command(select, "Second-verification")
            await wait_for_preference(verification_dir, "voice_pipeline", "second_verification")
