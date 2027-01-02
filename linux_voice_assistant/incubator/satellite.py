"""
The satellite side of the Voice Incubator protocol.

:class:`IncubatorSatellite` listens for the Voice Incubator app, serves one app at a time and carries out calls: LVA's wake word opens a
call, the audio of the microphone goes to the app, the app answers with audio and hangs up. Everything else (recognizing, answering,
timers) is the app's business, see ``docs/development/voice_incubator.md``.

Threads: the audio thread calls :meth:`handle_audio` and :meth:`wakeup` and only hands work to the event loop with
``call_soon_threadsafe``, which runs in order. Everything else, and every change to the state of a call, happens on the event loop.
"""

import asyncio
import logging
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Sequence, Set, Tuple, Union

from ..network import apply_keepalive, describe_peer
from ..peripheral_api import LVAEvent
from .call import accepted_output_rate, refusal_to_start, reopens_microphone
from .detection import FOLLOW_UP, MANUAL, call_start_for_detection
from .events import peripheral_events
from .playback import OUTPUT_BUFFER_BYTES, PcmPlayer, PcmSink, SoundcardSink, speaker_for_mpv_device
from .preroll import PreRollBuffer
from .protocol import (
    BYTES_PER_SECOND,
    SAMPLE_RATE,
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
    parse_config,
    parse_event,
    parse_hangup,
)

if TYPE_CHECKING:
    from pymicro_wakeword import MicroWakeWord
    from pyopen_wakeword import OpenWakeWord

    from ..models import DetectionResult, ServerState

_LOGGER = logging.getLogger(__name__)

MAX_PENDING_AUDIO_BYTES = 64 * 1024
"""Microphone audio that waits to be sent, about two seconds. More means the app or the network is too slow: audio is dropped, not queued."""

_READ_SIZE = 64 * 1024
_DUCK_OWNER = "conversation"
_UNSUPPORTED_BY_US = frozenset({MessageType.MODEL_START, MessageType.MODEL_DATA, MessageType.MODEL_END, MessageType.MODEL_CLEAR, MessageType.MONITOR})


@dataclass(frozen=True)
class IncubatorSettings:
    """What the user can set for the Voice Incubator mode."""

    port: int
    host: str = "0.0.0.0"
    preroll_ms: int = 1500
    output_sample_rates: Sequence[int] = (SAMPLE_RATE, 48000)
    call_timeout_seconds: float = 30.0
    output_device: Optional[str] = None
    """``--audio-output-device``, the name mpv knows the output by."""


@dataclass
class _Call:
    """A call that is open."""

    wake_word: str
    follow_up: bool
    started_at: float
    timeout: Optional[asyncio.TimerHandle] = None


class IncubatorSatellite:  # pylint: disable=too-many-instance-attributes
    """A Linux satellite for the Voice Incubator app."""

    def __init__(self, state: "ServerState", settings: IncubatorSettings, sink_factory: Optional[Callable[[int], PcmSink]] = None) -> None:
        """
        :param state: The state of LVA.
        :param settings: What the user set.
        :param sink_factory: Makes the audio output of one stream for a sample rate. Only tests pass it.
        """
        self._state = state
        self._settings = settings
        self._sink_factory = sink_factory or self._soundcard_sink
        self._preroll_bytes = max(0, settings.preroll_ms * BYTES_PER_SECOND // 1000) & ~1
        self._preroll = PreRollBuffer(self._preroll_bytes)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._server: Optional[asyncio.AbstractServer] = None
        # The connection to the app, all of it set and cleared together on the event loop
        self._writer: Optional[asyncio.StreamWriter] = None
        self._player: Optional[PcmPlayer] = None
        self._call: Optional[_Call] = None
        self._dropping_output = False
        self._speaking = False
        self._ducked = False
        self._unsupported_seen: Set[int] = set()
        self._dropped_audio_bytes = 0
        self._last_drop_warning = 0.0
        # A call was claimed by the audio thread or a button and has not ended yet. The audio thread reads it as ``active``
        self._claim_lock = threading.Lock()
        self._claimed = False

    # ------------------------------------------------------------------ the audio thread, and any thread

    @property
    def active(self) -> bool:
        """True while a call is open (or about to open), so wake words are ignored."""
        return self._claimed

    @property
    def announcing(self) -> bool:
        """Always False: the app has no announcements. Announcements of Home Assistant play through the media player."""
        return False

    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:  # pylint: disable=unused-argument
        """
        Keep the audio for a pre-roll and send it to the app while a call is open. Called from the audio thread for every chunk, before the
        wake words look at it, so the pre-roll of a detection ends with the chunk that completed it.
        :param audio_chunk: Channel 0 after LVA's processing, 16 kHz 16-bit mono.
        :param audio_chunk_2: Not used.
        """
        if self._state.muted:
            self._preroll.clear()
            if self._claimed:
                self._schedule(self._cancel, "muted")
            return
        if self._claimed:
            self._schedule(self._forward_audio, audio_chunk)
        else:
            self._preroll.append(audio_chunk)

    def wakeup(self, wake_word: "Union[MicroWakeWord, OpenWakeWord]", detection: "Optional[DetectionResult]" = None) -> None:
        """
        Open a call after a wake word detection. Called from the audio thread right after :meth:`handle_audio` of the chunk that completed it.
        :param wake_word: The wake word model that fired.
        :param detection: Slot and score of the detection, None when unknown.
        """
        refusal = refusal_to_start(self._writer is not None, self._claimed, self._state.muted)
        if refusal is not None:
            _LOGGER.debug("Wake word ignored: %s", refusal.value)
            return
        if not self._claim():
            return
        fallback = str(getattr(wake_word, "id", "") or getattr(wake_word, "wake_word", ""))
        start = call_start_for_detection(detection, self._state.available_wake_words, fallback)
        preroll = self._preroll.snapshot()
        self._schedule(self._begin_call, start.wake_word, preroll, (start.probability, start.max_probability, start.cutoff), detection)

    def emit_media_playing(self) -> None:
        """Tell the peripherals that a Sendspin player started playing. Skipped during a call, so it does not replace the state of the call."""
        if not self.active:
            self._emit(LVAEvent.MEDIA_PLAYER_PLAYING, None)

    def start_listening(self) -> None:
        """Open a call without a wake word (a button), with no audio from before it."""
        refusal = refusal_to_start(self._writer is not None, self._claimed, self._state.muted)
        if refusal is not None:
            _LOGGER.debug("Call not started: %s", refusal.value)
            return
        if self._claim():
            self._schedule(self._begin_call, MANUAL, b"", None, None)

    def stop_listening(self) -> None:
        """End the call in any phase (a button, the stop word). The app is told the call was cancelled."""
        self._schedule(self._cancel, "cancelled")

    # ------------------------------------------------------------------ lifecycle (event loop)

    async def start(self) -> None:
        """
        Listen for the app.
        :raises OSError: if the port cannot be bound.
        """
        self._loop = asyncio.get_running_loop()
        self._server = await asyncio.start_server(self._on_connection, self._settings.host, self._settings.port, reuse_address=True)
        _LOGGER.info("Voice Incubator satellite listening on %s:%s", self._settings.host, self._settings.port)

    async def stop(self) -> None:
        """Close the connection to the app and stop listening."""
        server, self._server = self._server, None
        if server is not None:
            server.close()
        writer = self._writer
        if writer is not None:
            writer.close()
            self._connection_lost()
        if server is not None:
            await server.wait_closed()

    # ------------------------------------------------------------------ the connection

    async def _on_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = describe_peer(writer.get_extra_info("peername"))
        if self._writer is not None:
            _LOGGER.warning("Refused a second connection from %s, the satellite serves one app at a time", peer)
            writer.close()
            return
        _LOGGER.info("Voice Incubator app connected: %s", peer)
        apply_keepalive(writer.get_extra_info("socket"))
        self._writer = writer
        self._dropping_output = False
        self._player = PcmPlayer(
            asyncio.get_running_loop(),
            self._sink_factory,
            self._player_started,
            self._player_drained,
            max_sample_rate=max(self._settings.output_sample_rates),
        )
        self._player.start()
        decoder = FrameDecoder()
        try:
            self._send(encode_json(MessageType.HELLO, self._hello()))
            self._emit(LVAEvent.LVA_STATUS, {"status": "connected"})
            while True:
                data = await reader.read(_READ_SIZE)
                if not data:
                    break
                for frame in decoder.feed(data):
                    await self._dispatch_safely(frame)
        except ProtocolError as err:
            # Only a frame of impossible length ends up here: after it nothing in the byte stream can be trusted
            _LOGGER.error("The Voice Incubator app sent something that is not the protocol, closing the connection: %s", err)
        except (ConnectionError, asyncio.IncompleteReadError, OSError) as err:
            _LOGGER.debug("Connection to the Voice Incubator app broke: %s", err)
        finally:
            if self._writer is writer:
                self._connection_lost()
            writer.close()
            _LOGGER.info("Voice Incubator app disconnected: %s", peer)

    def _connection_lost(self) -> None:
        """The app is gone: whatever was going on with it is over."""
        if self._call is not None:
            _LOGGER.info("The Voice Incubator app went away during a call")
        self._finish_call()
        player, self._player = self._player, None
        if player is not None:
            player.stop()
        self._writer = None
        self._dropping_output = False
        self._speaking = False
        self._emit(LVAEvent.LVA_STATUS, {"status": "disconnected"})

    def _hello(self) -> Dict[str, Any]:
        return build_hello(
            name=self._state.name,
            mac=self._state.mac_address,
            firmware=self._state.version,
            preroll_ms=self._settings.preroll_ms,
            output_buffer_bytes=OUTPUT_BUFFER_BYTES,
            output_sample_rates=self._settings.output_sample_rates,
        )

    # ------------------------------------------------------------------ frames from the app

    async def _dispatch_safely(self, frame: Frame) -> None:
        """Handle a frame. One with a payload that cannot be read is ignored, the connection stays."""
        try:
            await self._dispatch(frame)
        except ProtocolError as err:
            _LOGGER.warning("Ignored a malformed message of the app: %s", err)

    async def _dispatch(self, frame: Frame) -> None:
        if frame.type == MessageType.AUDIO_OUT:
            await self._on_audio_out(frame.payload)
        elif frame.type == MessageType.AUDIO_OUT_END:
            await self._on_audio_out_end()
        elif frame.type == MessageType.HANGUP:
            self._on_hangup(frame)
        elif frame.type == MessageType.EVENT:
            self._on_event(frame)
        elif frame.type == MessageType.CONFIG:
            self._on_config(frame)
        elif frame.type in _UNSUPPORTED_BY_US:
            self._warn_once_unsupported(frame.type)
        else:
            _LOGGER.debug("Ignored message 0x%02x", frame.type)

    async def _on_audio_out(self, pcm: bytes) -> None:
        if self._dropping_output or self._player is None:
            return
        await self._player.write(pcm)

    async def _on_audio_out_end(self) -> None:
        # The end of a stream the call dropped is what the app answers a cancel with: from here on audio is played again
        self._dropping_output = False
        if self._player is not None:
            await self._player.end_stream()

    def _on_hangup(self, frame: Frame) -> None:
        hangup = parse_hangup(frame)
        if self._call is None:
            _LOGGER.debug("Hang-up (%s) without a call, ignored", hangup.reason)
            return
        _LOGGER.debug("The app hung up: %s%s", hangup.reason or "no reason", ", it wants an answer" if hangup.listen else "")
        if reopens_microphone(hangup, self._state.muted):
            self._finish_call(keep_claim=True)
            self._begin_call(FOLLOW_UP, b"", None, None)
        else:
            self._finish_call()

    def _on_event(self, frame: Frame) -> None:
        event = parse_event(frame)
        if event is None:
            return
        _LOGGER.debug("Event of the app: %s %s", event.type, event.data)
        for peripheral_event, data in peripheral_events(event):
            self._emit(peripheral_event, data)

    def _on_config(self, frame: Frame) -> None:
        rate = parse_config(frame)
        if rate is None or self._player is None:
            return
        if not accepted_output_rate(rate, self._settings.output_sample_rates):
            _LOGGER.warning("The app asked for an output rate of %s Hz, which was not offered (%s), staying at %s Hz", rate, list(self._settings.output_sample_rates), self._player.sample_rate)
            return
        _LOGGER.info("Playing the app's audio at %s Hz", rate)
        self._player.set_sample_rate(rate)

    def _warn_once_unsupported(self, message_type: int) -> None:
        if message_type not in self._unsupported_seen:
            self._unsupported_seen.add(message_type)
            _LOGGER.warning("The app sent message 0x%02x, which this satellite did not offer and ignores", message_type)

    # ------------------------------------------------------------------ calls (event loop)

    def _claim(self) -> bool:
        """Take the one call there can be. False if it is taken."""
        with self._claim_lock:
            if self._claimed:
                return False
            self._claimed = True
            return True

    def _begin_call(self, wake_word: str, preroll: bytes, scores: Optional[Tuple[int, int, int]], detection: "Optional[DetectionResult]") -> None:
        """
        Open a call: ``CALL_START``, then the pre-roll. The audio that follows is sent by :meth:`_forward_audio`.
        :param wake_word: Name for ``CALL_START``.
        :param preroll: Audio from before the detection, empty for a call without a wake word.
        :param scores: Probability, maximum probability and cutoff of the detection, None if there was none.
        :param detection: The detection, for the peripherals.
        """
        writer = self._writer
        if writer is None or writer.is_closing():
            self._release_claim()
            return
        follow_up = wake_word == FOLLOW_UP
        # Whatever plays now (an alarm, an announcement) ends with the call that opens: the device cuts it off, the app knows that
        if not follow_up and self._player is not None:
            self._player.abort()
            self._speaking = False
        self._dropping_output = False
        self._call = _Call(wake_word, follow_up, time.monotonic())
        if scores is None:
            data = build_call_start(wake_word, len(preroll))
        else:
            data = build_call_start(wake_word, len(preroll), *scores)
        self._send(encode_json(MessageType.CALL_START, data))
        self._send(encode_audio(MessageType.AUDIO_IN, preroll))
        loop = asyncio.get_running_loop()
        if self._settings.call_timeout_seconds > 0:
            self._call.timeout = loop.call_later(self._settings.call_timeout_seconds, self._on_timeout, self._call)
        if not self._ducked:
            self._ducked = True
            self._state.ducking.duck(_DUCK_OWNER)
        if not follow_up:
            if detection is not None:
                self._emit(LVAEvent.WAKE_WORD_DETECTED, {"wake_word_id": detection.wake_word_id, "slot": detection.slot, "score": detection.score})
            else:
                self._emit(LVAEvent.WAKE_WORD_DETECTED, {"wake_word_id": wake_word})
        _LOGGER.info("Call started: %s, %d bytes of audio from before it", wake_word, len(preroll))

    def _forward_audio(self, chunk: bytes) -> None:
        """Send live microphone audio of the open call, or drop it when the app or the network cannot keep up."""
        writer = self._writer
        if self._call is None or writer is None or writer.is_closing():
            return
        if writer.transport.get_write_buffer_size() > MAX_PENDING_AUDIO_BYTES:
            self._dropped_audio_bytes += len(chunk)
            now = time.monotonic()
            if now - self._last_drop_warning > 5.0:
                self._last_drop_warning = now
                _LOGGER.warning("The Voice Incubator app does not take the microphone audio fast enough, %d bytes dropped so far", self._dropped_audio_bytes)
            return
        writer.write(encode_audio(MessageType.AUDIO_IN, chunk))

    def _cancel(self, reason: str) -> None:
        """
        End the call from this side and cut off the reply. The app answers with ``AUDIO_OUT_END``, so what it already sent is dropped until then.
        :param reason: Why, for the log. The app is told ``cancelled``.
        """
        if self._call is None:
            self._release_claim()
            return
        _LOGGER.info("Call cancelled (%s)", reason)
        self._send(encode_json(MessageType.CALL_END, build_call_end("cancelled")))
        self._dropping_output = True
        if self._player is not None:
            self._player.abort()
        self._speaking = False
        self._finish_call()

    def _on_timeout(self, call: _Call) -> None:
        """The app did not hang up in time. What is playing is left to play out, the app ends the stream itself."""
        if self._call is not call:
            return
        _LOGGER.warning("The Voice Incubator app did not hang up within %s s, ending the call", self._settings.call_timeout_seconds)
        self._send(encode_json(MessageType.CALL_END, build_call_end("timeout")))
        self._finish_call()

    def _finish_call(self, keep_claim: bool = False) -> None:
        """
        Close the books of a call.
        :param keep_claim: A follow-up call opens at once, so wake words stay ignored and the music stays ducked.
        """
        call, self._call = self._call, None
        if call is not None and call.timeout is not None:
            call.timeout.cancel()
        if keep_claim:
            return
        if self._ducked:
            self._ducked = False
            self._state.ducking.unduck(_DUCK_OWNER)
        self._release_claim()
        if call is not None:
            self._emit(LVAEvent.IDLE, None)
            _LOGGER.info("Call ended")

    def _release_claim(self) -> None:
        with self._claim_lock:
            self._claimed = False

    # ------------------------------------------------------------------ playback callbacks (event loop)

    def _player_started(self) -> None:
        if self._call is not None and not self._speaking:
            self._speaking = True
            self._emit(LVAEvent.TTS_SPEAKING, None)

    def _player_drained(self) -> None:
        """Everything the app sent was played: this is what it waits for before it hangs up."""
        self._send(encode_frame(MessageType.PLAYBACK_DRAINED))
        if self._speaking:
            self._speaking = False
            self._emit(LVAEvent.TTS_FINISHED, None)

    # ------------------------------------------------------------------ helpers

    def _send(self, data: bytes) -> None:
        writer = self._writer
        if data and writer is not None and not writer.is_closing():
            writer.write(data)

    def _schedule(self, callback: Callable[..., None], *args: Any) -> None:
        """Run something on the event loop, in order, from any thread."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            _LOGGER.debug("The event loop is closed, %s dropped", getattr(callback, "__name__", callback))

    def _emit(self, event: LVAEvent, data: Optional[Dict[str, Any]]) -> None:
        api = self._state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)

    def _soundcard_sink(self, sample_rate: int) -> PcmSink:
        state = self._state
        return SoundcardSink(speaker_for_mpv_device(self._settings.output_device), sample_rate, lambda: 1.0 if state.system_volume is not None else state.volume)
