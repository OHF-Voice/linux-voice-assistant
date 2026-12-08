# End-to-end tests

These tests start a real LVA process and drive it the way a user and Home Assistant would, without hardware and without a real Home Assistant. Except for the tests in `peripheral_api/`, they do not use the peripheral WebSocket API.

```
 test ──paplay──▶ e2e_mic (null sink) ──▶ e2e_mic_source ──▶ LVA ──▶ e2e_speaker (null sink) ──parec──▶ test
                                                              │  ▲
                                                 ESPHome API  ▼  │
                                                    fake Home Assistant
```

| Part | File | Job |
|------|------|-----|
| Virtual audio | `audio.py` | Creates the null sinks, plays wav files into the microphone, records the speaker and detects tones and sound |
| LVA process | `lva.py` | Starts `python -m linux_voice_assistant --debug` with the virtual devices, collects the log. Tests wait for its debug log lines (`Detected wake word`, `Playing TTS response`, `TTS response finished`, `Stopping timer finished sound`, ...) to follow what LVA does |
| Fake Home Assistant | `fake_ha.py` | ESPHome API client (`aioesphomeapi`) that subscribes to the voice assistant, receives microphone audio, answers requests with the pipeline events and serves TTS/media URLs over HTTP |
| Fake Home Assistant that verifies wake words | `verifying_ha.py` | Subscribes with `wake_word_audio`, records the wake word audio of each start request and lets the test accept, reject or not answer; can subscribe again with other flags without reconnecting, as Home Assistant does. Used by `test_second_verification.py` |
| Fake Sendspin player | `fake_sendspin.py` | Control socket (`control.sock`) that answers `status-kv` like `sendspin-cli` with a playing player and records the commands LVA sends. For the duck mode `pulse` also its sound stream: an endless 700 Hz tone that `pacat --client-name=sendspin-cli` plays on the virtual speaker, so the stream has the application name LVA looks for |

One LVA instance runs for the whole session. Every test opens a fresh fake Home Assistant connection and waits for the wake word refractory period, so tests do not influence each other as long as each one ends with LVA idle.

## What the tests prove

Playback is verified without a microphone or speaker in two ways:

* **Into LVA:** `probe_tone.wav` (1 kHz) is played on the virtual microphone and must arrive as a 1 kHz tone in the audio LVA streams to Home Assistant. Speech files must trigger (or not trigger) the wake and stop word.
* **Out of LVA:** the fake Home Assistant hands out URLs of tone files (`tts_marker*.wav` 1.5 kHz, `music_first.wav` 0.8 kHz, `music_second.wav` 0.6 kHz). The recorder on the speaker monitor must hear exactly that tone, so the test knows that the right audio was played, how long, and that it stopped. The wake sound and the timer sound are checked for audible sound.

## Running locally

Needs `libmpv`, `pactl`, `paplay`, `parec`, `pacat` and a running PulseAudio or PipeWire-Pulse server. The tests create and remove their own virtual devices and skip when no server is available.

```bash
./script/e2e                                  # everything (LVA and peripheral API tests), about 4.5 minutes
./script/e2e --ignore=tests/e2e/peripheral_api  # only the LVA tests, as in CI
./script/e2e tests/e2e/peripheral_api         # only the peripheral API tests, as in CI
./script/e2e -k stop                          # selected tests
./script/e2e -s                               # also show the LVA log
```

Without a path argument `./script/e2e` runs all of `tests/e2e`. With a path argument only that path runs, other arguments go to pytest unchanged. Each selection works on its own: the `lva` instance only starts when a test asks for it.

The suite is not part of `./script/tests`, which only runs the fast unit tests. In CI the workflow `.github/workflows/e2e-tests.yml` (E2E-Tests) runs them in the same cases as the image builds (main, pull requests, version tags) as two jobs, each with its own job summary table (the docstring of every test is its description column) and annotations for failed tests: **LVA** (all tests except the peripheral API, artifact `e2e-results`) and **LVA-Peripheral-API-V1** (`tests/e2e/peripheral_api`, artifact `e2e-peripheral-results`). Each artifact holds the LVA log and `junit.xml` (set `E2E_LOG_DIR` to write the log to a directory locally, add `--junitxml=<file>` for the XML).

No real microphone, speaker or Home Assistant is involved. The tests show that LVA's logic and audio paths work, not that a specific sound card does.

## Peripheral API tests

`peripheral_api/` tests the peripheral WebSocket API the way a peripheral uses it, modelled on `examples/Peripheral web console`: the same registrations (light, button, button lock), the same commands and the events the console reacts to. They run against a second LVA instance (`peripheral_lva`), because registering entities adds them to the device and makes LVA reconnect Home Assistant once, which would change the entity list the other tests check. One test needs a ringing timer that stops after 3 s (`--timer-max-ring-seconds 3`), so it runs against a third instance (`auto_stop_lva`). Run them alone with `./script/e2e tests/e2e/peripheral_api`, they have their own job `LVA-Peripheral-API-V1` in `e2e-tests.yml`.

`test_wake_word_select.py` checks that Home Assistant's wake word selects show the active wake words when it sets LVA up. `HomeAssistantSetup` in `fake_ha.py` rebuilds Home Assistant's side: it fetches the configuration only on connect and after sending a selection, its two selects follow the rules of `esphome/select.py` and miss the first fetch when the device is set up, and it connects again when LVA closes the connection. Each test gets its own LVA with an empty preferences file (`fresh_lva`), like a new installation.

`test_sendspin.py` checks how each `--sendspin-player-duck-mode` ducks a Sendspin player while the assistant listens. Each mode runs against its own LVA instance (`sendspin_stop`, `sendspin_duck`, `sendspin_pulse`) with a fake Sendspin player. For `pulse` (the default) the test starts the sound stream of the player and checks at the virtual speaker that its tone is lowered while the assistant listens and restored afterwards, and that nothing is sent to the group. PulseAudio volumes are cubic, so the 50 % volume of the ducked stream is 1/8 of its amplitude. A second test without a stream checks that LVA logs an error and does not switch to another duck mode. LVA lowers every stream named `sendspin-cli` on the sound server: if a real Sendspin player plays on the same server while the tests run locally, it is ducked as well.

## Fixtures

`fixtures/*.wav` are 16 kHz mono files: speech synthesized with Piper (`okay_nabu`, `hey_jarvis`, `stop`, `unrelated_speech`) and computed tones. They are committed, CI does not need Piper. `generate_fixtures.py` documents how to recreate them. Check a new speech file against the wake word model before committing it, a synthetic voice does not always trigger a model.
