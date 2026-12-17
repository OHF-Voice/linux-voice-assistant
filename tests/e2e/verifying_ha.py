"""
A fake Home Assistant that verifies wake words, for the end-to-end tests of the Second-verification pipeline.

It subscribes to the voice assistant with ``wake_word_audio`` like Home Assistant's ESPHome integration does while the Voice support
app can verify every active wake word, so LVA sends the audio before a wake word with the start request. The tests decide the verdict
themselves (accept, reject or no answer). Like Home Assistant, it can unsubscribe and subscribe again with the other flag at runtime,
without reconnecting (``_async_wake_word_audio_wanted_changed()`` in ``esphome/assist_satellite.py``).
"""

# pylint: disable=protected-access, unused-argument

from typing import List, Optional

from aioesphomeapi import APIClient, VoiceAssistantAudioSettings, VoiceAssistantEventType, VoiceAssistantWakeWordAudio

from .fake_ha import FakeHomeAssistant, PipelineStart


class VerifyingHomeAssistant(FakeHomeAssistant):
    """One Home Assistant connection to LVA that asks for wake word audio."""

    def __init__(self) -> None:
        super().__init__()
        #: The wake word audio of every start request, None for a run without it
        self.wake_word_audios: List[Optional[VoiceAssistantWakeWordAudio]] = []
        self.wake_word_audio_subscribed = False

    async def connect(self, port: int, wake_word_audio: bool = True) -> None:  # type: ignore[override]  # pylint: disable=arguments-differ
        """
        Connect, read the entities and subscribe to the voice assistant.
        :param port: ESPHome API port of LVA.
        :param wake_word_audio: Ask for wake word audio, as Home Assistant does once the Voice support app can verify the wake words.
        """
        self._client = APIClient("127.0.0.1", port, None, client_info="e2e-fake-home-assistant-verifying")
        await self._client.connect(on_stop=self._on_stop, login=True)
        entities, _ = await self._client.list_entities_services()
        self.entities = list(entities)
        self._client.subscribe_states(self._on_state)
        self._subscribe(wake_word_audio)

    def subscribe_again(self, wake_word_audio: bool) -> None:
        """Unsubscribe and subscribe again with or without wake word audio, without reconnecting, as Home Assistant does when it changes its mind."""
        if self._unsubscribe is not None:
            self._unsubscribe()
        self._subscribe(wake_word_audio)

    def accept_wake_word(self) -> None:
        """Home Assistant verified the wake word."""
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_START)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START)

    def reject_wake_word(self) -> None:
        """Home Assistant rejected the wake word as a false detection and ends the run."""
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END)

    def _subscribe(self, wake_word_audio: bool) -> None:
        self.wake_word_audio_subscribed = wake_word_audio
        if wake_word_audio:
            self._unsubscribe = self.client.subscribe_voice_assistant(
                handle_start=self._handle_verified_start,
                handle_stop=self._handle_stop,
                handle_audio=self._handle_audio,
                wake_word_audio=True,
            )
        else:
            self._unsubscribe = self.client.subscribe_voice_assistant(handle_start=self._handle_start, handle_stop=self._handle_stop, handle_audio=self._handle_audio)

    async def _handle_verified_start(
        self,
        conversation_id: str,
        flags: int,
        audio_settings: VoiceAssistantAudioSettings,
        wake_word_phrase: Optional[str],
        wake_word_audio: Optional[VoiceAssistantWakeWordAudio],
    ) -> Optional[int]:
        """A start request while wake word audio is asked for: Home Assistant starts the run and waits with STT for its verdict."""
        self.starts.append(PipelineStart(conversation_id, flags, wake_word_phrase))
        self.wake_word_audios.append(wake_word_audio)
        self._event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START)
        if wake_word_audio is None:
            self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_START)
            self._event(VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START)
        return 0
