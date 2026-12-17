"""A fake Home Assistant for the end-to-end tests.

It talks the ESPHome native API to LVA like Home Assistant's Assist integration does: it subscribes to the voice assistant,
receives the streamed microphone audio and answers a voice request with the same sequence of pipeline events.
Text to speech is served by a small HTTP server, so LVA plays real audio from a URL.
`HomeAssistantSetup` rebuilds how Home Assistant sets a device up and keeps its wake word selects, see its docstring.
"""

# pylint: disable=unused-argument

import asyncio
import functools
import threading
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from aioesphomeapi import (
    APIClient,
    EntityInfo,
    EntityState,
    MediaPlayerCommand,
    MediaPlayerState,
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAudioSettings,
    VoiceAssistantConfigurationResponse,
    VoiceAssistantEventType,
    VoiceAssistantTimerEventType,
)

from .waiting import wait_until


@dataclass(frozen=True)
class PipelineStart:
    """A voice request of LVA, sent after a wake word or a button press."""

    conversation_id: str
    flags: int
    wake_word_phrase: Optional[str]


class FixtureServer:
    """Serves a directory over HTTP, the stand-in for the text to speech and media URLs of Home Assistant."""

    def __init__(self, directory: Path) -> None:
        handler = functools.partial(_QuietHandler, directory=str(directory))
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class FakeHomeAssistant:
    """One Home Assistant connection to LVA."""

    def __init__(self) -> None:
        self.starts: List[PipelineStart] = []
        self.stops: int = 0
        self.audio = bytearray()
        self.entities: List[EntityInfo] = []
        self.states: Dict[int, Any] = {}
        self._client: Optional[APIClient] = None
        self._unsubscribe: Any = None
        self.connection_lost = False

    async def connect(self, port: int) -> None:
        self._client = APIClient("127.0.0.1", port, None, client_info="e2e-fake-home-assistant")
        await self._client.connect(on_stop=self._on_stop, login=True)
        entities, _ = await self._client.list_entities_services()
        self.entities = list(entities)
        self._client.subscribe_states(self._on_state)
        self._unsubscribe = self._client.subscribe_voice_assistant(
            handle_start=self._handle_start,
            handle_stop=self._handle_stop,
            handle_audio=self._handle_audio,
        )

    async def disconnect(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None

    @property
    def client(self) -> APIClient:
        assert self._client is not None, "not connected"
        return self._client

    async def device_info(self) -> Any:
        return await self.client.device_info()

    def entity_by_name(self, name: str) -> EntityInfo:
        """
        Find an entity by its display name.
        :param name: Name as shown on the Home Assistant device page.
        """
        for entity in self.entities:
            if entity.name == name:
                return entity
        raise KeyError(f"no entity named {name!r}, have {[entity.name for entity in self.entities]}")

    async def wait_for_start(self, count: int, timeout: float) -> PipelineStart:
        """Wait until LVA has requested the given number of voice pipelines in total."""
        await wait_until(lambda: len(self.starts) >= count, timeout, f"voice request {count}")
        return self.starts[count - 1]

    def media_player_command(self, url: Optional[str] = None, command: Optional[MediaPlayerCommand] = None, announcement: bool = False) -> None:
        """
        Send a command to LVA's media player like Home Assistant or Music Assistant does.
        :param url: Media to play, which also replaces what plays now (this is how Music Assistant skips to the next track).
        :param command: Command such as pause, play or stop.
        :param announcement: Play the url as announcement, like tts.speak does.
        """
        key = self.entity_by_name("Media Player").key
        self.client.media_player_command(key, command=command, media_url=url, announcement=announcement or None)

    async def wait_for_media_state(self, state: MediaPlayerState, timeout: float = 5.0) -> None:
        """Wait until the media player entity reports the state."""
        key = self.entity_by_name("Media Player").key
        await wait_until(lambda: key in self.states and self.states[key].state == state, timeout, f"media player state {state.name}")

    def audio_received_since(self, mark: int) -> bytes:
        return bytes(self.audio[mark:])

    def run_pipeline(self, stt_text: str, reply_text: Optional[str], tts_url: Optional[str], continue_conversation: bool = False) -> None:
        """
        Answer the running voice request with the events Home Assistant sends.
        :param stt_text: What Home Assistant understood the user said.
        :param reply_text: Text of the spoken reply, None for a run that ends without a reply.
        :param tts_url: URL of the reply audio, None for no spoken reply.
        :param continue_conversation: Ask LVA to listen again after the reply.
        """
        self.stop_streaming()
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_END, {"text": stt_text})
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START)
        intent_end = {"continue_conversation": "1"} if continue_conversation else {}
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END, intent_end)
        if reply_text is not None and tts_url is not None:
            self._event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_START, {"text": reply_text})
            self._event(VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END, {"url": tts_url})
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

    def start_run(self) -> None:
        """Send what Home Assistant sends first when it accepts a voice request."""
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_START)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START)

    def stop_streaming(self) -> None:
        """End of speech detected, LVA stops sending microphone audio."""
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_END)

    def send_error(self, code: str, message: str) -> None:
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_ERROR, {"code": code, "message": message})

    async def announce(self, media_url: str, text: str = "", timeout: float = 20.0) -> VoiceAssistantAnnounceFinished:
        """Make LVA play an announcement and wait until it has finished."""
        return await self.client.send_voice_assistant_announcement_await_response(media_url, timeout, text)

    def timer_event(self, event_type: VoiceAssistantTimerEventType, timer_id: str, total_seconds: int, seconds_left: int) -> None:
        self.client.send_voice_assistant_timer_event(event_type, timer_id, "e2e timer", total_seconds, seconds_left, True)

    def _event(self, event_type: VoiceAssistantEventType, data: Optional[Dict[str, str]] = None) -> None:
        self.client.send_voice_assistant_event(event_type, data)

    async def _on_stop(self, expected_disconnect: bool) -> None:
        self.connection_lost = not expected_disconnect

    def _on_state(self, state: EntityState) -> None:
        self.states[state.key] = state

    async def _handle_start(self, conversation_id: str, flags: int, audio_settings: VoiceAssistantAudioSettings, wake_word_phrase: Optional[str]) -> Optional[int]:
        self.starts.append(PipelineStart(conversation_id, flags, wake_word_phrase))
        self.start_run()
        return 0

    async def _handle_stop(self, abort: bool) -> None:
        self.stops += 1

    async def _handle_audio(self, data: bytes, data2: Optional[bytes]) -> None:
        self.audio.extend(data)


NO_WAKE_WORD = "No wake word"
CONFIGURATION_TIMEOUT = 10.0
RECONNECT_INTERVAL = 0.5


class WakeWordSelect:
    """
    One wake word select of Home Assistant's ESPHome integration, rebuilt from `EsphomeAssistSatelliteWakeWordSelect` in `esphome/select.py`.

    Only the first select picks a wake word on its own: from no option or *No wake word*, and only if exactly one wake word is reported active.
    An option whose wake word is not reported active becomes *No wake word*.
    """

    def __init__(self, index: int) -> None:
        self.index = index
        self.option: Optional[str] = None
        self.wake_word_ids: Dict[str, str] = {}

    @property
    def wake_word_id(self) -> Optional[str]:
        """Id of the wake word the select shows, None for *No wake word*."""
        return self.wake_word_ids.get(self.option or "")

    def configuration_updated(self, config: VoiceAssistantConfigurationResponse) -> None:
        """Takes over a configuration fetched from the device, like `async_satellite_config_updated()`."""
        if not config.available_wake_words or config.max_active_wake_words < 1:
            self.wake_word_ids = {}
            self.option = NO_WAKE_WORD
            return

        self.wake_word_ids = {wake_word.wake_word: wake_word.id for wake_word in config.available_wake_words}
        option = self.option
        if self.index == 0 and len(config.active_wake_words) == 1 and option in (None, NO_WAKE_WORD):
            option = next((name for name, wake_word_id in self.wake_word_ids.items() if wake_word_id == config.active_wake_words[0]), None)

        wake_word_id = self.wake_word_ids.get(option or "")
        if wake_word_id is None or wake_word_id not in config.active_wake_words:
            option = NO_WAKE_WORD

        self.option = option


class HomeAssistantSetup:
    """
    Home Assistant setting a device up and keeping it connected, as far as its wake word selects are concerned (`esphome/assist_satellite.py`, `esphome/select.py`).

    - It fetches the configuration on every connect, and after it sent a new selection, and nowhere else.
    - When the device is set up, the selects register for the configuration only after the first fetch, so they miss it.
    - When the device closes the connection, it connects again until it succeeds.
    """

    def __init__(self, port: int) -> None:
        self.port = port
        self.selects = [WakeWordSelect(0), WakeWordSelect(1)]
        self.connects = 0
        self._selects_registered = False
        self._client: Optional[APIClient] = None
        self._closing = False
        self._reconnect_task: Optional[asyncio.Task] = None

    async def connect(self) -> None:
        """Connects and fetches the configuration. Raises if the device cannot be reached."""
        client = APIClient("127.0.0.1", self.port, None, client_info="e2e-home-assistant-setup")
        await client.connect(on_stop=self._on_stop, login=True)
        self._client = client
        await client.list_entities_services()
        client.subscribe_voice_assistant(handle_start=self._handle_start, handle_stop=self._handle_stop, handle_audio=self._handle_audio)
        self.connects += 1
        await self._fetch_configuration()
        self._selects_registered = True

    async def select(self, index: int, option: str) -> None:
        """Chooses an option in a select and sends the selection of both selects to the device, like `async_select_option()`."""
        self.selects[index].option = option
        selected = [wake_word_id for wake_word_id in (select.wake_word_id for select in self.selects) if wake_word_id is not None]
        assert self._client is not None, "not connected"
        await self._client.set_voice_assistant_configuration(selected)
        await self._fetch_configuration()

    async def disconnect(self) -> None:
        """Ends the connection for good, without connecting again."""
        self._closing = True
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
        if self._client is not None:
            await self._client.disconnect()
            self._client = None

    async def _fetch_configuration(self) -> None:
        assert self._client is not None, "not connected"
        config = await self._client.get_voice_assistant_configuration(CONFIGURATION_TIMEOUT)
        if not self._selects_registered:
            return
        for select in self.selects:
            select.configuration_updated(config)

    async def _on_stop(self, expected_disconnect: bool) -> None:
        self._client = None
        if not self._closing:
            self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect())

    async def _reconnect(self) -> None:
        while not self._closing:
            try:
                await self.connect()
                return
            except Exception:  # pylint: disable=broad-except
                await asyncio.sleep(RECONNECT_INTERVAL)

    async def _handle_start(self, conversation_id: str, flags: int, audio_settings: VoiceAssistantAudioSettings, wake_word_phrase: Optional[str]) -> Optional[int]:
        return 0

    async def _handle_stop(self, abort: bool) -> None:
        return

    async def _handle_audio(self, data: bytes, data2: Optional[bytes]) -> None:
        return


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # pylint: disable=redefined-builtin
        return
