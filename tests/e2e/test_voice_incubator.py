"""The Voice Incubator mode with a mock app on a real TCP connection (docs/behavior.md, "Voice Incubator mode (experimental)").

The mock app speaks the framing of the protocol with its own code, not with LVA's, so a mistake in LVA's protocol layer is not repeated here.
No real Voice Incubator app is involved, and the virtual devices say nothing about a real sound card.
"""

# pylint: disable=unused-argument, duplicate-code

import asyncio
import json
import struct
import time
import wave
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Iterator, Optional, Tuple

import numpy as np
import pytest

from .audio import PROBE_TONE_HZ, TTS_TONE_HZ, SpeakerRecorder, VirtualAudio, has_sound, has_tone, play_into_mic
from .conftest import LVA_START_TIMEOUT, SETTLE_SECONDS, _free_port, _store_log
from .fake_ha import FakeHomeAssistant, FixtureServer
from .lva import LvaProcess
from .music import RESTORED_SHARE, music_amplitude, start_music, stop_music

FIXTURES_DIR = Path(__file__).parent / "fixtures"

HEADER = struct.Struct(">BH")
HELLO, CALL_START, AUDIO_IN, CALL_END, HANGUP = 0x01, 0x02, 0x03, 0x04, 0x13
PLAYBACK_DRAINED = 0x06
AUDIO_OUT, AUDIO_OUT_END, CONFIG = 0x10, 0x11, 0x15

PREROLL_MAX_BYTES = 16000 * 2 * 3 // 2
CALL_TIMEOUT_SECONDS = 6


class MockApp:
    """What the Voice Incubator app does on the wire: read frames, keep the audio it receives, send frames."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.hello: Dict[str, Any] = {}
        self.audio = bytearray()
        self._frames: "asyncio.Queue[Optional[Tuple[int, bytes]]]" = asyncio.Queue()
        self._task = asyncio.create_task(self._read())

    @classmethod
    async def connect(cls, port: int) -> "MockApp":
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        return cls(reader, writer)

    async def frame(self, wanted: int, timeout: float = 10.0) -> bytes:
        """The payload of the next frame of a type. Frames of other types before it are skipped."""
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"no message 0x{wanted:02x} within {timeout} s")
            item = await asyncio.wait_for(self._frames.get(), remaining)
            if item is None:
                raise ConnectionError("LVA closed the connection")
            if item[0] == wanted:
                return item[1]

    async def json_frame(self, wanted: int, timeout: float = 10.0) -> Dict[str, Any]:
        data: Dict[str, Any] = json.loads(await self.frame(wanted, timeout))
        return data

    async def audio_after(self, mark: int, minimum_bytes: int, timeout: float = 10.0) -> bytes:
        """Wait until at least ``minimum_bytes`` of microphone audio arrived after the mark."""
        deadline = asyncio.get_running_loop().time() + timeout
        while len(self.audio) - mark < minimum_bytes:
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError(f"only {len(self.audio) - mark} of {minimum_bytes} bytes of audio arrived")
            await asyncio.sleep(0.05)
        return bytes(self.audio[mark:])

    def send(self, message_type: int, payload: bytes = b"") -> None:
        self.writer.write(HEADER.pack(message_type, len(payload)) + payload)

    def send_json(self, message_type: int, data: Dict[str, Any]) -> None:
        self.send(message_type, json.dumps(data).encode())

    def send_audio(self, pcm: bytes) -> None:
        for start in range(0, len(pcm), 4096):
            self.send(AUDIO_OUT, pcm[start : start + 4096])

    async def closed_by_lva(self, timeout: float = 5.0) -> bool:
        return await asyncio.wait_for(self.reader.read(), timeout) == b""

    async def close(self) -> None:
        self._task.cancel()
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except ConnectionError:
            pass

    async def _read(self) -> None:
        try:
            while True:
                message_type, length = HEADER.unpack(await self.reader.readexactly(HEADER.size))
                payload = await self.reader.readexactly(length) if length else b""
                if message_type == AUDIO_IN:
                    self.audio.extend(payload)
                else:
                    self._frames.put_nowait((message_type, payload))
        except (asyncio.IncompleteReadError, ConnectionError):
            self._frames.put_nowait(None)


def wav_pcm(name: str) -> bytes:
    """The 16 kHz mono samples of a fixture file, without the header."""
    with wave.open(str(FIXTURES_DIR / name)) as wav_file:
        samples: bytes = wav_file.readframes(wav_file.getnframes())
    return samples


def tone_pcm(frequency: int, seconds: float, sample_rate: int) -> bytes:
    t = np.arange(int(sample_rate * seconds)) / sample_rate
    return (np.sin(2 * np.pi * frequency * t) * 0.5 * 32767).astype("<i2").tobytes()


@pytest.fixture(scope="module")
def incubator_port() -> int:
    return _free_port()


@pytest.fixture(scope="module")
def incubator_peripheral_port() -> int:
    return _free_port()


@pytest.fixture(scope="module")
def incubator_lva(virtual_audio: VirtualAudio, tmp_path_factory: pytest.TempPathFactory, incubator_port: int, incubator_peripheral_port: int) -> Iterator[LvaProcess]:
    """An LVA in Voice Incubator mode, with a call timeout of 6 s so a test can wait for it. Its --peripheral-port is not the one of the peripheral API here."""
    process = LvaProcess(
        _free_port(),
        _free_port(),
        tmp_path_factory.mktemp("lva-incubator"),
        extra_args=[
            "--enable-incubator",
            "1",
            "--incubator-port",
            str(incubator_port),
            "--incubator-peripheral-port",
            str(incubator_peripheral_port),
            "--incubator-call-timeout",
            str(CALL_TIMEOUT_SECONDS),
        ],
    )
    process.start()
    try:
        if not process.wait_for_log("Voice Incubator satellite started", LVA_START_TIMEOUT):
            raise RuntimeError(f"LVA did not start:\n{process.full_log()}")
        yield process
    finally:
        process.stop()
        _store_log(process, "lva-incubator.log")


@pytest.fixture
async def app(incubator_lva: LvaProcess, incubator_port: int) -> AsyncIterator[MockApp]:
    """The app, connected. The wake word of the previous test is out of its refractory period when the test speaks."""
    mock_app = await MockApp.connect(incubator_port)
    mock_app.hello = await mock_app.json_frame(HELLO)
    await asyncio.sleep(SETTLE_SECONDS)
    yield mock_app
    await mock_app.close()


@pytest.fixture
async def incubator_ha(incubator_lva: LvaProcess) -> AsyncIterator[FakeHomeAssistant]:
    """Home Assistant, connected to the ESPHome API of the LVA in Voice Incubator mode."""
    home_assistant = FakeHomeAssistant()
    await home_assistant.connect(incubator_lva.api_port)
    yield home_assistant
    await home_assistant.disconnect()


async def start_call(app: MockApp) -> Dict[str, Any]:
    """Say the wake word and return the CALL_START message."""
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    return await app.json_frame(CALL_START, timeout=10)


async def test_hello_comes_first_and_offers_only_what_lva_can_do(app: MockApp) -> None:
    """When the app connects, LVA sends HELLO with protocol 3, the MAC address, the output rates and no features it does not have."""
    hello = app.hello
    assert hello["protocol"] == 3
    assert hello["mac"] == "020000000001"
    assert hello["preroll_ms"] == 1500
    assert 16000 in hello["output_sample_rates"] and 48000 in hello["output_sample_rates"]
    assert not any(hello.get(feature) for feature in ("aec", "monitor", "intercom", "stop_word", "wake_format"))


async def test_a_second_app_is_refused_and_the_first_keeps_working(app: MockApp, incubator_port: int) -> None:
    """A second app is refused while one is connected, and the first one can still start a call."""
    second = await MockApp.connect(incubator_port)
    try:
        assert await second.closed_by_lva(), "the second app was not refused"
    finally:
        await second.close()

    start = await start_call(app)
    assert start["wake_word"] == "okay_nabu"
    app.send_json(HANGUP, {"reason": "done"})


async def test_wake_word_opens_a_call_with_the_audio_from_before_it(app: MockApp, incubator_lva: LvaProcess) -> None:
    """A wake word sends CALL_START with the detection and a pre-roll that holds the wake word, then live audio follows."""
    await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
    start = await app.json_frame(CALL_START, timeout=10)

    assert start["wake_word"] == "okay_nabu"
    assert 0 < start["preroll_bytes"] <= PREROLL_MAX_BYTES
    assert 0 <= start["probability"] <= 255 and start["cutoff"] > 0
    preroll = await app.audio_after(0, start["preroll_bytes"])
    assert has_sound(np.frombuffer(preroll[: start["preroll_bytes"]], dtype=np.int16)), "the pre-roll has no speech in it"

    mark = len(app.audio)
    await play_into_mic(FIXTURES_DIR / "probe_tone.wav")
    live = await app.audio_after(mark, 16000)
    assert has_tone(np.frombuffer(live, dtype=np.int16), PROBE_TONE_HZ), "the live audio after the pre-roll did not arrive"
    app.send_json(HANGUP, {"reason": "done"})


async def test_reply_is_played_and_drained_only_after_it_was_heard(app: MockApp, speaker: SpeakerRecorder) -> None:
    """The reply of the app plays on the speaker, and PLAYBACK_DRAINED comes when the audio has been played, not when it was received."""
    await start_call(app)
    mark = speaker.mark()
    sent_at = time.monotonic()
    app.send_audio(wav_pcm("tts_marker.wav"))
    app.send(AUDIO_OUT_END)

    await app.frame(PLAYBACK_DRAINED, timeout=10)
    elapsed = time.monotonic() - sent_at
    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=1), "the reply was not heard"
    assert elapsed >= 1.7, f"PLAYBACK_DRAINED came after {elapsed:.2f} s, the reply is 2 s long"
    app.send_json(HANGUP, {"reason": "done"})


async def test_reply_at_48_khz_plays_at_the_right_pitch(app: MockApp, speaker: SpeakerRecorder) -> None:
    """When the app asks for 48 kHz with CONFIG, audio of the app plays at 48 kHz: a 1.5 kHz tone is heard at 1.5 kHz."""
    app.send_json(CONFIG, {"output_sample_rate": 48000})
    await start_call(app)
    mark = speaker.mark()
    app.send_audio(tone_pcm(TTS_TONE_HZ, 1.0, 48000))
    app.send(AUDIO_OUT_END)

    await app.frame(PLAYBACK_DRAINED, timeout=10)
    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=1), "the 48 kHz reply was not heard at the right pitch"
    app.send_json(HANGUP, {"reason": "done"})


async def test_hangup_with_listen_opens_the_microphone_again_without_a_wake_word(app: MockApp) -> None:
    """A hang-up that asks to listen starts a follow-up call at once, with no pre-roll and no wake word."""
    await start_call(app)
    app.send_json(HANGUP, {"reason": "question", "listen": True})

    follow_up = await app.json_frame(CALL_START, timeout=5)
    assert follow_up["wake_word"] == "follow_up"
    assert follow_up["preroll_bytes"] == 0

    mark = len(app.audio)
    await play_into_mic(FIXTURES_DIR / "probe_tone.wav")
    heard = await app.audio_after(mark, 16000)
    assert has_tone(np.frombuffer(heard, dtype=np.int16), PROBE_TONE_HZ), "the answer of the speaker did not reach the app"
    app.send_json(HANGUP, {"reason": "done"})


async def test_a_call_the_app_does_not_end_is_ended_by_lva_after_the_timeout(app: MockApp) -> None:
    """When the app does not hang up, LVA ends the call with the reason timeout, counted from the start of the call."""
    speaking = asyncio.create_task(play_into_mic(FIXTURES_DIR / "okay_nabu.wav"))
    await app.json_frame(CALL_START, timeout=10)
    started = time.monotonic()
    end = await app.json_frame(CALL_END, timeout=CALL_TIMEOUT_SECONDS + 5)
    elapsed = time.monotonic() - started
    await speaking

    assert end == {"reason": "timeout"}
    assert CALL_TIMEOUT_SECONDS - 1 <= elapsed <= CALL_TIMEOUT_SECONDS + 1.5, f"the call ended {elapsed:.1f} s after it started"


async def test_a_call_can_follow_the_app_that_went_away_in_the_middle_of_one(app: MockApp, incubator_port: int, incubator_lva: LvaProcess) -> None:
    """When the app disconnects during a call, LVA accepts the next app and a wake word starts a new call for it."""
    await start_call(app)
    await app.close()
    await asyncio.sleep(1.0)

    next_app = await MockApp.connect(incubator_port)
    try:
        assert (await next_app.json_frame(HELLO))["protocol"] == 3
        await asyncio.sleep(SETTLE_SECONDS)
        assert (await start_call(next_app))["wake_word"] == "okay_nabu"
        next_app.send_json(HANGUP, {"reason": "done"})
    finally:
        await next_app.close()


# What Home Assistant gets in this mode: the media player, the microphone settings with the mute switch, the audio settings
OFFERED_ENTITIES = [
    "Media Player",
    "Mute",
    "Mic Auto Gain",
    "Mic Noise Suppression",
    "Mic Volume",
    "Output Device Default",
    "Output Device Music",
    "Duck volume reduction",
]


async def test_home_assistant_gets_only_the_media_player_the_microphone_and_the_audio_settings(incubator_ha: FakeHomeAssistant) -> None:
    """Home Assistant connects as usual, but the voice assistant entities are left to the app and no Assist satellite is announced."""
    assert sorted(entity.name for entity in incubator_ha.entities) == sorted(OFFERED_ENTITIES)
    assert (await incubator_ha.device_info()).voice_assistant_feature_flags == 0


async def test_the_duck_volume_reduction_of_home_assistant_lowers_the_music_during_a_call(app: MockApp, incubator_ha: FakeHomeAssistant, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """Music from Home Assistant is lowered by the duck volume reduction while a call is open, and returns when the call is over."""
    duck = incubator_ha.entity_by_name("Duck volume reduction").key
    incubator_ha.client.number_command(duck, 80)
    normal = await start_music(incubator_ha, speaker, media_server)
    try:
        await start_call(app)
        await asyncio.sleep(1.0)
        ducked = music_amplitude(speaker)
        app.send_json(HANGUP, {"reason": "done"})
        await asyncio.sleep(2.0)
        restored = music_amplitude(speaker)
    finally:
        await stop_music(incubator_ha)
        incubator_ha.client.number_command(duck, 50)

    assert ducked < normal * 0.5, f"music not lowered by 80 % during the call: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored after the call: {normal:.0f} -> {restored:.0f}"


async def test_muting_in_home_assistant_ends_the_call_and_the_wake_word_stays_quiet(app: MockApp, incubator_ha: FakeHomeAssistant) -> None:
    """The Mute switch cancels a call that is open, a wake word while muted starts nothing, and after unmuting a call starts again."""
    mute = incubator_ha.entity_by_name("Mute").key
    await start_call(app)
    try:
        incubator_ha.client.switch_command(mute, True)
        assert await app.json_frame(CALL_END, timeout=5) == {"reason": "cancelled"}
        app.send(AUDIO_OUT_END)
        await asyncio.sleep(SETTLE_SECONDS)

        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        with pytest.raises(TimeoutError):
            await app.frame(CALL_START, timeout=3)
    finally:
        incubator_ha.client.switch_command(mute, False)
    await asyncio.sleep(SETTLE_SECONDS)

    assert (await start_call(app))["wake_word"] == "okay_nabu"
    app.send_json(HANGUP, {"reason": "done"})


async def test_the_peripheral_api_listens_on_the_incubator_peripheral_port(incubator_lva: LvaProcess, incubator_peripheral_port: int) -> None:
    """In this mode the peripheral API uses --incubator-peripheral-port, and --peripheral-port is not used."""
    _, writer = await asyncio.open_connection("127.0.0.1", incubator_peripheral_port)
    writer.close()
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", incubator_lva.peripheral_port)
