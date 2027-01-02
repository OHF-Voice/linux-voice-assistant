# Voice Incubator satellite mode (experimental)

> **Experimental, branch `voice-incubator`.** Requires the [Voice Incubator app](https://github.com/OHF-Voice/voice-incubator) to be of any use.
> Docker image: `ghcr.io/ohf-voice/linux-voice-assistant:incubator`. Off by default. Nothing here has been tested against the real Voice Incubator app or
> with real microphone/speaker hardware yet, see [Status](#status).

LVA can run as a satellite of the [Voice Incubator](https://github.com/OHF-Voice/voice-incubator) app instead of as an ESPHome voice
satellite of Home Assistant. The two architectures differ so much that the Voice Incubator mode is **not** a variant of the Assist
pipeline: it has its own server, its own call lifecycle and its own playback path. It only reuses what is independent of Assist
(microphone capture, wake word engines, ducking, peripherals, Sendspin).

Home Assistant stays connected over ESPHome, but with a reduced device: **no Assist satellite** (`voice_assistant_feature_flags` is 0), only the
media player, the microphone settings with the mute switch, the audio settings (duck volume reduction, output devices) and the entities that
peripherals register (LED light, button press sensor, button lock). Everything that belongs to the conversation is in the app. The same device
(name, MAC address) is used in both modes, entity names and object ids are identical where an entity exists in both, so Home Assistant keeps
its entities when the mode is switched.

The sources this design was derived from (read at these commits, not from memory):

| Source | Commit | What for |
|---|---|---|
| `OHF-Voice/firmware-voice-incubator` `PROTOCOL.md`, `components/voice_incubator/`, `devices/voice-pe.yaml` | `4769443` (2026-12-17) | The protocol and the reference satellite |
| `OHF-Voice/voice-incubator` `voice_incubator/protocol.py`, `server.py`, `discover.py`, `wake_words.py`, `wake.yaml`, `DESIGN.md`, `CHANGELOG.md` | `d4f2f15` (2026-12-29) | What the app really does with a satellite |
| `OHF-Voice/app-voice-incubator` | `ed85d18` (2026-12-28) | Home Assistant add-on wrapper only, no protocol code |

The older `voice-labs.yaml` firmware (protocol 1) is not used as a reference.

## 1. The existing LVA architecture (what matters here)

| Area | How it works today | Independent of Assist? |
|---|---|---|
| Capture | `process_audio()` thread in `__main__.py`: `ReconnectingRecorder` (soundcard) at **16 kHz**, blocks of `--audio-input-block-size` (1024 frames = 64 ms), channel 0 to int16, mic volume, optional WebRTC gain/noise suppression. Hands each chunk to `satellite.pipeline.handle_audio()` | Capture: yes. The hand-over: no, it goes through `state.satellite` |
| Wake words | microWakeWord / openWakeWord, `wake_word/detection.py` (`gate_wake_words()`, `process_wake_words()`, refractory time), slots and thresholds from the preferences | Yes (pure functions), only the call site in `process_audio()` knows `state.satellite` |
| Stop word | `stop_word.py`: `StopWordRequests` (owners), model runs only while someone requested it | Yes |
| Assist | `VoiceSatelliteProtocol` (one per HA connection, ESPHome API :6053) owns a `StandardPipeline`: wake sound, `VoiceAssistantRequest`, HA events, TTS **URLs** | No |
| Playback | Three `MpvMediaPlayer`s (`music`, `tts`, `alarm`) built around **URL playlists** with `end-file` callbacks and a duck factor | URL-centric: not suited to a raw PCM stream |
| Ducking | `ServerState.duck_music()/unduck_music()` with owners, also reaches Sendspin | Yes |
| Peripherals | `peripheral_api/` (v1 frozen, v2), `emit_event_sync()` is thread-safe. Commands reach the pipeline through `state.satellite` | Events: yes. Commands: through `state.satellite` |
| Music | `MediaPlayerEntity` (an HA entity), `SendspinPlayer` (control socket), `PulseStreamDucker` | Sendspin: yes. The HA media player entity: no |
| Config | argparse in `__main__.py` -> `docker-entrypoint.sh` -> `.env.example` -> systemd doc -> `docs/configuration.md`. State in `preferences.json` | Yes |
| Lifecycle | `main()`: resolve network/MAC/name -> microphone -> wake words -> `ServerState` -> peripheral API -> ESPHome server -> audio thread -> mDNS -> `serve_forever()` | Mixed |

Ports: ESPHome API `6053`, peripheral API `6055` (bound to `127.0.0.1` by default).

## 2. Assist pipeline compared with the Voice Incubator

| | Assist (ESPHome) | Voice Incubator |
|---|---|---|
| Who connects | Home Assistant connects to LVA (:6053), one `VoiceSatelliteProtocol` per connection | The app connects to LVA, **one app at a time** |
| Transport | ESPHome native API, protobuf | Own binary framing: type (1 byte) + length (2 bytes, big endian, max 4096) + payload, JSON or raw PCM |
| Discovery | `_esphomelib._tcp` | `_voice-incubator._tcp`, TXT `mac`, `protocol` |
| Wake word | Local, HA may add a second check with `second_verification` (#509) | Local detection, **the app checks again** on the pre-roll |
| Audio to the server | After the wake sound, until HA's VAD ends it | `CALL_START`, then **1.5 s pre-roll ending at the detection**, then live audio, until the app says `HANGUP` |
| Endpointing / STT / intent / TTS | Home Assistant | The app. LVA has no VAD in this mode |
| Reply | A URL, played by mpv | **Raw PCM** (`AUDIO_OUT`), paced by TCP backpressure, `PLAYBACK_DRAINED` when played |
| Follow-up question | `continue_conversation` | `HANGUP` with `listen`, the satellite opens `CALL_START follow_up` at once |
| Timers, alarms, announcements, intercom | HA timers, HA announce | The app (it streams the alarm sound; events say what to show) |
| Entities in HA | Many (mute, volume, sensitivities, ...) | None from LVA. The app's integration creates a device per satellite |

The existing way to use Voice Incubator **without** this work is to keep LVA as it is and pick the app's Wyoming STT/TTS/conversation
agent in a Home Assistant voice assistant. That gives the app's recognition, but not what needs the direct connection: second-stage
wake word check, speaker identification, timers and alarms on the satellite, announcements, intercom, night mode.

## 3. Proposed module structure

Everything new lives in `linux_voice_assistant/incubator/`. Nothing in it imports `pipeline/` or `satellite.py`. Only `home_assistant.py` and `controls.py` use the ESPHome API, for the reduced device that Home Assistant sees.

| Module | Responsibility | Pure? |
|---|---|---|
| `protocol.py` | Message types, `FrameDecoder` (partial reads, several frames per read, bad lengths), frame encoders, `HELLO` builder, parsers for `HANGUP`, `EVENT`, `CONFIG` | Yes, no sockets, no threads |
| `preroll.py` | `PreRollBuffer`: the last N bytes of audio, thread-safe | Yes |
| `detection.py` | A `DetectionResult` as the `CALL_START` fields (name, 0-255 probability and cutoff) | Yes |
| `call.py` | Decisions of the call lifecycle (may a call start, does a hang-up reopen the microphone, may the output rate change) | Yes |
| `events.py` | App `EVENT` -> LVA peripheral events | Yes |
| `playback.py` | `PcmPlayer` (bounded buffer, worker thread, discard, drain signal) and `SoundcardSink` (the only part that touches the sound server). A `PcmSink` protocol in between | Sink: no |
| `discovery.py` | mDNS announcement | No |
| `satellite.py` | `IncubatorSatellite`: the TCP server, one connection, frame dispatch, the call state machine, glue to playback/peripherals/ducking | No |
| `options.py` | Checks the command line options of the mode, `check_ports()` (the three ports must differ) | Yes |
| `home_assistant.py` | `HomeAssistantLink(APIServer)`: the reduced ESPHome device (media player, microphone and audio settings, entities of peripherals), one instance per connection of Home Assistant | No |
| `controls.py` | `IncubatorControls`: stands in for the connection to Home Assistant towards the frozen peripheral API (`state.satellite`): start/stop call, mute, `send_messages()`, registration of the peripheral entities, reconnect of Home Assistant. Stateless | No |
| `runtime.py` | `run_incubator()`: the replacement of the ESPHome server block of `main()` (bind with retries for the satellite and the ESPHome server, audio thread, both mDNS services, Sendspin, system volume, status events, shutdown) | No |

Shared components that have to change, and nothing else:

| File | Change | Behavior when the mode is off |
|---|---|---|
| `voice_frontend.py` (new) | `VoiceFrontend` protocol (`active`, `handle_audio()`, `wakeup()`) and `voice_frontend(state)`: the incubator if it runs, else `satellite.pipeline`, else None | Returns exactly what `process_audio()` used |
| `__main__.py` `process_audio()` | Uses `voice_frontend(state)` instead of `state.satellite.pipeline` in 4 places | Unchanged |
| `__main__.py` `main()` | New options, one early branch that calls the incubator runtime instead of the ESPHome server block, and `_start_audio()` (the lines that started the audio thread and watchdog, moved into a function that both paths call) | Branch not taken |
| `models.py` | `ServerState.incubator: Optional[IncubatorSatellite] = None`, and the type of `ServerState.satellite` admits `IncubatorControls` | None |
| `zeroconf.py` | `HomeAssistantZeroconf.close()` | Unused |
| `docker-entrypoint.sh`, `.env.example`, `docs/*` | The documented checklist for new options | Options unset |

The ESPHome code path of the normal mode is not edited, so with `--enable-incubator 0` (the default) no new service starts, no port is bound, no mDNS
record is announced, and `soundcard` is not asked for an output.

### Threads

```
audio thread (process_audio)            event loop (asyncio)                    playback thread
  handle_audio(chunk) ───────────────►  append to pre-roll (lock)
  wakeup(word, detection)               ─ snapshot pre-roll at the detection
     └─ call_soon_threadsafe ─────────► begin call: CALL_START, pre-roll, then live AUDIO_IN
  handle_audio(chunk) (call open) ────► write AUDIO_IN (dropped when the write buffer is over 64 KB)
                                        read socket ─► FrameDecoder ─► dispatch
                                        AUDIO_OUT ──► PcmPlayer.write() (awaits when full = TCP backpressure) ──► sink.write()
                                        drained ◄─────────────────────────────────────────── after the audio was played
```

All state of a call changes on the event loop. The audio thread only appends to the pre-roll, reads one flag and schedules callbacks
(they run in order, so the pre-roll always arrives before the live audio). The capture thread never waits for the network.

## 4. What is reused, what is replaced

**Reused unchanged:** `ReconnectingRecorder` and the capture loop, WebRTC processing, `load_wake_models`, `gate_wake_words`,
`process_wake_words`, wake word preferences and sensitivities, `StopWordRequests`/`process_stop_word` (Phase 2/3), `ServerState.duck_music()`
and Sendspin, `emit_event_sync()` and both peripheral APIs, `apply_keepalive()`, `apply_volume()`/`system_volume`, `startup_paths`,
`resolve_mac_address`.

**Not usable as they are:**

| Component | Why | Instead |
|---|---|---|
| `MpvMediaPlayer` / `LibMpvPlayer` | Built for URL playlists and `end-file` callbacks. The app sends raw PCM. mpv could read PCM through a Python stream callback (`python://`), which would give exact drain and flush, but it means extending a component marked "extra care" | `PcmSink` + `SoundcardSink` (soundcard is already a dependency, PulseAudio/PipeWire). An mpv-backed sink can be added later behind the same protocol |
| `VoiceSatelliteProtocol`, `StandardPipeline` | ESPHome and Assist specific | `IncubatorSatellite` |
| HA entities (mute, volume, sensitivity, media player) | They are ESPHome entities | Peripheral API for mute/volume. Phase 2: decide what is still needed |
| `EsphomeEndpoint`/`follow_interface_address()` | Follows an IP change for the ESPHome server and its mDNS | Phase 2 |

## 5. Protocol compatibility decisions

| Question | Finding | Decision |
|---|---|---|
| Which version? | `PROTOCOL.md` is headed "protocol 2" but its `HELLO` table says `protocol: 3` and the firmware sends `3`. The app speaks 3 (`PROTOCOL = 3`) and reads the version **only** from `HELLO`. Protocol 3 = `output_sample_rates` in `HELLO` + `CONFIG` | `HELLO` says `3` |
| mDNS TXT `protocol` | Text and firmware YAML still say `2`. The app's discovery reads only the `mac` TXT key and ignores `protocol` | Advertise `3`, what is spoken. Raise the inconsistency upstream, nothing depends on it |
| Service name | `_voice-incubator._tcp`, `_voice-labs._tcp` is legacy | Only `_voice-incubator._tcp` |
| Port | Default 6055. The app also takes a satellite "by address" with another port | `--incubator-port`, default 6055. The peripheral API has its own `--incubator-peripheral-port`, default **6060** (below) |
| `model` | `linux` is defined | `linux` |
| `wake_format` | Absent = "none from the app", the app pushes nothing and treats the satellite as press-to-talk or own wake words | Absent (no MixedNet) |
| Wake word name in `CALL_START` | `server.py` `_verify_wake()`: a name the app has a verifier for (`wake.yaml`: `okay_nabu`, `hey_jarvis`, `hey_mycroft`) is **verified with Kaldi on the pre-roll**; any other name "stands as detected" (unverified) | Report the model file id without the openWakeWord version. So LVA's Okay Nabu / Hey Jarvis / Hey Mycroft get the second check. **Untested** with the real app |
| `manual` | Not a wake word the app knows, so unverified and accepted | Used for press to talk |
| Pre-roll | The app measures the wake word position from `preroll_bytes` ("ends at the detection"), its verifier window is 1.4 s and it retries with a tail when the word runs off the end | 1.5 s, ending with the chunk that completed the detection |
| `listen` | Needed for follow-up questions | Advertised |
| `aec`, `monitor`, `monitor_aec`, `intercom`, `stop_word` | Not implemented | Not advertised (Phase 3/4) |
| `output_sample_rates` | Offered rates the app may choose with `CONFIG`; the app picks 48 kHz when offered | `[16000, 48000]` by default (`--incubator-output-rates`). PulseAudio/PipeWire resample to the device, so the playback path can accept both. Only rates in the list are accepted, others in `CONFIG` are refused and logged |

Behavior the spec only implies, read from the firmware and the app, that the implementation follows:

* **`cancelled`:** the satellite always sets "drop `AUDIO_OUT`" (not only while a stream is open), and the app **always** answers a `cancelled`
  `CALL_END` with `AUDIO_OUT_END`, which ends the dropping. Frames the app sent before it saw the cancellation are dropped too.
* **`PLAYBACK_DRAINED`** follows every `AUDIO_OUT_END` once what was received has played, also for an empty or dropped stream. The app waits for it
  (up to 30 s) before it hangs up, and clears its own "drained" flag when it starts a stream.
* **A call always ends with `HANGUP`** from the app, also after `wake_rejected` (the event only says why). `wake_rejected` and `wake_overturned` are
  display events, not the end of the call.
* **Call start** flushes what is playing (an alarm, an announcement): "the device already cut the alarm off when the call started".
* **Timeout** is measured from `CALL_START` (the firmware's `call_timeout`, 30 s), not from the last frame.
* The firmware also answers a `HANGUP` with a `CALL_END` carrying the hang-up reason. The specification does not require it and the app does not
  use it, so LVA does not send it.
* `HANGUP listen` starts `CALL_START follow_up` with `preroll_bytes: 0` and **no old audio**, unless muted.

## 6. Conflicts and open questions

1. **Port 6055.** The incubator server and the peripheral API of the normal mode both default to it. In this mode the peripheral API listens on
   `--incubator-peripheral-port` (default `6060`), `--peripheral-port` is not used, and LVA exits at start unless `--port`, `--incubator-port` and
   `--incubator-peripheral-port` are three different ports.
2. **Home Assistant.** The ESPHome server runs in both modes. In this one it offers a device without an Assist satellite (see the beginning of this
   page). The peripheral API versions are frozen and look for the connection to Home Assistant in `state.satellite`, so `IncubatorControls` is
   assigned there instead of changing them. Things that are affected by a non-None `state.satellite` were checked: the audio thread's
   reload of the wake word sensitivities skips the entities, which do not exist in this mode (`IncubatorControls.state` is there for it), the audio thread picks `state.incubator` before `state.satellite`, and `state.connected` is set by
   `HomeAssistantLink` after login (version 1 decides about a reconnect by it). `lva_status` still describes the app.
3. **Switching modes.** The entity keys differ between the modes (they are the position in the entity list), but Home Assistant identifies ESPHome
   entities by name (see `CLAUDE.md`), so the shared entities stay. The Assist entities (Assist satellite, wake word and voice pipeline selects,
   sensitivities, thinking sound, timers) become unavailable in the incubator mode and return when switching back.
4. **Wake word verification with LVA's own words** is a code-level conclusion, not a measurement. Detection latency of LVA's microWakeWord must be
   close to the firmware's for the app's 1.4 s window. Needs a test with the real app.
5. **Cancelling playback.** `soundcard` cannot flush the server buffer, so after a cancel up to the stream's buffer (about 64 ms of audio
   plus device latency) may still be heard. `__exit__` also does not wait for `pa_stream_drain`, so `PLAYBACK_DRAINED` is timed from a playhead
   estimate and the stream latency. Both need a listening test. An mpv-backed sink would fix both.
6. **Output device names.** `--audio-output-device` is an mpv name (`pulse/<sink>`, `alsa/...`). The soundcard sink understands `pulse/` and
   `pipewire/` sinks and plays on the default output for anything else (logged).
7. **Name.** `HELLO name` is the node name (`lva-<mac>`), unique and stable. `--name` (friendly name) has no field in the protocol.
8. **IP changes** are not followed in Phase 1 (the mDNS record keeps the old address until restart).
9. **Echo.** Without echo cancellation the satellite hears its own replies. The app is hung up on only after the reply has played, so only
   alarms and announcements can feed the wake word. Use the sound server's AEC (see `docs/features.md`).
10. **Call timeout of 30 s** cuts a long streamed answer, as on the reference firmware. Kept, configurable.
11. **Docker.** `network_mode: host` is used, so the port and mDNS work. A bridged container needs the port published and "Satellites by address" in the app.

## 7. Protocol implementation checklist

Satellite to app:

| Type | Name | Phase | Notes |
|---|---|---|---|
| `01` | `HELLO` | 1 | protocol 3, model `linux`, `listen`, `output_sample_rates` |
| `02` | `CALL_START` | 1 | wake word, `preroll_bytes`, probability/max/cutoff (0-255) |
| `03` | `AUDIO_IN` | 1 | pre-roll then live, frames of at most 4096 bytes |
| `04` | `CALL_END` | 1 | `timeout`, `cancelled` |
| `05` | `STATUS` | 2 | diagnostic only |
| `06` | `PLAYBACK_DRAINED` | 1 | |
| `07` | `MODEL_RESULT` | 3 | only with `wake_format` |
| `08` | `AUDIO_IN_AEC` | 4 | needs a second capture |
| `09` | `DEVICE_EVENT` | 2 | `stop_timer` (button), `announcing`/`announced` |
| `0A`/`0C` | `AUDIO_MONITOR(_AEC)` | 4 | |
| `0B` | `WAKE_REPORT` | 3/4 | |

App to satellite:

| Type | Name | Phase | Notes |
|---|---|---|---|
| `10`/`11` | `AUDIO_OUT` / `AUDIO_OUT_END` | 1 | |
| `12` | `EVENT` | 1 (display), 2 (timers, night) | unknown types ignored |
| `13` | `HANGUP` | 1 | `listen` in 2 |
| `14` | `MONITOR` | 4 | not advertised, ignored with a warning |
| `15` | `CONFIG` | 1 | output rate, only from the offered list |
| `20`-`23` | `MODEL_*` | 3 | not advertised, ignored with a warning |

## 8. Phases and test criteria

| Phase | Scope | Automated test criteria | Needs real hardware / the real app |
|---|---|---|---|
| 0 | This document | Reviewed | |
| 1 | Server, mDNS, framing, `HELLO`, mic capture + pre-roll, wake word call, `CALL_START`/`AUDIO_IN`/`CALL_END`/`HANGUP`, `AUDIO_OUT`/`END`/`DRAINED`, `CONFIG` | Frames survive any split of the byte stream; `HELLO` parses with the app's own `Hello.parse`; pre-roll bytes = `preroll_bytes`; the live audio follows the pre-roll in order; a second client is refused; `HANGUP` ends the call; discard after cancel; `DRAINED` only after the sink says the audio was heard; disconnect in a call and in playback cleans up | A basic interaction with the real app, listening tests |
| 2 | What is left of the call lifecycle: the stop word, timers/announcement events, `DEVICE_EVENT`, `STATUS`, IP-change following (manual call, cancel and runtime mute from peripherals and Home Assistant are done, see Status) | State machine tests, ducking owners balanced in every end path | Everyday reliability |
| 3 | MixedNet executor, `MODEL_*`, `WAKE_REPORT`, model slots, stop word | Blob decoding compared with the app's `check_mixednet.py` | |
| 4 | AEC capture, monitor, intercom | | Hardware with a second capture |

Every phase keeps `./script/tests` and the ESPHome mode unchanged.

## Status

Implemented on this branch (Phase 1 and the call lifecycle of Phase 2): framing and protocol 3 (`protocol.py`), TCP server with one app at a time and
keepalive, `HELLO` on connect, mDNS, capture with a pre-roll that ends exactly at the detection, `CALL_START`/`AUDIO_IN`/`CALL_END`/`HANGUP`,
follow-up (`HANGUP listen`), call timeout, cancel by mute, `AUDIO_OUT`/`AUDIO_OUT_END`/`PLAYBACK_DRAINED` with a bounded buffer and TCP backpressure,
`CONFIG` for the output rate, event mapping, ducking with the owner `conversation`, `lva_status` for the app, the options and the runtime.

Also implemented: the reduced ESPHome device for Home Assistant (media player, microphone settings with the mute switch, duck volume reduction and
output devices), the peripheral API on `--incubator-peripheral-port` with everything a peripheral needs (LED light, button press sensor and button
lock entities in Home Assistant, button commands, manual call and cancel, mute, volume, media player).

**Not implemented yet** (not advertised in `HELLO` where the protocol has a capability for it, ignored with one warning per message kind otherwise):
the stop word, `STATUS`, `DEVICE_EVENT`, timer/announcement/night events, following a changed IP address, `MODEL_*`/`wake_format`/`WAKE_REPORT`,
echo cancellation reference, monitor, intercom.

**Tested:** unit tests with a mock app over a real TCP connection on localhost and a fake audio sink (`tests/unit/test_incubator_*.py`,
`test_voice_frontend.py`, the seam in `test_main.py`), and end-to-end tests with a real LVA process, the virtual microphone and speaker of
`tests/e2e/README.md`, a mock app, a fake Home Assistant and a fake peripheral (`tests/e2e/test_voice_incubator.py`,
`tests/e2e/test_voice_incubator_peripherals.py`). A throwaway script (not in the repository) compared the protocol layer with the app's own
`voice_incubator/protocol.py` at `d4f2f15`: all message numbers, `HELLO` read by `Hello.parse`, frame bytes in both directions, and the fields
of `CALL_START`, `HANGUP`, `CONFIG` and `EVENT` the app reads and sends. **Not tested:** the real Voice Incubator app, a real microphone, a real speaker and sound server (latency of
`PLAYBACK_DRAINED`, what is heard after a cancel), the wake word check of the app with LVA's wake words, echo, real Home Assistant, and real LED or
button hardware. No hardware or compatibility is claimed.
