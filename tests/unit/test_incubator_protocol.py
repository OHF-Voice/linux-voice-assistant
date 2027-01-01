"""Unit tests for the wire format of the Voice Incubator satellite protocol."""

import json
import random

import pytest

from linux_voice_assistant.incubator.protocol import (
    BYTES_PER_SECOND,
    MAX_PAYLOAD,
    Frame,
    FrameDecoder,
    MessageType,
    ProtocolError,
    build_call_end,
    build_call_start,
    build_hello,
    encode_audio,
    encode_frame,
    encode_json,
    normalize_mac,
    parse_config,
    parse_event,
    parse_hangup,
)


def frames_of(data: bytes):
    return FrameDecoder().feed(data)


class TestEncode:
    def test_frame_layout_is_type_length_payload(self):
        assert encode_frame(MessageType.AUDIO_IN, b"\x01\x02\x03") == b"\x03\x00\x03\x01\x02\x03"

    def test_length_is_big_endian(self):
        frame = encode_frame(MessageType.AUDIO_OUT, bytes(0x1234 - 0x1000))
        assert frame[:3] == bytes([0x10, 0x02, 0x34])

    def test_payload_of_the_maximum_length_fits(self):
        assert len(encode_frame(MessageType.AUDIO_IN, bytes(MAX_PAYLOAD))) == MAX_PAYLOAD + 3

    def test_longer_payload_is_refused(self):
        with pytest.raises(ValueError):
            encode_frame(MessageType.AUDIO_IN, bytes(MAX_PAYLOAD + 1))

    def test_json_is_compact_and_round_trips(self):
        frame = encode_json(MessageType.CALL_END, {"reason": "café", "n": 1})
        assert frame[0] == MessageType.CALL_END
        assert b" " not in frame[3:]
        assert json.loads(frame[3:].decode("utf-8")) == {"reason": "café", "n": 1}

    def test_audio_is_cut_at_the_maximum_payload(self):
        pcm = bytes(range(256)) * 40  # 10240 bytes
        frames = frames_of(encode_audio(MessageType.AUDIO_IN, pcm))
        assert [len(f.payload) for f in frames] == [4096, 4096, 2048]
        assert b"".join(f.payload for f in frames) == pcm

    def test_empty_audio_gives_no_frame(self):
        assert encode_audio(MessageType.AUDIO_IN, b"") == b""


class TestFrameDecoder:
    def test_one_frame(self):
        assert frames_of(encode_frame(MessageType.PLAYBACK_DRAINED, b"{}")) == [Frame(MessageType.PLAYBACK_DRAINED, b"{}")]

    def test_several_frames_in_one_read(self):
        data = encode_frame(1, b"a") + encode_frame(2, b"bc") + encode_frame(3, b"")
        assert [(f.type, f.payload) for f in frames_of(data)] == [(1, b"a"), (2, b"bc"), (3, b"")]

    def test_a_frame_split_at_every_possible_byte(self):
        data = encode_frame(0x12, b"hello world")
        for cut in range(1, len(data)):
            decoder = FrameDecoder()
            assert decoder.feed(data[:cut]) == []
            assert decoder.feed(data[cut:]) == [Frame(0x12, b"hello world")]

    def test_byte_by_byte(self):
        data = encode_frame(0x10, bytes(300)) + encode_frame(0x11, b"")
        decoder = FrameDecoder()
        frames = []
        for value in data:
            frames.extend(decoder.feed(bytes([value])))
        assert [(f.type, len(f.payload)) for f in frames] == [(0x10, 300), (0x11, 0)]

    def test_random_chunking_gives_the_same_frames(self):
        rng = random.Random(7)
        sent = [(rng.choice([0x03, 0x10, 0x12]), bytes(rng.randrange(256) for _ in range(rng.randrange(0, 600)))) for _ in range(60)]
        data = b"".join(encode_frame(t, p) for t, p in sent)
        decoder = FrameDecoder()
        received = []
        position = 0
        while position < len(data):
            step = rng.randrange(1, 900)
            received.extend((f.type, f.payload) for f in decoder.feed(data[position : position + step]))
            position += step
        assert received == sent

    def test_an_unknown_type_is_a_frame_like_any_other(self):
        frames = frames_of(encode_frame(0xEE, b"x") + encode_frame(MessageType.HANGUP, b"{}"))
        assert [f.type for f in frames] == [0xEE, MessageType.HANGUP]

    def test_a_payload_longer_than_the_maximum_is_a_protocol_error(self):
        with pytest.raises(ProtocolError):
            FrameDecoder().feed(bytes([0x10, 0x10, 0x01]))  # announces 4097 bytes

    def test_an_incomplete_header_waits(self):
        decoder = FrameDecoder()
        assert decoder.feed(b"\x03\x00") == []
        assert decoder.feed(b"\x01\xff") == [Frame(3, b"\xff")]


class TestFrameJson:
    def test_object(self):
        assert Frame(1, b'{"a": 1}').json() == {"a": 1}

    @pytest.mark.parametrize("payload", [b"not json", b"\xff\xfe", b"[1, 2]", b'"text"', b"5"])
    def test_anything_but_a_json_object_is_a_protocol_error(self, payload):
        with pytest.raises(ProtocolError):
            Frame(1, payload).json()


class TestHello:
    def test_what_the_app_reads(self):
        hello = build_hello("lva-0200", "02:00:00:00:00:01", "1.2.3", 1500, 32768, (16000, 48000))
        assert hello["protocol"] == 3
        assert hello["name"] == "lva-0200"
        assert hello["mac"] == "020000000001"
        assert hello["model"] == "linux"
        assert hello["firmware"] == "1.2.3"
        assert (hello["sample_rate"], hello["channels"], hello["bits_per_sample"]) == (16000, 1, 16)
        assert hello["output_sample_rates"] == [16000, 48000]
        assert hello["preroll_ms"] == 1500
        assert hello["output_buffer_bytes"] == 32768
        assert hello["listen"] is True

    def test_16_khz_is_always_offered(self):
        assert build_hello("n", "m", "v", 1500, 1, (48000,))["output_sample_rates"] == [16000, 48000]
        assert build_hello("n", "m", "v", 1500, 1)["output_sample_rates"] == [16000]

    def test_does_not_claim_what_it_cannot_do(self):
        hello = build_hello("n", "m", "v", 1500, 1, (16000, 48000))
        for field in ("wake_format", "aec", "monitor_aec", "monitor", "intercom", "stop_word", "model_slots", "wake_models", "feature_size", "max_pool"):
            assert field not in hello

    def test_is_json_serializable(self):
        json.dumps(build_hello("n", "m", "v", 1500, 1))

    @pytest.mark.parametrize("mac", ["02:00:00:00:00:01", "02-00-00-00-00-01", "020000000001", "02:00:00:AA:BB:CC"])
    def test_mac_is_lowercase_hex_without_separators(self, mac):
        normalized = normalize_mac(mac)
        assert len(normalized) == 12
        assert normalized == normalized.lower()
        assert ":" not in normalized and "-" not in normalized


class TestCallStart:
    def test_a_detection(self):
        data = build_call_start("okay_nabu", 48000, 200, 230, 170)
        assert data["wake_word"] == "okay_nabu"
        assert data["preroll_bytes"] == 48000
        assert data["preroll_ms"] == 1500
        assert (data["probability"], data["max_probability"], data["cutoff"]) == (200, 230, 170)

    def test_without_a_detection_the_probabilities_are_left_out(self):
        data = build_call_start("follow_up", 0)
        assert data["preroll_bytes"] == 0
        for field in ("probability", "max_probability", "cutoff"):
            assert field not in data

    def test_preroll_ms_matches_the_byte_rate(self):
        assert build_call_start("manual", BYTES_PER_SECOND // 2)["preroll_ms"] == 500

    def test_call_end(self):
        assert build_call_end("cancelled") == {"reason": "cancelled"}


class TestParsers:
    def test_hangup_with_listen(self):
        hangup = parse_hangup(Frame(MessageType.HANGUP, b'{"reason":"answered","listen":true}'))
        assert (hangup.reason, hangup.listen) == ("answered", True)

    def test_hangup_without_listen(self):
        assert parse_hangup(Frame(MessageType.HANGUP, b'{"reason":"done"}')).listen is False

    @pytest.mark.parametrize("value", ["true", 1, "yes", None])
    def test_listen_is_only_true_for_the_json_true(self, value):
        assert parse_hangup(Frame(MessageType.HANGUP, json.dumps({"listen": value}).encode())).listen is False

    def test_hangup_without_fields(self):
        hangup = parse_hangup(Frame(MessageType.HANGUP, b"{}"))
        assert (hangup.reason, hangup.listen) == ("", False)

    def test_event(self):
        event = parse_event(Frame(MessageType.EVENT, b'{"type":"recognized","data":{"text":"lights on"}}'))
        assert event is not None
        assert (event.type, event.data) == ("recognized", {"text": "lights on"})

    def test_event_without_data(self):
        event = parse_event(Frame(MessageType.EVENT, b'{"type":"timer_stopped"}'))
        assert event is not None and event.data == {}

    @pytest.mark.parametrize("payload", [b"{}", b'{"type":""}', b'{"type":5}'])
    def test_event_without_a_type_is_none(self, payload):
        assert parse_event(Frame(MessageType.EVENT, payload)) is None

    def test_event_with_data_that_is_not_an_object(self):
        event = parse_event(Frame(MessageType.EVENT, b'{"type":"x","data":[1]}'))
        assert event is not None and event.data == {}

    def test_config(self):
        assert parse_config(Frame(MessageType.CONFIG, b'{"output_sample_rate":48000}')) == 48000

    @pytest.mark.parametrize("payload", [b"{}", b'{"output_sample_rate":"48000"}', b'{"output_sample_rate":0}', b'{"output_sample_rate":-1}', b'{"output_sample_rate":true}'])
    def test_config_without_a_usable_rate_is_none(self, payload):
        assert parse_config(Frame(MessageType.CONFIG, payload)) is None

    def test_malformed_json_is_a_protocol_error(self):
        with pytest.raises(ProtocolError):
            parse_hangup(Frame(MessageType.HANGUP, b"{oops"))
