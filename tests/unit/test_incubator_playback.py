"""Unit tests for the playback of the audio of the Voice Incubator app."""

import asyncio
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from linux_voice_assistant.incubator.playback import PcmPlayer, PlayheadClock, SoundcardSink, speaker_for_mpv_device


class FakeSink:
    """Records what the player does with it. ``block_write`` and ``block_close`` hold the worker thread until set."""

    def __init__(self, log, rate, block_write=None, block_close=None, fail_open=False, fail_write=False):  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self.log, self.rate = log, rate
        self.block_write, self.block_close = block_write, block_close
        self.fail_open, self.fail_write = fail_open, fail_write

    def open(self):
        if self.fail_open:
            raise OSError("no output")
        self.log.append(("open", self.rate))

    def write(self, pcm):
        if self.block_write is not None:
            self.block_write.wait(5)
        if self.fail_write:
            raise OSError("broken pipe")
        self.log.append(("write", pcm))

    def close(self, drain=True):
        if self.block_close is not None:
            self.block_close.wait(5)
        self.log.append(("close", drain))


class Harness:
    def __init__(self, **sink_options):
        self.log = []
        self.started = asyncio.Event()
        self.drained = asyncio.Event()
        self.started_count = 0
        self.drained_count = 0
        self.sink_options = sink_options
        self.player = None

    def make_sink(self, rate):
        return FakeSink(self.log, rate, **self.sink_options)

    def on_started(self):
        self.started_count += 1
        self.started.set()

    def on_drained(self):
        self.drained_count += 1
        self.drained.set()

    def start(self, **player_options):
        self.player = PcmPlayer(asyncio.get_running_loop(), self.make_sink, self.on_started, self.on_drained, **player_options)
        self.player.start()
        return self.player

    async def drained_soon(self):
        await asyncio.wait_for(self.drained.wait(), 3)
        self.drained.clear()

    def written(self):
        return b"".join(item[1] for item in self.log if item[0] == "write")


@pytest.fixture
async def harness():
    created = []

    def make(**sink_options):
        h = Harness(**sink_options)
        created.append(h)
        return h

    yield make
    for h in created:
        if h.player is not None:
            h.player.stop()
    await asyncio.sleep(0.05)


class TestPlayheadClock:
    def test_nothing_written_means_nothing_to_wait_for(self):
        assert PlayheadClock().remaining(10.0) == 0.0

    def test_remaining_counts_down_in_real_time(self):
        clock = PlayheadClock()
        clock.wrote(2.0, now=100.0)
        assert clock.remaining(100.0) == pytest.approx(2.0)
        assert clock.remaining(101.5) == pytest.approx(0.5)
        assert clock.remaining(103.0) == 0.0

    def test_audio_written_ahead_of_the_playhead_is_added_to_what_is_queued(self):
        clock = PlayheadClock()
        clock.wrote(1.0, now=0.0)
        clock.wrote(1.0, now=0.2)
        assert clock.remaining(0.2) == pytest.approx(1.8)

    def test_a_gap_in_the_writing_does_not_count_as_audio_to_play(self):
        clock = PlayheadClock()
        clock.wrote(1.0, now=0.0)
        clock.wrote(0.5, now=5.0)
        assert clock.remaining(5.0) == pytest.approx(0.5)


class TestPcmPlayer:
    async def test_plays_a_stream_in_order_and_reports_start_and_drain(self, harness):
        h = harness()
        player = h.start()
        await player.write(b"\x01\x00\x02\x00")
        await player.write(b"\x03\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.log == [("open", 16000), ("write", b"\x01\x00\x02\x00"), ("write", b"\x03\x00"), ("close", True)]
        assert (h.started_count, h.drained_count) == (1, 1)

    async def test_drained_only_after_the_sink_has_finished_playing(self, harness):
        release = threading.Event()
        h = harness(block_close=release)
        player = h.start()
        await player.write(b"\x00\x00")
        await player.end_stream()
        await asyncio.sleep(0.2)
        assert h.drained_count == 0, "the sink is still playing the tail"
        release.set()
        await h.drained_soon()
        assert h.drained_count == 1

    async def test_an_end_without_audio_is_answered_at_once_and_opens_nothing(self, harness):
        h = harness()
        player = h.start()
        await player.end_stream()
        await h.drained_soon()
        assert h.log == []
        assert h.started_count == 0

    async def test_two_streams_one_after_the_other(self, harness):
        h = harness()
        player = h.start()
        for chunk in (b"\x01\x00", b"\x02\x00"):
            await player.write(chunk)
            await player.end_stream()
            await h.drained_soon()
        assert [item[0] for item in h.log] == ["open", "write", "close", "open", "write", "close"]
        assert h.started_count == 2

    async def test_a_sample_split_between_two_frames_is_put_together(self, harness):
        h = harness()
        player = h.start()
        await player.write(b"\x01\x00\x02")
        await player.write(b"\x00\x03\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.written() == b"\x01\x00\x02\x00\x03\x00"

    async def test_a_lone_odd_byte_is_not_played(self, harness):
        h = harness()
        player = h.start()
        await player.write(b"\x07")
        await player.end_stream()
        await h.drained_soon()
        assert h.log == []

    async def test_the_rate_is_the_one_set_before_the_stream(self, harness):
        h = harness()
        player = h.start()
        assert player.sample_rate == 16000
        player.set_sample_rate(48000)
        await player.write(b"\x00\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.log[0] == ("open", 48000)

    async def test_backpressure_a_full_buffer_holds_the_writer_back(self, harness):
        release = threading.Event()
        h = harness(block_write=release)
        player = h.start(buffer_frames=2)
        # One frame is in the blocked sink, two wait in the buffer, the fourth has to wait
        for _ in range(3):
            await asyncio.wait_for(player.write(b"\x00\x00"), 1)
        pending = asyncio.ensure_future(player.write(b"\x00\x00"))
        await asyncio.sleep(0.2)
        assert not pending.done(), "write() must wait while the buffer is full"
        release.set()
        await asyncio.wait_for(pending, 2)

    async def test_abort_drops_what_is_waiting_and_stops_the_output_without_draining(self, harness):
        release = threading.Event()
        h = harness(block_write=release)
        player = h.start()
        await player.write(b"\x01\x00")
        await player.write(b"\x02\x00")
        await player.write(b"\x03\x00")
        await asyncio.sleep(0.1)
        player.abort()
        release.set()
        await asyncio.sleep(0.3)
        assert ("close", False) in h.log
        assert ("close", True) not in h.log
        assert len([item for item in h.log if item[0] == "write"]) <= 1, "the frames that were waiting are not played"

    async def test_after_an_abort_the_end_of_the_cancelled_stream_is_still_answered(self, harness):
        h = harness()
        player = h.start()
        await player.write(b"\x01\x00")
        await asyncio.sleep(0.1)
        player.abort()
        await player.end_stream()
        await h.drained_soon()
        assert h.drained_count == 1

    async def test_the_drain_of_an_aborted_stream_is_not_reported_late(self, harness):
        release = threading.Event()
        h = harness(block_close=release)
        player = h.start()
        await player.write(b"\x01\x00")
        await player.end_stream()
        await asyncio.sleep(0.1)
        player.abort()
        release.set()
        await asyncio.sleep(0.3)
        assert h.drained_count == 0, "the app does not wait for the stream it cancelled"

    async def test_audio_of_a_new_stream_plays_after_an_abort(self, harness):
        h = harness()
        player = h.start()
        await player.write(b"\x01\x00")
        await asyncio.sleep(0.1)
        player.abort()
        await player.write(b"\x09\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.written().endswith(b"\x09\x00")

    async def test_an_output_that_cannot_be_opened_drops_the_stream_but_answers_its_end(self, harness):
        h = harness(fail_open=True)
        player = h.start()
        await player.write(b"\x00\x00")
        await player.write(b"\x00\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.started_count == 0

    async def test_an_output_that_breaks_drops_the_rest_of_the_stream_but_answers_its_end(self, harness):
        h = harness(fail_write=True)
        player = h.start()
        await player.write(b"\x00\x00")
        await player.write(b"\x00\x00")
        await player.end_stream()
        await h.drained_soon()
        assert h.written() == b""
        assert ("close", False) in h.log

    async def test_stop_ends_the_worker(self, harness):
        h = harness()
        player = h.start()
        player.stop()
        await asyncio.sleep(0.2)
        assert not player._thread.is_alive()

    def test_stop_before_start_is_harmless(self):
        PcmPlayer(MagicMock(), MagicMock(), MagicMock(), MagicMock()).stop()

    @pytest.mark.parametrize("rate, frames", [(16000, 8), (48000, 24)])
    def test_the_buffer_holds_about_a_second_at_the_highest_rate(self, rate, frames):
        player = PcmPlayer(MagicMock(), MagicMock(), MagicMock(), MagicMock(), max_sample_rate=rate)
        assert player._buffer_frames == frames


class TestSpeakerForMpvDevice:
    @pytest.mark.parametrize(
        "device, speaker",
        [
            (None, None),
            ("", None),
            ("pulse/alsa_output.usb-Jabra", "alsa_output.usb-Jabra"),
            ("pipewire/my_sink", "my_sink"),
            ("pulse/", None),
            ("alsa/hw:0,0", None),
        ],
    )
    def test_only_sound_server_sinks_are_picked(self, device, speaker):
        assert speaker_for_mpv_device(device) == speaker


@pytest.fixture
def fake_soundcard():
    """A ``soundcard`` module with one speaker, so the sink runs without a sound server."""
    stream = MagicMock()
    stream.latency = 0.2
    speaker = MagicMock()
    speaker.name = "Speaker"
    speaker.player.return_value = stream
    module = SimpleNamespace(get_speaker=MagicMock(return_value=speaker), default_speaker=MagicMock(return_value=speaker))
    with patch.dict(sys.modules, {"soundcard": module}):
        yield SimpleNamespace(module=module, speaker=speaker, stream=stream)


class TestSoundcardSink:
    def test_opens_a_mono_stream_at_the_given_rate_on_the_default_output(self, fake_soundcard):
        SoundcardSink(None, 48000, lambda: 1.0).open()
        fake_soundcard.module.default_speaker.assert_called_once()
        kwargs = fake_soundcard.speaker.player.call_args.kwargs
        assert (kwargs["samplerate"], kwargs["channels"]) == (48000, 1)
        fake_soundcard.stream.__enter__.assert_called_once()

    def test_opens_the_named_output(self, fake_soundcard):
        SoundcardSink("my_sink", 16000, lambda: 1.0).open()
        fake_soundcard.module.get_speaker.assert_called_once_with("my_sink")

    def test_writes_float_samples_at_the_volume(self, fake_soundcard):
        sink = SoundcardSink(None, 16000, lambda: 0.5)
        sink.open()
        sink.write(np.array([32767, -32768, 0, 16384], dtype="<i2").tobytes())
        played = fake_soundcard.stream.play.call_args.args[0]
        assert played.dtype == np.float32
        assert played == pytest.approx([0.49998, -0.5, 0.0, 0.25], abs=1e-4)

    def test_the_volume_is_read_for_every_write_and_limited(self, fake_soundcard):
        volume = [1.5]
        sink = SoundcardSink(None, 16000, lambda: volume[0])
        sink.open()
        pcm = np.array([16384], dtype="<i2").tobytes()
        sink.write(pcm)
        assert fake_soundcard.stream.play.call_args.args[0][0] == pytest.approx(0.5)
        volume[0] = 0.0
        sink.write(pcm)
        assert fake_soundcard.stream.play.call_args.args[0][0] == 0.0

    def test_closing_waits_for_the_audio_that_was_written_before_it_leaves_the_stream(self, fake_soundcard):
        sink = SoundcardSink(None, 16000, lambda: 1.0)
        sink.open()
        sink.write(bytes(16000 * 2))  # one second
        with patch("linux_voice_assistant.incubator.playback.time.sleep") as sleep:
            sink.close(drain=True)
        waited = sleep.call_args.args[0]
        assert 0.9 <= waited <= 1.2
        fake_soundcard.stream.__exit__.assert_called_once()

    def test_closing_waits_at_least_the_latency_of_the_stream(self, fake_soundcard):
        fake_soundcard.stream.latency = 0.4
        sink = SoundcardSink(None, 16000, lambda: 1.0)
        sink.open()
        with patch("linux_voice_assistant.incubator.playback.time.sleep") as sleep:
            sink.close(drain=True)
        assert sleep.call_args.args[0] >= 0.4

    def test_an_unknown_latency_is_not_fatal(self, fake_soundcard):
        type(fake_soundcard.stream).latency = property(lambda self: (_ for _ in ()).throw(RuntimeError("no timing info")))
        sink = SoundcardSink(None, 16000, lambda: 1.0)
        sink.open()
        sink.write(bytes(3200))
        with patch("linux_voice_assistant.incubator.playback.time.sleep") as sleep:
            sink.close(drain=True)
        assert sleep.call_args.args[0] > 0.0

    def test_closing_without_draining_does_not_wait(self, fake_soundcard):
        sink = SoundcardSink(None, 16000, lambda: 1.0)
        sink.open()
        sink.write(bytes(32000))
        with patch("linux_voice_assistant.incubator.playback.time.sleep") as sleep:
            sink.close(drain=False)
        sleep.assert_not_called()
        fake_soundcard.stream.__exit__.assert_called_once()

    def test_closing_twice_is_harmless(self, fake_soundcard):
        sink = SoundcardSink(None, 16000, lambda: 1.0)
        sink.open()
        sink.close(drain=False)
        sink.close(drain=False)
        fake_soundcard.stream.__exit__.assert_called_once()
