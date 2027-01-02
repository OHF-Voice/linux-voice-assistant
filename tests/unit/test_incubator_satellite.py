"""Unit tests for the Voice Incubator satellite, against a mock app over a real TCP connection on localhost."""

import asyncio
import threading
from unittest.mock import MagicMock

import pytest

from linux_voice_assistant.incubator.protocol import BYTES_PER_SECOND, FrameDecoder, MessageType, encode_frame, encode_json
from linux_voice_assistant.incubator.satellite import MAX_PENDING_AUDIO_BYTES, IncubatorSatellite, IncubatorSettings
from linux_voice_assistant.models import DetectionResult
from linux_voice_assistant.peripheral_api import LVAEvent
from tests.unit.conftest import make_state

PREROLL_BYTES = BYTES_PER_SECOND * 3 // 2
CHUNK = 2048


def stream(first, count):
    """The microphone audio of chunks ``first`` to ``first + count - 1``, as ``Rig.audio`` delivers it."""
    return b"".join(bytes([number % 256]) * CHUNK for number in range(first, first + count))


class FakeSink:
    def __init__(self, log, rate, block_close=None, block_write=None):
        self.log, self.rate, self.block_close, self.block_write = log, rate, block_close, block_write

    def open(self):
        self.log.append(("open", self.rate))

    def write(self, pcm):
        if self.block_write is not None:
            self.block_write.wait(5)
        self.log.append(("write", pcm))

    def close(self, drain=True):
        if self.block_close is not None and drain:
            self.block_close.wait(5)
        self.log.append(("close", drain))


class FakeApp:
    """The Voice Incubator app, as far as the satellite can tell."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.decoder = FrameDecoder()
        self.pending = []

    @classmethod
    async def connect(cls, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        return cls(reader, writer)

    async def next(self, timeout=3.0):
        while not self.pending:
            data = await asyncio.wait_for(self.reader.read(65536), timeout)
            if not data:
                raise ConnectionError("closed by the satellite")
            self.pending.extend(self.decoder.feed(data))
        return self.pending.pop(0)

    async def next_of(self, message_type, timeout=3.0):
        """The next frame of a type, audio from the microphone skipped."""
        while True:
            frame = await self.next(timeout)
            if frame.type == message_type:
                return frame
            assert frame.type == MessageType.AUDIO_IN, f"unexpected message 0x{frame.type:02x}"

    async def nothing_more(self, wait=0.2):
        with pytest.raises((asyncio.TimeoutError, ConnectionError)):
            await self.next(wait)

    async def audio_until(self, count):
        """AUDIO_IN payloads until ``count`` bytes arrived."""
        received = b""
        while len(received) < count:
            received += (await self.next_of(MessageType.AUDIO_IN)).payload
        return received

    def send(self, message_type, payload=b""):
        self.writer.write(encode_frame(message_type, payload))

    def send_json(self, message_type, data):
        self.writer.write(encode_json(message_type, data))

    async def closed(self, timeout=3.0):
        return await asyncio.wait_for(self.reader.read(), timeout) == b""

    def close(self):
        self.writer.close()


class Rig:
    def __init__(self, tmp_path, **settings):
        self.state = make_state(tmp_path, available_wake_words={})
        self.state.peripheral_api = MagicMock()
        self.sink_log = []
        self.block_close = None
        self.block_write = None
        options = dict(port=0, host="127.0.0.1", preroll_ms=1500, output_sample_rates=(16000, 48000), call_timeout_seconds=30.0)
        options.update(settings)
        self.satellite = IncubatorSatellite(self.state, IncubatorSettings(**options), sink_factory=self._sink)
        self.apps = []

    def _sink(self, rate):
        return FakeSink(self.sink_log, rate, self.block_close, self.block_write)

    async def start(self):
        await self.satellite.start()
        return self

    @property
    def port(self):
        return self.satellite._server.sockets[0].getsockname()[1]

    async def connect(self):
        app = await FakeApp.connect(self.port)
        self.apps.append(app)
        hello = await app.next()
        assert hello.type == MessageType.HELLO
        app.hello = hello.json()
        return app

    def events(self):
        return [call.args for call in self.state.peripheral_api.emit_event_sync.call_args_list]

    def event_types(self):
        return [args[0] for args in self.events()]

    async def audio(self, chunks, start=0):
        """Microphone audio, as the audio thread delivers it. Chunk number ``n`` is filled with the byte ``n``."""
        for number in range(start, start + chunks):
            await asyncio.to_thread(self.satellite.handle_audio, bytes([number % 256]) * CHUNK)

    async def wake(self, detection=None):
        await asyncio.to_thread(self.satellite.wakeup, MagicMock(id="okay_nabu"), detection)

    async def settle(self, seconds=0.05):
        await asyncio.sleep(seconds)

    async def close(self):
        for app in self.apps:
            app.close()
        await self.satellite.stop()


@pytest.fixture
async def rig(tmp_path):
    rigs = []

    async def make(**settings):
        r = Rig(tmp_path, **settings)
        rigs.append(r)
        return await r.start()

    yield make
    for r in rigs:
        await r.close()


async def open_call(r, app, detection=None, chunks=60):
    """Fill the pre-roll, wake up, and read CALL_START."""
    await r.audio(chunks)
    await r.wake(detection)
    return (await app.next_of(MessageType.CALL_START)).json()


class TestConnection:
    async def test_hello_comes_first_and_says_what_this_satellite_is(self, rig):
        r = await rig()
        app = await r.connect()
        hello = app.hello
        assert hello["protocol"] == 3
        assert hello["name"] == "lva-test"
        assert hello["mac"] == "aabbccddeeff"
        assert hello["model"] == "linux"
        assert hello["firmware"] == "1.0.0"
        assert hello["output_sample_rates"] == [16000, 48000]
        assert hello["preroll_ms"] == 1500
        assert hello["listen"] is True
        assert "wake_format" not in hello

    async def test_a_second_app_is_refused_and_the_first_is_not_disturbed(self, rig):
        r = await rig()
        first = await r.connect()
        second = await FakeApp.connect(r.port)
        r.apps.append(second)
        assert await second.closed()
        await open_call(r, first)

    async def test_the_peripherals_are_told_when_the_app_comes_and_goes(self, rig):
        r = await rig()
        app = await r.connect()
        assert (LVAEvent.LVA_STATUS, {"status": "connected"}) in r.events()
        app.close()
        await r.settle(0.2)
        assert r.events()[-1] == (LVAEvent.LVA_STATUS, {"status": "disconnected"})

    async def test_a_refused_second_app_is_not_a_status_change(self, rig):
        r = await rig()
        await r.connect()
        second = await FakeApp.connect(r.port)
        r.apps.append(second)
        assert await second.closed()
        assert r.event_types().count(LVAEvent.LVA_STATUS) == 1

    async def test_the_app_can_come_back(self, rig):
        r = await rig()
        first = await r.connect()
        first.close()
        await r.settle(0.2)
        second = await r.connect()
        assert second.hello["name"] == "lva-test"

    async def test_unknown_message_types_are_ignored(self, rig):
        r = await rig()
        app = await r.connect()
        app.send(0xEE, b"whatever")
        app.send(0x40, b"")
        await open_call(r, app)

    async def test_a_message_of_the_app_in_pieces(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        data = encode_json(MessageType.HANGUP, {"reason": "done"})
        for value in data:
            app.writer.write(bytes([value]))
            await app.writer.drain()
        await r.settle(0.2)
        assert not r.satellite.active

    async def test_an_impossible_length_closes_the_connection(self, rig):
        r = await rig()
        app = await r.connect()
        app.writer.write(bytes([0x10, 0xFF, 0xFF]))
        assert await app.closed()

    async def test_a_malformed_message_is_ignored_and_the_call_goes_on(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send(MessageType.HANGUP, b"{broken")
        await r.settle(0.1)
        assert r.satellite.active
        app.send_json(MessageType.HANGUP, {"reason": "done"})
        await r.settle(0.1)
        assert not r.satellite.active

    async def test_messages_the_satellite_did_not_offer_are_ignored(self, rig, caplog):
        r = await rig()
        app = await r.connect()
        for message_type in (MessageType.MODEL_START, MessageType.MODEL_DATA, MessageType.MONITOR):
            app.send(message_type, b"{}")
        await r.settle(0.1)
        await open_call(r, app)
        assert len([record for record in caplog.records if "did not offer" in record.message]) == 3

    async def test_the_port_must_be_free(self, rig):
        r = await rig()
        other = IncubatorSatellite(make_state(), IncubatorSettings(port=r.port, host="127.0.0.1"))
        with pytest.raises(OSError):
            await other.start()


class TestCallStart:
    async def test_call_start_then_the_preroll_then_live_audio_in_order(self, rig):
        r = await rig()
        app = await r.connect()
        await r.audio(100)
        await r.wake()
        start = (await app.next_of(MessageType.CALL_START)).json()
        assert start["wake_word"] == "okay_nabu"
        assert start["preroll_bytes"] == PREROLL_BYTES
        await r.audio(3, start=100)
        audio = await app.audio_until(PREROLL_BYTES + 3 * CHUNK)
        assert audio[:PREROLL_BYTES] == stream(0, 100)[-PREROLL_BYTES:]
        assert audio[PREROLL_BYTES:] == stream(100, 3)

    async def test_the_preroll_ends_exactly_with_the_chunk_that_completed_the_detection(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app, chunks=80)
        preroll = await app.audio_until(start["preroll_bytes"])
        assert preroll == stream(0, 80)[-PREROLL_BYTES:]
        assert preroll[-CHUNK:] == bytes([79]) * CHUNK

    async def test_the_audio_of_the_chunk_before_the_wake_word_is_not_sent_twice(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app, chunks=80)
        await r.audio(1, start=80)
        audio = await app.audio_until(start["preroll_bytes"] + CHUNK)
        assert audio == stream(0, 80)[-PREROLL_BYTES:] + stream(80, 1)

    async def test_a_short_preroll_is_what_there_is(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app, chunks=3)
        assert start["preroll_bytes"] == 3 * CHUNK

    async def test_what_the_detection_says_goes_to_the_app_and_the_peripherals(self, rig):
        r = await rig()
        r.state.available_wake_words = {}
        app = await r.connect()
        start = await open_call(r, app, DetectionResult("okay_nabu", 1, 0.8, 0.5))
        assert (start["probability"], start["max_probability"], start["cutoff"]) == (204, 204, 128)
        assert (LVAEvent.WAKE_WORD_DETECTED, {"wake_word_id": "okay_nabu", "slot": 1, "score": 0.8}) in r.events()

    async def test_the_music_is_ducked_for_the_call(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.state.ducking.duck.assert_called_once_with("conversation")

    async def test_wake_words_are_ignored_while_the_call_is_open(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        assert r.satellite.active
        await r.wake()
        await r.settle(0.1)
        frames = []
        while True:
            try:
                frames.append(await app.next(0.2))
            except asyncio.TimeoutError:
                break
        assert MessageType.CALL_START not in [f.type for f in frames]

    async def test_without_an_app_a_wake_word_does_nothing(self, rig):
        r = await rig()
        await r.audio(10)
        await r.wake()
        await r.settle(0.05)
        assert not r.satellite.active
        assert r.events() == []

    async def test_a_muted_microphone_does_not_open_a_call(self, rig):
        r = await rig()
        app = await r.connect()
        r.state.muted = True
        await r.audio(5)
        await r.wake()
        await app.nothing_more()
        assert not r.satellite.active

    async def test_audio_from_before_the_mute_is_never_sent(self, rig):
        r = await rig()
        app = await r.connect()
        await r.audio(40)
        r.state.muted = True
        await r.audio(1)
        r.state.muted = False
        await r.wake()
        start = (await app.next_of(MessageType.CALL_START)).json()
        assert start["preroll_bytes"] == 0

    async def test_a_button_opens_a_call_without_preroll(self, rig):
        r = await rig()
        app = await r.connect()
        await r.audio(20)
        await asyncio.to_thread(r.satellite.start_listening)
        start = (await app.next_of(MessageType.CALL_START)).json()
        assert start["wake_word"] == "manual"
        assert start["preroll_bytes"] == 0
        assert "probability" not in start


class TestCallEnd:
    async def test_hangup_ends_the_call_and_gives_the_music_back(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send_json(MessageType.HANGUP, {"reason": "done"})
        await r.settle(0.1)
        assert not r.satellite.active
        r.state.ducking.unduck.assert_called_once_with("conversation")
        assert r.event_types()[-1] == LVAEvent.IDLE

    async def test_no_more_audio_goes_to_the_app_after_the_hangup(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app)
        app.send_json(MessageType.HANGUP, {"reason": "done"})
        await r.settle(0.1)
        await app.audio_until(start["preroll_bytes"])
        await r.audio(3, start=200)
        await app.nothing_more()

    async def test_hangup_with_listen_starts_a_call_for_the_answer_without_a_wake_word(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app)
        await app.audio_until(start["preroll_bytes"])
        app.send_json(MessageType.HANGUP, {"reason": "question", "listen": True})
        follow_up = (await app.next_of(MessageType.CALL_START)).json()
        assert follow_up["wake_word"] == "follow_up"
        assert follow_up["preroll_bytes"] == 0
        assert r.satellite.active, "wake words stay ignored in between"
        await r.audio(2, start=150)
        assert await app.audio_until(2 * CHUNK) == bytes([150]) * CHUNK + bytes([151]) * CHUNK

    async def test_a_follow_up_neither_ducks_the_music_twice_nor_gives_it_back(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send_json(MessageType.HANGUP, {"reason": "question", "listen": True})
        await app.next_of(MessageType.CALL_START)
        r.state.ducking.duck.assert_called_once()
        r.state.ducking.unduck.assert_not_called()
        app.send_json(MessageType.HANGUP, {"reason": "done"})
        await r.settle(0.1)
        r.state.ducking.unduck.assert_called_once_with("conversation")

    async def test_a_follow_up_does_not_announce_a_second_wake_word(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app, DetectionResult("okay_nabu", 0, 0.9, 0.5))
        app.send_json(MessageType.HANGUP, {"reason": "question", "listen": True})
        await app.next_of(MessageType.CALL_START)
        assert r.event_types().count(LVAEvent.WAKE_WORD_DETECTED) == 1
        assert LVAEvent.IDLE not in r.event_types()

    async def test_hangup_with_listen_while_muted_ends_the_call(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.state.muted = True
        app.send_json(MessageType.HANGUP, {"reason": "question", "listen": True})
        await r.settle(0.1)
        assert not r.satellite.active

    async def test_a_hangup_without_a_call_is_ignored(self, rig):
        r = await rig()
        app = await r.connect()
        app.send_json(MessageType.HANGUP, {"reason": "late", "listen": True})
        await app.nothing_more()
        assert not r.satellite.active

    async def test_wake_rejected_is_only_an_event_the_call_ends_with_the_hangup(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send_json(MessageType.EVENT, {"type": "wake_rejected"})
        await r.settle(0.1)
        assert r.satellite.active
        assert LVAEvent.WAKE_WORD_REJECTED in r.event_types()
        app.send_json(MessageType.HANGUP, {"reason": "wake_rejected"})
        await r.settle(0.1)
        assert not r.satellite.active

    async def test_the_app_not_hanging_up_in_time_ends_the_call_with_a_timeout(self, rig):
        r = await rig(call_timeout_seconds=0.3)
        app = await r.connect()
        start = await open_call(r, app)
        await app.audio_until(start["preroll_bytes"])
        frame = await app.next_of(MessageType.CALL_END)
        assert frame.json() == {"reason": "timeout"}
        await r.settle(0.05)
        assert not r.satellite.active
        r.state.ducking.unduck.assert_called_once()

    async def test_what_the_app_says_after_a_timeout_is_still_played(self, rig):
        r = await rig(call_timeout_seconds=0.2)
        app = await r.connect()
        await open_call(r, app)
        await app.next_of(MessageType.CALL_END)
        app.send(MessageType.AUDIO_OUT, b"\x05\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert ("write", b"\x05\x00" * 10) in r.sink_log

    async def test_the_timeout_counts_from_the_start_of_the_call_and_a_hangup_stops_it(self, rig):
        r = await rig(call_timeout_seconds=0.3)
        app = await r.connect()
        await open_call(r, app)
        app.send_json(MessageType.HANGUP, {"reason": "done"})
        await r.settle(0.5)
        with pytest.raises(asyncio.TimeoutError):
            await app.next_of(MessageType.CALL_END, 0.2)

    async def test_a_timeout_of_zero_means_no_limit(self, rig):
        r = await rig(call_timeout_seconds=0)
        app = await r.connect()
        await open_call(r, app)
        await r.settle(0.3)
        assert r.satellite.active

    async def test_the_app_going_away_during_a_call_ends_it(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.close()
        await r.settle(0.3)
        assert not r.satellite.active
        r.state.ducking.unduck.assert_called_once_with("conversation")
        assert r.event_types()[-2:] == [LVAEvent.IDLE, LVAEvent.LVA_STATUS]
        await r.audio(2)
        await r.wake()
        await r.settle(0.05)
        assert not r.satellite.active

    async def test_muting_during_a_call_cancels_it(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.state.muted = True
        await r.audio(1)
        assert (await app.next_of(MessageType.CALL_END)).json() == {"reason": "cancelled"}
        await r.settle(0.05)
        assert not r.satellite.active


class TestCancel:
    async def test_cancelling_tells_the_app_and_ends_the_call(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.satellite.stop_listening()
        assert (await app.next_of(MessageType.CALL_END)).json() == {"reason": "cancelled"}
        await r.settle(0.05)
        assert not r.satellite.active
        r.state.ducking.unduck.assert_called_once()

    async def test_cancelling_without_a_call_does_nothing(self, rig):
        r = await rig()
        app = await r.connect()
        r.satellite.stop_listening()
        await app.nothing_more()

    async def test_the_reply_the_app_already_sent_is_dropped_until_it_ends_the_stream(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.satellite.stop_listening()
        await app.next_of(MessageType.CALL_END)
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        app.send(MessageType.AUDIO_OUT, b"\x02\x00" * 100)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert [item for item in r.sink_log if item[0] == "write"] == []

    async def test_audio_plays_again_after_the_end_of_the_dropped_stream(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        r.satellite.stop_listening()
        await app.next_of(MessageType.CALL_END)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        app.send(MessageType.AUDIO_OUT, b"\x07\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert ("write", b"\x07\x00" * 10) in r.sink_log

    async def test_audio_the_app_sent_before_the_cancel_and_not_yet_played_is_not_played(self, rig):
        r = await rig()
        r.block_close = threading.Event()
        app = await r.connect()
        await open_call(r, app)
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 50)
        await r.settle(0.2)
        r.satellite.stop_listening()
        await app.next_of(MessageType.CALL_END)
        await r.settle(0.1)
        r.block_close.set()
        assert ("close", False) in r.sink_log


class TestPlayback:
    async def test_the_reply_is_played_and_drained_is_sent_when_it_has_been_heard(self, rig):
        r = await rig()
        r.block_close = threading.Event()
        app = await r.connect()
        await open_call(r, app)
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        app.send(MessageType.AUDIO_OUT, b"\x02\x00" * 100)
        app.send(MessageType.AUDIO_OUT_END)
        await r.settle(0.3)
        assert ("write", b"\x01\x00" * 100) in r.sink_log and ("write", b"\x02\x00" * 100) in r.sink_log
        with pytest.raises(asyncio.TimeoutError):
            await app.next_of(MessageType.PLAYBACK_DRAINED, 0.3)
        r.block_close.set()
        await app.next_of(MessageType.PLAYBACK_DRAINED)

    async def test_an_end_without_audio_is_answered_at_once(self, rig):
        r = await rig()
        app = await r.connect()
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)

    async def test_the_peripherals_see_when_the_reply_is_spoken(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        types = r.event_types()
        assert types.index(LVAEvent.TTS_SPEAKING) < types.index(LVAEvent.TTS_FINISHED)

    async def test_audio_outside_a_call_plays_without_a_peripheral_event(self, rig):
        r = await rig()
        app = await r.connect()
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert ("write", b"\x01\x00" * 100) in r.sink_log
        assert LVAEvent.TTS_SPEAKING not in r.event_types()

    async def test_a_new_call_cuts_off_what_plays(self, rig):
        r = await rig()
        r.block_close = threading.Event()
        app = await r.connect()
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        await r.settle(0.2)
        await open_call(r, app)
        await r.settle(0.1)
        r.block_close.set()
        assert ("close", False) in r.sink_log

    async def test_the_app_going_away_stops_the_output(self, rig):
        r = await rig()
        app = await r.connect()
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 100)
        await r.settle(0.2)
        app.close()
        await r.settle(0.3)
        assert ("close", False) in r.sink_log

    async def test_an_app_that_sends_faster_than_the_output_plays_is_held_back_and_a_cancel_frees_it(self, rig):
        r = await rig()
        r.block_write = threading.Event()
        app = await r.connect()
        await open_call(r, app)
        for _ in range(40):
            app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 2048)
        await r.settle(0.3)
        # The read loop waits for room in the output buffer, so it has not taken all 40 frames
        assert r.satellite._player._queue.full()
        r.satellite.stop_listening()
        await app.next_of(MessageType.CALL_END)
        app.send(MessageType.AUDIO_OUT_END)
        await r.settle(0.2)
        r.block_write.set()
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert len([item for item in r.sink_log if item[0] == "write"]) == 1, "only the frame that was being played, nothing that was queued"

    async def test_the_default_rate_is_16_khz(self, rig):
        r = await rig()
        app = await r.connect()
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert r.sink_log[0] == ("open", 16000)

    async def test_config_switches_the_output_to_an_offered_rate(self, rig):
        r = await rig()
        app = await r.connect()
        app.send_json(MessageType.CONFIG, {"output_sample_rate": 48000})
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert r.sink_log[0] == ("open", 48000)

    async def test_config_with_a_rate_that_was_not_offered_is_refused(self, rig, caplog):
        r = await rig()
        app = await r.connect()
        app.send_json(MessageType.CONFIG, {"output_sample_rate": 22050})
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert r.sink_log[0] == ("open", 16000)
        assert "not offered" in caplog.text

    async def test_the_rate_is_16_khz_again_for_the_next_connection(self, rig):
        r = await rig()
        first = await r.connect()
        first.send_json(MessageType.CONFIG, {"output_sample_rate": 48000})
        await r.settle(0.1)
        first.close()
        await r.settle(0.2)
        second = await r.connect()
        second.send(MessageType.AUDIO_OUT, b"\x01\x00" * 10)
        second.send(MessageType.AUDIO_OUT_END)
        await second.next_of(MessageType.PLAYBACK_DRAINED)
        assert r.sink_log[0] == ("open", 16000)

    async def test_only_16_khz_is_offered_when_nothing_else_is_configured(self, rig):
        r = await rig(output_sample_rates=(16000,))
        app = await r.connect()
        assert app.hello["output_sample_rates"] == [16000]
        app.send_json(MessageType.CONFIG, {"output_sample_rate": 48000})
        app.send(MessageType.AUDIO_OUT, b"\x01\x00" * 10)
        app.send(MessageType.AUDIO_OUT_END)
        await app.next_of(MessageType.PLAYBACK_DRAINED)
        assert r.sink_log[0] == ("open", 16000)


class TestEvents:
    async def test_what_the_app_says_reaches_the_peripherals(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        app.send_json(MessageType.EVENT, {"type": "listening"})
        app.send_json(MessageType.EVENT, {"type": "recognized", "data": {"text": "lights on"}})
        app.send_json(MessageType.EVENT, {"type": "processing"})
        app.send_json(MessageType.EVENT, {"type": "responding", "data": {"text": "Done."}})
        await r.settle(0.2)
        assert (LVAEvent.LISTENING, None) in r.events()
        assert (LVAEvent.STT_TEXT, {"text": "lights on"}) in r.events()
        assert (LVAEvent.THINKING, None) in r.events()
        assert (LVAEvent.TTS_TEXT, {"text": "Done."}) in r.events()

    async def test_unknown_events_are_ignored(self, rig):
        r = await rig()
        app = await r.connect()
        app.send_json(MessageType.EVENT, {"type": "something_new", "data": {"x": 1}})
        app.send_json(MessageType.EVENT, {"no_type": True})
        await r.settle(0.1)
        assert r.events() == [(LVAEvent.LVA_STATUS, {"status": "connected"})]


class TestMediaPlaying:
    async def test_sendspin_playing_reaches_the_peripherals_between_calls(self, rig):
        r = await rig()
        r.satellite.emit_media_playing()
        assert (LVAEvent.MEDIA_PLAYER_PLAYING, None) in r.events()

    async def test_but_not_during_a_call_so_the_state_of_the_call_stays(self, rig):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        before = r.events()
        r.satellite.emit_media_playing()
        await r.settle(0.05)
        assert r.events() == before


class TestMicrophoneBackpressure:
    async def test_audio_is_dropped_not_queued_when_the_app_cannot_keep_up(self, rig, caplog):
        r = await rig()
        app = await r.connect()
        await open_call(r, app)
        writer = r.satellite._writer
        writer.transport.get_write_buffer_size = lambda: MAX_PENDING_AUDIO_BYTES + 1
        written = []
        real_write = writer.write
        writer.write = lambda data: (written.append(data), real_write(data))
        r.satellite._forward_audio(bytes(CHUNK))
        assert written == []
        assert r.satellite._dropped_audio_bytes == CHUNK
        assert "dropped" in caplog.text

    async def test_audio_is_sent_while_there_is_room(self, rig):
        r = await rig()
        app = await r.connect()
        start = await open_call(r, app)
        await app.audio_until(start["preroll_bytes"])
        await r.audio(1, start=7)
        assert await app.audio_until(CHUNK) == bytes([7]) * CHUNK


class TestAudioThreadSeam:
    async def test_handle_and_wakeup_before_the_server_runs_do_nothing(self, tmp_path):
        satellite = IncubatorSatellite(make_state(tmp_path), IncubatorSettings(port=0))
        satellite.handle_audio(bytes(CHUNK))
        satellite.wakeup(MagicMock(id="x"))
        assert not satellite.active

    async def test_the_second_chunk_of_a_wake_word_claim_does_not_open_a_second_call(self, rig):
        r = await rig()
        app = await r.connect()
        await r.audio(10)
        await asyncio.gather(asyncio.to_thread(r.satellite.wakeup, MagicMock(id="a")), asyncio.to_thread(r.satellite.start_listening))
        first = await app.next_of(MessageType.CALL_START)
        assert first.type == MessageType.CALL_START
        with pytest.raises(asyncio.TimeoutError):
            await app.next_of(MessageType.CALL_START, 0.3)
