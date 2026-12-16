"""
The standard voice pipeline of LVA.

It runs a conversation with Home Assistant: wake sound and listening after a wake word or a button, the events of the run
(speech, thinking, reply), the spoken reply, voice announcements, follow-up questions and stopping in every phase. It calls
everything around it (players, ducking, stop word, timers, peripheral events); the satellite only passes the messages of
Home Assistant and the audio on to it. Other variants are complete copies in their own modules, see ``interface.py``.

Stopping (stop word, ``stop_pipeline`` of the peripheral API version 1, ``listening_stop`` of version 2) can happen in every phase
of a conversation; :meth:`PipelineStop.for_phase` decides what a stop does in the current phase. While a reply or a sound plays, stopping
the assistant player is enough, because its done callback finishes the conversation. While LVA listens or Home Assistant is
thinking nothing plays with a callback, so the run in Home Assistant is aborted and the conversation finished with the pipeline
ended sound. The same applies to the pause before a follow-up question and to a sound that plays before listening starts.
"""

import logging
import threading
from enum import Enum
from typing import Any, Dict, Optional, Union

# pylint: disable=no-name-in-module
from aioesphomeapi.api_pb2 import (  # type: ignore[attr-defined]
    VoiceAssistantAnnounceFinished,
    VoiceAssistantAnnounceRequest,
    VoiceAssistantAudio,
    VoiceAssistantAudioSettings,
    VoiceAssistantRequest,
)
from aioesphomeapi.model import VoiceAssistantEventType
from pymicro_wakeword import MicroWakeWord
from pyopen_wakeword import OpenWakeWord

from ..models import DetectionResult, ServerState
from ..peripheral_api import LVAEvent
from ..wake_word.detection import has_active_wake_word
from ..wake_word.names import name_for_wake_word_id
from .interface import MessageSender

_LOGGER = logging.getLogger(__name__)

_STOP_WORD_OWNER = "speech"
# Error code Home Assistant sends to the satellites that lost a wake word to another one
# (homeassistant/components/assist_pipeline, DuplicateWakeUpDetectedError).
_DUPLICATE_WAKE_UP_CODE = "duplicate_wake_up_detected"

_HAS_AUDIO_DATA2 = "data2" in {f.name for f in VoiceAssistantAudio.DESCRIPTOR.fields}


class PipelineStop(str, Enum):
    """What stopping the pipeline does."""

    ABORT_RUN = "abort_run"
    """A run in Home Assistant is open and has no spoken reply yet: abort it and finish the conversation."""

    SKIP_FOLLOW_UP = "skip_follow_up"
    """The pause before listening for the answer to a follow-up question: skip the follow-up and finish the conversation."""

    SKIP_LISTENING = "skip_listening"
    """A sound plays before listening starts (wake or follow-up sound): do not listen and finish the conversation."""

    STOP_PLAYBACK = "stop_playback"
    """Anything else: stop the assistant player, whose done callback finishes the conversation."""

    @classmethod
    def for_phase(cls, *, run_requested: bool, reply_started: bool, follow_up_pending: bool, listening_pending: bool) -> "PipelineStop":
        """
        Choose what stopping the pipeline does in the current phase.
        :param run_requested: LVA asked Home Assistant to start a run and the run has not ended yet.
        :param reply_started: The spoken reply of that run is already playing.
        :param follow_up_pending: LVA waits before listening for the answer to a follow-up question.
        :param listening_pending: A sound plays and listening starts when it has finished.
        """
        if run_requested and not reply_started:
            stop = cls.ABORT_RUN
        elif follow_up_pending:
            stop = cls.SKIP_FOLLOW_UP
        elif listening_pending:
            stop = cls.SKIP_LISTENING
        else:
            stop = cls.STOP_PLAYBACK
        _LOGGER.debug(
            "Stopping the pipeline: %s (run requested: %s, reply started: %s, follow-up pending: %s, listening pending: %s)",
            stop.value,
            run_requested,
            reply_started,
            follow_up_pending,
            listening_pending,
        )
        return stop


class StandardPipeline:  # pylint: disable=too-many-instance-attributes
    """The standard voice pipeline, see the module docstring."""

    def __init__(self, state: ServerState, connection: MessageSender) -> None:
        """
        Create the pipeline of one connection to Home Assistant.
        :param state: State of LVA, shared by all connections.
        :param connection: The connection the pipeline sends its requests and audio through.
        """
        self.state = state
        self._connection = connection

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
        Stream a chunk of microphone audio to Home Assistant while the pipeline listens and the microphone is not muted.
        :param audio_chunk: Channel 0 after LVA's processing (``data``).
        :param audio_chunk_2: Channel 0 before LVA's processing (``data2``), None if not available.
        """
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
        :param detection: Slot and score of the detection, forwarded to peripherals.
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
        pipeline ended sound.
        """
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
        """Stop streaming and stop the assistant player because the microphone was muted (voice_assistant.stop behavior)."""
        self._is_streaming_audio = False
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
        self._connection.send_messages([_pipeline_start_request(wake_word_phrase)])
        self._run_requested = True
        self._is_streaming_audio = True

    def _abort_run(self) -> None:
        """Stop streaming and abort the open run in Home Assistant, so it neither processes the speech nor answers."""
        _LOGGER.debug("Aborting the run in Home Assistant (streaming audio: %s)", self._is_streaming_audio)
        self._is_streaming_audio = False
        self._run_requested = False
        self._run_aborted = True
        self._connection.send_messages([VoiceAssistantRequest(start=False)])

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

    Home Assistant applies these settings to the microphone audio. Without them protobuf sends a volume multiplier
    of 0.0 and Home Assistant mutes the audio. LVA processes the audio itself (Mic Volume, WebRTC), so it asks for no processing.
    """
    audio_settings = VoiceAssistantAudioSettings(noise_suppression_level=0, auto_gain=0, volume_multiplier=1.0)
    return VoiceAssistantRequest(start=True, wake_word_phrase=wake_word_phrase, audio_settings=audio_settings)
