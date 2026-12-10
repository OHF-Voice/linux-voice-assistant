# Voice pipelines

This document describes the voice pipelines of LVA for developers: which ones exist, when each one runs, how the satellite changes between them, and what happens during a voice request, with one diagram of all pipelines. What the user experiences is in [behavior.md](../behavior.md#voice-pipelines-different-ways-a-conversation-runs). The interfaces around it (ESPHome API, mDNS, peripheral WebSocket API, threads) are in [communication.md](communication.md).

## The pipelines and when they run

A voice pipeline runs one conversation with Home Assistant: wake sound and listening, the events of the run, the spoken reply, announcements, follow-up questions, stopping and ducking. The satellite (`satellite.py`) only passes the messages of Home Assistant, the audio, mute and disconnects on to it. Callers outside (audio thread, peripheral APIs) use `satellite.pipeline`. Each pipeline is a complete module in [`pipeline/`](../../linux_voice_assistant/pipeline/) that implements `VoicePipeline` from `pipeline/interface.py`. The select *Voice pipeline* (`--voice-pipeline`, stored as `voice_pipeline` in the preferences) chooses one; `pipeline/choice.py` decides which one runs for the choice:

| Option | Module | Runs while | Differs from the standard pipeline |
|--------|--------|------------|------------------------------------|
| Standard (`standard`) | `pipeline/standard.py` (`StandardPipeline`) | Always when chosen, and whenever another option cannot run | – |
| Second-verification (`second_verification`) | `pipeline/wake_word_verification.py` (`WakeWordVerificationPipeline`) | `satellite.wake_word_audio_active`: chosen, Home Assistant subscribed with `VoiceAssistantSubscriptionFlag.WAKE_WORD_AUDIO`, not `--output-only` | Keeps the audio before a wake word in `handle_audio()`; `wakeup()` sends it with the start request, without wake sound and ducking; handles `WAKE_WORD_END`, `WAKE_WORD_REJECTED` and a 2 s timeout, see *Wake word audio* in [How the wake word is named towards Home Assistant](communication.md#how-the-wake-word-is-named-towards-home-assistant) and [behavior.md](../behavior.md#wake-word-verification-by-home-assistant) |
| Incubator (`incubator`) | `pipeline/voice_incubator.py` (placeholder) | Never: the standard pipeline runs instead, with a warning in the log and the error in the sensor | Placeholder, not implemented |

The satellite keeps the standard and the Second-verification pipeline per connection and changes between them only between conversations (`_select_pipeline()`): not while the pipeline in use is active and not while a run of Home Assistant is open (`RUN_START` seen, `RUN_END` not yet). The pipeline it changes to is reset first. The diagnostic sensor *Active voice pipeline* shows the one in use, or `ERROR (fallback to standard enabled)` while Incubator is chosen, or Second-verification is chosen but Home Assistant does not ask for wake word audio (`active_pipeline_label()` in `pipeline/choice.py`; `_report_active_pipeline()` sends it only when it changed). Home Assistant changes its mind without reconnecting: it unsubscribes and subscribes again with the other flags (`_async_wake_word_audio_wanted_changed()` in `esphome/assist_satellite.py`). The variants are copies, not subclasses, so a change to the standard pipeline usually has to be made in the other one too.

## What happens during a voice request

The diagram shows all voice pipelines in one. The steps outside the coloured boxes are the same in every pipeline. Only the start after the wake word differs: the standard pipeline is shown plain, the **Second-verification** pipeline in the **orange** box, and the **Incubator** pipeline in the grey box, which is only a **placeholder**: it is not implemented, and choosing it runs the standard pipeline.

```mermaid
sequenceDiagram
    participant U as User
    participant A as Audio thread
    participant L as LVA (event loop)
    participant H as Home Assistant
    participant P as Peripherals

    H->>L: SubscribeVoiceAssistantRequest (flags, WAKE_WORD_AUDIO or not)
    Note over L: select Voice pipeline and flags decide the pipeline, changed only between conversations
    U->>A: says the wake word
    A->>L: wakeup() (blocked if muted or a pipeline is active)
    L->>P: wake_word_detected
    alt Standard (also Second-verification without WAKE_WORD_AUDIO, and Incubator)
        Note over L: duck music, play wake sound
        L->>H: VoiceAssistantRequest(start=True)
        L->>P: listening
    else Second-verification (WAKE_WORD_AUDIO requested)
        rect rgb(255, 224, 178)
            Note over L: no wake sound, no ducking yet
            L->>H: VoiceAssistantRequest(start=True) with wake_word_id and audio sizes
            A->>H: VoiceAssistantAudio, the 1.5 s before the wake word
            L->>P: listening
            alt accepted
                H->>L: WAKE_WORD_END
                Note over L: duck music, the run continues as below
            else rejected
                H->>L: WAKE_WORD_REJECTED
                L->>P: wake_word_rejected (v2), idle
                Note over L: rest of the run is ignored
            else no answer within 2 s
                L->>H: VoiceAssistantRequest(start=False)
                L->>P: pipeline_error, then idle
            end
        end
    else Incubator (placeholder only, not implemented)
        rect rgb(224, 224, 224)
            Note over L: placeholder for the voice incubator pipeline, runs the standard pipeline today
        end
    end
    loop while listening
        A->>H: VoiceAssistantAudio
    end
    H->>L: RUN_START
    H->>L: STT_VAD_END / STT_END (stop streaming)
    L->>P: stt_text
    H->>L: INTENT_START
    L->>P: thinking
    H->>L: INTENT_END (optional continue_conversation)
    H->>L: TTS_START
    L->>P: tts_text
    H->>L: TTS_END (reply URL)
    L->>P: tts_speaking
    Note over L: fetch and play the URL
    H->>L: RUN_END
    Note over L: playback ends
    L->>H: VoiceAssistantAnnounceFinished
    L->>P: tts_finished
    alt continue_conversation
        Note over L: wait continue_conversation_delay
        L->>H: VoiceAssistantRequest(start=True)
    else
        Note over L: unduck music
        L->>P: idle
    end
```

Notes on the flow:

- **Who starts a run.** The wake word (audio thread), a button press (`start_listening` command from a peripheral), or a follow-up conversation after a reply. Home Assistant decides when speech ends (voice activity detection) and ends the streaming with `STT_VAD_END` or `STT_END`. In the Second-verification pipeline a wake word starts differently, and a button press plays no sound and starts at once; a follow-up starts as in the standard pipeline.
- **Order in the Second-verification pipeline.** Home Assistant may send `RUN_START` before its verdict; the diagram shows the verdict first for readability. A rejected or timed out run ends there, the events Home Assistant still sends for it are ignored.
- **Early speech.** With `INTENT_PROGRESS` carrying `tts_start_streaming`, LVA starts playing the reply before `TTS_END`. Playback of the same reply is only started once.
- **No spoken reply.** If `RUN_END` arrives without any TTS playback, LVA finishes immediately and may play the pipeline ended sound.
- **Wake word protection.** While a pipeline run is active, including the TTS playback, wake words are ignored so the speaker output cannot trigger a new run.
- **Stop word.** The stop word is only active during TTS, announcements and a ringing timer, and stops playback locally without involving Home Assistant. See [behavior.md](../behavior.md#the-stop-word).
- **Announcements and timers** do not start a pipeline run. Home Assistant pushes them with `VoiceAssistantAnnounceRequest` and `VoiceAssistantTimerEventResponse`, and LVA plays the sounds itself. See [behavior.md](../behavior.md#announcements) and [behavior.md](../behavior.md#timers).
