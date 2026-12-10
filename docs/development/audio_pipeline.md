# Audio Input Pipeline

This document follows a microphone sample from the sound card to the Home Assistant (HA) connection. It describes what the code does today. The code is the source of truth: [`process_audio()`](../../linux_voice_assistant/__main__.py), [`_float_to_pcm16()`](../../linux_voice_assistant/__main__.py), [`webrtc.py`](../../linux_voice_assistant/webrtc.py), `handle_audio()` and `wakeup()` of the voice pipeline in use, reached through `satellite.pipeline` of the satellite in [`satellite.py`](../../linux_voice_assistant/satellite.py): the standard pipeline in [`pipeline/standard.py`](../../linux_voice_assistant/pipeline/standard.py), or the wake word verification pipeline in [`pipeline/wake_word_verification.py`](../../linux_voice_assistant/pipeline/wake_word_verification.py) while Home Assistant verifies wake words (see [pipelines.md](pipelines.md)), and `APIServer.send_messages()` in [`api_server.py`](../../linux_voice_assistant/api_server.py).

## Overview

Data formats are written on the arrows. "Audio thread" and "event loop" mark the thread boundary: everything up to `send_messages()` runs on the audio thread, only the final socket write is handed to the asyncio event loop.

```mermaid
flowchart TD
    subgraph AT["Audio thread (process_audio)"]
        A["Sound card / PulseAudio / PipeWire<br/>system capture level"] -->|"server converts to 16 kHz, N channels"| B["soundcard recorder<br/>fixed format: float32 (32 bit)"]
        B -->|"float32 array, 1024 x N, range -1..1"| C["_float_to_pcm16 per channel<br/>Mic Volume scalar 0.1..1.0, clip"]
        C -->|"int16 bytes, 2048 B per channel"| D{"AGC or NS > 0?"}
        D -- no --> F["audio_chunk = channel 0"]
        D -- yes --> E["WebRTCProcessor, channel 0 only<br/>10 ms frames, AGC + noise suppression"]
        E -->|"empty while buffering"| X["skip block"]
        E -->|"int16 bytes, variable length"| F
        F --> G["handle_audio"]
        F --> H["Wake word / stop word detection"]
        G -->|"only if _is_streaming_audio and not muted"| I["VoiceAssistantAudio<br/>data + optional data2"]
        H -->|"wake word fired"| L["wakeup: VoiceAssistantRequest start=True"]
        L -.->|"sets _is_streaming_audio"| G
        H -->|"stop word, only while active"| M["satellite.stop"]
        I --> J["send_messages"]
    end
    subgraph EL["asyncio event loop"]
        J -->|"call_soon_threadsafe"| K["ESPHome TCP connection to HA"]
    end
```

Nothing is buffered before streaming starts: audio is only sent from the moment `_is_streaming_audio` is set (right after a wake word when `listen_during_wake_sound` is enabled, or after the wake sound otherwise; for a button start after the start-listening sound, or at once while HA verifies wake words). HA events such as `STT_VAD_END` arrive on the event loop and clear the flag again.

The same flow as plain text:

```
 Microphone / sound card
        |  system capture level (PulseAudio / PipeWire / ALSA)
        |  audio server converts to 16 kHz, N channels
 ===== AUDIO THREAD (process_audio) =================================
        v
 +--------------------------------------------+
 | soundcard recorder                         |
 | fixed format: float32 (32 bit)             |
 | 16 kHz sample rate, block = 1024 samples   |
 +--------------------------------------------+
        |  float32 array (1024 x N), range -1..1
        |  N = 1 or 2 channels
        v
 +--------------------------------------------+
 | _float_to_pcm16 (per channel)              |
 | x mic_vol_scalar (0.1 .. 1.0), clip, int16 |
 +--------------------------------------------+
        |  int16 bytes, 2048 B per channel
        |  channel_chunks[0] = mic
        |  channel_chunks[1] = reference (if N = 2)
        v
   AGC > 0 or NS > 0 ?
     |no                        |yes
     |                          v
     |            +------------------------------+
     |            | WebRTCProcessor (ch 0 only)  |
     |            | 10 ms frames (320 bytes)     |
     |            | AGC + noise suppression      |
     |            +------------------------------+
     |                          |
     |                 empty (buffering)? --yes--> skip block
     |                          |no  int16 bytes, variable length
     v                          v
 audio_chunk = channel 0 (processed if WebRTC active)
        |
        v
   state.satellite exists? --no--> skip block
        |yes
        +--------------------------+------------------------------+
        |                          |                              |
        v                          v                              v
 handle_audio()            wake word models              stop word model
        |                  (slot 0 / slot 1)             (only while
        |                          |                      requested)
 _is_streaming_audio               | fired, not muted,            |
 and not muted?                    | refractory passed            v
        |yes                       v                       handle_detection()
        v                   satellite.pipeline.wakeup()
 VoiceAssistantAudio               |
 data  = audio_chunk               v
 data2 = unprocessed ch 0   VoiceAssistantRequest(start=True)
         or none (N = 1)           |
                                   +--> _is_streaming_audio = True
        |
        v
 send_messages()
        |  call_soon_threadsafe
 ===== ASYNCIO EVENT LOOP ===========================================
        v
 ESPHome TCP connection --> Home Assistant (STT)
```

Everything from capture to `send_messages()` runs on one thread, the audio thread started in `main()` (`process_audio`). Only the final write is handed over to the asyncio event loop.

## Stages

### 1. Capture

| Item | Value |
|------|-------|
| Library | `soundcard`, `mic.recorder(samplerate=16000, channels=N, blocksize=B)` |
| Device | `--audio-input-device` (name or a part of it), otherwise the default input of PulseAudio/PipeWire at startup |
| Sample rate | fixed 16 kHz |
| Channels `N` | `--audio-input-channels` (1 or 2, default 1) |
| Block size `B` | `--audio-input-block-size` (default 1024 samples, 64 ms at 16 kHz) |
| Sample format | float32 (32 bit) in the range [-1, 1], shape `(B, N)` |

Channel 0 is the microphone. Channel 1, when present, is a reference signal for AEC (for example the speaker feed of a hardware echo canceller). It is captured but not streamed to Home Assistant; what is streamed does not depend on `N`. The system capture level set in PulseAudio/PipeWire/ALSA is applied before LVA sees any sample. See [`features.md`](../features.md#acoustic-echo-cancellation) for system-level echo cancellation.

The float32 format is fixed in `soundcard` (version 0.4.6, PulseAudio backend: `PA_SAMPLE_FLOAT32LE`) and cannot be configured. The audio server (PulseAudio or PipeWire) converts whatever the device delivers to 16 kHz, `N` channels and float32. The real bit depth of the sound card is therefore decided by the audio server and the hardware. A float32 stream does not add resolution if the source only has 16 bit.

`record()` blocks until a full block is available, so the loop is paced by the sound card.

### 2. Software volume and PCM conversion

`mic_vol_scalar = max(0.1, min(1.0, state.mic_volume / 100.0))` is recalculated for every block. It can only attenuate, never amplify. Each channel goes through `_float_to_pcm16()`:

1. multiply by the scalar,
2. clip to [-1, 1],
3. scale by 32767,
4. convert to little-endian int16 bytes.

The result is `channel_chunks`, one `bytes` object per channel, each `B * 2` bytes (2048 bytes for the default block size).

`state.mic_volume` is the Home Assistant entity "Mic Volume" (0 to 100, `--mic-volume`, persisted in the preferences). Values from 0 to 10 all give the same 0.1 factor.

### 3. Optional WebRTC processing (channel 0 only)

`audio_chunk` starts as channel 0. `audio_chunk_unprocessed` keeps the same bytes before any WebRTC step.

If `preferences.mic_auto_gain > 0` or `preferences.mic_noise_suppression > 0`, the chunk goes through `WebRTCProcessor`:

- `mic_auto_gain` is the "Mic Gain" entity, values 0 to 31, passed as the AGC level. This is not the same as Mic Volume.
- `mic_noise_suppression` is the "Mic Noise Suppression" select, 0 (Off) to 4 (Max).
- The processor works on 10 ms frames (320 bytes). Input is buffered, whole frames are processed, and the result can be shorter than the input or empty (`b""`). On an empty result the loop skips the block (`continue`), including wake word detection.
- Because of the buffering, processed chunk sizes vary from block to block (for 2048-byte input: 1920 bytes now, the 128-byte remainder is carried over).
- Changing the settings in HA re-creates the `AudioProcessor` (`update_settings`).

`webrtc_active` records whether this step ran.

### 4. Gate: satellite must exist

If `state.satellite` is `None`, the block is dropped. This is the case before the first HA connection has created a `VoiceSatelliteProtocol`.

### 5. Wake word model refresh

If no models are loaded, or `state.wake_words_changed` is set, the loop rebuilds `wake_words` from `state.wake_words` filtered by `state.active_wake_words`. It also:

- picks the threshold per slot (preference override or the model's `probability_cutoff`),
- syncs the sensitivity entities and pushes their values to HA,
- creates `MicroWakeWordFeatures` and, if an openWakeWord model is active, `OpenWakeWordFeatures`.

### 6. Streaming to Home Assistant

`handle_audio(audio_chunk, audio_chunk_2)` is called for every block that reaches this point. Which second stream is attached:

| Situation | `audio_chunk` (`data`) | `audio_chunk_2` (`data2`) |
|-----------|------------------------|---------------------------|
| any | channel 0 (processed if WebRTC is active) | channel 1 before any WebRTC processing |

`data2` is only sent if the installed `aioesphomeapi` knows the field (`_HAS_AUDIO_DATA2`). See "How Home Assistant and aioesphomeapi treat `data2`" below for what HA does with it.

`handle_audio()` returns immediately unless `_is_streaming_audio` is true and the device is not muted. Otherwise it sends one `VoiceAssistantAudio` message through `send_messages()`.

`send_messages()` serializes the protobuf message, wraps it in the ESPHome plaintext frame and calls the transport's `writelines`. Because this runs on the audio thread, it schedules the write with `loop.call_soon_threadsafe()`.

Audio flows to HA only between a wake word (or a manual start) and the end of speech. `_is_streaming_audio` is set to true when `VoiceAssistantRequest(start=True, wake_word_phrase=...)` is sent. It is set to false by HA's `STT_VAD_END` / `STT_END` events (see "Voice pipeline state" in `CLAUDE.md`).

#### Who decides when streaming stops (VAD)

LVA has no voice activity detection (VAD) of its own. While `_is_streaming_audio` is true, every block is sent, including silence and noise. Speech detection runs in Home Assistant on the received audio and is reported back as pipeline events (`VoiceAssistantEventResponse`, handled in `handle_voice_event()`):

| Event from HA | LVA reaction |
|---------------|--------------|
| `STT_VAD_START` | Only logged. Streaming already runs. |
| `STT_VAD_END` | `_is_streaming_audio = False`, streaming stops. |
| `STT_END` | `_is_streaming_audio = False`. The transcript is emitted as `stt_text` to peripherals. |
| `RUN_END` | `_is_streaming_audio = False` as a safety net, for example if no speech was detected. |

Audio is sent in these windows only:

- From the wake word (after the wake sound, or immediately with `--listen-during-wake-sound`) until HA ends the speech.
- While Home Assistant verifies wake words: from the detection, starting with the last 1.5 s before it (see below), until HA ends the speech, rejects the wake word, or gives no verdict within 2 s.
- From a button start (`start_listening()`) until HA ends the speech.
- During a continued conversation, from the end of the settle delay until HA ends the speech.

Outside these windows nothing is sent. Wake word and stop word detection run locally on every block and send no audio to HA. Muting also stops the stream immediately.

#### Wake word audio

While Home Assistant asks for wake word audio and *Second-verification* is chosen in the select *Voice pipeline* (`satellite.wake_word_audio_active`), the satellite uses the wake word verification pipeline ([`pipeline/wake_word_verification.py`](../../linux_voice_assistant/pipeline/wake_word_verification.py)), changed only between conversations. Its `handle_audio()`, which `process_audio()` calls for every block before the wake words see it, keeps the blocks of both channels in a buffer (`buffer_wake_word_audio()` in `wake_word_audio.py`, at least 1.5 s plus one block). The buffer pauses while muted or while a conversation runs, and starts empty when it resumes or when the satellite changes to this pipeline. On a detection the block with the detection is already in the buffer. `wakeup()` cuts each channel to its last 1.5 s on its own (`data` can be a few milliseconds shorter while WebRTC holds back part of a frame), sends the start request with the size per channel and then the audio, split into messages that carry both channels. The level of both channels (peak and RMS in dBFS) is logged at debug level, to find out whether `data2` is loud enough for the verification (the Voice PE amplifies its unprocessed channel by 16 for it).

If nobody speaks, LVA keeps sending until HA's own speech timeout ends the run. That timeout is not configurable in LVA.

### 7. Wake word and stop word detection (same loop, same chunk)

After `handle_audio()`, the processed `audio_chunk` feeds the detectors:

1. `MicroWakeWordFeatures.process_streaming()` (and the openWakeWord equivalent) turns the PCM into feature windows.
2. Each active wake word model evaluates the windows against its threshold of its slot (slot 0 uses `wake_word_1_threshold`, slot 1 `wake_word_2_threshold`). The models only run while no voice pipeline is active (`satellite.pipeline.active`). They are reset when detection resumes. See `linux_voice_assistant/wake_word/detection.py`.
3. If a model fires, the device is not muted and the optional refractory time (`state.refractory_seconds`, default 0 = off, counted from the last accepted detection) has passed, `satellite.pipeline.wakeup(wake_word)` runs. A detection inside the refractory time is discarded and logged at debug level.
4. The stop word model runs on every block to keep its state correct. It only acts if something has requested it in `state.stop_word_requests` (a reply, an announcement or a ringing timer) and the device is not muted. Then `StopWordRequests.handle_detection()` tells every requester, and each one stops what it requested the stop word for (the satellite cuts off the reply or announcement with `stop_listening()`, the timer alarm stops the ringing timers).

`wakeup()` returns early when muted or when a pipeline is already active. Otherwise it ducks music, plays the wake sound and sends `VoiceAssistantRequest(start=True)`. With `listen_during_wake_sound` the request is sent right away; otherwise after the wake sound has finished. This is what turns streaming on in step 6. While Home Assistant verifies wake words, `wakeup()` of the wake word verification pipeline instead sends the request with the wake word audio at once, without wake sound and without ducking (see "Wake word audio" above).

Every start request carries `audio_settings` with `noise_suppression_level = 0`, `auto_gain = 0` and `volume_multiplier = 1.0` (`_pipeline_start_request()` in [`pipeline/standard.py`](../../linux_voice_assistant/pipeline/standard.py)). Home Assistant applies these settings to the audio it receives: since home-assistant/core#190096 (first in 2026.12.0b0) it multiplies every sample by `volume_multiplier` when it is not 1.0. Without the field, protobuf delivers its default `0.0` and Home Assistant receives only silence. The values are fixed because LVA does its own processing (Mic Volume, WebRTC) and Home Assistant must not process the audio a second time.

The wake word runs on the same audio as the stream. Attenuation from Mic Volume and the WebRTC result therefore also change detection.

## How Home Assistant and aioesphomeapi treat `data2`

**Status: derived from reading the code, not reproduced on a running system.** Sources: the `aioesphomeapi` repository (`origin/main`, 46.22.0; the version LVA pins in `pyproject.toml` also contains the `data2` field and the `MULTI_CHANNEL_AUDIO` flag) and Home Assistant Core (`homeassistant/components/esphome/assist_satellite.py`, `stt/models.py`, `wyoming/stt.py`, `cloud/stt.py`; commit not recorded). Behavior may differ in other Home Assistant versions.

**Protocol (aioesphomeapi)**

- `VoiceAssistantAudio` has the fields `data = 1`, `end = 2` and `data2 = 3`.
- `VoiceAssistantFeature.MULTI_CHANNEL_AUDIO` is bit 6 (`1 << 6`). Older releases do not have the `data2` field or this flag, which is why LVA checks the protobuf descriptor (`_HAS_AUDIO_DATA2`). The `aioesphomeapi` version is pinned in `pyproject.toml`.

**Audio format expected by Home Assistant**

- The satellite pipeline is started with a fixed STT format: WAV/PCM, 16 bit, 16 kHz, mono. This matches what LVA sends in `data`.
- The STT engine is chosen in the Home Assistant pipeline and is independent of LVA. Speech-to-Phrase and Whisper are Wyoming engines, the Home Assistant Cloud is a separate STT integration.

**Channel selection**

1. If the satellite advertises `MULTI_CHANNEL_AUDIO`, Home Assistant starts with channel 0 (`data`) for each pipeline run.
2. At `STT_START` it looks at the engine's `audio_processing` information. If the engine reports `prefers_auto_gain_enabled = False` **and** `prefers_noise_reduction_enabled = False`, Home Assistant switches to channel 1 (`data2`) for the rest of that run.
3. Home Assistant describes `data2` as "non-enhanced audio", so it treats it as the unprocessed microphone signal.
4. Since home-assistant/core#189485, a run that starts at speech-to-text, which is every run of LVA because LVA detects the wake word itself, gets its channel once at the start of the run, by the same rule, because wake word audio arrives before `STT_START`. Home Assistant verifies the wake word on that channel and takes the size of the wake word audio from `wake_word_audio_bytes` or `wake_word_audio_bytes2` accordingly.

The Home Assistant Cloud STT reports both preferences as `False`. Wyoming engines report what their `info` message contains. The Speech-to-Phrase source does not set these fields.

**Consequence for LVA**

LVA always advertises `MULTI_CHANNEL_AUDIO` (unless output only), independent of `audio_input_channels`. `data2` always carries the microphone (channel 0) before any WebRTC gain or noise suppression, which is what Home Assistant expects as "non-enhanced audio". Without WebRTC, `data` and `data2` are identical. System-level processing such as echo cancellation in PulseAudio/PipeWire happens before LVA reads the samples and therefore is also contained in `data2`.

This is derived from the code and has not been reproduced on a running system. Whether it triggers depends on the `prefers_*` values of the STT engine in use.

## `_float_to_pcm16`, AGC and `WebRTCProcessor`

These are three different stages of the same chain. `_float_to_pcm16` is not an AGC.

| | `_float_to_pcm16` | AGC | `WebRTCProcessor` |
|---|---|---|---|
| **What it is** | Helper function in `__main__.py` | One of two functions of the WebRTC audio processor | Class in `webrtc.py` wrapping the `AudioProcessor` from `webrtc_noise_gain` |
| **Purpose** | Convert format: float32 (-1 to 1) to int16 PCM bytes | Adjust the level automatically so quiet speech gets louder and loud speech quieter | Frame wrapper: buffers input, calls `Process10ms` per 10 ms frame, joins the results |
| **Level change** | Only through the scalar (0.1 to 1.0), so at most quieter, plus clipping | Dynamic, can amplify and attenuate | None itself, the effect comes from AGC and NS |
| **Setting** | Mic Volume (`mic_volume`) | Mic Gain (`mic_auto_gain`), 0 to 31, 0 = off | AGC level and NS level (`mic_noise_suppression`, 0 to 4) |
| **Runs** | Always, for every channel | Only if gain or NS is greater than 0 | Only if gain or NS is greater than 0, channel 0 only |

Order in the code:

1. `_float_to_pcm16` converts the samples and applies the fixed Mic Volume scalar.
2. If enabled, `WebRTCProcessor` processes the result. AGC (level) and noise suppression (noise) work inside it.

Mic Volume is a fixed control that only attenuates, the AGC keeps adjusting. Because the scalar is applied before WebRTC, the AGC already sees the attenuated signal. What the individual AGC levels do is defined in the `webrtc_noise_gain` library, not in LVA.

### Why `_float_to_pcm16` is needed although an AGC exists

The AGC does not replace it:

1. **Format conversion:** `soundcard` delivers float32 in the range -1 to 1. Everything downstream expects int16 PCM bytes: WebRTC (`Process10ms` takes bytes), the wake word models and `VoiceAssistantAudio` sent to Home Assistant. The AGC only receives its input from this function.
2. **The AGC is optional:** It only runs if gain or NS is greater than 0. With the default values (both 0) WebRTC is skipped entirely and `_float_to_pcm16` is the only stage.
3. **The AGC only handles channel 0:** Channel 1 (the AEC reference, never streamed) never goes through WebRTC.

The Mic Volume scalar only lives in the same function by convenience. The conversion would still be required with a scalar of 1.0. The scalar is merely a fixed, predictable control that can be set from Home Assistant. It only attenuates. For the basic input level, the system capture level (PulseAudio/PipeWire/ALSA) is usually the better place, because it acts before LVA reads the samples and can amplify.

## Timing summary

| Quantity | Value |
|----------|-------|
| Block duration (default) | 64 ms (1024 samples at 16 kHz) |
| Bytes per block and channel | 2048 |
| WebRTC frame | 10 ms, 320 bytes |
| Messages to HA | one `VoiceAssistantAudio` per block while streaming |

## Settings that affect this path

| Setting | Where | Effect |
|---------|-------|--------|
| `--audio-input-device`, `--audio-input-channels`, `--audio-input-block-size` | CLI / env | Capture parameters |
| Mic Volume (`--mic-volume`) | HA entity, preferences | Software attenuation, 0.1 to 1.0 |
| Mic Gain (`--mic-auto-gain`) | HA entity, preferences | WebRTC AGC level |
| Mic Noise Suppression (`--mic-noise-suppression`) | HA entity, preferences | WebRTC NS level |
| Mute switch | HA entity | Stops streaming and wake word activation |
| Wake word and stop word sensitivity | HA entities | Detection thresholds |

## Things to be aware of

- With WebRTC active, `data` and `data2` come from the same microphone block but can have different lengths, because only `data` goes through the 10 ms framing buffer.
- When WebRTC returns no data for a block, that block is skipped entirely, including wake word detection.
- Latency: one block is 64 ms, and a block is only sent once it is complete. This is the lower bound for the delay until the first audio packet. Capture buffering in the audio server, WebRTC framing and the network add to it. No measured values exist for this document.
