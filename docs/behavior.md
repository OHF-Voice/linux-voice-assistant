# Behavior Guide

This page describes what Linux Voice Assistant (LVA) does in everyday situations, from the user's point of view: what happens to music when you talk to the assistant, what happens when a timer rings, what the stop word does, and so on.

For the list of Home Assistant entities see [configuration.md](configuration.md). For the events sent to hardware peripherals see [peripheral_api/readme.md](peripheral_api/readme.md), for what peripherals can trigger see the specification of each version ([v1](peripheral_api/v1.md), [v2](peripheral_api/v2.md)).

---

## Contents

- [Basics: three audio channels](#basics-three-audio-channels)
  - [Output devices](#output-devices)
  - [Microphone and monitor sources](#microphone-and-monitor-sources)
  - [When a sound counts as finished](#when-a-sound-counts-as-finished)
- [Ducking](#ducking)
- [Talking to the assistant](#talking-to-the-assistant)
  - [Starting and stopping](#starting-and-stopping)
  - [Wake words](#wake-words)
  - [Wake word names in Home Assistant](#wake-word-names-in-home-assistant)
  - [Voice pipelines: different ways a conversation runs](#voice-pipelines-different-ways-a-conversation-runs)
  - [Wake word verification by Home Assistant](#wake-word-verification-by-home-assistant)
- [Music and media playback](#music-and-media-playback)
  - [Sendspin player](#sendspin-player)
- [Announcements](#announcements)
- [Timers](#timers)
  - [Ducking, volume and stopping while a timer rings](#ducking-volume-and-stopping-while-a-timer-rings)
- [The stop word](#the-stop-word)
- [Mute](#mute)
- [Volume](#volume)
- [Directories and files at startup](#directories-and-files-at-startup)
  - [Docker Compose version](#docker-compose-version)
- [Version](#version)
- [Microphone failure](#microphone-failure)
- [Peripheral API versions](#peripheral-api-versions)
- [Connection to Home Assistant](#connection-to-home-assistant)
- [Quick reference: what happens to music?](#quick-reference-what-happens-to-music)

---

## Basics: three audio channels

LVA has three independent audio players that share one volume setting:

| Player | Used for |
|--------|----------|
| **Music player** | Media sent from Home Assistant (music, radio, `media_player.play_media` without `announce`) |
| **Assistant player** | Wake / mute / unmute chimes, the thinking sound, the continued conversation sound, spoken replies (TTS), announcements, button sounds |
| **Alarm player** | The sound of a ringing timer |

All players start a sound as soon as the output accepts it, without silence ahead of it, and play it to its end. A paused player pauses its output stream instead of feeding it silence.

Two rules apply everywhere:

- **Music is never ended by the assistant on its own.** During a conversation and during an announcement it is lowered (*ducked*), see [Ducking](#ducking). Only an explicit *stop* from Home Assistant or a peripheral, or losing the connection to Home Assistant, stops it for good.
- **Announcements report `announcing`.** During a TTS or announcement sent to the media player (for example `tts.speak` with `announce: true`) the music is ducked and the media player reports `announcing`.

### Output devices

- By default all players use `--audio-output-device`. The music player can use another sound card with `--music-output-device`. The alarm player has no device option of its own.
- `--audio-output-device` defaults to `pulse`, the default PulseAudio output (PulseAudio itself, or PipeWire through `pipewire-pulse`). With `pulse` alone LVA names no device: the sound server decides, and the output follows a change of the default output while LVA runs (for example an unplugged USB sound card; observed with PipeWire).
- A device name carries its mpv driver as a prefix (for example `pulse/...`), and that driver is used.
- **Check at startup.** mpv accepts an unknown name and then plays nothing. So LVA checks both options against the devices mpv reports (the list of `--list-output-devices`; a bare driver name like `pulse` matches any of its devices).
  - Unknown name: LVA logs `Audio output device '<name>' not found.` with the available devices and exits with exit code 1.
  - mpv does not report its devices within 20 seconds, or fails to: LVA logs a warning naming the step that did not finish, skips the check and starts anyway. `--list-output-devices` then exits with exit code 1 instead of printing a list.

### Microphone and monitor sources

- **Choosing it.** `--audio-input-device` chooses the microphone by its name (or a part of it) from `--list-input-devices`.
- **Default.** Without the option, LVA uses the **default input** (default source) of PulseAudio/PipeWire, not the first entry of the list. The list does not mark the default.
- **Looked up once.** Unlike the output, LVA looks the default input up **once at startup** and keeps recording from that device. A later change of the default input takes effect only after a restart. A device that disappears: see [Microphone failure](#microphone-failure).
- **Monitor sources** record what a speaker plays. The audio server can make one the default input, for example when no microphone is connected. `--list-input-devices` shows microphones and monitor sources in two separate lists.
  - Without `--audio-input-device`, a monitor source is never used. If the default input is one, LVA logs a warning and records from the first microphone of the list. Without a default input it does the same, without the warning.
  - With `--audio-input-device` a monitor source can be chosen on purpose; LVA then logs a warning that it records a speaker output. The name is searched among the microphones first, so a part of a name that matches both (for example `Built-in Audio`) chooses the microphone.
- **No usable device.** LVA logs an error starting with `No microphone found`, lists the available input devices and exits with exit code 1, so Docker or systemd tries again. This applies without `--audio-input-device` when there is no microphone (no input device at all, or only monitor sources), and with it when the name matches no device.
- **Output only without a microphone.** With `--output-only` a microphone is optional. If none is found, LVA logs a warning starting with `No microphone found` instead, does not exit and runs without recording: no wake word, no stop word during announcements, no check for a stuck microphone. A microphone that is found is used as above.

### When a sound counts as finished

Whatever waits for a sound or reply (listening after the wake sound, restoring the music, the next sound of a playlist, the pause before the timer sound repeats) starts when the sound has been played out of the speaker, about 0.1 s after its last sample.

- The output buffers up to about a second of audio. LVA works out how much is still in it from the file's length and the position played, so a short chime ends after its own length, not after a fixed second.
- If the length is unknown (for example a stream), LVA waits a fixed 0.9 s.
- The wait is logged at debug level (`Playout delay`, with the length, the played position and the time left).

---

## Ducking

Ducking lowers the music while the assistant talks, an announcement plays or a timer rings. When it is over, the music returns to 100 % of your set volume.

- **Reasons are counted separately.** A conversation, a ringing timer, a voice announcement and a media player announcement each ask for ducking on their own. The music returns to full volume only when all of them are over. For example, a timer that is stopped during a conversation does not end the ducking of the conversation.
- **The timer alarm.** While the assistant talks or an announcement plays, the alarm of a ringing timer is lowered by the same reduction and returns to full volume afterwards. A ringing timer ducks the music only, never its own alarm.
- **Disconnect.** When the last Home Assistant client disconnects, every reason is released except a ringing timer, which keeps ringing.

**Duck volume reduction.** One value in percent of the set volume says how far ducking lowers: `0` leaves the volume as it is, `50` (the default) halves it, `100` silences it.

- It applies to every reason for ducking and to every player that is lowered: LVA's music in `duck` mode, the alarm of a ringing timer, and a Sendspin player in `pulse` and `duck` mode. It does not apply where nothing is lowered: `--mpv-player-duck-mode pause` and `--sendspin-player-duck-mode stop`.
- It is set with the number *Duck volume reduction* in Home Assistant and stored in `preferences.json` (`duck_volume_reduction`), so it survives a restart.
- `--duck-volume-reduction` (`DUCK_VOLUME_REDUCTION`) sets and stores it on every start, so a value set in Home Assistant lasts only until the next start. Without the option the stored value is used.
- If none is stored yet (first start, or a preferences file from a version without the setting), 50 is used and written to `preferences.json` at startup. A stored value outside 0 to 100 is clamped with a warning.
- A change applies from the next ducking on. What is ducked right now keeps its volume until the ducking ends, also when another reason for ducking joins it.
- A Sendspin stream still remembered as ducked (see [Sendspin player](#sendspin-player)) is restored to its volume from before, whatever the value is now.

**Pause mode (`--mpv-player-duck-mode pause`, `MPV_PLAYER_DUCK_MODE=pause`).** The default is `duck`, which lowers the volume.

- With `pause` LVA's music is **paused** instead and resumed when the last reason for ducking is over. Music that was already paused stays paused.
- A pause or stop from Home Assistant or a peripheral meanwhile takes over, so the music is not resumed against it.
- While paused for ducking, the media player keeps reporting `playing`.
- Music started while ducked plays at full volume, because nothing pauses it again.
- The option applies to the music player only. The assistant player and the alarm are always lowered, never paused.

---

## Talking to the assistant

A normal voice interaction runs through these phases. They describe the **standard pipeline**. In the Second-verification pipeline, used while Home Assistant verifies wake words, phases 1 and 2 differ, see [Voice pipelines](#voice-pipelines-different-ways-a-conversation-runs).

| # | Phase | What you hear / what happens | Music |
|---|-------|------------------------------|-------|
| 1 | **Wake word** is detected | The wake sound plays (`--wakeup-sound`). | Ducked immediately |
| 2 | **Listening** | Your speech is streamed to Home Assistant. LVA asks Home Assistant not to change the audio (no noise suppression, no automatic gain, volume unchanged), because LVA already applies Mic Volume and, if switched on, its own noise suppression and automatic gain. By default listening starts when the wake sound has finished. With `--listen-during-wake-sound` it starts right away, so you can talk over the chime. | Stays ducked |
| 3 | **Thinking** | Home Assistant processes the request. If the *Thinking Sound* switch is on, a short sound plays. | Stays ducked |
| 4 | **Speaking** | The spoken reply (TTS) plays. The stop word is now active. | Stays ducked |
| 5 | **Done** | The assistant returns to idle. | Restored to full volume after the reply has finished playing |

Details:

- **No wake word during a conversation.** While a conversation runs (phases 1–4, the delay before a follow-up and the pipeline ended sound included) the wake word models are paused. This keeps the assistant from triggering on its own voice and saves CPU. They are reset when the conversation ends, so audio from before the pause is never scored.
- **Dead zone after a conversation (about 0.2 s).** Resumed wake word models first refill their sliding windows. A wake word spoken in the first 0.2 s after a conversation, or after the start of the assistant, is not detected. The stop word behaves the same (see [The stop word](#the-stop-word)).
- **Refractory period (`--refractory-seconds`, default 0 = off).** An optional extra block: above 0, every detection of any wake word within this many seconds after an accepted wake word is discarded.
  - Off by default, because the paused models already prevent repeated triggers. It can help with a very short conversation or a wake word detected again right after the pause.
  - The period is counted from the accepted detection, not from the end of the conversation. The models keep running; only their result is dropped.
  - Each blocked detection is logged at debug level (`blocked by refractory period`, with the probability, the threshold and the time left).
- **Early speech.** If Home Assistant streams the reply, playback starts as soon as the first part is available.
- **No spoken reply.** If the pipeline finishes without speech (no speech detected, an error, a command with no reply), the pipeline ended sound (`--pipeline-ended-sound`) plays, then the assistant goes idle and music is restored. The sound is not played:
  - after announcements,
  - when the reply is stopped with the stop word or a peripheral,
  - when another satellite heard the same wake word and Home Assistant gave the run to it (`duplicate_wake_up_detected`),
  - when Home Assistant ends the run right after speech recognition because something else handles the transcript (for example the answer to a question asked by an automation).
- **Continued conversation.** If Home Assistant asks a follow-up question, the assistant listens again after the reply, without a wake word.
  - It waits `--continue-conversation-delay` (default 0.5 s) after the reply, so the microphone does not record the tail of its own voice. Muting during that delay skips the follow-up and restores the music.
  - Music stays ducked until the conversation ends.
  - The follow-up runs on the pipeline of the wake word that started the conversation. After a button press or an announcement there is no wake word, so the first pipeline is used.
- **Continued conversation sound.** With `--enable-continue-conversation-sound 1` (default 0 = off; no switch in Home Assistant), a sound tells you that the assistant listens again.
  - The sound is `--continue-conversation-sound`, by default `sounds/wake_word_triggered.flac`, the file of the default wake sound (`--wakeup-sound` does not change it).
  - It plays after the delay above, also after an announcement that starts a conversation. A muted assistant plays no sound.
  - Listening starts when it has finished, with `--listen-during-wake-sound` right away.
  - Without `--listen-during-wake-sound`: a peripheral's stop command during the sound means no listening and the pipeline ended sound (see *Stopping by peripheral*). Losing the connection to Home Assistant during the sound means no listening, and music is restored.
- **Errors.** If the pipeline reports an error, version 1 peripherals receive a `pipeline_error` event, version 2 peripherals the state `pipeline_error`. See [peripheral_api/readme.md](peripheral_api/readme.md).

### Starting and stopping

- **Wake word while a timer rings.** The wake word silences the ringing timer and starts a normal interaction. While Home Assistant verifies wake words, the timer is silenced on the detection, before Home Assistant has decided; a rejected wake word does not make it ring again.
- **Starting by button.** A peripheral button starts the conversation like the wake word: the wake sound (`--wakeup-sound`) plays, and listening starts when it has finished, with `--listen-during-wake-sound` right away.
  - No wake word phrase is sent to Home Assistant, so the first pipeline is used.
  - It also silences a ringing timer. It does nothing while no wake word is active (see [Wake words](#wake-words)).
  - `--start-listening-sound` (`START_LISTENING_SOUND`) is removed: it is still accepted and ignored with a warning.
- **Stopping by peripheral.** A peripheral can stop the conversation in every phase, however it was started (`stop_pipeline` in API version 1, `listening_stop` in API version 2).
  - While the wake sound plays, while the assistant listens or while Home Assistant thinks: LVA stops streaming the microphone and aborts the run in Home Assistant, so Home Assistant does not answer. The sound and the thinking sound are cut off and the pipeline ended sound (`--pipeline-ended-sound`) plays. When it has finished (at once without one), music is restored and the assistant goes idle. The wake words stay paused while the sound plays.
  - In the pause before a follow-up question and while the continued conversation sound plays, the follow-up is skipped in the same way.
  - While a reply or announcement plays, the command acts like the stop word (see [The stop word](#the-stop-word)). The stop word itself still works only while something is audible.
  - Events of the aborted run that Home Assistant still sends are ignored (debug log `Ignoring voice event ... of the run that was stopped`).
  - If the connection to Home Assistant is lost while the wake sound plays, the assistant does not start listening and returns to idle, without the pipeline ended sound.

### Wake words

- **Two wake words.** Home Assistant can activate up to two wake words at once. Each slot has its own sensitivity setting (*Wake Word 1/2 Sensitivity*).
  - A word keeps its slot while the other one changes, and always uses the sensitivity of its slot, also when it is the only active word.
  - The sensitivities are stored in the preferences file. A slot without a stored value gets the cutoff (`probability_cutoff`) of its model, stored right away.
  - A value set in Home Assistant is kept while the slot keeps its wake word, also across restarts. Another wake word for the slot replaces it with the new model's cutoff, shown in Home Assistant as the new sensitivity. "No wake word" keeps the value.
- **Locations.** Wake words are read from `wakewords/internal`, `wakewords/downloaded` and `wakewords/custom` (root: `--wake-word-root-dir`), each with a `microwakeword` and an `openwakeword` subdirectory.
  - The same model in two directories is two separate wake words.
  - `--wake-model` and `--wake-model-2` accept the file name (`hey_jarvis`) or the id (`Internal - MWW - Hey Jarvis`). For a file name in several origins, `custom` wins over `downloaded`, which wins over `internal`. The same applies to the stop word.
- **Wake words from Home Assistant.** Home Assistant offers the microWakeWord models of its `custom_wake_words` folder for download. They appear in the selection as `Download from HA - <phrase>` (for example `Download from HA - Hey Computer`), unless the file is already in `downloaded` (same file name). Of several offers with the same phrase only the first is listed (debug log). Each offer and why it is offered or not is logged at debug level.
  - A chosen one is downloaded into `downloaded` in the background. The new selection becomes active when the download has finished; until then the previous wake words stay active and the assistant keeps working (Home Assistant connection, peripherals, timers).
  - A model already on disk with the same size and SHA-256 is not downloaded again. If a newer selection arrives during a download, the older one is not applied.
  - A failed download (network error, Home Assistant not answering for 30 s, HTTP error) is logged as a warning, leaves no partial file, and the rest of the selection becomes active.
  - After a download the name changes to the plain phrase, so LVA makes Home Assistant reload the wake word list (see [Wake word names in Home Assistant](#wake-word-names-in-home-assistant)).
- **Stored wake words.** `preferences.json` stores each active wake word with origin, engine and file name, for example `{"origin": "internal", "engine": "mww", "file_id": "hey_jarvis"}`.
  - Once after the update that introduced this, wake words stored under a former id (`hey_jarvis`) or a name (`Hey Jarvis`, `Hey Jarvis (OWW)`, `Internal - MWW - Hey Jarvis`) are replaced by such an entry, with a log message. A plain phrase means the microWakeWord model. Values that match nothing are kept and skipped at startup with a warning.
  - A former id that Home Assistant still sends is resolved as well. The numbers of the migrations that ran are stored in `applied_migrations`.
- **No wake word active.** With both selects in Home Assistant at *No wake word*, nothing starts the assistant, not even a button (as while muted), and LVA runs without that load. The stored wake words are then empty, so after a restart the default wake words (`--wake-model`) are active again.
- **Default wake words.** `--wake-model` fills the first slot and `--wake-model-2` the second, but only while no wake words are stored (first start, removed preferences file) or none of the stored ones can be loaded (for example a deleted custom file).
  - The defaults then replace the stored ones in `preferences.json`. Once wake words are stored, the choice made in Home Assistant is kept and both options are ignored.
  - Without `--wake-model-2` (the default) only one wake word is active. If it is unknown, fails to load or equals the first wake word, it is skipped with a log message.

### Wake word names in Home Assistant

- **Id and name.** Each wake word has an id made of origin, engine and the phrase from its `.json` file, for example `Internal - MWW - Hey Jarvis`. The id is stored, sent to peripherals and logged, and Home Assistant sends it back when a wake word is chosen.
- **Shown name.** Home Assistant shows microWakeWord models by their plain phrase (`Hey Jarvis`), openWakeWord models with ` (OWW)` (`Hey Jarvis (OWW)`). LVA adds the suffix when it loads the model; the `.json` file is not changed. Each offered wake word and its name are logged at debug level.
- **Phrase on a detection.** LVA sends this name, because Home Assistant compares it with its wake word select to choose the pipeline, and the Voice support app recognizes the plain microWakeWord phrases (`Okay Nabu`, `Hey Jarvis`, `Hey Mycroft`).
- **One wake word per name.** Home Assistant shows one option per name, so within one engine LVA offers one wake word per phrase: `custom` wins over `downloaded`, which wins over `internal`.
  - Phrases are compared without case and surrounding spaces. Each hidden wake word is logged at debug level.
  - A microWakeWord whose phrase is the name of an openWakeWord (for example a custom microWakeWord `Hey Jarvis (OWW)`) wins over it, and an error is logged.
  - Two wake words of one origin and engine with the same phrase: only the last one found is used, with a warning.
- **Hidden active wake word.** If an active wake word is hidden by another one with the same name (for example a custom `Hey Jarvis` added while the internal one was active), LVA switches to the offered one at startup and logs it. If that one is already in the other slot, the slot becomes empty.
- **Reloading the wake word list.** Home Assistant reads the list only when it connects. When names change, its select no longer finds its option and shows *No wake word*. So LVA makes it reconnect:
  1. After a download, LVA closes every connection 1 s after the download. After the update that introduced plain phrases, the first connection already reads the new list.
  2. In the handshake with the new list, LVA closes the connection once more 1 s later.
  3. In the handshake after that, LVA reports only the first active wake word, because Home Assistant restores its first select only from *No wake word* and only with exactly one active wake word.
  - Music of LVA's music player keeps playing during these reconnects, also if Home Assistant does not come back. Everything else behaves as on any disconnect (TTS stops, ducking ends, a ringing timer keeps ringing).
  - With two active wake words, the second select shows *No wake word* afterwards while LVA keeps listening for both; a warning says to choose it again. Until then, changing the first select deactivates the second wake word, and the second wake word starts the pipeline of the first assistant, because Home Assistant chooses the pipeline by the text of its select.
- **Default wake words in Home Assistant.** When Home Assistant sets the device up, its selects miss the first handshake and show *No wake word*, although the default wake word is active.
  - So whenever LVA starts with its default wake words (nothing stored, or nothing stored could be loaded), it runs steps 2 and 3 above: it closes the connection 1 s after the next handshake and then reports only the first active wake word.
  - This is stored in `preferences.json` until done, so it also works if LVA restarts before Home Assistant sets the device up.
  - With `--wake-model-2` the second select stays at *No wake word* while LVA listens for both, with a warning to choose it again. On a device already set up, this costs one extra reconnect.

### Voice pipelines: different ways a conversation runs

A voice pipeline is the part of LVA that runs a conversation with Home Assistant, from the wake word or button to the end of the reply. The select **Voice pipeline** in Home Assistant (or `--voice-pipeline` / `VOICE_PIPELINE`, see [configuration](configuration.md#voice-pipeline)) chooses one. All options are always offered:

| Option | Runs | What is different |
|--------|------|-------------------|
| **Standard** (default, `standard`) | Always | Nothing: everything on this page describes it, unless a section says otherwise |
| **Second-verification** (`second_verification`) | The wake word verification pipeline while Home Assistant asks for wake word audio; otherwise (Home Assistant does not ask, or `--output-only`) the standard pipeline | It keeps the last 1.5 s of microphone audio. A wake word starts the run at once with that audio, **without wake sound**, and music is ducked only once Home Assistant accepts the wake word. Home Assistant can reject it. See [Wake word verification by Home Assistant](#wake-word-verification-by-home-assistant) |
| **Incubator** (`incubator`) | The standard pipeline | A placeholder for the voice incubator, not implemented yet. LVA logs the warning `Voice pipeline 'incubator' is not implemented yet, the standard pipeline runs instead` at startup and when it is chosen, and the sensor *Active voice pipeline* shows `ERROR (fallback to standard enabled)` |

- **Stored choice.** `--voice-pipeline` sets the choice at every start; without the option the stored value is kept, *Standard* until changed. An unknown stored value falls back to *Standard* with a warning. An unknown option from Home Assistant is ignored with a warning and the select keeps its value.
- **Active voice pipeline.** The read-only sensor *Active voice pipeline* (*Diagnostic*) shows the pipeline that really runs on the connection: `Standard` or `Second-verification`.
  - It shows `ERROR (fallback to standard enabled)` while *Incubator* is chosen, and while *Second-verification* is chosen but Home Assistant does not ask for wake word audio (the Voice support integration is missing or cannot verify every active wake word, or `--output-only`). The standard pipeline then runs, and LVA logs once per change: `Voice pipeline second_verification is chosen, but Home Assistant does not ask for wake word audio (...): the standard pipeline runs`.
  - Before Home Assistant has subscribed to the voice assistant on a connection it shows `Standard`.
  - It follows every change, also when Home Assistant starts asking at runtime: it subscribes again without reconnecting, and the next conversation runs in the Second-verification pipeline.
- **Only one pipeline at a time.** Each connection uses one of them. LVA changes only between conversations: not while a conversation runs (its reply, a follow-up and the pipeline ended sound included) or Home Assistant has not ended its run. The new pipeline starts without audio or state from before. Each change is logged at debug level (`Voice pipeline changed to Second-verification (chosen: second_verification)` or `... to Standard (chosen: ...)`).
- **The same in all.** A button start, follow-up questions, announcements, stopping (stop word and peripherals), mute, ducking and the peripheral events work the same in every pipeline. In the wake word verification pipeline, a wake word without kept audio (empty buffer) starts the conversation as in the standard pipeline, with the wake sound. The same applies if another option was chosen while LVA had not yet changed back.

### Wake word verification by Home Assistant

Home Assistant can check a detected wake word itself (with the Voice support app) and reject false detections. For that LVA sends the audio from before the detection with the start of the run. The wake word verification pipeline does this (see [Voice pipelines](#voice-pipelines-different-ways-a-conversation-runs)).

- **When it is active.** Only while Home Assistant asks for it and *Second-verification* is chosen in the select *Voice pipeline*. It is **off by default** (*Standard*).
  - `--voice-pipeline second_verification` (`VOICE_PIPELINE`) chooses it at startup and stores it; without the option the stored value is kept.
  - Home Assistant asks only if it can verify **every** active wake word; one unknown wake word turns verification off for both. The Voice support app knows `Okay Nabu`, `Hey Jarvis` and `Hey Mycroft` as microWakeWord names. openWakeWord names end with ` (OWW)` and are not recognized, so an active openWakeWord turns verification off. Home Assistant decides this.
  - With `--output-only` there is no verification.
  - A change (the select, or Home Assistant asking or no longer asking) takes effect between conversations: a running conversation ends as it started.
- **Detection.** LVA starts the run at once and sends the last 1.5 s of audio before the detection, then the live audio. **No wake sound plays**, so the command can follow the wake word directly; `--listen-during-wake-sound` has no effect. Music is **not** ducked yet. Peripherals get `wake_word_detected` and `listening` at once.
- **Accepted.** Music is ducked and the run continues as usual (phases 2 to 5).
- **Rejected.** LVA stops streaming and goes idle. Nothing is played, also not the pipeline ended sound. Version 2 peripherals get the state `wake_word_rejected`, immediately followed by `idle`; version 1 peripherals only get `idle`.
- **Stopped by a peripheral.** `stop_pipeline` (v1) or `listening_stop` (v2), before the answer or after the acceptance, works as in any other run (see *Stopping by peripheral*): LVA stops streaming, aborts the run, plays the pipeline ended sound and goes idle.
- **No answer within 2 s.** LVA stops the run itself, logs a warning (`wake-word-verification-timeout`) and sends `pipeline_error` to peripherals. Nothing is played. It goes idle 1 s later: version 1 peripherals get `idle` then, version 2 peripherals get the state `idle` right after `pipeline_error`. Wake words are not detected in that second.
- **No audible feedback.** Without LEDs or other peripherals you hear nothing on a detection while verification is active, also not when the wake word is accepted, as on the Voice PE: a sound would play into the command. Choose *Standard* to keep the wake sound.
- **Audio before the detection.** LVA keeps it only while it may be needed: not while muted and not while a conversation runs. It starts empty afterwards, so a wake word within 1.5 s after a conversation or after unmuting is sent with less audio before it. Each detection logs the size and level (peak and RMS in dBFS) of both channels at debug level.
- **Thresholds.** The sensitivity settings stay as they are. LVA does not lower them while verification is active (the Voice PE does).
- **Unchanged.** A button press, a follow-up question and an announcement that starts a conversation start runs as before, without audio from before.

---

## Music and media playback

Music started from Home Assistant (a media player service call or the media player card) plays on the music player.

| Action | What happens |
|--------|--------------|
| Play | The track plays. Home Assistant sees the state `playing`. |
| Pause / Resume | The music pauses or resumes. |
| Stop | The music stops and the state becomes `idle`. |
| Track ends | The state becomes `idle` and Home Assistant is informed. |
| Volume change | Applies to music, assistant sounds **and** the timer sound, see [Volume](#volume). |
| Wake word / conversation | Music is ducked and restored afterwards, see [Ducking](#ducking). |
| Timer rings | Music is ducked while the timer rings and restored when it stops, see [Timers](#timers). |
| Mute switch | Does **not** affect music, see [Mute](#mute). |

Music that is paused when you start talking stays paused. Ducking only changes the volume (or, in `pause` mode, pauses and resumes only music it paused itself). The music is not resumed automatically at the end of a conversation.

### Sendspin player

A Sendspin player (`sendspin-cli`, for example the [Music Assistant Local Audio add-on](https://github.com/music-assistant/local-audio-addon)) plays outside LVA, so LVA cannot control it through mpv. LVA drives it through the player's control socket (`control.sock` in `--sendspin-control-dir`, default `/run/sendspin-cli/socket`) and treats it as the music of the media player entity. This Sendspin bridge is on by default (`--enable-sendspin-bridge 1`, `ENABLE_SENDSPIN_BRIDGE=1`). With `--enable-sendspin-bridge 0` LVA leaves the player alone.

| Situation | Sendspin player / media player entity |
|-----------|---------------------------------------|
| Sendspin plays and LVA's own music player does not | The entity reports `playing`. In every other case (paused, stopped, unknown, not connected to a server, socket unreachable) it reports `idle`, like an ESPHome device. LVA's own music has priority: while it plays or is paused, the entity shows that. |
| Pause / Stop from Home Assistant while Sendspin is `playing` | Sent to the Sendspin player (`pause`, `stop`) instead of LVA's music player. The entity then reports `idle`. |
| Play from Home Assistant while LVA's own music neither plays nor is paused | Sent to the Sendspin player (`play`), which continues where it stopped. If LVA's music is paused, Play resumes it. |
| Music started from Home Assistant (`media_player.play_media` without `announce`) while Sendspin is `playing` | Sendspin is **stopped** (a command for the whole group) and LVA's music plays, so only one of them plays. |
| Sendspin starts playing while LVA's own music plays or is paused | LVA's music is **stopped**, so only one of them plays. |
| Sendspin starts playing | Peripherals get `media_player_playing` (version 1), like for music from Home Assistant. Not while a conversation runs, so it does not replace the state of the conversation. |
| Volume or mute set on the media player entity (Home Assistant or peripheral) | Applied to LVA's own volume **and** sent to the Sendspin player as its group volume / mute. Not sent with `--enable-volume-hardware-sync 1`, see [Volume](#volume). |
| Volume or mute changed at the Sendspin group (Music Assistant, another player), playing or not | The entity follows it, so the card and LVA's shared volume change too and both directions stay in sync. Not taken over while LVA ducks the player (every duck mode, until the last reason is over, because the group volume is then not the real volume) and for 2 s after LVA set the volume itself; a change made meanwhile is taken over with the next status after the ducking. Never taken over with `--enable-volume-hardware-sync 1`. |
| `media_player.play_media` with `sendspin://current` | Resumes the Sendspin player. |
| `media_player.play_media` with any other `sendspin://` URL | Ignored with a warning. LVA cannot make the player connect to a server; the player announces itself over mDNS. |
| Ducking (wake word, button, conversation, voice or media player announcement, timer ringing) | Depends on `--sendspin-player-duck-mode`, see below. It ends when the last reason is over, like for LVA's own music. |
| Last Home Assistant client disconnects | The Sendspin player is **not** stopped and keeps playing. Ducking that ends with the connection ends for it too. |

**Ducking modes** (`--sendspin-player-duck-mode`, `SENDSPIN_PLAYER_DUCK_MODE`). Every mode acts only while the player plays. A player that is paused, stopped or not connected to a server is left alone until it starts playing while ducking is still active; it is then ducked within about a second, when LVA reads its status.

- **`pulse` (default).** LVA lowers the player's **sound stream** in PulseAudio/PipeWire by the duck volume reduction and gives it its volume back afterwards. The player keeps playing.
  - LVA sends nothing to the Sendspin group itself. The Local Audio add-on notices the changed stream volume and passes it on to its group as a change in percent, so the other players are ducked too and Music Assistant shows the lowered group volume; restoring works the same way. (Observed with the Local Audio add-on, in the LVA log as group volume 10 → 5 → 10; not checked in the sources of `sendspin-cli`.) LVA does not take this lowered group volume over into its own volume, so the assistant's reply is not lowered with it.
  - LVA finds the stream by its application name `sendspin-cli` (`application.name`, or `application.process.binary` when the player plays through the ALSA plugin). It needs the same sound server as the player (in Docker `PULSE_SERVER` of both containers), and the control socket to see that the player plays.
  - Once LVA has asked for ducking, a new stream of the player (for example after a restart of it) is lowered as soon as it appears. Only a stream at its volume from before is lowered, and only a stream still at the ducked volume gets its volume back: a stream whose volume someone changed meanwhile is left alone.
  - The sound server gives the next stream of the player its last volume (stream-restore). So LVA keeps the volume before and after ducking in `preferences.json` (`sendspin_stream_ducked_from`, `sendspin_stream_ducked_to`) until it is restored, also across a restart. If the player has no stream when ducking ends, the next stream that starts at the ducked volume gets its volume back.
  - Sound server unreachable: LVA logs a warning once and retries after 1 s, 2 s, 4 s and so on up to every 60 s. Nothing is ducked meanwhile.
  - The player plays but no stream of it is found (for example because it plays through ALSA): nothing is ducked and LVA logs an error (`Cannot duck: no stream of sendspin-cli found in the sound server`). LVA does not switch to another mode.
  - All channels get the same volume (the mean of the channels before), so a balance set on the stream is lost by ducking.
- **`stop`.** A playing player is **stopped** and started again when ducking ends. The volume is not touched. The stop applies to the whole Sendspin group.
- **`duck`.** For a playing player, the volume of the **whole Sendspin group** is lowered by the duck volume reduction from its current value and restored when ducking ends. Every player of the group and Music Assistant follow it.
  - A volume change by someone else while ducked is overwritten when ducking ends. A volume set on the media player entity meanwhile becomes the real volume: the group stays ducked relative to it and is restored to it.
  - LVA keeps the volumes before and after ducking in `preferences.json` (`sendspin_ducked_from`, `sendspin_ducked_to`). If LVA starts and finds them, it sets the group volume back once the player answers, but only if it still is the ducked value.

**Connection to the control socket.**

- The status is read once a second (`status-kv`), the first time right at startup, so a change shows up in Home Assistant after up to about a second.
- Only this status check decides whether the socket counts as **connected**. Without a Sendspin player the socket does not exist and nothing is controlled through it.
- If the socket is missing, cannot be opened or the player does not answer within 1 s, it counts as not connected: nothing is paused, stopped or mirrored, and the entity reports `idle` for Sendspin.
- LVA logs a critical message once when the socket becomes unreachable (also at startup) and an info message once when it is reachable again. While unreachable, it is tried less often: every 5 s after 30 s, every 30 s after 120 s, every 60 s after 600 s.
- While not connected (also before the first check), LVA sends nothing. Every command (play, pause, stop, volume, mute) and every ducking, in every mode, is skipped with an error (`Sendspin command '<command>' not sent: the control socket <path> is not connected`, `Sendspin not ducked now: the control socket <path> is not connected`). Skipped commands are not sent later.
- A command that fails although the socket counted as connected is logged as a warning and does not change the connection state; the next status check notices it.
- Once connected again, the status check applies what is still wanted within about a second: a ducking still requested ducks the player if it plays, and a ducking that ended meanwhile is ended then (`stop`: the player is started again, `duck`: the group volume is restored; logged as `Sendspin ducking not ended yet: the control socket <path> is not connected`). Until then LVA counts the player as ducked and does not take over its group volume. In `pulse` mode the stream is restored at once, without the socket.

**Limits.**

- A stop from Music Assistant keeps the position, and `sendspin-cli` then reports `paused`. LVA treats everything that is not `playing` as stopped.
- A stop does not take the player out of its group. The control socket of `sendspin-cli` has no command for that.
- Whether Sendspin is supported and the pairing token of the player are not announced to Home Assistant.

#### Control socket protocol

Plain text over a Unix stream socket, one request per connection:

1. LVA connects and sends one line, for example `status-kv\n`, `vol 25\n`, `pause\n` or `play\n`.
2. The player answers with `ok` or `error <kind>: <reason>` as the first line and closes the connection. `status-kv` continues with `key=value` lines.
3. LVA reads `state` (`playing`, also `playing (speed …)`; anything else counts as idle), `group_volume` and `group_muted` from `status-kv`.
4. Other requests LVA sends: `play`, `pause`, `stop`, `vol <0-100>` and `mute on|off`.

---

## Announcements

There are two kinds of announcements, and they treat running music differently.

### Voice announcements (Assist satellite announce)

Triggered by Home Assistant's Assist satellite, for example `assist_satellite.announce` or "start conversation" with a prompt.

1. The music is **ducked** (see [Ducking](#ducking)), and so is the sound of a ringing timer.
2. An optional pre-announce sound plays, followed by the spoken announcement.
3. The stop word is active while it plays, so you can say "stop" to cut it short.
4. When the announcement ends, the music and the sound of a ringing timer return to full volume.

If the announcement was started with `start_conversation`, the assistant then listens for your answer, exactly like a continued conversation (the music stays ducked until that conversation ends).

### Media player announcements and TTS (`announce: true`)

Triggered by `media_player.play_media` with `announce: true` on the LVA media player, which is also what `tts.speak` with `announce: true` does. The music is **ducked** while the announcement is spoken, like on ESPHome devices, and the media player reports `announcing` until it is over. A ringing timer's sound and a Sendspin player are ducked as well (see [Sendspin player](#sendspin-player)).

| Music state when the announcement arrives | What happens |
|-------------------------------------------|--------------|
| **Playing** | The music is ducked, the announcement plays, then the music returns to full volume. The media player reports `announcing` meanwhile and `playing` afterwards. |
| **Paused** (by you) | The announcement plays, the music stays paused. The media player reports `announcing` meanwhile and `paused` afterwards. |
| **Not playing** | The announcement plays. The media player reports `announcing` meanwhile and `idle` afterwards. |

- A second announcement replaces the first one.
- A media player announcement is its own reason for ducking (see [Ducking](#ducking)). For example, one that ends during a voice announcement does not end that ducking.
- A ringing timer keeps ringing; only its alarm is ducked.

---

## Timers

Timers are created by voice ("set a timer for 5 minutes") and managed by Home Assistant. LVA keeps its own list of all timers with the statuses of Home Assistant (`active`, `paused`, `finished`, `cancelled`), counts them down itself and rings them. The list is stored in `preferences.json` on every change, so it outlives a lost connection and a restart of LVA.

To get its timer list back from Home Assistant after a reconnect, the ESPHome option *Allow the device to perform Home Assistant actions* must be on, see [Feature: Timer List from Home Assistant](features.md#feature-timer-list-from-home-assistant).

| Event | What happens |
|-------|--------------|
| Timer started / updated | The timer is added to the list or its end time is set again. A timer that Home Assistant reports as paused keeps the time it had left and does not count down. Peripherals receive `timer_ticking` / `timer_updated` with the remaining time (for example for a countdown on LEDs). |
| Timer cancelled | The timer is set to `cancelled`; if it rang, its ringing stops. Peripherals receive `timer_updated` with 0 seconds left. If no other timer counts down, is paused or rings, the assistant returns to idle. Otherwise peripherals receive `timer_ticking` for the one that ends first. |
| **Timer finished** (from Home Assistant) | The timer is due now and rings at once, see the next line. If it is `finished` already (it rings, or its ringing has ended), nothing happens. |
| **Time is up** | LVA checks its list once a second. A timer whose end time has passed starts ringing, whether Home Assistant is connected or not: the music is **ducked**, the stop word becomes active, peripherals receive `timer_ringing`, and the timer sound (`--timer-finished-sound`) repeats on the alarm player with a 1 second pause. |
| A second timer finishes while one rings | Peripherals receive `timer_ringing` for it too. The sound does not play twice. |
| Timer is ringing and you say the **stop word** | **All** ringing timers stop at once, together with a reply or announcement that is playing. Music is restored. The assistant goes idle, unless the reply asked a follow-up question: it then listens for the answer. |
| Timer is ringing and you say the **wake word** or press the **start-listening button** | All ringing timers stop at once and a normal interaction begins. Not while a conversation runs: the wake word is paused then and the button is ignored. |
| The assistant speaks while a timer rings (reply or announcement) | The timer keeps ringing on the alarm player, lowered together with the music while the assistant speaks. The stop word stays active for the timer when the reply or announcement ends. |
| Timer is ringing and a peripheral sends `stop_timer_ringing` (API v1) or `timer_stop` (API v2) | All ringing timers stop, music is restored, the assistant goes idle. A reply or announcement that is playing is not touched. |
| Timer is ringing and a peripheral sends `stop_pipeline` (API v1) | Like the stop word: all ringing timers stop and a reply or announcement that is playing is cut off. |
| Timer is ringing and a peripheral sends `listening_stop` (API v2) | Only a reply or announcement that is playing is cut off. The timers keep ringing. |
| **Timer ringing** switch turned on in Home Assistant | LVA adds a timer with id `0` (no name, 0 seconds) to its timer list that is due now, so it rings at once like a finished timer: music ducked, stop word active, timer sound on repeat. Everything else is the same as for any timer: peripherals receive `timer_ringing` with the data of this timer (API v1) or `timer_status` `ringing` (API v2), it stops automatically after `--timer-max-ring-seconds`, it rings again after a restart of LVA, and it stays in the list as `finished` until it is deleted 7 days later. An earlier timer `0` is replaced. Does nothing if a timer rings already. |
| **Timer ringing** switch turned off in Home Assistant | Like the stop word for the alarm: all ringing timers stop, music is restored, the assistant goes idle. |
| Nobody reacts | Each timer **stops ringing automatically** `--timer-max-ring-seconds` (default 900 s = 15 minutes, `0` = no limit) after it started ringing. Peripherals receive `timer_auto_stopped` (with how long it rang). When the last ringing timer has stopped, the music is restored and peripherals receive `idle`, so they can show that the timer was not dismissed. |

**Timer ringing switch.** The **Timer ringing** switch on the Home Assistant device page (icon `mdi:timer-alert`) follows the alarm of the device, like the **Mute** switch follows the mute state, and every connected Home Assistant is told when it changes:

- It is **on** while a timer rings, also the timer `0` that the switch adds.
- Turning it **off** in Home Assistant stops the ringing.
- The stop word, the wake word, the start-listening button, `stop_timer_ringing` (API v1), `timer_stop` (API v2) turn it off, because they stop the ringing. It also turns off when the last ringing timer auto-stops after `--timer-max-ring-seconds`.
- Turning it **on** adds the timer `0` that is due now, so the alarm rings also when no timer has finished (see the table above).

A timer that stopped ringing stays `finished` and does not ring again. `finished` and `cancelled` timers are deleted 7 days after they ended. A `paused` timer that Home Assistant did not report in its last list (or if there is no list) is deleted 7 days after its last change (info log).

**Without Home Assistant.** When the last client disconnects, the timers keep counting.

- A ringing timer keeps ringing; the stop word stays active and the music stays ducked for it. Assistant playback and music are stopped as before, the alarm player is not.
- Timers finish and ring as usual. The stop word, the buttons and the timer commands of the peripherals stop them: `start_listening` and `stop_pipeline` only stop the ringing (there is no pipeline), `listening_stop` does nothing.
- The wake word is not listened for. Timers cannot be created or cancelled by voice.

**After a restart of LVA.** The stored list is loaded. A timer that was ringing rings again right after the start, for the full `--timer-max-ring-seconds`. A timer whose time ran out while LVA was not running rings right after the start.

**Merge with the list of Home Assistant.** Home Assistant sends no timer list when LVA connects, and timer events during a disconnect are lost. So after every connect (also at the start of LVA), once Home Assistant accepts actions from the device, LVA asks for its timer list with the action `timer_list.get_timers` and merges it by timer id:

| Case | What LVA does |
|------|---------------|
| In Home Assistant `active` or `paused`, not in LVA | Taken over. |
| In Home Assistant and in LVA, different | The values of Home Assistant are taken (end time, time left, status). A timer that rang in LVA and runs again in Home Assistant stops ringing. |
| In Home Assistant `finished`, in LVA `active` or `paused` | It rings right away. |
| In Home Assistant `cancelled`, in LVA not | Set to `cancelled`. If it rang, its ringing stops. |
| In Home Assistant `finished` or `cancelled`, not in LVA | Ignored. |
| The same in both | Nothing. |
| Not in Home Assistant, in LVA | Kept, because Home Assistant forgets its timers when it restarts. It rings when its time is up. |

If the list changed and no timer rings, peripherals receive `timer_ticking` for the timer that is shown. If Home Assistant cannot perform the action (no `timer_list` yet, or the ESPHome option is off) or does not answer within 10 s, LVA logs a hint once per run (info) and works with its own list and the events only.

**Known limits.**

- Without the merge, LVA only hears about timers through events while it is connected: a timer cancelled in Home Assistant while LVA was not connected still rings in LVA.
- With the merge, a timer created and ended completely while LVA was not connected still does not ring: Home Assistant reports it as `finished`, and finished timers unknown to LVA are ignored.
- A timer cancelled in Home Assistant and evicted from its archive before LVA reconnects looks like one that Home Assistant forgot in a restart. LVA keeps it and rings it.
- After a restart of Home Assistant, the timers still in LVA cannot be cancelled by voice. They end when they ring and are stopped, or after `--timer-max-ring-seconds`.
- Stopping a ringing timer is not reported to Home Assistant.
- Sounds of the assistant player (chimes, button sounds, the mute sound) play over a ringing timer without silencing it. Only the stop word, the wake word, the buttons, the peripheral commands and `--timer-max-ring-seconds` end the ringing.

Notes:

- A finishing timer does not stop or pause the music. It is only ducked, so the timer is audible over it.
- While muted, the stop word and the wake word do not work. Unmute first, or stop the ringing with a peripheral button. Muting does not silence a ringing timer; the volume of the media player entity does (at 0 nothing is audible).
- **Time.** The end time of a timer comes from Home Assistant, so LVA counts on the time of Home Assistant.
  - It asks Home Assistant for its time right after connecting and every 30 s while connected, and keeps the difference to its own clock (accurate to about half a second, not stored).
  - Until the first answer after a start, LVA uses its own clock; offline after a connection, the last known difference.
  - A difference above 10 s logs an error at every check: the device clock is probably not set. If LVA starts without Home Assistant and its clock is not set yet, stored timers ring too early or too late until the clock is set or Home Assistant is connected.

### Ducking, volume and stopping while a timer rings

The timer sound plays on its own player (the **alarm player**), so chimes, replies and announcements of the assistant player never replace it.

| Situation | Music | Timer sound |
|-----------|-------|-------------|
| A timer starts ringing | Ducked (or paused with `--mpv-player-duck-mode pause`) as long as at least one timer rings. A Sendspin player is ducked as well. | Plays at the set volume. A ringing timer never ducks its own sound. |
| The assistant speaks or an announcement plays while a timer rings | Stays ducked. | Lowered by the duck volume reduction (never paused) while it lasts, back to full volume afterwards. |
| A conversation is already running when a timer starts ringing | Ducked for the timer as well; back to full volume only when both are over. | Plays lowered until the conversation is over. |
| Wake word or start-listening button (when no conversation is running) | The conversation takes over the ducking before the timers stop, so the music does not jump back to full volume in between. | Lowered, then stopped with the timers. |
| All ringing timers stop (stop word, peripheral, automatic stop) | Restored, unless a conversation or announcement still wants it ducked. | Stops. |
| Last Home Assistant client disconnects | The ducking of a conversation and an announcement is released, the one of the ringing timer stays. | Keeps ringing, the stop word stays active for it. |
| Volume or mute of the media player entity, volume commands of a peripheral | Applies as described under [Volume](#volume). | The same volume applies (0 is silent). |
| Mute switch of the assistant | Not touched. | Not touched. The stop word does not work while muted. |

A timer that starts ringing does not stop the music or a reply that is playing.

---

## The stop word

The stop word (default model `stop`, configurable with `--stop-model`) is **only listened for while something is audible that you might want to cancel**:

- while a spoken reply (TTS) is playing,
- while an announcement is playing,
- while a timer is ringing.

At all other times it is ignored, so "stop" in a normal conversation does nothing. It is also ignored while the thinking sound plays and while the assistant listens or waits for Home Assistant.

The stop model is reset each time it becomes active, so a word in the first fraction of a second (about 0.2 s) of a reply, announcement or ringing timer may not be heard.

| Situation | Effect |
|-----------|--------|
| Timer ringing | Timer silenced, music restored, idle. A reply or announcement that plays at the same time is cut off too. |
| Spoken reply playing | Reply is cut off. The assistant finishes as if the reply had ended: music is restored and it returns to idle. If the reply asked a follow-up question, the assistant still listens for the answer. |
| Announcement playing | Announcement is cut off, music is restored. |

The stop word does **not** stop music started from Home Assistant. Use the media player (or a peripheral button) for that.

The sensitivity is set with the *Stop Word Sensitivity* number in Home Assistant and stored in the preferences file. Without a stored value it starts at the cutoff (`probability_cutoff`) of the stop word model, stored right away.

---

## Mute

The **Mute** switch (Home Assistant device page) turns the assistant's ears off. When muted:

- The wake word and the stop word are disabled, and a button cannot start listening.
- No microphone audio is sent to Home Assistant.
- A running reply or announcement is stopped and the mute sound (`--mute-sound`) plays.
- **Music keeps playing.** Mute concerns the voice assistant only.
- **A ringing timer keeps ringing** on its own player. The stop word does not work while muted, so stop it with a peripheral button.
- Peripherals receive a `muted` event (for example to show a red LED).

When unmuted, the unmute sound (`--unmute-sound`) plays and the assistant returns to idle.

**After a restart.** The mute state is saved in `preferences.json` and restored. A muted device stays muted until it is unmuted. No mute sound plays at startup. Home Assistant's **Mute** switch (or **Mute** sensor) and the first peripheral snapshot (`muted` in `snapshot`) show the restored state right away. With `--enable-remote-unmute 0` only a peripheral can undo it.

**Remote unmute.** `--enable-remote-unmute` (`ENABLE_REMOTE_UNMUTE`, `1` by default) decides who may unmute. It is only read at startup and not saved in `preferences.json`.

- `1`: Home Assistant's **Mute** switch and peripherals (`mute_mic` / `unmute_mic` in API version 1, `muted_on` / `muted_off` in version 2) can mute and unmute.
- `0`: only a peripheral can unmute (`unmute_mic` / `muted_off`, for example a physical mute switch). Home Assistant gets a read-only **Mute** sensor instead of the switch.

Do not confuse this with the **media player mute**, which sets the shared volume to 0, see [Volume](#volume).

**Hardware mute.** Some hardware mutes its microphone itself. That is separate from this switch: LVA only learns about it from a version 2 peripheral, see [peripheral_api/v2.md](peripheral_api/v2.md#hardware-mute). Neither mute triggers the other, and Home Assistant sees the hardware mute through the peripheral, not through LVA.

---

## Volume

- There is **one shared volume** for music, all assistant sounds (chimes, replies) and the timer alarm. The media player entity and a peripheral's volume buttons change all of them. By default it is set in LVA's own players; it can be set on the output device instead, see *Volume hardware sync* below.
- The volume is saved in `preferences.json` and restored after a restart.
- **First start.** A missing preferences file is created at startup with the defaults (info log). Startup may write it again, for example when the default wake words are stored, when no duck volume reduction is stored yet, or when `--enable-thinking-sound`, `--duck-volume-reduction`, `--mic-volume`, `--mic-auto-gain` or `--mic-noise-suppression` is set.
- **Media player mute** (the speaker icon on the card) sets the volume to 0 (music, assistant sounds, timer alarm) and remembers the previous value. Unmuting restores it.
- **Ducking** is temporary and independent of the set volume, see [Ducking](#ducking).
- **Mic Volume** controls the microphone level and does not affect playback, see [configuration.md](configuration.md). It is saved in `preferences.json`. Only an explicitly given `--mic-volume` (0 to 100) overrides the stored value at start. Without it, the stored value is used, or 100 if none is stored yet.

**Volume hardware sync (`--enable-volume-hardware-sync 1`, `ENABLE_VOLUME_HARDWARE_SYNC=1`).** By default (`0`) the volume is set in LVA's own players. With `1` LVA sets it on the **sink** of its output device in PulseAudio/PipeWire instead, and its players always play at 100 % (ducking still lowers them).

- **Which sink.** The one named in `--audio-output-device` (`pulse/<sink>` or `pipewire/<sink>`), the default sink for `pulse` alone. If `--music-output-device` names another sink, both get the volume. An output device that does not play through PulseAudio/PipeWire logs a warning and uses the default sink.
- **Setting.** A volume set on the media player entity or by a peripheral, and the media player mute (volume 0), are set on the sink. At start, the stored volume is set as soon as the sound server is reachable.
- **Following.** When someone else changes the sink volume (the buttons of a USB speaker, `pactl`, a desktop mixer), LVA takes it over like a volume set in Home Assistant: the entity and the peripherals follow, it is saved, and it ends a media player mute. Above 100 % counts as 100 %. The same happens when LVA reconnects to the sound server and the sink volume is not the one LVA set last.
- The sink volume changes everything that plays on that sink, not only LVA.
- **Sendspin player.** Volume and mute are not synced with the Sendspin group in either direction (see [Sendspin player](#sendspin-player)), because a Sendspin player on the same sink would be lowered twice. With the Sendspin bridge on, LVA logs a warning about this at startup. Ducking of the Sendspin player is not affected.
- **Sound server unreachable.** LVA logs a warning and retries (after 1 s, then up to every 60 s), and sets the last requested volume once it is reachable. A missing sink logs `Cannot set the volume: sink <name> not found in the sound server`.

---

## Directories and files at startup

At startup LVA checks every directory and file it needs and creates missing directories: the preferences and encryption key files before it loads the encryption key, the wake word directories before it loads the wake words.

| Path | Needed |
|---|---|
| Wake word directories below `--wake-word-root-dir` (`internal`, `downloaded` and `custom`, each with `microwakeword` and `openwakeword`) | created if missing, readable |
| `downloaded/microwakeword` (wake words downloaded from Home Assistant) | also writable |
| `--preferences-file` | readable and writable; if it does not exist yet, its directory is created if missing and must be writable |
| `--encryption-key-file`, only with `--enable-encryption` | readable (write access is not needed); if it does not exist yet, its directory is created if missing and must be writable |

If a path cannot be used, LVA exits with a non-zero status before it connects to anything:

- It logs one error per path, naming the path and the problem: it cannot be created, read or written, or a file is where a directory is needed (or the other way round).
- For missing permissions or a read-only file system, the error also names the user and group LVA runs as and the owner and permissions of the path (or of the nearest existing directory above it), and how to fix it. In Docker: use the `docker-compose.yml` of the same LVA version as the image, so the volumes and the `fix-permissions` service match. Without Docker: give the user access.
- Then it logs that it stopped: `Cannot use the preferences or encryption key file, app stopped.` or `Cannot use the wake word directories below <root>, app stopped.`

### Docker Compose version

`docker-compose.yml` and `docker-compose.dev.yml` set `LVA_COMPOSE_VERSION` in the environment of the LVA container. It numbers the layout of the Compose file (volumes, mounts) and goes up when the image needs a changed Compose file. It belongs to the Compose file and is not set in `.env`. A Compose file without it is version 1 (the `docker-compose.yml` up to 1.1.18). The image checks it before LVA starts and, when supported, logs `Compose version: <n> (this image supports <oldest> to <current>)`:

| Compose version | What happens |
|---|---|
| current (2) | LVA starts normally. |
| older, but still supported (1) | LVA starts and logs a warning that `docker-compose.yml` is outdated, with a link to the current one. |
| newer than the image knows | The container logs an error that the Compose file needs a newer image and exits with status 1 before LVA starts. |
| older than the image supports, or not a number | The container logs an error and exits with status 1 before LVA starts. |

**Compose version 1.** Its volume for downloaded wake words is mounted at `/app/local`, and its `fix-permissions` service gives LVA no write access to `/app/wakewords/downloaded`, so LVA would stop with a path error.

- With compose version 1, no `WAKE_WORD_ROOT_DIR`, `/app/wakewords/downloaded` not writable and `/app/local` writable, the image builds a wake word root in `/tmp/lva-wakewords` instead: `internal` and `custom` point to the directories in `/app/wakewords`, `downloaded` to the volume at `/app/local`.
- Wake words that 1.1.18 or older downloaded (`/app/local/external_wake_words`) are copied to `/app/local/microwakeword`, unless a file of the same name is there, so they are found without a new download. They are copied, not moved, so an older image still finds them. The image logs a warning with the number of copied files.
- Compose version 1 does not mount the Sendspin control directory, so the Sendspin bridge has no control socket there.

---

## Version

LVA logs its version at startup (`Version: <version>`) and reports it to Home Assistant as the device version (`project_version` of the ESPHome device info). It is the version of the installed `linux-voice-assistant` package. setuptools-scm derives it from the Git tags at install time (`[tool.setuptools_scm]` in `pyproject.toml`): on a tag it is the tag's version, on a later commit the next version with the number of commits since the tag and the commit.

| Where LVA runs | Version, for example |
|---|---|
| Release image (tag `v2.1.1`, `v1.3.0-alpha1`) | `2.1.1`, `1.3.0a1` |
| `nightly` image (11 commits after `v2.1.1`) | `2.1.2.dev11+g572dec1` |
| Image of pull request 319 | `2.1.2.dev3+gabc1234.pr319` |
| Bare metal, installed with `./script/setup` | Version of the checkout when it was installed. Uncommitted changes add `.d<date>` (`2.1.2.dev11+g572dec1.d20261208`). |
| `docker-compose.dev.yml` | Version of the checkout when the `venv` service installed the package (at every start), read from the read-only mounted `.git`, marked with `development` (`2.1.2.dev26+g9d24569.development`, on a tag `2.1.1+development`). Uncommitted changes add no date. |
| `docker-compose.dev.yml` in a git worktree (its `.git` is only a file pointing to a path of the host) | `0+development` |
| An image built without the build argument `VERSION`, a checkout without Git | `0+unknown` |
| Package not installed (started from the source without installing it) | `unknown` |

The version is read from the package metadata, so a new commit only shows after the package is installed again.

---

## Microphone failure

**Failed stream.** If the audio server reports that the microphone stream failed (device suspended or unplugged, PipeWire/PulseAudio restarted), the assistant logs an error naming the microphone and reopens it at once. If that fails, it tries once more after 2 seconds.

- After a successful reconnect, listening continues without a restart. Both attempts reopen the device chosen at startup (also a monitor source chosen with `--audio-input-device`), not the current default input.
- If the second attempt fails too, the assistant logs the error and exits with a non-zero status, so Docker (`restart: unless-stopped`) or systemd (`Restart=on-failure`) restarts it.

**Unplugged microphone.** When the microphone in use (for example a USB microphone or sound board) is unplugged, both attempts fail and the assistant stops with exit code 1. Docker or systemd restarts it if set up as above; without them it stays stopped. After the restart:

- **Without `--audio-input-device`:** it looks up the default input again, which is now whatever the audio server uses (for example the built-in microphone). A monitor source is skipped for the first remaining microphone; with no microphone left it exits again with exit code 1, see [Microphone and monitor sources](#microphone-and-monitor-sources). A replugged USB device is used again only after the next restart, and only if the audio server makes it the default input again.
- **With `--audio-input-device`:** it looks for that device only. While it is unplugged, it logs `No microphone found` and exits with exit code 1, so Docker or systemd keeps restarting it until the device is back.
- **With `--output-only`:** in both cases it does not exit without a microphone and runs without recording, see [Microphone and monitor sources](#microphone-and-monitor-sources).

**Stuck microphone.** The microphone can also stop delivering audio without a reported failure, for example when its source is suspended. The assistant records all the time (also while muted and without Home Assistant), so this never happens on purpose.

- It checks every 5 seconds. If no audio arrived for 10 to 15 seconds (counted from when it started waiting, opening and reconnecting included), it logs an error naming the microphone and exits with a non-zero status.
- It does not try to reconnect first, because the stuck recording cannot be interrupted safely.
- A process paused as a whole (for example with `docker pause`) does not count as stuck.

**Not detected.** If the microphone disappears and the audio server moves the recording to another source, audio keeps arriving and the assistant keeps running on that source, possibly a monitor source that hears its own speaker. PulseAudio does this with `module-rescue-streams`, PipeWire (through WirePlumber) by default. To prevent it with PulseAudio, remove `load-module module-rescue-streams` from its `default.pa`; the recording then fails and the assistant exits as described above.

---

## Peripheral API versions

The peripheral API is versioned. Choosing a version and what LVA does in each version is described in [peripheral_api/readme.md](peripheral_api/readme.md) and the specification of each version.

**Access.** The peripheral API has no authentication. By default it is bound to `127.0.0.1` (`--peripheral-host`), so only peripherals on the same machine can connect, including containers with `network_mode: host`. A peripheral on another device, or in a container with its own network, needs `--peripheral-host 0.0.0.0` (or another address). For any address other than `127.0.0.1`, `::1` or `localhost`, LVA logs a warning at startup that every device on the network can reach it.

**Entities of version 1 peripherals.** A version 1 peripheral can add a light, a button and a button lock to the device in Home Assistant (`register_*`). Home Assistant only sees an entity when it reads the entity list, which it does when it connects. LVA does not wait for peripherals at startup; it serves Home Assistant right away. LVA and the peripherals tell each other their status (`starting`, `started`, `connected`, `disconnected`, see [v1.md](peripheral_api/v1.md#status-handshake)):

- A peripheral that reports `connected` (after its `register_*` commands) before Home Assistant is connected needs nothing: Home Assistant reads its entities when it connects.
- If it reports `connected` while Home Assistant is connected and misses entities, LVA closes its connections so Home Assistant reconnects and reads the entity list. Home Assistant misses entities when LVA has more than in the list Home Assistant read last. A peripheral that registers nothing new causes no reconnect.
- LVA closes the connection at once, with a warning naming the number of missing entities. Once Home Assistant has read the list again, the same entities cause no second reconnect.
- There is no limit on how often this happens: every peripheral that adds entities while Home Assistant is connected gets its reconnect.
- When a peripheral that reported a status disconnects, LVA does the same check, so entities of a peripheral that crashed before reporting `connected` are not lost.
- A peripheral without status: every new registration while Home Assistant is connected leads to the check and reconnect. Its `register_*` commands are not bundled, so one that arrives after Home Assistant has read the list again reconnects once more.
- `--peripheral-startup-wait` (`PERIPHERAL_STARTUP_WAIT`) is removed. It is still accepted and ignored with a warning.

How the reconnect works. The ESPHome protocol has no message that makes Home Assistant read the entity list again, so LVA closes the connection:

1. The peripheral sends `peripheral_status` `started`, then its `register_*` commands. LVA adds each entity to its list at once; Home Assistant does not see it yet. While the peripheral has a status, a registration does not trigger the check (debug log only).
2. The peripheral sends `peripheral_status` `connected`. LVA checks whether Home Assistant is connected and whether its list has more entities than Home Assistant read with its last `ListEntitiesRequest`. If not, nothing happens (debug log with both numbers).
3. If entities are missing, LVA logs a warning (`Home Assistant misses <n> entities registered by peripherals (after <trigger>): closing its connection so it reconnects and reads the entity list again`) and closes every client connection at once. This is the reconnect of the wake word list reload (see [Wake word names in Home Assistant](#wake-word-names-in-home-assistant)), without its 1 s wait.
4. Home Assistant sees an unexpected disconnect and reconnects at once (reconnect logic of `aioesphomeapi`). It reads the entity list and creates the new entities. LVA stores the number of entities it read.
5. A later check (another registration, another `connected`) finds nothing missing.

Music of LVA's music player keeps playing during this reconnect, also if Home Assistant does not come back. Everything else behaves as on any disconnect (see [Connection to Home Assistant](#connection-to-home-assistant)): assistant playback stops, ducking ends, a ringing timer keeps ringing.

**Status of version 2 peripherals.** Version 2 has the same status handshake (see [v2.md](peripheral_api/v2.md#status-handshake)). Its `lva_status` has the same four values (`starting`, `started`, `connected`, `disconnected`), so a version 2 peripheral sees `starting` or `started` before Home Assistant connected the first time. The peripheral reports its own status with the event `peripheral_status`. LVA logs it; nothing else depends on it, because LVA creates no Home Assistant entities for a version 2 peripheral.

---

## Connection to Home Assistant

- **Discovery.** Home Assistant discovers LVA via mDNS (ESPHome integration). Several clients can be connected at the same time.
- **Without mDNS.** With `--enable-zeroconf 0` LVA announces nothing, so Home Assistant does not discover it. Add it manually in the ESPHome integration with the host IP address and port `6053` (`--port`). Everything else (ESPHome API, peripheral API, `zeroconf` peripheral events) works as before.
- **Identity.** Home Assistant knows the device by its MAC address, which is also in its name (`lva-<mac>`): by default the network interface's. With `--mac-address` it is that one instead, so the device stays the same when the machine uses another interface, and several instances on one machine get one identity each.
- **Reconnect.** When Home Assistant reconnects (for example after a restart), settings and entities are kept. Playback is not interrupted while at least one client stays connected. When a client disconnects while others stay (for example an overlapping reconnect), the most recently connected remaining client takes over, and the wake word keeps working.
- **Last client disconnects.** LVA **stops music and assistant playback**, goes idle and waits for Home Assistant to reconnect.
  - Music keeps playing when LVA closed the connections itself so Home Assistant reads the device again (wake word list, entities of peripherals).
  - A Sendspin player is not stopped, see [Sendspin player](#sendspin-player).
  - A ringing timer keeps ringing on its alarm player, see [Timers](#timers).
- **Peripherals** are told when Home Assistant is connected (`zeroconf` event with status `connected`) and that it is lost (`disconnected`) only when the **last** client disconnects. Other clients connecting or disconnecting meanwhile report no disconnect (peripheral API version 2: `lva_status` stays `connected`).
- **Logging.** Every connection is logged at debug level with the client address and the number of open connections: when it connects, authenticates and disconnects (with the reason), and which client starts the voice pipelines afterwards.

**Encryption.** With `--enable-encryption`, the connection is encrypted as on ESPHome devices with an API encryption key. Without it the connection is plaintext.

- The key is read from `--encryption-key-file` (default: `encryption.key` next to the preferences file). Home Assistant asks for it when adding the device; clients without it (or with another one) are refused.
- A missing key file is created with a new random key (readable only by its user), with a warning naming the path. The key itself is never logged: read it from the file to enter it in Home Assistant.
- LVA warns if the key file is accessible by other users (group/other permission bits set). It refuses to start if the file cannot be read or does not hold 32 bytes of base64.

**Dead connections.** A connection that goes silent without being closed (a Wi-Fi drop, a DHCP renewal) is closed by the kernel after about 10 s: 4 s without traffic, then 3 unanswered keepalive probes 2 s apart, or 10 s of unacknowledged data. It is then handled like any other disconnect.

- The timings are fixed, so a network stall longer than 10 s ends the connection, and Home Assistant reconnects.
- This relies on Linux socket options, each set on its own. If the kernel refuses some, keepalive works with the others but may close later than 10 s, or not at all if the basic keepalive switch is refused. LVA logs a warning naming the options that could not be set.

**Changing network address.** The ESPHome server listens on the IPv4 address that the network interface (`--network-interface`, default: the interface of the default gateway) had at startup.

- LVA reads the address again whenever **a** client disconnects, even if others stay, and every 30 s as a fallback.
- If it is **different**, LVA listens on the new address, stops listening on the old one and announces the new address over mDNS (without restarting mDNS). If it is the same, nothing happens.
- If the interface has **no address** yet, or moving fails, LVA retries after 1 s, then 2 s, 4 s and so on up to every 60 s. Without mDNS (`--enable-zeroconf 0`) only the listener moves.
- With `--host` the address is fixed and never checked or replaced.
- An open connection is not closed by the move; keepalive ends it if it is dead.

---

## Quick reference: what happens to music?

| Situation | Music |
|-----------|-------|
| Wake word detected / button starts listening | Ducked. While Home Assistant verifies wake words: only once it accepts the wake word, not at all if it rejects it or does not answer in time |
| Listening, thinking, speaking | Stays ducked |
| Conversation finished | Restored to 100 % of the set volume |
| Follow-up question (continued conversation) | Stays ducked until the conversation ends |
| Voice announcement (`assist_satellite.announce`) | Ducked, restored after |
| Media player announcement / `tts.speak` (`announce: true`), music playing | Ducked during the announcement, restored after |
| Media player announcement, music paused | Stays paused |
| Timer finishes | Ducked while ringing, restored when ringing stops |
| The assistant speaks while a timer rings | Stays ducked, the alarm is lowered too, see [Timers](#timers) |
| Stop word said | Music is not stopped, only restored from ducking |
| Same situations with a Sendspin player | While it plays: its stream lowered (`pulse`, default), stopped (`stop`) or its group volume lowered (`duck`), see [Sendspin player](#sendspin-player) |
| Mute switch toggled | Unchanged |
| Media player stop (Home Assistant / peripheral) | Stopped |
| Last Home Assistant client disconnects | Stopped (kept when LVA closed the connections itself so Home Assistant reads the device again) |

"Ducked" means lowered by the duck volume reduction (50 % by default), see [Ducking](#ducking).

> **Note:** This page was written from the program logic. Behavior that depends on audio hardware (exact timing of chimes, ducking audibility) depends on your sound card and audio server.
