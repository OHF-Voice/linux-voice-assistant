"""A button start through the peripheral API plays its own sound, not the wake sound.

See "Starting by button" in docs/behavior.md. Both sounds are replaced by marker tones, so the virtual speaker can tell them apart.
"""

import asyncio
from pathlib import Path

from ..audio import PROBE_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, has_tone, play_into_mic
from ..conftest import FIXTURES_DIR, SETTLE_SECONDS
from ..fake_ha import FixtureServer
from ..instances import home_assistant_of, running_lva
from ..peripheral import PeripheralClient
from ..verifying_ha import VerifyingHomeAssistant

WAKE_SOUND_TONE_HZ = TTS_TONE_HZ
BUTTON_SOUND_TONE_HZ = PROBE_TONE_HZ


async def test_button_start_plays_another_sound_than_the_wake_word(tmp_path: Path, speaker: SpeakerRecorder) -> None:
    """A wake word plays the wake sound, a button start plays the start-listening sound."""
    args = ["--wakeup-sound", str(FIXTURES_DIR / "tts_marker.wav"), "--start-listening-sound", str(FIXTURES_DIR / "probe_tone.wav"), "--sendspin-control-dir", str(tmp_path / "no-sendspin")]
    with running_lva(tmp_path, "button-start-sound", args) as lva:
        async with home_assistant_of(lva) as ha:
            peripheral = PeripheralClient()
            await peripheral.connect(lva.peripheral_port)
            events = peripheral.mark()
            speaker_mark = speaker.mark()

            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")

            await ha.wait_for_start(1, timeout=10)
            assert await speaker.wait_for_tone(speaker_mark, WAKE_SOUND_TONE_HZ, timeout=5), "the wake sound was not played"
            assert not has_tone(speaker.samples_since(speaker_mark), BUTTON_SOUND_TONE_HZ), "a wake word played the start-listening sound"
            ha.run_pipeline("never mind", None, None)
            await peripheral.wait_for("idle", events)

            events = peripheral.mark()
            speaker_mark = speaker.mark()

            await peripheral.command("start_listening")

            await ha.wait_for_start(2, timeout=10)
            assert await speaker.wait_for_tone(speaker_mark, BUTTON_SOUND_TONE_HZ, timeout=5), "the start-listening sound was not played"
            assert not has_tone(speaker.samples_since(speaker_mark), WAKE_SOUND_TONE_HZ), "a button start played the wake sound"
            ha.run_pipeline("never mind", None, None)
            await peripheral.wait_for("idle", events)
            await peripheral.disconnect()


async def test_conversation_started_by_home_assistant_does_not_play_the_button_sound(tmp_path: Path, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """A conversation Home Assistant starts with an announcement never plays the start-listening sound.

    Before it listens, only the continued conversation sound plays, if enabled. Its default is the file of the wake sound, so the test uses
    the wake sound's marker tone for it.
    """
    args = [
        "--wakeup-sound",
        str(FIXTURES_DIR / "tts_marker.wav"),
        "--start-listening-sound",
        str(FIXTURES_DIR / "probe_tone.wav"),
        "--sendspin-control-dir",
        str(tmp_path / "no-sendspin"),
        "--enable-continue-conversation-sound",
        "1",
        "--continue-conversation-sound",
        str(FIXTURES_DIR / "tts_marker.wav"),
    ]
    with running_lva(tmp_path, "home-assistant-start-sound", args) as lva:
        async with home_assistant_of(lva) as ha:
            speaker_mark = speaker.mark()

            await ha.client.send_voice_assistant_announcement_await_response(f"{media_server.base_url}/hey_jarvis.wav", 20.0, "Anything else?", start_conversation=True)

            start = await ha.wait_for_start(1, timeout=15)
            assert not start.wake_word_phrase
            assert await speaker.wait_for_tone(speaker_mark, WAKE_SOUND_TONE_HZ, timeout=5), "no sound was played before listening"
            assert not has_tone(speaker.samples_since(speaker_mark), BUTTON_SOUND_TONE_HZ), "the start-listening sound was played"
            ha.run_pipeline("never mind", None, None)


async def test_button_start_plays_its_sound_while_home_assistant_verifies_wake_words(tmp_path: Path, speaker: SpeakerRecorder) -> None:
    """In the Second-verification pipeline a button start plays the start-listening sound and sends no wake word audio."""
    args = ["--voice-pipeline", "second_verification", "--start-listening-sound", str(FIXTURES_DIR / "probe_tone.wav"), "--sendspin-control-dir", str(tmp_path / "no-sendspin")]
    with running_lva(tmp_path, "verification-button-sound", args) as lva:
        ha = VerifyingHomeAssistant()
        await ha.connect(lva.api_port)
        peripheral = PeripheralClient()
        await peripheral.connect(lva.peripheral_port)
        try:
            await asyncio.sleep(SETTLE_SECONDS)
            speaker_mark = speaker.mark()

            await peripheral.command("start_listening")

            start = await ha.wait_for_start(1, timeout=10)
            assert not start.wake_word_phrase
            assert ha.wake_word_audios[-1] is None
            assert await speaker.wait_for_tone(speaker_mark, BUTTON_SOUND_TONE_HZ, timeout=5), "the start-listening sound was not played"
            ha.run_pipeline("never mind", None, None)
        finally:
            await peripheral.disconnect()
            await ha.disconnect()
