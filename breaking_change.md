# Breaking changes

What users have to change when updating. Entries are added automatically when a pull request labelled `breaking-change` is merged, newest first, and grouped under the release that shipped them.

## v2.2.1 (2026-12-10)

### #752 Revert "Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end"

The `--start-listening-sound` (environment variable `START_LISTENING_SOUND`) that plays when a peripheral api sends the `start_listening` command is back.

## v2.2.0 (2026-12-09)

### #729 Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end

The option `--start-listening-sound` (environment variable `START_LISTENING_SOUND`) is removed. LVA still starts with it, but ignores it and logs a warning. A conversation started by a peripheral button now plays the wake sound, like a wake word. To change that sound, set `--wakeup-sound` (`WAKEUP_SOUND`); it applies to the wake word and the button alike. You can remove `START_LISTENING_SOUND` from your `.env` or systemd unit.

## v2.1.1 (2026-12-08)

### #717 Bind the peripheral API to 127.0.0.1 by default

The peripheral API now only accepts connections from the same machine by default. If a peripheral (or the peripheral web console) connects to LVA from another device, or from a container with its own Docker network instead of `network_mode: host`, start LVA with `--peripheral-host 0.0.0.0` (Docker: `PERIPHERAL_HOST="0.0.0.0"` in `.env`). The API has no authentication, so only do this in a trusted network.

### #690 Look for the Sendspin control socket in /run/sendspin-cli/socket

LVA now looks for the control socket of a Sendspin player in `/run/sendspin-cli/socket`. A player that creates its socket in `/run/sendspin-cli` is not found any more: update the player, or set `SENDSPIN_CONTROL_DIR="/run/sendspin-cli"`. If you use the Local Audio Compose project from `docs/docker/local-audio/`, start again from its new `.env.example`: `LOCAL_AUDIO_CONTROL_DIR` is now `LOCAL_AUDIO_SOCKET_DIR`, and `LOCAL_AUDIO_USER_ID`/`LOCAL_AUDIO_USER_GROUP` are now `SENDSPIN_USER_ID`/`SENDSPIN_USER_GROUP`.

The same project: the data volume of the player is renamed from `data` to `local-audio-data`. The player starts with an empty volume, so it gets a new identity and shows up in Music Assistant as a new player: set up its settings and groups again. The old volume stays on the disk and is not used any more.

## v2.0.0 (2026-12-01)

### #591 Wake word directory layout with internal, downloaded and custom

Wake words are now read from `wakewords/internal`, `wakewords/downloaded` and `wakewords/custom`, each with a `microwakeword` and an `openwakeword` folder. `WAKE_WORD_DIR` (`--wake-word-dir`) and `DOWNLOAD_DIR` (`--download-dir`) are replaced by `WAKE_WORD_ROOT_DIR` (`--wake-word-root-dir`). `WAKE_WORD_DIR` and the command line options are ignored with a warning in the log, `DOWNLOAD_DIR` is ignored without one, and LVA starts with the bundled wake words. Move your own wake words to `custom/microwakeword` or `custom/openwakeword` (in Docker the volume `wakeword_custom`). In your own compose file, replace the volume `wakeword_data` (`/app/local`) with `wakeword_downloaded:/app/wakewords/downloaded`. Wake words that Home Assistant sent before are downloaded again. In Home Assistant the wake words have new names such as `Internal - MWW - Hey Jarvis`. Home Assistant remembers the text of its wake word selects itself, so a select may show "No wake word" or an old name although LVA has the wake word active. Choose the wake word again in each select. If a select keeps showing the old name, set it to "No wake word" once and then choose the wake word.

## v1.1.16 (2026-10-24)

### #451 Dual audio channel enhancement

The default of `--audio-input-channels` (`AUDIO_INPUT_CHANNELS`) was changed from 1 to 2. It was reverted in #467 before any release contained it, so the default is 1 again. If you want two channels (microphone plus AEC reference), set `--audio-input-channels 2` / `AUDIO_INPUT_CHANNELS=2` explicitly.

## v1.1.7 (2026-03-11)

### #221 fix(config): remove unix: prefix from default pulseaudio socket path …

The default `LVA_PULSE_SERVER` in `.env.example` no longer has the `unix:` prefix (`/run/user/<uid>/pulse/native`). An existing `.env` keeps its value. When you copy the new default and your PulseAudio/PipeWire setup needs the prefix, set `LVA_PULSE_SERVER="unix:/run/user/<uid>/pulse/native"`.

## v1.1.4 (2026-02-20)

### #165 Feature/custom paths

The Docker Compose file mounts two additional named volumes, `wakeword_custom` (`/app/wakewords/custom`) and `sounds_custom` (`/app/sounds/custom`), and the entrypoint passes `WAKE_WORD_DIR` to the application. If you use your own compose file instead of the shipped one, add these volumes to use custom wake words and sounds. The PipeWire setup in the docs was changed as well; compare it with your audio server configuration.
