"""
Wire format of the Voice Incubator satellite protocol, protocol 3.

The specification is ``PROTOCOL.md`` in https://github.com/OHF-Voice/firmware-voice-incubator. The Voice Incubator app connects to the
satellite over TCP and everything else (recognizing, answering, timers) happens in the app. This module only knows how a message
looks on the wire; it has no sockets and no threads.

Every message is one frame: one byte message type, two bytes payload length (big-endian, at most :data:`MAX_PAYLOAD`), the payload.
Audio payloads are raw PCM (16-bit signed little-endian, mono) in both directions, at 16 kHz except ``AUDIO_OUT`` after the app chose
another rate with ``CONFIG``. Every other payload is a UTF-8 JSON object.

Protocol 3 added ``output_sample_rates`` in ``HELLO`` and ``CONFIG`` to protocol 2. The version the app speaks is read from ``HELLO``.
"""

import json
import re
import struct
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Dict, List, Optional, Sequence

PROTOCOL_VERSION = 3
SERVICE_TYPE = "_voice-incubator._tcp.local."
MAX_PAYLOAD = 4096

SAMPLE_RATE = 16000
"""The microphone's rate, and the rate of ``AUDIO_OUT`` until the app chooses another one with ``CONFIG``."""
SAMPLE_WIDTH = 2
CHANNELS = 1
BYTES_PER_SECOND = SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS

_HEADER = struct.Struct(">BH")


class MessageType(IntEnum):
    """Message types of protocol 3. Those from the satellite are below 0x10, those from the app start at 0x10."""

    HELLO = 0x01
    CALL_START = 0x02
    AUDIO_IN = 0x03
    CALL_END = 0x04
    STATUS = 0x05
    PLAYBACK_DRAINED = 0x06
    MODEL_RESULT = 0x07
    AUDIO_IN_AEC = 0x08
    DEVICE_EVENT = 0x09
    AUDIO_MONITOR = 0x0A
    WAKE_REPORT = 0x0B
    AUDIO_MONITOR_AEC = 0x0C
    AUDIO_OUT = 0x10
    AUDIO_OUT_END = 0x11
    EVENT = 0x12
    HANGUP = 0x13
    MONITOR = 0x14
    CONFIG = 0x15
    MODEL_START = 0x20
    MODEL_DATA = 0x21
    MODEL_END = 0x22
    MODEL_CLEAR = 0x23


class ProtocolError(ValueError):
    """The other side sent something that is not the protocol. The connection cannot be trusted any more and is closed."""


@dataclass(frozen=True)
class Frame:
    """One message as it was received. The type is a plain integer, because an unknown type has to be ignored, not rejected."""

    type: int
    payload: bytes

    def json(self) -> Dict[str, Any]:
        """
        The payload as a JSON object.
        :raises ProtocolError: if the payload is not a UTF-8 encoded JSON object.
        """
        try:
            data = json.loads(self.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise ProtocolError(f"Payload of message 0x{self.type:02x} is not JSON: {err}") from err
        if not isinstance(data, dict):
            raise ProtocolError(f"Payload of message 0x{self.type:02x} is not a JSON object")
        return data


@dataclass(frozen=True)
class Hangup:
    """The app ends the call."""

    reason: str
    listen: bool
    """The app wants an answer: the satellite opens the microphone again at once, without a wake word."""


@dataclass(frozen=True)
class AppEvent:
    """What the app says is happening, for whatever the satellite shows it on."""

    type: str
    data: Dict[str, Any]


class FrameDecoder:
    """Cuts the byte stream of a connection into frames. Bytes of an incomplete frame are kept until the rest arrives."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> List[Frame]:
        """
        Add received bytes and return every frame that is complete now.
        :param data: Bytes as they came from the socket.
        :raises ProtocolError: if a frame announces a payload longer than :data:`MAX_PAYLOAD`.
        """
        self._buffer.extend(data)
        frames: List[Frame] = []
        while len(self._buffer) >= _HEADER.size:
            message_type, length = _HEADER.unpack_from(self._buffer)
            if length > MAX_PAYLOAD:
                raise ProtocolError(f"Payload of message 0x{message_type:02x} is {length} bytes, the maximum is {MAX_PAYLOAD}")
            end = _HEADER.size + length
            if len(self._buffer) < end:
                break
            frames.append(Frame(message_type, bytes(self._buffer[_HEADER.size : end])))
            del self._buffer[:end]
        return frames


def encode_frame(message_type: int, payload: bytes = b"") -> bytes:
    """
    Build one frame.
    :param message_type: A :class:`MessageType`.
    :param payload: The payload, at most :data:`MAX_PAYLOAD` bytes.
    :raises ValueError: if the payload is too long for one frame.
    """
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"A payload of {len(payload)} bytes does not fit in one frame (maximum {MAX_PAYLOAD})")
    return _HEADER.pack(message_type, len(payload)) + payload


def encode_json(message_type: int, data: Dict[str, Any]) -> bytes:
    """
    Build one frame with a JSON object as its payload.
    :param message_type: A :class:`MessageType`.
    :param data: The object.
    """
    return encode_frame(message_type, json.dumps(data, separators=(",", ":")).encode("utf-8"))


def encode_audio(message_type: int, pcm: bytes) -> bytes:
    """
    Build the frames for a piece of audio, cut at :data:`MAX_PAYLOAD`, one after the other.
    :param message_type: ``AUDIO_IN`` (or one of the other audio types).
    :param pcm: Raw PCM audio. Empty audio gives no frame.
    """
    return b"".join(encode_frame(message_type, pcm[start : start + MAX_PAYLOAD]) for start in range(0, len(pcm), MAX_PAYLOAD))


def normalize_mac(mac: str) -> str:
    """
    A MAC address as an ESPHome device writes it, which is how the app knows it: lowercase hex digits without separators.
    :param mac: MAC address, for example ``02:00:00:00:00:01``.
    """
    return re.sub(r"[^0-9a-f]", "", mac.lower())


def build_hello(
    name: str,
    mac: str,
    firmware: str,
    preroll_ms: int,
    output_buffer_bytes: int,
    output_sample_rates: Sequence[int] = (SAMPLE_RATE,),
    listen: bool = True,
) -> Dict[str, Any]:
    """
    The ``HELLO`` of a Linux satellite that runs its own wake words, which the satellite sends first when the app connects.
    :param name: Node name, unique in the network. Home Assistant knows the device by it.
    :param mac: MAC address, what the app keys the satellite on.
    :param firmware: Version of the software, shown in the app.
    :param preroll_ms: How much audio from before the wake word a call starts with.
    :param output_buffer_bytes: Size of the playback buffer, in bytes of 16 kHz audio.
    :param output_sample_rates: The rates ``AUDIO_OUT`` may come in. 16 kHz is always offered.
    :param listen: The satellite opens the microphone again when the app hangs up and asks for an answer.

    No ``wake_format``: the app pushes no wake word models and the call says which of the satellite's own wake words fired. No second
    capture (``aec``), no ``monitor``, no ``intercom``, no ``stop_word``: what is left out counts as false.
    """
    rates = sorted({SAMPLE_RATE, *output_sample_rates})
    return {
        "protocol": PROTOCOL_VERSION,
        "name": name,
        "mac": normalize_mac(mac),
        "model": "linux",
        "firmware": firmware,
        "sample_rate": SAMPLE_RATE,
        "channels": CHANNELS,
        "bits_per_sample": SAMPLE_WIDTH * 8,
        "output_sample_rates": rates,
        "preroll_ms": preroll_ms,
        "output_buffer_bytes": output_buffer_bytes,
        "listen": listen,
    }


def build_call_start(wake_word: str, preroll_bytes: int, probability: Optional[int] = None, max_probability: Optional[int] = None, cutoff: Optional[int] = None) -> Dict[str, Any]:
    """
    The ``CALL_START`` of a call.
    :param wake_word: The wake word that fired, ``manual`` for a button or ``follow_up`` for the answer the app asked for.
    :param preroll_bytes: How many bytes of ``AUDIO_IN`` come from before the detection, which is where the pre-roll ends.
    :param probability: Mean of the detection window, 0 to 255. Left out when there was no detection.
    :param max_probability: Highest single inference of the window, 0 to 255.
    :param cutoff: The threshold the mean had to reach, 0 to 255.
    """
    data: Dict[str, Any] = {"wake_word": wake_word, "preroll_bytes": preroll_bytes, "preroll_ms": preroll_bytes * 1000 // BYTES_PER_SECOND}
    if probability is not None:
        data["probability"] = probability
    if max_probability is not None:
        data["max_probability"] = max_probability
    if cutoff is not None:
        data["cutoff"] = cutoff
    data.update({"sample_rate": SAMPLE_RATE, "channels": CHANNELS, "bits_per_sample": SAMPLE_WIDTH * 8})
    return data


def build_call_end(reason: str) -> Dict[str, Any]:
    """
    The ``CALL_END`` the satellite sends when it ends a call itself.
    :param reason: ``timeout`` (no ``HANGUP`` in time) or ``cancelled`` (a button, the stop word, muting).
    """
    return {"reason": reason}


def parse_config(frame: Frame) -> Optional[int]:
    """
    Read a ``CONFIG``.
    :param frame: The frame.
    :return: The sample rate the app wants ``AUDIO_OUT`` in from now on, None if it asks for none.
    :raises ProtocolError: if the payload is not a JSON object.
    """
    rate = frame.json().get("output_sample_rate")
    if isinstance(rate, bool) or not isinstance(rate, int) or rate <= 0:
        return None
    return rate


def parse_hangup(frame: Frame) -> Hangup:
    """
    Read a ``HANGUP``.
    :param frame: The frame.
    :raises ProtocolError: if the payload is not a JSON object.
    """
    data = frame.json()
    return Hangup(reason=str(data.get("reason", "")), listen=data.get("listen") is True)


def parse_event(frame: Frame) -> Optional[AppEvent]:
    """
    Read an ``EVENT``.
    :param frame: The frame.
    :return: The event, None if it has no type.
    :raises ProtocolError: if the payload is not a JSON object.
    """
    data = frame.json()
    event_type = data.get("type")
    if not isinstance(event_type, str) or not event_type:
        return None
    event_data = data.get("data")
    return AppEvent(type=event_type, data=event_data if isinstance(event_data, dict) else {})
