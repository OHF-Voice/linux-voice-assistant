# Communication and Process Overview

This document explains who talks to whom in Linux Voice Assistant (LVA), over which interface, and in which order things happen during a voice request. It is the entry point; details live in the linked documents. The code is the source of truth: [`__main__.py`](../../linux_voice_assistant/__main__.py), [`api_server.py`](../../linux_voice_assistant/api_server.py), [`satellite.py`](../../linux_voice_assistant/satellite.py), [`pipeline/standard.py`](../../linux_voice_assistant/pipeline/standard.py), [`peripheral_api.py`](../../linux_voice_assistant/peripheral_api.py), [`zeroconf.py`](../../linux_voice_assistant/zeroconf.py) and [`network.py`](../../linux_voice_assistant/network.py).

## Interfaces at a glance

LVA is one process. It offers two network interfaces and uses two audio paths.

```mermaid
flowchart LR
    HA["Home Assistant<br/>(ESPHome integration, Assist)"]
    LVA["LVA process"]
    P["Peripherals<br/>(LEDs, buttons, displays)"]
    MIC["Microphone<br/>(PulseAudio / PipeWire)"]
    SPK["Speaker<br/>(libmpv)"]

    HA <-->|"ESPHome native API, TCP 6053<br/>protobuf, optional Noise encryption"| LVA
    HA -.->|"mDNS _esphomelib._tcp<br/>discovery"| LVA
    LVA <-->|"WebSocket API, TCP 6055<br/>JSON events and commands"| P
    MIC -->|"audio samples"| LVA
    LVA -->|"TTS, music, sounds"| SPK
    HA -.->|"HTTP media URLs<br/>(TTS, music), fetched by LVA"| LVA
```

| Interface | Direction | Purpose | Option | Details |
|-----------|-----------|---------|--------|---------|
| ESPHome native API (TCP `6053`) | Home Assistant ⇄ LVA | Voice pipeline, entities, timers, announcements, media player, wake word configuration | `--port` | below |
| mDNS (`_esphomelib._tcp`) | LVA → network | Lets Home Assistant discover the device | `--name`, `--network-interface` | below |
| Peripheral WebSocket API (TCP `6055`) | Peripheral ⇄ LVA | Visual state for LEDs/displays, button and volume input, extra entities | `--peripheral-host`, `--peripheral-port`, `--disable-peripheral-api` | [peripheral_api/readme.md](peripheral_api/readme.md) |
| Microphone capture | Sound server → LVA | Audio for wake word detection and speech to text | `--audio-input-device` | [audio_pipeline.md](audio_pipeline.md) |
| Media URLs over HTTP | Home Assistant server → LVA | TTS replies, music and announcement audio. LVA plays the URL, Home Assistant does not push audio data | | below |

## Network connections and firewall rules

Only the connections that cross the network matter for a firewall. The arrows point from the side that opens the connection to the side that listens.

```mermaid
flowchart LR
    subgraph HAH["Home Assistant host"]
        HA["Home Assistant"]
    end
    subgraph LVAH["LVA host"]
        LVA["LVA<br/>listens on 6053 and 6055"]
    end
    subgraph PER["Peripheral (same host or container, or another host)"]
        P["Peripheral script"]
    end

    HA -->|"TCP 6053<br/>ESPHome API"| LVA
    P -->|"TCP 6055<br/>WebSocket"| LVA
    LVA -->|"HTTP/HTTPS, port of the URL<br/>(HA: usually 8123)<br/>TTS, music, announcements, wake word models"| HA
    LVA <-.->|"UDP 5353 to 224.0.0.251<br/>mDNS multicast"| HA
```

| From | To | Protocol and port | Needed for | Required |
|------|----|-------------------|------------|----------|
| Home Assistant | LVA host | TCP `6053` (`--port`) | ESPHome API: voice pipeline, entities, timers | yes |
| LVA host | Home Assistant | HTTP/HTTPS, port from the URL Home Assistant sends (usually `8123`, or the external URL's port) | Fetching TTS replies, music, announcement audio and external wake word models | yes |
| LVA host and Home Assistant host | multicast `224.0.0.251` | UDP `5353` | mDNS discovery (`_esphomelib._tcp`) | only for automatic discovery |
| Peripheral | LVA host | TCP `6055` (`--peripheral-port`) | WebSocket API | only if peripherals are used from another host |

Notes:

- A connection that goes silent without being closed (for example after a Wi-Fi drop) is ended by TCP keepalive after about 10 s: probes start after 4 s without traffic, and the connection is dropped after 3 unanswered probes (2 s apart) or 10 s of unacknowledged data. This depends on the kernel accepting the socket options: LVA sets each one on its own and logs a warning with the ones it could not set, then the connection is closed later or not at all. The timings are fixed, there is no option for them.
- Whenever a Home Assistant client disconnects, and every 30 s as a fallback, LVA reads the IPv4 address of the network interface again. If it changed, the ESPHome listener moves and the new address is announced over mDNS. See [Connection to Home Assistant](../behavior.md#connection-to-home-assistant).
- The ESPHome API connection is opened by **Home Assistant**, so an inbound rule on the LVA host for `6053` is needed. LVA itself opens no outgoing connection for it.
- The media URLs are chosen by Home Assistant (internal/external URL setting). LVA must be able to reach exactly that address, otherwise the connection works but replies and music stay silent. Music can also point to other servers, so the target port is not always the Home Assistant port.
- Without mDNS (different VLAN, multicast blocked, or `--enable-zeroconf 0`), add the device manually in Home Assistant with the LVA host's IP address and port `6053`.
- The peripheral API has no authentication. It is bound to `127.0.0.1` by default; with `--peripheral-host 0.0.0.0` (needed for peripherals on another host) restrict `6055` to trusted hosts. Peripherals in Docker containers need to reach the host's port accordingly.
- Ports follow `--port` and `--peripheral-port`. In Docker the container usually uses host networking, so these are the ports on the host.

## Home Assistant: the ESPHome native API

LVA pretends to be an ESPHome device. Home Assistant connects **to** LVA (LVA is the server), so the ESPHome integration must be able to reach the LVA host on the configured port.

### Discovery and connection

1. LVA registers the service `<name>._esphomelib._tcp.local.` over mDNS with its port and MAC address (skipped with `--enable-zeroconf 0`). If an encryption key is configured, the service also advertises `api_encryption`, so Home Assistant asks for the key when adding the device.
2. Home Assistant connects over TCP. [`APIServer`](../../linux_voice_assistant/api_server.py) answers `HelloRequest`, `AuthenticationRequest`, `PingRequest` and `DisconnectRequest` on its own. Every other message goes to `VoiceSatelliteProtocol.handle_message()`.
3. Without an encryption key, frames are plaintext. With a key, the connection uses the ESPHome Noise handshake (`Noise_NNpsk0_25519_ChaChaPoly_SHA256`), and a client without or with a wrong key is rejected. See [API Encryption](../features.md#feature-api-encryption).
4. Home Assistant asks for `DeviceInfoRequest`, `ListEntitiesRequest` and `SubscribeStatesRequest` / `SubscribeHomeAssistantStatesRequest`. Every entity answers for itself (see [configuration.md](../configuration.md)), and the current states are replayed.
5. Home Assistant sends `VoiceAssistantConfigurationRequest` and LVA answers with the available and active wake words (at most 2 active). Home Assistant changes the selection with `VoiceAssistantSetConfiguration`. The result is stored in the preferences file.

Each Home Assistant connection gets its own protocol instance, but the settings, entities and players live in one shared state and survive reconnects. When the **last** connection closes, playback is stopped, except a ringing timer. See [behavior.md](../behavior.md#connection-to-home-assistant).

### Messages LVA receives and sends

| Message | Direction | Meaning |
|---------|-----------|---------|
| `VoiceAssistantRequest(start=True, wake_word_phrase, audio_settings)` | LVA → HA | Start a pipeline run. The phrase is empty after a button press; a continued conversation sends the phrase of the wake word that started the conversation. `audio_settings` always asks for no processing in Home Assistant (no noise suppression, no auto gain, volume multiplier 1.0), see [audio_pipeline.md](audio_pipeline.md) |
| `VoiceAssistantAudio(data, data2)` | LVA → HA | One chunk of microphone audio. `data2` is the unprocessed channel when two channels are captured. See [audio_pipeline.md](audio_pipeline.md) |
| `VoiceAssistantEventResponse` | HA → LVA | Progress of the run: `RUN_START`, `STT_*`, `INTENT_*`, `TTS_*`, `RUN_END`, `ERROR` |
| `VoiceAssistantAnnounceRequest` | HA → LVA | Play an announcement, optionally with a pre-announce sound and a follow-up conversation |
| `VoiceAssistantAnnounceFinished` | LVA → HA | Playback of a reply or announcement has ended |
| `VoiceAssistantTimerEventResponse` | HA → LVA | Timer started, updated, cancelled or finished. Applied to the timer list of LVA, see [behavior.md](../behavior.md#timers) |
| `HomeassistantActionRequest` (`timer_list.get_timers`, `wants_response`) / `HomeassistantActionResponse` | LVA → HA / HA → LVA | After `SubscribeHomeassistantServicesRequest` of a connection, LVA asks for its timer list and merges the answer ([`timers.py`](../../linux_voice_assistant/timers.py)). Home Assistant answers with the timers of this device only. Needs the ESPHome option *Allow the device to perform Home Assistant actions* |
| `GetTimeRequest` / `GetTimeResponse` | LVA → HA / HA → LVA | LVA asks for the time of Home Assistant after connecting and every 30 s, and compares its timers on it ([`home_assistant_time.py`](../../linux_voice_assistant/home_assistant_time.py)) |
| `MediaPlayerCommandRequest` | HA → LVA | Play, pause, stop, volume, mute and URL for music or announcements |
| `Switch`/`Number`/`Select`/`LightCommandRequest` | HA → LVA | Changes of the device page entities |
| state responses | LVA → HA | New entity state, sent to all connected clients |

Audio is only sent while a pipeline run is listening and the device is not muted. Nothing is sent before the wake word.

### How the wake word is named towards Home Assistant

LVA identifies a wake word in two ways, and Home Assistant uses them for different things:

| Name | Source | Sent where | Used for |
|------|--------|------------|----------|
| `id` | Id of the wake word: origin, engine and phrase (for example `Internal - MWW - Okay Nabu`). A wake word Home Assistant offers for download keeps the id it gets after the download | `VoiceAssistantConfigurationResponse` (`available_wake_words`, `active_wake_words`), `VoiceAssistantSetConfiguration` | Choosing which model is active in which slot |
| `wake_word` (the phrase) | Name in Home Assistant: the phrase for microWakeWord (`Okay Nabu`), the phrase with ` (OWW)` for openWakeWord, `Download from HA - <phrase>` for a download | `VoiceAssistantConfigurationResponse` (`available_wake_words`) and `VoiceAssistantRequest(wake_word_phrase)` | Naming the word that started a run |

- **The phrase starts a run.** LVA sends `wake_word_phrase` in `VoiceAssistantRequest`. It is the name of the wake word, for example `Okay Nabu`, the same text as in the wake word select.
- **Wake word audio (verification).** LVA reports `VoiceAssistantFeature.WAKE_WORD_AUDIO`. While Home Assistant subscribes with `VoiceAssistantSubscriptionFlag.WAKE_WORD_AUDIO` (in `SubscribeVoiceAssistantRequest.flags`, kept per connection; Home Assistant unsubscribes and subscribes again whenever it changes its mind) and *Second-verification* is chosen in the select *Voice pipeline*, the satellite uses the wake word verification pipeline (see [Voice pipelines](#voice-pipelines)), and a detection sends `VoiceAssistantRequest` with `wake_word_phrase`, `wake_word_id` (LVA's id, the same as `id` in `available_wake_words`), `wake_word_audio_bytes` / `wake_word_audio_bytes2` (size of the audio before the detection in `data` / `data2`), `wake_word_probability` and `wake_word_probability_cutoff`. The buffered audio follows at once, then the live audio, without waiting for the answer. Home Assistant answers with `WAKE_WORD_END` (accepted) or `WAKE_WORD_REJECTED`; without an answer within 2 s LVA sends `VoiceAssistantRequest(start=False)`. aioesphomeapi passes the audio fields to Home Assistant only if `wake_word_id` is set, so it is only set on such a run. ESPHome devices send the same fields; Home Assistant uses `wake_word_id` only to look up the phrase if `wake_word_phrase` is empty. See `linux_voice_assistant/wake_word_audio.py` and [behavior.md](../behavior.md#wake-word-verification-by-home-assistant).
- **Pipeline selection.** Home Assistant compares the phrase with the state of each wake word select entity of the satellite and runs the pipeline of the first match. An empty phrase (button press, announcement) runs the first pipeline. A follow-up conversation sends the phrase of the original wake word again.
- **Wake word verification by an app.** For a run with a phrase, Home Assistant passes it as `wake_word_phrase` in the `run-start` message to the Voice Support app. The app compares it with its own wake word ids after normalising both (lower case, `-` and spaces become `_`, other special characters are dropped). Its comparison is exact, so it recognises the plain microWakeWord phrases, but not an openWakeWord name with ` (OWW)`.
- **Why the phrase is the name.** Home Assistant builds the wake word select from the `wake_word` field and chooses the pipeline by comparing the phrase with the select, so both have to be the same text, and it keeps only one option per name. So microWakeWord gets the plain phrase, openWakeWord the suffix ` (OWW)`, and within one engine only one wake word per phrase is offered (custom, downloaded, internal). Home Assistant reads the list only on connect, so after a rename LVA closes the connection (see [behavior.md](../behavior.md), *Reloading the wake word list in Home Assistant*).

This description comes from reading the source of the Home Assistant `esphome` and `voice_support` integrations and of the Voice Support app. It was not tested against a running Voice Support app.

## Voice pipelines

A voice pipeline runs one conversation with Home Assistant: wake sound and listening, the events of the run, the spoken reply, announcements, follow-up questions, stopping and ducking. The satellite (`satellite.py`) only passes the messages of Home Assistant, the audio, mute and disconnects on to it. Callers outside (audio thread, peripheral APIs) use `satellite.pipeline`. Each pipeline is a complete module in [`pipeline/`](../../linux_voice_assistant/pipeline/) that implements `VoicePipeline` from `pipeline/interface.py`. The select *Voice pipeline* (`--voice-pipeline`, stored as `voice_pipeline` in the preferences) chooses one; `pipeline/choice.py` decides which one runs for the choice:

| Option | Module | Runs while | Differs from the standard pipeline |
|--------|--------|------------|------------------------------------|
| Standard (`standard`) | `pipeline/standard.py` (`StandardPipeline`) | Always when chosen, and whenever another option cannot run | – |
| Second-verification (`second_verification`) | `pipeline/wake_word_verification.py` (`WakeWordVerificationPipeline`) | `satellite.wake_word_audio_active`: chosen, Home Assistant subscribed with `VoiceAssistantSubscriptionFlag.WAKE_WORD_AUDIO`, not `--output-only` | Keeps the audio before a wake word in `handle_audio()`; `wakeup()` sends it with the start request, without wake sound and ducking; handles `WAKE_WORD_END`, `WAKE_WORD_REJECTED` and a 2 s timeout, see *Wake word audio* in [How the wake word is named towards Home Assistant](#how-the-wake-word-is-named-towards-home-assistant) above and [behavior.md](../behavior.md#wake-word-verification-by-home-assistant) |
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

- **Who starts a run.** The wake word (audio thread), a button press (`start_listening` command from a peripheral), or a follow-up conversation after a reply. Home Assistant decides when speech ends (voice activity detection) and ends the streaming with `STT_VAD_END` or `STT_END`. Only a wake word starts differently in the Second-verification pipeline; a button press and a follow-up start as in the standard pipeline.
- **Order in the Second-verification pipeline.** Home Assistant may send `RUN_START` before its verdict; the diagram shows the verdict first for readability. A rejected or timed out run ends there, the events Home Assistant still sends for it are ignored.
- **Early speech.** With `INTENT_PROGRESS` carrying `tts_start_streaming`, LVA starts playing the reply before `TTS_END`. Playback of the same reply is only started once.
- **No spoken reply.** If `RUN_END` arrives without any TTS playback, LVA finishes immediately and may play the pipeline ended sound.
- **Wake word protection.** While a pipeline run is active, including the TTS playback, wake words are ignored so the speaker output cannot trigger a new run.
- **Stop word.** The stop word is only active during TTS, announcements and a ringing timer, and stops playback locally without involving Home Assistant. See [behavior.md](../behavior.md#the-stop-word).
- **Announcements and timers** do not start a pipeline run. Home Assistant pushes them with `VoiceAssistantAnnounceRequest` and `VoiceAssistantTimerEventResponse`, and LVA plays the sounds itself. See [behavior.md](../behavior.md#announcements) and [behavior.md](../behavior.md#timers).

## Peripherals: the WebSocket API

LVA is the WebSocket **server** on port `6055`, a peripheral connects as a client. Messages are JSON:

- **Events** (LVA → peripheral) report what the assistant does: `wake_word_detected`, `listening`, `thinking`, `tts_speaking`, `idle`, timer and volume events. The latest state event is replayed as a `snapshot` when a peripheral connects.
- **Commands** (peripheral → LVA) control it: `start_listening`, `stop_pipeline`, volume, mute, and `register_*` commands that add a light, button or button lock entity to Home Assistant.

Because registered entities are announced to Home Assistant over the ESPHome API, LVA and version 1 peripherals exchange their status (`lva_status` event, `peripheral_status` command). LVA does not wait for peripherals at startup. When a peripheral reports `connected` (all `register_*` sent) while Home Assistant is connected and misses new entities, LVA closes the Home Assistant connection once so Home Assistant re-reads the entity list. See [v1.md](../peripheral_api/v1.md#status-handshake).

The full protocol, all event and command names and examples are in [peripheral_api/readme.md](../peripheral_api/readme.md).

## Startup order

1. Parse options, resolve network interface, name and MAC address, load the preferences file and the wake word models.
2. Create the shared state, then the peripheral API server (when not disabled).
3. Test-create the satellite protocol once, so initialization errors stop the start immediately, then bind the ESPHome server on `--port` (retrying up to 15 times if the address is in use).
4. Start the audio thread and the microphone watchdog, which ends the process when the audio thread waits too long for the microphone.
5. Register the mDNS service (skipped with `--enable-zeroconf 0`).
6. Start the peripheral API and send the `zeroconf` event (`getting_started`) and `lva_status` (`starting`). The ESPHome server already accepts connections since step 3.
7. Send `lva_status` (`started`) unless Home Assistant is already connected. From now on every client disconnect and a 30 s timer check the interface address (see above).

## Threads

| Context | Runs |
|---------|------|
| asyncio event loop (main thread) | ESPHome server, peripheral WebSocket server, mDNS, handling of Home Assistant messages, microphone watchdog |
| audio thread | microphone capture, WebRTC processing, wake and stop word detection, sending audio chunks |
| libmpv threads | playback end callbacks, which continue the flow after a sound, reply or timer ends |

Messages from other threads are handed to the event loop, so the socket is only written from one place. Event handling for peripherals follows the same rule.

## Related documents

| Document | Contents |
|----------|----------|
| [audio_pipeline.md](audio_pipeline.md) | Microphone to Home Assistant, in detail |
| [behavior.md](../behavior.md) | What the user experiences in each situation |
| [configuration.md](../configuration.md) | Entities on the Home Assistant device page |
| [peripheral_api/readme.md](../peripheral_api/readme.md) | WebSocket protocol for peripheral authors |
| [debugging.md](../debugging.md) | Troubleshooting audio and container sockets |
