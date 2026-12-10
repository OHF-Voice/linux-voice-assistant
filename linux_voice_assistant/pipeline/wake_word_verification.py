"""
Voice pipeline with wake word verification by Home Assistant (Voice support app, issue #509).

A complete copy of the standard pipeline (``standard.py``) with these changes: while Home Assistant asks for wake word audio and
"Second-verification" is chosen in the select "Voice pipeline", it keeps the last 1.5 s of microphone audio, and a detection starts the run at once
with that audio, without wake sound and without ducking. Home Assistant accepts the wake word (``WAKE_WORD_END``, the music is
ducked then) or rejects it (``WAKE_WORD_REJECTED``, LVA goes idle). Without an answer within 2 s the run is aborted. Everything
else (button, follow-up questions, announcements, stopping) behaves as in the standard pipeline, and a detection without buffered
audio starts the run as the standard pipeline does. The satellite uses this pipeline while verification is wanted and changes it
only between conversations. The pure parts (buffer, start request, audio messages) are in ``wake_word_audio.py``.
"""

import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAnnounceRequest,
    VoiceAssistantAudio,
    VoiceAssistantRequest,
)
from aioesphomeapi.model import VoiceAssistantEventType
from google.protobuf import message
from pymicro_wakeword import MicroWakeWord
from pyopen_wakeword import OpenWakeWord

from ..models import DetectionResult, ServerState
from ..peripheral_api import LVAEvent
from ..wake_word.detection import has_active_wake_word
from ..wake_word.names import name_for_wake_word_id
from ..wake_word_audio import (
    ERROR_SHOWN_SECONDS,
    VERDICT_TIMEOUT_SECONDS,
    VERIFICATION_TIMEOUT_CODE,
    AudioChunk,
    WakeWordAudio,
    audio_messages,
    buffer_wake_word_audio,
    pipeline_audio_settings,
    start_request,
    take_wake_word_audio,
)
from .interface import MessageSender
from .standard import PipelineStop

_LOGGER = logging.getLogger(__name__)

_STOP_WORD_OWNER = "speech"
# Error code Home Assistant sends to the satellites that lost a wake word to another one
# (homeassistant/components/assist_pipeline, DuplicateWakeUpDetectedError).
_DUPLICATE_WAKE_UP_CODE = "duplicate_wake_up_detected"

_HAS_AUDIO_DATA2 = "data2" in {f.name for f in VoiceAssistantAudio.DESCRIPTOR.fields}


class WakeWordVerificationPipeline:  # pylint: disable=too-many-instance-attributes
    """The voice pipeline with wake word verification by Home Assistant, see the module docstring."""

    def __init__(self, state: ServerState, connection: MessageSender, verification_wanted: Callable[[], bool]) -> None:
        """
        Create the pipeline of one connection to Home Assistant.
        :param state: State of LVA, shared by all connections.
        :param connection: The connection the pipeline sends its requests and audio through.
        :param verification_wanted: Whether Home Assistant asks for wake word audio and "Second-verification" is chosen.
            While it returns False, no audio is kept and a detection starts the run as the standard pipeline does.
        """
        self.state = state
        self._connection = connection
        self._verification_wanted = verification_wanted

        self._is_streaming_audio = False
        self._tts_url: Optional[str] = None
        self._tts_played = False
        # HA gave this run to another satellite that heard the same wake word.
        self._run_taken_by_other = False
        # HA ended the run after speech recognition, so something else (e.g. an automation) handles the transcript.
        self._intent_started = False
        self._stt_text_received = False
        self._continue_conversation = False
        self._announce_ducking = False
        # Phrase that started the conversation. HA selects the pipeline from it, so a
        # follow-up request without it would run the first pipeline instead of the one
        # the user woke up. Empty after a button press or an HA announcement.
        self._wake_word_phrase = ""
        self._pipeline_active = False
        # LVA asked Home Assistant to start a run that has not ended yet; a stop then aborts it in Home Assistant.
        self._run_requested = False
        # The run was aborted by a stop, so its remaining events are ignored until the next run starts.
        self._run_aborted = False
        # LVA waits before listening for the answer to a follow-up question.
        self._follow_up_pending = False
        # A sound plays and listening starts in its done callback (wake or follow-up sound).
        self._listening_pending = False
        # The microphone audio before a detection, oldest block first, see wake_word_audio.py.
        self._wake_word_audio: Tuple[AudioChunk, ...] = ()
        # Runs while LVA waits for Home Assistant to accept or reject a wake word.
        self._verdict_timer: Optional[threading.Timer] = None

    @property
    def active(self) -> bool:
        """Whether a voice pipeline is running, in which case wake words are ignored."""
        return self._pipeline_active

    @property
    def announcing(self) -> bool:
        """True while a voice announcement of Home Assistant plays."""
        return self._announce_ducking

    # ------------------------------------------------------------------
    # Voice pipeline event handler
    # ------------------------------------------------------------------

    def handle_voice_event(self, event_type: VoiceAssistantEventType, data: Dict[str, str]) -> None:
        """
        Handle an event of the run in Home Assistant.
        :param event_type: Type of the event.
        :param data: Arguments of the event.
        """
        _LOGGER.info("Voice event: type=%s, data=%s", event_type.name, data)

        if self._run_aborted and event_type != VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START:
            _LOGGER.debug("Ignoring voice event %s of the run that was stopped", event_type.name)
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END:
                self._run_aborted = False
            return

        if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_START:
            self._run_aborted = False
            self._tts_url = data.get("url")
            self._tts_played = False
            self._run_taken_by_other = False
            self._intent_started = False
            self._stt_text_received = False
            self._continue_conversation = False
            self._pipeline_active = True

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_END:
            if self._stop_waiting_for_verdict("accepted"):
                # As on the Voice PE, media is ducked once the wake word is accepted, not on the detection
                self.duck()

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_WAKE_WORD_REJECTED:  # pylint: disable=no-member
            if not self._stop_waiting_for_verdict("rejected"):
                _LOGGER.debug("Ignoring wake word rejection, LVA is not waiting for a verdict")
                return
            # Home Assistant ends the run itself, LVA only stops streaming and ignores what is left of it
            self._ignore_rest_of_run()
            self._pipeline_active = False
            self._emit(LVAEvent.WAKE_WORD_REJECTED)
            self._emit(LVAEvent.IDLE)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_START:
            self._emit(LVAEvent.SPEECH_DETECTED)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_START:
            self._intent_started = True
            self._emit(LVAEvent.THINKING)
            # Play optional audible thinking sound
            if self.state.thinking_sound_enabled and not self.state.muted:
                processing = getattr(self.state, "processing_sound", None)
                if processing:
                    _LOGGER.debug("Playing processing sound: %s", processing)
                    self.state.stop_word.is_active = True  # type: ignore[attr-defined]
                    self.duck()
                    self.state.tts_player.play(self.state.processing_sound)

        elif event_type in (
            VoiceAssistantEventType.VOICE_ASSISTANT_STT_VAD_END,
            VoiceAssistantEventType.VOICE_ASSISTANT_STT_END,
        ):
            self._is_streaming_audio = False
            if event_type == VoiceAssistantEventType.VOICE_ASSISTANT_STT_END:
                stt_text = data.get("text", "").strip()
                if stt_text:
                    self._stt_text_received = True
                    self._emit(LVAEvent.STT_TEXT, {"text": stt_text})
                    _LOGGER.debug("STT transcript: %s", stt_text)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_PROGRESS:
            if data.get("tts_start_streaming") == "1":
                # Start streaming early
                self.play_tts()

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_INTENT_END:
            if data.get("continue_conversation") == "1":
                self._continue_conversation = True

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_TTS_START:
            tts_text = data.get("text", "").strip()
            if tts_text:
                self._emit(LVAEvent.TTS_TEXT, {"text": tts_text})
                _LOGGER.debug("TTS response text: %s", tts_text)

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_TTS_END:
            self._tts_url = data.get("url")
            self.play_tts()

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END:
            self._is_streaming_audio = False
            self._run_requested = False
            self._stop_waiting_for_verdict("run ended")
            if not self._tts_played:
                self._pipeline_active = False
                # The pipeline ended sound is for the user's own run, not one another satellite answers
                # and not one that stopped after speech recognition (the transcript is handled elsewhere).
                stt_only_run = self._stt_text_received and not self._intent_started
                self._tts_finished(pipeline_ended=not (self._run_taken_by_other or stt_only_run))
            # When TTS is playing, keep _pipeline_active = True to block
            # false wake word detections from speaker audio feedback.
            # _tts_finished() callback will clear it when playback ends.

            self._tts_played = False
            self._run_taken_by_other = False
            self._intent_started = False
            self._stt_text_received = False

        elif event_type == VoiceAssistantEventType.VOICE_ASSISTANT_ERROR:
            self._stop_waiting_for_verdict("error")
            self._emit(LVAEvent.PIPELINE_ERROR)
            if data.get("code") == _DUPLICATE_WAKE_UP_CODE:
                self._run_taken_by_other = True

    # ------------------------------------------------------------------
    # Announcements
    # ------------------------------------------------------------------

    def announce(self, msg: VoiceAssistantAnnounceRequest) -> None:
        """
        Play a voice announcement of Home Assistant, with its pre-announcement sound.
        :param msg: The announcement request. With ``start_conversation`` LVA listens for an answer afterwards.
        """
        _LOGGER.debug("Announcing: %s", msg.text)

        urls = []
        if msg.preannounce_media_id:
            urls.append(msg.preannounce_media_id)
        urls.append(msg.media_id)

        self.state.stop_word_requests.request(_STOP_WORD_OWNER, self.stop_listening)
        self._continue_conversation = msg.start_conversation
        self._wake_word_phrase = ""

        self._announce_ducking = True
        self.duck(owner="announce")
        self._emit(LVAEvent.TTS_SPEAKING)
        self.state.tts_player.play(urls, done_callback=self._tts_finished)

    # ------------------------------------------------------------------
    # Audio streaming
    # ------------------------------------------------------------------

    # handle_audio — both channels in ONE message
    def handle_audio(self, audio_chunk: bytes, audio_chunk_2: Optional[bytes] = None) -> None:
        """
        Keep the chunk as audio before a wake word, and stream it to Home Assistant while the pipeline listens and the microphone is not muted.
        :param audio_chunk: Channel 0 after LVA's processing (``data``).
        :param audio_chunk_2: Channel 0 before LVA's processing (``data2``), None if not available.

        Called for every chunk before the wake words see it, so the chunk with a detection is already kept. The audio is kept only
        while verification is wanted, the microphone is not muted, no conversation runs and both channels are available.
        """
        buffering = audio_chunk_2 is not None and not self.state.muted and not self._pipeline_active and self._verification_wanted()
        self._wake_word_audio = buffer_wake_word_audio(self._wake_word_audio, AudioChunk(audio_chunk, audio_chunk_2 or b""), buffering)
        if not self._is_streaming_audio or self.state.muted:
            return
        use_data2 = _HAS_AUDIO_DATA2 and audio_chunk_2 is not None
        _LOGGER.debug("Sending audio with %d channel(s)", 2 if use_data2 else 1)
        if use_data2:
            self._connection.send_messages([VoiceAssistantAudio(data=audio_chunk, data2=audio_chunk_2)])
        else:
            self._connection.send_messages([VoiceAssistantAudio(data=audio_chunk)])

    # ------------------------------------------------------------------
    # Wake word / stop
    # ------------------------------------------------------------------

    def wakeup(self, wake_word: Union[MicroWakeWord, OpenWakeWord], detection: Optional[DetectionResult] = None) -> None:
        """
        Start the voice pipeline after a wake word detection.
        :param wake_word: The detected wake word model.
        :param detection: Slot, score and threshold of the detection, forwarded to peripherals and to Home Assistant.

        With audio from before the detection, the run starts at once with that audio, without wake sound and without ducking.
        Without it (verification not wanted, buffer empty), the run starts as in the standard pipeline.
        """

        if self.state.muted:
            # Don't respond to wake words when muted (voice_assistant.stop behavior)
            return

        if self._pipeline_active:
            _LOGGER.debug("Ignoring wake word - pipeline already active")
            return

        # Home Assistant compares the phrase with the name in its wake word selection to choose the pipeline
        wake_word_phrase = name_for_wake_word_id(detection.wake_word_id, self.state.available_wake_words) if detection is not None else wake_word.wake_word  # type: ignore[union-attr]
        _LOGGER.debug("Detected wake word: %s", wake_word_phrase)

        self._pipeline_active = True
        self._emit(LVAEvent.WAKE_WORD_DETECTED, _detection_event_data(detection))
        wake_word_audio = self._take_wake_word_audio(detection)
        if detection is not None and wake_word_audio is not None:
            self._begin_verified_conversation(wake_word_phrase, detection, wake_word_audio)
            return
        self._begin_conversation(wake_word_phrase)

    def start_listening(self) -> None:
        """
        Start the voice pipeline from a button press, like :meth:`wakeup` but without a wake word phrase.

        Plays the start-listening sound before listening; ``--listen-during-wake-sound`` applies only to wake-word detections.
        Also stops a ringing timer. Ignored while muted, without an active wake word or while a pipeline runs.
        """
        if self.state.muted:
            return

        if not has_active_wake_word(self.state):
            _LOGGER.debug("Ignoring start_listening - no wake word is active")
            return

        if self._pipeline_active:
            _LOGGER.debug("Ignoring start_listening - pipeline already active")
            return

        _LOGGER.debug("Button start_listening triggered")
        self._pipeline_active = True
        self._begin_conversation("")

    def stop_listening(self) -> None:
        """
        End the active pipeline in any phase. Ringing timers are not touched.

        While a reply or announcement plays it is cut off and the conversation finishes as if it had ended (a follow-up question
        is still asked). While LVA listens or waits for Home Assistant, the run is aborted in Home Assistant. In the pause before a
        follow-up question and while a sound plays before listening, the assistant does not listen. These stops end with the
        pipeline ended sound. A stop while LVA waits for Home Assistant to accept the wake word aborts the run in the same way.
        """
        self._stop_waiting_for_verdict("stopped")
        stop = PipelineStop.for_phase(
            run_requested=self._run_requested and self._pipeline_active,
            reply_started=self._tts_played,
            follow_up_pending=self._follow_up_pending,
            listening_pending=self._listening_pending and self._pipeline_active,
        )
        self._pipeline_active = False
        self._follow_up_pending = False
        # The done callback of the sound must not finish the conversation, the stop does that below
        self._listening_pending = False
        self.state.stop_word_requests.release(_STOP_WORD_OWNER)
        if stop == PipelineStop.ABORT_RUN:
            self._abort_run()
        # tts_player.stop() invokes the done_callback (_tts_finished or the callback of a sound),
        # so we don't call _tts_finished() again explicitly.
        self.state.tts_player.stop()
        if stop != PipelineStop.STOP_PLAYBACK:
            # Played only after tts_player.stop() has returned, because stop() drops a done callback set while it runs
            self._finish_stopped_pipeline()
        _LOGGER.debug("Pipeline stopped manually (%s)", stop.value)

    # ------------------------------------------------------------------
    # TTS
    # ------------------------------------------------------------------

    def play_tts(self) -> None:
        """Play the spoken reply of the run once, as soon as Home Assistant has sent its URL."""
        if (not self._tts_url) or self._tts_played:
            return
        if self.state.muted:
            # Muting ends the conversation: RUN_END finishes it, so no reply waits for a callback a later sound could replace
            _LOGGER.info("Skipping TTS response: muted")
            return

        self._tts_played = True
        _LOGGER.debug("Playing TTS response: %s", self._tts_url)

        self.state.stop_word_requests.request(_STOP_WORD_OWNER, self.stop_listening)
        self._emit(LVAEvent.TTS_SPEAKING)
        self.state.tts_player.play(self._tts_url, done_callback=self._tts_finished)

    # ------------------------------------------------------------------
    # Ducking
    # ------------------------------------------------------------------

    def duck(self, owner: str = "conversation") -> None:
        """
        Duck the music and the timer alarm. They stay ducked until every owner has called :meth:`unduck`.
        :param owner: ``conversation``, ``timer`` (ringing) or ``announce`` (voice announcements). A ringing timer ducks only the music, never its own alarm.
        """
        _LOGGER.debug("Duck requested by %s", owner)
        self.state.duck_music(owner=owner)
        if owner != "timer":
            self.state.alarm_player.duck(owner=owner)

    def unduck(self, owner: str = "conversation") -> None:
        """
        End the ducking of an owner. The volume is restored when no owner is left.
        :param owner: The owner that called :meth:`duck`.
        """
        _LOGGER.debug("Unduck requested by %s", owner)
        self.state.unduck_music(owner=owner)
        if owner != "timer":
            self.state.alarm_player.unduck(owner=owner)

    # ------------------------------------------------------------------
    # Mute and connection lifecycle
    # ------------------------------------------------------------------

    def mute(self) -> None:
        """Stop streaming, stop waiting for a verdict and stop the assistant player because the microphone was muted (voice_assistant.stop behavior)."""
        self._is_streaming_audio = False
        self._stop_waiting_for_verdict("muted")
        self.state.tts_player.stop()

    def reset(self) -> None:
        """Forget the conversation of a connection that was lost. Playback and ducking are left to :meth:`end_after_last_disconnect`."""
        self._is_streaming_audio = False
        self._tts_url = None
        self._tts_played = False
        self._continue_conversation = False
        self._announce_ducking = False
        self._pipeline_active = False
        self._run_requested = False
        self._run_aborted = False
        self._follow_up_pending = False
        self._wake_word_audio = ()
        self._stop_waiting_for_verdict("disconnected")

    def end_after_last_disconnect(self, timer_ringing: bool) -> None:
        """
        Release the ducking of every owner and stop the assistant player after the last connection to Home Assistant was lost.
        :param timer_ringing: A timer rings; it keeps its own ducking (owner ``timer``).
        """
        for owner in ("conversation", "announce") if timer_ringing else ("conversation", "timer", "announce"):
            self.unduck(owner=owner)

        try:
            self.state.tts_player.stop()
        except Exception:  # pylint: disable=broad-except
            _LOGGER.exception("Failed to stop TTS player during disconnect")

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _emit(self, event: LVAEvent, data: Optional[Dict[str, Any]] = None) -> None:
        """
        Emit a peripheral event.
        :param event: The event.
        :param data: Its payload, None if it has none.

        Thread-safe: ``emit_event_sync`` uses ``run_coroutine_threadsafe`` when called from outside the event loop.
        """
        api = self.state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)

    def _start_audio_streaming(self, wake_word_phrase: str) -> None:
        """Start streaming audio during wake sound detection."""
        _LOGGER.debug("Sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s'", wake_word_phrase)
        self._request_run(wake_word_phrase)
        self._emit(LVAEvent.LISTENING)

    def _on_wakeup_sound_finished(self, wake_word_phrase: str) -> None:
        """Callback invoked when the wakeup chime finishes or is stopped; begin STT streaming unless the pipeline was stopped meanwhile."""
        if self._skip_listening_after_sound("wakeup sound"):
            return
        _LOGGER.debug("Wakeup sound finished, sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s'", wake_word_phrase)
        self._request_run(wake_word_phrase)
        self._emit(LVAEvent.LISTENING)

    def _tts_finished(self, pipeline_ended: bool = False) -> None:
        """
        Clean up after playback ended or the pipeline finished, then continue the conversation or go idle.
        :param pipeline_ended: True if the pipeline ended without a spoken reply, which plays the pipeline ended sound.
        """
        self._pipeline_active = False
        self.state.stop_word_requests.release(_STOP_WORD_OWNER)
        self._connection.send_messages([VoiceAssistantAnnounceFinished()])
        self._emit(LVAEvent.TTS_FINISHED)

        if self._announce_ducking:
            self._announce_ducking = False
            if self._continue_conversation:
                # The conversation takes over the ducking of an announcement without a gap
                self.duck(owner="conversation")
            self.unduck(owner="announce")

        if self._continue_conversation and self.state.muted:
            _LOGGER.debug("Skipping continued conversation: muted")

        if self._continue_conversation and not self.state.muted:
            self._continue_conversation = False
            # Keep pipeline active during the settle delay so the mic stays closed
            # and does not capture the tail end of the TTS audio from the speaker.
            self._pipeline_active = True
            self._follow_up_pending = True
            self._emit(LVAEvent.LISTENING)
            _LOGGER.debug("Continuing conversation after %.2fs settle delay", self.state.continue_conversation_delay)

            def _start_continued_conversation() -> None:
                if not self._follow_up_pending:
                    _LOGGER.debug("Skipping continued conversation: the pipeline was stopped during the settle delay")
                    return
                self._follow_up_pending = False
                if self.state.muted:
                    _LOGGER.debug("Skipping continued conversation: muted")
                    self._pipeline_active = False
                    self.unduck()
                    return

                if not (self.state.continue_conversation_sound_enabled and self.state.continue_conversation_sound):
                    self._send_continued_conversation_request()
                elif self.state.listen_during_wake_sound:
                    _LOGGER.debug("Playing continued conversation sound while listening (listen_during_wake_sound enabled)")
                    self.state.tts_player.play(self.state.continue_conversation_sound)
                    self._send_continued_conversation_request()
                else:
                    # The sound plays first, so the microphone does not stream it back to Home Assistant
                    _LOGGER.debug("Playing continued conversation sound before listening")
                    self._listening_pending = True
                    self.state.tts_player.play(self.state.continue_conversation_sound, done_callback=self._on_continued_conversation_sound_finished)

            threading.Timer(self.state.continue_conversation_delay, _start_continued_conversation).start()
        elif pipeline_ended and self.state.pipeline_ended_sound and not self.state.muted:
            _LOGGER.debug("Playing pipeline ended sound")
            # Keep the pipeline active so the sound can't trigger the wake word.
            self._pipeline_active = True
            self.state.tts_player.play(self.state.pipeline_ended_sound, done_callback=self._pipeline_ended_sound_finished)
        else:
            self._continue_conversation = False
            self.unduck()
            self._emit(LVAEvent.IDLE)

        _LOGGER.debug("TTS response finished")

    def _on_continued_conversation_sound_finished(self) -> None:
        """Callback invoked when the continued conversation sound finishes or is stopped; begin STT streaming unless the conversation was ended meanwhile."""
        # tts_player.stop() also invokes this callback, after stop() or a disconnect has ended the conversation
        if self._skip_listening_after_sound("continued conversation sound"):
            return
        if self.state.muted:
            _LOGGER.debug("Skipping continued conversation after the continued conversation sound: muted")
            self._pipeline_active = False
            self.unduck()
            self._emit(LVAEvent.IDLE)
            return
        self._send_continued_conversation_request()

    def _send_continued_conversation_request(self) -> None:
        """Ask Home Assistant to listen for the answer to a follow-up question."""
        _LOGGER.debug("Sending VoiceAssistantRequest to Home Assistant with wake_word_phrase '%s' (continued conversation)", self._wake_word_phrase)
        self._request_run(self._wake_word_phrase)
        _LOGGER.debug("Continued conversation started")

    def _pipeline_ended_sound_finished(self) -> None:
        self._pipeline_active = False
        self.unduck()
        self._emit(LVAEvent.IDLE)

    def _begin_conversation(self, wake_word_phrase: str) -> None:
        """
        Duck, stop a ringing timer, play the wake or start-listening sound and start listening. The option to listen during the sound applies only to wake-word detections.
        :param wake_word_phrase: Name of the wake word that started the conversation, empty for a button start.
        """
        self._wake_word_phrase = wake_word_phrase
        self.duck()
        self.state.timer_alarm.stop_ringing(report_idle=False)
        sound = self.state.wakeup_sound if wake_word_phrase else self.state.start_listening_sound
        if wake_word_phrase and self.state.listen_during_wake_sound:
            _LOGGER.debug("Starting audio streaming immediately (listen_during_wake_sound enabled)")
            self.state.tts_player.play(sound)
            self._start_audio_streaming(wake_word_phrase)
        else:
            self._listening_pending = True
            self.state.tts_player.play(
                sound,
                done_callback=lambda: self._on_wakeup_sound_finished(wake_word_phrase),
            )

    def _request_run(self, wake_word_phrase: str) -> None:
        """
        Ask Home Assistant to start a run and stream the microphone to it.
        :param wake_word_phrase: Name of the wake word that started the conversation, empty if none did.
        """
        self._send_start_request([_pipeline_start_request(wake_word_phrase)])

    def _send_start_request(self, messages: List[message.Message]) -> None:
        """
        Send a start request and stream the microphone right after it. Every run this pipeline starts goes through here.
        :param messages: The start request, followed by the audio before the wake word for a verified run.
        """
        self._connection.send_messages(messages)
        self._run_requested = True
        self._is_streaming_audio = True

    def _abort_run(self) -> None:
        """Stop streaming and abort the open run in Home Assistant, so it neither processes the speech nor answers."""
        _LOGGER.debug("Aborting the run in Home Assistant (streaming audio: %s)", self._is_streaming_audio)
        self._ignore_rest_of_run()
        self._connection.send_messages([VoiceAssistantRequest(start=False)])

    def _ignore_rest_of_run(self) -> None:
        """Stop streaming and ignore the remaining events of the open run, until its ``RUN_END`` or the next ``RUN_START``."""
        self._is_streaming_audio = False
        self._run_requested = False
        self._run_aborted = True

    def _take_wake_word_audio(self, detection: Optional[DetectionResult]) -> Optional[WakeWordAudio]:
        """
        The audio before a detection, for the start request of a verified run.
        :param detection: The detection, None when unknown.
        :return: The audio, or None if the run starts without verification.
        """
        if detection is None or not self._verification_wanted():
            return None
        return take_wake_word_audio(self._wake_word_audio, detection.wake_word_id)

    def _begin_verified_conversation(self, wake_word_phrase: str, detection: DetectionResult, wake_word_audio: WakeWordAudio) -> None:
        """
        Stop a ringing timer and start a run whose wake word Home Assistant verifies: no wake sound and no ducking until it accepts
        the wake word.
        :param wake_word_phrase: Name of the wake word in Home Assistant.
        :param detection: The detection, with score and threshold.
        :param wake_word_audio: The audio before the detection.
        """
        self._wake_word_phrase = wake_word_phrase
        self.state.timer_alarm.stop_ringing(report_idle=False)
        _LOGGER.debug(
            "Sending VoiceAssistantRequest with wake word audio for verification (phrase '%s', probability %.3f, threshold %.3f)",
            wake_word_phrase,
            detection.score or 0.0,
            detection.threshold or 0.0,
        )
        # Waiting for the answer would let the live audio pile up behind the buffered audio
        self._send_start_request([start_request(wake_word_phrase, detection, wake_word_audio), *audio_messages(wake_word_audio)])
        self._emit(LVAEvent.LISTENING)

        timer = threading.Timer(VERDICT_TIMEOUT_SECONDS, lambda: self._on_verdict_timeout(timer))
        timer.daemon = True
        self._verdict_timer = timer
        timer.start()

    def _stop_waiting_for_verdict(self, reason: str) -> bool:
        """
        Stop the timeout of a wake word verification.
        :param reason: Why, for the log.
        :return: True if LVA was waiting for Home Assistant to accept or reject the wake word.
        """
        timer, self._verdict_timer = self._verdict_timer, None
        if timer is None:
            return False
        timer.cancel()
        _LOGGER.debug("Wake word verification ended: %s", reason)
        return True

    def _on_verdict_timeout(self, timer: threading.Timer) -> None:
        """Give up a run whose wake word Home Assistant neither accepted nor rejected in time: abort it, show the error, then go idle."""
        if self._verdict_timer is not timer:
            return
        self._verdict_timer = None
        _LOGGER.warning("Home Assistant neither accepted nor rejected the wake word within %.1f s (%s)", VERDICT_TIMEOUT_SECONDS, VERIFICATION_TIMEOUT_CODE)
        self._abort_run()
        self._emit(LVAEvent.PIPELINE_ERROR)

        def _go_idle() -> None:
            self._pipeline_active = False
            self._emit(LVAEvent.IDLE)

        idle_timer = threading.Timer(ERROR_SHOWN_SECONDS, _go_idle)
        idle_timer.daemon = True
        idle_timer.start()

    def _skip_listening_after_sound(self, sound: str) -> bool:
        """
        Do not listen if the pipeline was stopped while the sound played. After a disconnect the assistant goes idle here,
        after :meth:`stop_listening` that method finishes the conversation.
        :param sound: Name of the sound for the log.
        :return: True if listening is skipped.
        """
        finished_here = self._listening_pending
        self._listening_pending = False
        if self._pipeline_active:
            return False
        if not finished_here:
            _LOGGER.debug("Skipping listening after the %s: the pipeline was stopped while it played", sound)
            return True
        _LOGGER.debug("Skipping listening after the %s: the pipeline ended while it played", sound)
        self.unduck()
        self._emit(LVAEvent.IDLE)
        return True

    def _finish_stopped_pipeline(self) -> None:
        """Finish a conversation that a stop ended before its reply: play the pipeline ended sound, then go idle."""
        self._continue_conversation = False
        if not self.state.pipeline_ended_sound:
            self.unduck()
            self._emit(LVAEvent.IDLE)
            return
        _LOGGER.debug("Playing pipeline ended sound after the stop")
        # Keep the pipeline active so the sound can't trigger the wake word.
        self._pipeline_active = True
        self.state.tts_player.play(self.state.pipeline_ended_sound, done_callback=self._pipeline_ended_sound_finished)


def _detection_event_data(detection: Optional[DetectionResult]) -> Optional[Dict[str, Any]]:
    """
    Build the ``wake_word_detected`` event payload.
    :param detection: Detection result, or None when unknown.
    """
    if detection is None:
        return None
    return {"wake_word_id": detection.wake_word_id, "slot": detection.slot, "score": detection.score}


def _pipeline_start_request(wake_word_phrase: str) -> VoiceAssistantRequest:
    """
    Build the request that starts a voice pipeline, with audio settings that leave the audio unchanged.
    :param wake_word_phrase: Name of the wake word that started the pipeline, empty if none did (button, peripheral).

    The audio settings are the same as in the start request of a verified run, see ``pipeline_audio_settings()``.
    """
    return VoiceAssistantRequest(start=True, wake_word_phrase=wake_word_phrase, audio_settings=pipeline_audio_settings())
