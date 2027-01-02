# Behavior Guide

This page describes what Linux Voice Assistant (LVA) does in everyday situations, from the user's point of view: what happens to music when you talk to the assistant, what happens when a timer rings, what the stop word does, and so on.

For the list of Home Assistant entities see [configuration.md](configuration.md). For the events sent to hardware peripherals see [peripheral_api/readme.md](peripheral_api/readme.md), for what peripherals can trigger see the specification of each version ([v1](peripheral_api/v1.md), [v2](peripheral_api/v2.md)).

---

## Contents

- [Basics: three audio channels](#basics-three-audio-channels)
- [Talking to the assistant](#talking-to-the-assistant)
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
- [Voice Incubator mode (experimental)](#voice-incubator-mode-experimental)
- [Quick reference: what happens to music?](#quick-reference-what-happens-to-music)

---

## Basics: three audio channels

LVA has three independent audio players that share one volume setting:

| Player | Used for |
|--------|----------|
| **Music player** | Media sent from Home Assistant (music, radio, `media_player.play_media` without `announce`) |
| **Assistant player** | Wake / mute / unmute chimes, the thinking sound, the continued conversation sound, spoken replies (TTS), announcements, button sounds |
| **Alarm player** | The sound of a ringing timer |

The music player can be sent to a different sound card with `--music-output-device`. By default all of them use `--audio-output-device`; the alarm player has no device option of its own. `--audio-output-device` defaults to `pulse`, the default PulseAudio output (PulseAudio itself, or PipeWire through `pipewire-pulse`). With `pulse` alone LVA names no device, so the sound server decides where the sound goes and the output follows a change of the default output while LVA runs, for example when a USB sound card is unplugged (observed with PipeWire). A device name carries its mpv driver as a prefix (for example `pulse/...`) and that driver is used.

At startup LVA checks `--audio-output-device` and `--music-output-device` against the devices mpv reports (the list of `--list-output-devices`; a bare driver name like `pulse` matches any of its devices), because mpv accepts an unknown name and then plays nothing. If a name is unknown, LVA logs `Audio output device '<name>' not found.` with the available devices and exits with exit code 1. If mpv does not report its devices within 20 seconds or fails to, LVA logs a warning naming the step that did not finish, skips the check and starts anyway; `--list-output-devices` then exits with exit code 1 instead of printing a list.

**Output Device Default in Home Assistant.** The select **Output Device Default** on the device page offers the output devices of the sound server by their mpv names, the same names `--list-output-devices` prints and `--audio-output-device` accepts: `pulse` (the default output of the sound server, which mpv does not list itself) followed by every `pulse/<sink>` device, and the same for `pipewire` if mpv reports it. Devices of other mpv drivers (`alsa/...`, `jack`, `auto`, ...) are not offered, except `--audio-output-device` and the active device, which are always offered. LVA reads the list once at startup (the same list as the startup check below) and again in the background each time Home Assistant connects; when the offered devices changed, LVA logs `Offered audio output devices changed` and Home Assistant shows the new list the next time it reads the entities, which is the connection that started the refresh if the list was read before Home Assistant asked for the entities, otherwise the next one. If mpv does not report its devices, the list read before is kept. Choosing a device switches the assistant player, the alarm player and the music player to that device; what they play moves to the new device and keeps playing (a reply, an announcement, a ringing timer, music). The music player only follows while the **Output Device Music** select (below) is set to `Same as Output Device Default`; otherwise it is left alone and keeps its own device. Choosing `pulse` switches back to the default output of the sound server. Choosing the device that is already active changes nothing. A device that is not offered is not switched to: LVA logs a warning and the select shows the active device again. The choice is stored in `preferences.json` and used at the next start, unless `--audio-output-device` names a device (`pulse/...`), which then wins at every start and is shown by the select; a bare driver name such as the default `pulse` does not win. If mpv does not report the stored device at startup (for example a Bluetooth speaker that is switched off), LVA logs `Output device '<name>' chosen in Home Assistant not found, using --audio-output-device '<name>'` and starts with `--audio-output-device`; the choice stays stored and is used again at a later start when the device is back. If mpv does not report its devices at all, the stored device is used unchecked.

**Output Device Music in Home Assistant.** The select **Output Device Music** chooses the device of the music player, the counterpart of `--music-output-device`. It offers `Same as Output Device Default` first (the music plays where the assistant sounds play and follows the Output Device Default select), then the same devices as the Output Device Default select, plus `--music-output-device` and the active device. Without `--music-output-device` and without a choice it shows `Same as Output Device Default`. The list is read and refreshed together with the Output Device Default select. Choosing an option switches the music player to the new device only if the device it plays on changes; music that plays moves along and keeps playing (for example choosing `Same as Output Device Default` while the music already plays on that device changes nothing audible; the choice is still stored). The assistant player and the alarm player are never touched. Choosing the option that is already active changes nothing, an option that is not offered is not switched to (warning in the log, the select shows the active option again). The choice is stored in `preferences.json` and used at the next start, with the same rules as the Output Device Default select: `--music-output-device` wins when it names a device (`pulse/...`), a bare driver name or no option does not; a stored device that mpv does not report at startup is not used (log `Output device '<name>' chosen in Home Assistant not found, using --music-output-device '<value>'`, where the value is `Same as Output Device Default` without `--music-output-device`), the music then plays on `--music-output-device` or follows the audio output.

The microphone is chosen with `--audio-input-device`, by its name (or a part of it) from `--list-input-devices`. Without it, LVA uses the **default input** (default source) of PulseAudio/PipeWire, not the first entry of that list (unless the default input is a monitor source, see below); the list does not mark which entry is the default. Unlike the output, LVA looks the default input up **once at startup** and then keeps recording from that device: if the default input is changed later, LVA does not follow the change until it is restarted. What happens when that device disappears is described under [Microphone failure](#microphone-failure).

**Monitor sources.** Besides microphones, the audio server offers *monitor sources*, which record what a speaker plays (the audio server can make one the default input, for example when no microphone is connected). `--list-input-devices` shows microphones and monitor sources in two separate lists. Without `--audio-input-device`, a monitor source is never used: if the default input is a monitor source, LVA skips it with a warning in the log and records from the first microphone of the list instead. It does the same, without the warning, when the audio server reports no default input. A monitor source can still be chosen on purpose with `--audio-input-device`, and LVA then logs a warning that it records a speaker output; the name is searched among the microphones first and only then among the monitor sources, so a part of a name that matches both (for example `Built-in Audio`) chooses the microphone. If no device can be used, LVA logs an error starting with `No microphone found`, lists the available input devices and exits with exit code 1, so Docker or systemd tries again. This applies both without `--audio-input-device` when there is no microphone (no input device at all, or only monitor sources) and with `--audio-input-device` when the given name matches no device.

**Output only without a microphone.** With `--output-only` a microphone is optional. If none is found in the cases above, LVA logs a warning starting with `No microphone found` instead of the error, does not exit and runs without recording: there is no wake word, no stop word during announcements and no check for a stuck microphone. If a microphone is found, it is used as described above.

All players start a sound as soon as the output accepts it; no silence is played ahead of it, and the sound is played to its end. When playback is paused, the player pauses its output stream instead of feeding it silence.

Two rules apply everywhere:

- **Music is never ended by the assistant on its own.** During a conversation it is lowered (*ducked*). During a TTS / announcement sent to the media player (for example `tts.speak` with `announce: true`) it is **ducked** for the duration of the announcement and then restored, and the media player reports `announcing`. Only an explicit *stop* from Home Assistant or a peripheral, or losing the connection to Home Assistant (see below), stops it for good.
- **Ducking** means the music volume is reduced by the **duck volume reduction**, by default **50 %** of the volume you set. When the interaction is over it returns to 100 % of your set volume. The music stays ducked as long as something still wants it ducked: a conversation, a ringing timer, a voice announcement and a media player announcement ask for it separately, so the music returns to full volume only when all of them are over. For example, a timer that is stopped during a conversation does not end the ducking of the conversation. The **alarm** of a ringing timer is ducked in the same way while the assistant talks or an announcement plays: it is lowered by the same reduction together with the music and returns to full volume when the conversation or announcement is over. A ringing timer ducks the music only, never its own alarm. When the last Home Assistant client disconnects, all of them are released, except the one of a ringing timer, which keeps ringing.
- **Duck volume reduction.** One value in percent of the set volume says how far ducking lowers: `0` leaves the volume as it is, `50` (the default) halves it, `100` silences it. It applies to every reason for ducking (conversation, voice announcement, media player announcement, ringing timer) and to every player that is lowered: LVA's music in `duck` mode, the alarm of a ringing timer and a Sendspin player in `pulse` and `duck` mode. It does not apply where nothing is lowered: `--mpv-player-duck-mode pause` and `--sendspin-player-duck-mode stop`. It is set with the number *Duck volume reduction* in Home Assistant and stored in `preferences.json` (`duck_volume_reduction`), so it survives a restart. `--duck-volume-reduction` (`DUCK_VOLUME_REDUCTION`) sets and stores it on every start, so a value set in Home Assistant lasts only until the next start; without the option the stored value is used. If none is stored yet (first start, or a preferences file from a version without the setting), 50 is used and written to `preferences.json` at startup. A stored value outside 0 to 100 is clamped with a warning. A change applies from the next ducking on: what is ducked right now keeps its volume until the ducking ends, also when another reason for ducking joins it. A Sendspin stream that is still remembered as ducked (see [Sendspin player](#sendspin-player)) is restored to its volume from before, whatever the value is now.
- **When a sound counts as finished.** Whatever waits for a sound or reply (listening after the wake sound, restoring the music, the next sound of a playlist, the pause before the timer sound repeats) starts when the sound has been played out of the speaker, about 0.1 s after its last sample. The output keeps up to about a second of audio in a buffer, so LVA works out how much of the file is still in it from the file's length and the position played so far. A short chime therefore ends after its own length, not after a fixed second. If the length of the file is unknown (for example a stream), LVA waits a fixed 0.9 s. The wait is logged at debug level (`Playout delay`, with the length, the played position and the time left).
- **Pause mode (`--mpv-player-duck-mode pause`, `MPV_PLAYER_DUCK_MODE=pause`).** The default is `duck`, which lowers the volume as described above. With `pause` the music of LVA is **paused** instead of lowered, and resumed when the last reason for ducking is over. Music that was already paused stays paused. A pause or stop from Home Assistant or a peripheral during that time takes over, so the music is not resumed against it. While it is paused for ducking, the media player keeps reporting `playing`. Music that is started while it is ducked plays at full volume, because nothing pauses it again. The option only applies to the music player, not to the assistant player (announcements, chimes, TTS) nor the alarm player (timer sound): the alarm is always lowered by the duck volume reduction, never paused.

---

## Talking to the assistant

A normal voice interaction runs through these phases. They describe the **standard pipeline**. LVA has other voice pipelines that can be chosen; in the Second-verification pipeline, used while Home Assistant verifies wake words, phases 1 and 2 differ, see [Voice pipelines](#voice-pipelines-different-ways-a-conversation-runs).

| # | Phase | What you hear / what happens | Music |
|---|-------|------------------------------|-------|
| 1 | **Wake word** is detected | The wake sound plays (`--wakeup-sound`). | Ducked immediately |
| 2 | **Listening** | Your speech is streamed to Home Assistant. LVA asks Home Assistant not to change the audio (no noise suppression, no automatic gain, volume unchanged), because LVA already applies Mic Volume and, if switched on, its own noise suppression and automatic gain. By default listening starts when the wake sound has finished playing. For wake-word detections, `--listen-during-wake-sound` starts it right away, so you can talk over the chime. A button start (`start_listening` in API version 1, `listening_start` in API version 2) waits for the start-listening sound to finish. | Stays ducked |
| 3 | **Thinking** | Home Assistant processes the request. If the *Thinking Sound* switch is on, a short sound plays. | Stays ducked |
| 4 | **Speaking** | The spoken reply (TTS) plays. The stop word is now active. | Stays ducked |
| 5 | **Done** | The assistant returns to idle. | Restored to full volume after the reply has finished playing |

Details:

- **No wake word during a conversation.** While a conversation is running (phases 1–4, including the delay before a follow-up and the pipeline ended sound) the wake word models are paused and do not listen at all. This prevents the assistant from triggering itself on its own voice and saves CPU. They are reset when the conversation ends, so audio from before the pause is never scored. See the dead zone below.
- **Dead zone after a conversation (about 0.2 s).** When the wake word models resume, they have to refill their sliding windows before they can score anything. For about 0.2 s after a conversation ended, a wake word is therefore not detected. The same applies when the assistant is started. Only a wake word spoken in this short time is affected; everything after that is detected as usual. This is the same behavior as the stop word has after it becomes active (see [The stop word](#the-stop-word)).
- **Refractory period (`--refractory-seconds`, default 0 = off).** Optional extra block. When set above 0, every detection after an accepted wake word, of any wake word, is blocked for this many seconds and discarded. By default it is off, because the wake word models are already paused while a conversation runs, which prevents repeated triggers. It can still help with a very short conversation or a wake word that is detected again right after the pause ends. The wake word models keep running during that time; only their result is dropped. Each blocked detection is logged at debug level (`blocked by refractory period`, with the probability, the threshold and the time left). Setting it to `0` (the default) turns the block off. The period is counted from the accepted detection, not from the end of the conversation, so it matters mostly for very short conversations.
- **Early speech.** If Home Assistant streams the reply (the response starts before it is complete), playback starts as soon as the first part is available.
- **No spoken reply.** If the pipeline finishes without any speech (for example no speech was detected, an error, or a command with no reply), the pipeline ended sound (`--pipeline-ended-sound`) plays. Afterwards the assistant goes back to idle and music is restored. The sound is not played after announcements, when the reply is stopped with the stop word or a peripheral, when another satellite heard the same wake word and Home Assistant gave the run to it (`duplicate_wake_up_detected`), or when Home Assistant ends the run right after speech recognition because something else handles the transcript (for example the answer to a question asked by an automation).
- **Continued conversation.** If Home Assistant asks a follow-up question, the assistant listens again after the reply, without a wake word. It waits `--continue-conversation-delay` (default 0.5 s) after the reply so the microphone does not record the tail of its own voice. Music stays ducked through the whole conversation and is restored only when the conversation ends. The follow-up runs on the same pipeline as the wake word that started the conversation. After a button press or an announcement from Home Assistant there is no wake word, so the first pipeline is used. If you mute the assistant during that delay, the follow-up is skipped and music is restored.
- **Continued conversation sound.** With `--enable-continue-conversation-sound 1` (default 0 = off; there is no switch for it in Home Assistant), a sound tells you that the assistant listens again: `--continue-conversation-sound`, by default `sounds/wake_word_triggered.flac`, the file of the default wake sound (`--wakeup-sound` does not change it). It plays after the delay above, also after an announcement that starts a conversation. Listening starts when the sound has finished, with `--listen-during-wake-sound` right away. Without `--listen-during-wake-sound`, stopping the sound with a peripheral's stop command means that the assistant does not listen and plays the pipeline ended sound (see "Stopping by peripheral" below); losing the connection to Home Assistant while it plays means that the assistant does not listen, and music is restored. A muted assistant plays no sound.
- **Wake word while a timer rings.** Saying the wake word silences the ringing timer and starts a normal interaction. While Home Assistant verifies wake words, the timer is silenced on the detection, before Home Assistant has decided; a rejected wake word does not make it ring again.
- **Starting by button.** A peripheral button can start listening without a wake word. Instead of the wake sound, the start-listening sound (`--start-listening-sound`) plays, and listening starts when it has finished, also with `--listen-during-wake-sound`. Everything else is identical. This also silences a ringing timer. It does nothing while no wake word is active, see below.
- **Difference to the Home Assistant Voice PE (button start).** Like LVA, the Voice PE plays its own sound for a press of the centre button, not the wake sound. It differs in when it starts to listen: the Voice PE starts 300 ms after it has started the sound, LVA only when the start-listening sound has finished, also with `--listen-during-wake-sound`. While Home Assistant verifies wake words, both still play the button sound.
- **Stopping by peripheral.** A peripheral can stop the conversation in every phase, whether it was started by the wake word, by a button or as a follow-up (`stop_pipeline` in API version 1, `listening_stop` in API version 2). While the wake sound or start-listening sound plays, while the assistant listens or while Home Assistant is thinking, LVA stops streaming the microphone and aborts the run in Home Assistant, so Home Assistant does not answer. The sound and the thinking sound are cut off and the pipeline ended sound (`--pipeline-ended-sound`) plays, so you hear that the assistant stopped. When it has finished, music is restored and the assistant returns to idle; without a pipeline ended sound this happens at once. The wake words stay paused while the sound plays. In the pause before a follow-up question and while the continued conversation sound plays, the follow-up is skipped in the same way. While a reply or announcement plays, the command acts like the stop word (see [The stop word](#the-stop-word)). Events of the aborted run that Home Assistant still sends are ignored (debug log `Ignoring voice event ... of the run that was stopped`). The stop word itself still works only while something is audible. If the connection to Home Assistant is lost while the wake sound or start-listening sound plays, the assistant does not start listening either and returns to idle, without the pipeline ended sound.
- **Errors.** If the pipeline reports an error, version 1 peripherals receive a `pipeline_error` event, version 2 peripherals the state `pipeline_error`. See [peripheral_api/readme.md](peripheral_api/readme.md).
- **Two wake words.** Home Assistant can activate up to two wake words at once. Each has its own sensitivity setting (*Wake Word 1/2 Sensitivity*). A word keeps its slot while the other one changes, and always uses the sensitivity of its own slot, also when it is the only active word. The sensitivities are stored in the preferences file. A slot without a stored value gets the cutoff (`probability_cutoff`) of its wake word's model, which is stored right away. A value set in Home Assistant is stored and kept while the slot keeps its wake word, also across restarts. When another wake word is selected for the slot, its stored value is replaced by the new model's cutoff, shown in Home Assistant as the new sensitivity. Selecting "No wake word" for a slot keeps its value.
- **Wake word locations.** Wake words are read from `wakewords/internal`, `wakewords/downloaded` and `wakewords/custom` (root: `--wake-word-root-dir`), each with a `microwakeword` and an `openwakeword` subdirectory. The same model in two directories is two separate wake words. `--wake-model` and `--wake-model-2` accept the file name (`hey_jarvis`) or the id of the wake word (`Internal - MWW - Hey Jarvis`). If a file name exists in more than one origin, `custom` wins over `downloaded`, which wins over `internal`. The same applies to the stop word. Wake words that Home Assistant sends are stored in `downloaded`.
- **Wake words from Home Assistant.** Home Assistant offers the microWakeWord models from its `custom_wake_words` folder for download; they appear in the wake word selection as `Download from HA - <phrase>` (for example `Download from HA - Hey Computer`), unless the file is already in `downloaded` (same file name). If several offers have the same phrase, only the first one is listed (logged at debug level). When one is chosen, LVA downloads it into `downloaded` in the background and activates the new selection when the download has finished. Until then the previous wake words stay active, and the assistant keeps working (Home Assistant connection, peripherals, timers). A model already on disk with the same size and SHA-256 is not downloaded again. If a newer selection arrives during a download, the older selection is not applied. A failed download (network error, Home Assistant not answering for 30 s, HTTP error) is logged as a warning and the rest of the selection becomes active; it leaves no partial file in `downloaded`. Every offered wake word and the reason why it is offered or not is logged at debug level. After a download its name changes to the plain phrase, so LVA makes Home Assistant reload the wake word list (see *Wake word names*).
- **Wake word names.** Each wake word has an id made of origin, engine and the phrase from its `.json` file, for example `Internal - MWW - Hey Jarvis`. The id is stored, sent to peripherals and logged, and Home Assistant sends it back when a wake word is chosen. Home Assistant shows a different name: microWakeWord models are named by their plain phrase (`Hey Jarvis`), openWakeWord models by their phrase with ` (OWW)` (`Hey Jarvis (OWW)`). LVA adds the suffix when it loads the model; the `.json` file is not changed. On a detection LVA sends this name as the phrase, because Home Assistant compares it with its wake word select to choose the pipeline, and the Voice support app recognizes the plain microWakeWord phrases (`Okay Nabu`, `Hey Jarvis`, `Hey Mycroft`). Each offered wake word and its name are logged at debug level.
- **One wake word per name.** Home Assistant shows only one option per name, so within one engine LVA offers only one wake word per phrase: `custom` wins over `downloaded`, which wins over `internal`. Phrases are compared without case and surrounding spaces. Each hidden wake word is logged at debug level. A microWakeWord whose phrase is the name of an openWakeWord (for example a custom microWakeWord with the phrase `Hey Jarvis (OWW)`) wins over it, and an error is logged. If two wake words of one origin and engine have the same phrase, only the last one found is used and a warning is logged.
- **Hidden active wake word.** If an active wake word is hidden by another one with the same name (for example a custom `Hey Jarvis` was added while the internal one was active), LVA switches to the offered one when it loads the wake words at startup and logs it. If that one is already in the other slot, the slot becomes empty.
- **Reloading the wake word list in Home Assistant.** Home Assistant reads the list of wake words only when it connects. When the names change, Home Assistant no longer finds the option its wake word select had and shows *No wake word*. After a download, LVA closes every connection 1 s after the download, so Home Assistant reconnects at once and reads the new list; after the update that introduced plain phrases, the first connection already reads it. In the handshake with the new list, LVA closes the connection once more 1 s later, and in the handshake after that it reports only the first active wake word, because Home Assistant restores its first wake word select only from *No wake word* and only with exactly one active wake word. Music of LVA's music player keeps playing during these reconnects, also if Home Assistant does not come back. Everything else behaves as on any disconnect (TTS stops, ducking ends, a ringing timer keeps ringing). With two active wake words, Home Assistant's second select shows *No wake word* afterwards, while LVA keeps listening for both; a warning says to choose it again. Until then, changing the first select in Home Assistant deactivates the second wake word, and the second wake word starts the pipeline of the first assistant, because Home Assistant chooses the pipeline by the text of its select.
- **Stored wake words.** `preferences.json` stores each active wake word with its origin, engine and file name, for example `{"origin": "internal", "engine": "mww", "file_id": "hey_jarvis"}`. Once after the update that introduced this, wake words stored under a former id (`hey_jarvis`) or a name (`Hey Jarvis`, `Hey Jarvis (OWW)` or `Internal - MWW - Hey Jarvis`) are replaced by such an entry and a message is logged. A plain phrase means the microWakeWord model. Values that match nothing are kept and then skipped at startup with a warning. A former id that Home Assistant still sends is resolved to the wake word as well. The numbers of the migrations that ran are stored in `applied_migrations`.
- **No wake word active.** When both wake word selects in Home Assistant are set to *No wake word*, no wake word starts the assistant, and LVA keeps running without any load. A button cannot start listening either, as it does not while muted. The stored wake words are then empty, so after a restart the default wake words (`--wake-model`) are active again.
- **Default wake words.** `--wake-model` fills the first slot and `--wake-model-2` the second one, but only while no wake words are stored yet (first start, or after the preferences file was removed) or none of the stored wake words can be loaded (for example a custom wake word whose file was deleted). The default wake words then replace the stored ones in `preferences.json`. Once the active wake words are stored, the choice made in Home Assistant is kept and both options are ignored. Without `--wake-model-2` (the default), only one wake word is active. If it is unknown, fails to load or is the same as the first wake word, it is skipped with a log message and the assistant starts with one wake word.
- **Default wake words in Home Assistant.** When Home Assistant sets the device up, its wake word selects miss the first configuration handshake and show *No wake word*, although the default wake word is active. So whenever LVA starts with its default wake words (nothing stored, or none of the stored wake words could be loaded), it goes through the same steps as after a rename (see *Reloading the wake word list in Home Assistant*): it closes the connection 1 s after the next handshake, and in the handshake after that it reports only the first active wake word, so Home Assistant shows it in its first select. This is stored in `preferences.json` until done, so it also works if LVA restarts before Home Assistant sets the device up. With `--wake-model-2`, the second select stays at *No wake word* while LVA listens for both, and a warning says to choose it again. If the device was already set up in Home Assistant, this only means one extra reconnect after such a start.

### Voice pipelines: different ways a conversation runs

LVA has several voice pipelines. A voice pipeline is the part of LVA that runs a conversation with Home Assistant, from the wake word or button to the end of the reply. The select **Voice pipeline** in Home Assistant (or `--voice-pipeline` / `VOICE_PIPELINE`, see [configuration](configuration.md#voice-pipeline)) chooses one. Both options are always offered:

| Option | Runs | What is different |
|--------|------|-------------------|
| **Standard** (default, `standard`) | Always | Nothing: everything on this page describes it, unless a section says otherwise |
| **Second-verification** (`second_verification`) | The wake word verification pipeline while Home Assistant asks for wake word audio; otherwise (Home Assistant does not ask, or `--output-only`) the standard pipeline | It keeps the last 1.5 s of microphone audio. A wake word starts the run at once with that audio, **without wake sound**, and music is ducked only once Home Assistant accepts the wake word. Home Assistant can reject it. See [Wake word verification by Home Assistant](#wake-word-verification-by-home-assistant) |

- **Stored choice.** The choice is stored. `--voice-pipeline` sets it at every start; without the option the stored value is kept, which is *Standard* until it is changed. An unknown stored value falls back to *Standard* with a warning. An unknown option sent by Home Assistant is ignored with a warning and the select keeps its value.
- **Active voice pipeline.** The read-only sensor *Active voice pipeline* (*Diagnostic*) shows the pipeline that really runs on the connection: `Standard` or `Second-verification`. While *Second-verification* is chosen but Home Assistant does not ask for wake word audio (the Voice support integration is missing or cannot verify every active wake word, or LVA runs with `--output-only`), it shows `ERROR (fallback to standard enabled)`: the standard pipeline runs, and LVA logs the warning `Voice pipeline second_verification is chosen, but Home Assistant does not ask for wake word audio (...): the standard pipeline runs` once per change. Before Home Assistant has subscribed to the voice assistant on a connection it shows `Standard`. It is updated whenever this changes, also when Home Assistant starts asking at runtime: it subscribes again without reconnecting, and the next conversation runs in the Second-verification pipeline.
- **Only one pipeline at a time.** Each connection to Home Assistant uses one of them. LVA changes to another one only between conversations: while a conversation runs (including its reply, a follow-up question and the pipeline ended sound) or Home Assistant has not yet ended its run, it stays. The new pipeline starts without any audio or state from before. Each change is logged at debug level (`Voice pipeline changed to Second-verification (chosen: second_verification)` or `... to Standard (chosen: ...)`).
- **The same in all.** A button start, follow-up questions, announcements, stopping (stop word and peripherals), mute, ducking and the peripheral events work the same in every pipeline. In the wake word verification pipeline a wake word for which no audio could be kept (empty buffer) starts the conversation as in the standard pipeline, with the wake sound. The same applies if another option was chosen while LVA had not yet changed back to the standard pipeline.

### Wake word verification by Home Assistant

Home Assistant can check a detected wake word itself (with the Voice support app) and reject false detections. For that LVA sends the audio from before the detection along with the start of the run. This is done by the wake word verification pipeline (see [Voice pipelines](#voice-pipelines-different-ways-a-conversation-runs)).

- **When it is active.** Only while Home Assistant asks for it and *Second-verification* is chosen in the select *Voice pipeline*. It is **off by default** (*Standard*). `--voice-pipeline second_verification` (`VOICE_PIPELINE`) chooses it at startup, and the value is stored; without the option the stored value is kept. Home Assistant asks for it only if it can verify **every** active wake word. If one active wake word is unknown to it, nothing is verified, also not the other one. Today the Voice support app knows `Okay Nabu`, `Hey Jarvis` and `Hey Mycroft` as microWakeWord names. openWakeWord names end with ` (OWW)` and are not recognized, so an active openWakeWord turns verification off. This is decided by Home Assistant. With `--output-only` there is no verification. A change (the select, or Home Assistant asking or no longer asking) takes effect between conversations: a conversation that is running ends as it started.
- **Detection.** LVA starts the run at once and sends the last 1.5 s of audio before the detection, then the live audio. **No wake sound plays**, so the command can follow the wake word directly, and `--listen-during-wake-sound` has no effect. Music is **not** ducked yet. Peripherals get `wake_word_detected` and `listening` at once.
- **Accepted.** Music is ducked, and the run continues as usual (phases 2 to 5).
- **Rejected.** LVA stops streaming and goes back to idle. Nothing is played, also not the pipeline ended sound. Version 2 peripherals get the state `wake_word_rejected`, immediately followed by `idle`; version 1 peripherals only get `idle`.
- **Stopped by a peripheral.** `stop_pipeline` (API version 1) or `listening_stop` (API version 2) before the answer or after the acceptance works as in any other run (see *Stopping by peripheral* above): LVA stops streaming, aborts the run in Home Assistant and plays the pipeline ended sound, then goes idle.
- **No answer in time.** LVA waits 2 s from the detection, as the Voice PE does; `--wake-word-verification-timeout` (`WAKE_WORD_VERIFICATION_TIMEOUT`, seconds, above 0) changes that. Then LVA stops the run itself, logs a warning (`wake-word-verification-timeout`) and sends `pipeline_error` to peripherals. It goes idle 1 s later; version 1 peripherals get `idle` then, version 2 peripherals get the state `idle` right after `pipeline_error`. Nothing is played. Wake words are not detected in that second, nor while LVA waits for the answer.
- **No audible feedback.** Without LEDs or other peripherals you hear nothing on a detection while verification is active, also not when the wake word is accepted, as on the Voice PE: a sound would play into the command. Choose *Standard* to keep the wake sound; LVA then starts runs as before.
- **Audio before the detection.** LVA keeps it only while it may be needed: not while muted and not while a conversation runs. It starts empty afterwards, so a wake word said within 1.5 s after a conversation or after unmuting is sent with less audio before it. Each detection logs the size and the level (peak and RMS in dBFS) of the audio of both channels at debug level.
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
| Wake word / conversation | Music is ducked (by the duck volume reduction, 50 % by default) and restored afterwards, see [Talking to the assistant](#talking-to-the-assistant). |
| Timer rings | Music is ducked while the timer rings and restored when it stops, see [Timers](#timers). |
| Mute switch | Does **not** affect music, see [Mute](#mute). |

If music is paused when you start talking to the assistant, it stays paused. Ducking only changes the volume (or pauses the music in `pause` mode, which resumes only music that it paused itself). The music is not resumed automatically at the end of a conversation.

### Sendspin player

A Sendspin player (`sendspin-cli`, for example the [Music Assistant Local Audio add-on](https://github.com/music-assistant/local-audio-addon)) plays outside LVA, so LVA cannot control it through mpv. LVA drives it through the control socket of the player (`control.sock` in `--sendspin-control-dir`, default `/run/sendspin-cli/socket`) and treats it as the music of the media player entity. This is the Sendspin bridge, on by default (`--enable-sendspin-bridge 1`, `ENABLE_SENDSPIN_BRIDGE=1`). With `--enable-sendspin-bridge 0` LVA leaves the player alone and works as without it.

| Situation | Sendspin player / media player entity |
|-----------|---------------------------------------|
| Sendspin plays and LVA's own music player does not | The entity reports `playing`. In every other case (paused, stopped, unknown, not connected to a server, socket unreachable) it reports `idle`, like an ESPHome device: LVA counts only `playing` as playing. LVA's own music has priority: while it plays or is paused, the entity shows that. |
| Pause / Stop from Home Assistant while Sendspin is `playing` | Sent to the Sendspin player (`pause`, `stop`) instead of LVA's music player. The entity then reports `idle`. |
| Play from Home Assistant while LVA's own music neither plays nor is paused | Sent to the Sendspin player (`play`), which continues where it stopped. If LVA's music is paused, Play resumes it. |
| Music started from Home Assistant (`media_player.play_media` without `announce`) while Sendspin is `playing` | Sendspin is **stopped** and LVA's music plays, so only one of them plays. `stop` is a command for the whole Sendspin group. |
| Sendspin starts playing while LVA's own music plays or is paused | LVA's music is **stopped**, so only one of them plays. |
| Sendspin starts playing | Peripherals get `media_player_playing` (version 1), like for music from Home Assistant. Not while a conversation is running, so it does not replace the state of the conversation. |
| Volume or mute set on the media player entity (Home Assistant or peripheral) | Applied to LVA's own volume as before **and** sent to the Sendspin player as its group volume / mute. Not sent with `--enable-volume-hardware-sync 1`, see [Volume](#volume). |
| Volume or mute changed at the Sendspin group (Music Assistant, another player), whether Sendspin plays or not | The entity follows it, also while the player is paused or stopped, so the volume of the card and LVA's shared volume ([Volume](#volume)) change too and both directions stay in sync at all times. Not taken over while LVA ducks the player (in every duck mode, until the last reason for ducking is over, because the group volume is then not the real volume) and for 2 s after LVA set the volume itself. A change made during that time is taken over with the next status after the ducking. Never taken over with `--enable-volume-hardware-sync 1`, see [Volume](#volume). |
| `media_player.play_media` with `sendspin://current` | Resumes the Sendspin player. |
| `media_player.play_media` with any other `sendspin://` URL | Ignored with a warning. LVA cannot make the player connect to a server, the player announces itself over mDNS. |
| Ducking (wake word, button, conversation, voice or media player announcement, timer ringing) | Depends on `--sendspin-player-duck-mode`, see below. The ducking ends when the last of them is over, like for LVA's own music. |
| Last Home Assistant client disconnects | The Sendspin player is **not** stopped and keeps playing. Ducking that ends with the connection ends for it too. |

**Ducking modes** (`--sendspin-player-duck-mode`, `SENDSPIN_PLAYER_DUCK_MODE`):

- **`pulse` (default).** LVA lowers the **sound stream** of the player in PulseAudio/PipeWire by the duck volume reduction (50 % by default) and gives it its volume back afterwards. The player keeps playing. LVA itself sends nothing to the Sendspin group, but the Local Audio add-on notices the change of its stream volume and passes it on to its Sendspin group as a change in percent. So the other players of the group are ducked as well, as expected, and Music Assistant shows the lowered group volume. When LVA gives the stream its volume back, the group follows again. (Observed with the Local Audio add-on, in the LVA log as group volume 10 → 5 → 10 during a conversation; not checked in the sources of `sendspin-cli`.) LVA finds the stream by its application name `sendspin-cli` (`application.name`, or `application.process.binary` when the player plays through the ALSA plugin). It needs the same sound server as the player (in Docker `PULSE_SERVER` of both containers), and the control socket to see that the player plays: like the other modes, `pulse` acts only while the player plays, a player that is paused, stopped or not connected to a server is left alone until it starts playing while ducking is still active.
  - A player that starts playing while ducking is active is ducked within about a second, when LVA reads its status. Once LVA has asked for its stream to be ducked, a new stream of the player (for example after the player restarted it) is lowered as soon as it appears. Only a stream at the volume it had before ducking is lowered, and only a stream still at the ducked volume gets its volume back: a stream whose volume someone changed in the meantime is left alone.
  - The sound server remembers the last volume of an application (stream-restore) and gives it to the next stream of the player. So LVA keeps the volume before and after ducking until it is restored: in `preferences.json` (`sendspin_stream_ducked_from`, `sendspin_stream_ducked_to`), also across a restart of LVA. If the player has no stream when ducking ends, the next stream that starts at the ducked volume gets its volume back.
  - If the sound server cannot be reached, LVA logs a warning once and tries again after 1 s, then 2 s, 4 s and so on up to every 60 s. Nothing is ducked meanwhile. If the player plays but no stream of it is found when ducking starts (for example because it plays through ALSA), nothing is ducked and LVA logs an error (`Cannot duck: no stream of sendspin-cli found in the sound server`). LVA does not switch to another mode.
  - All channels of the stream get the same volume (the mean of the channels before), so a balance set on the stream is lost by ducking.
  - LVA does not take this lowered group volume over into its own volume (see the table above), so the reply of the assistant is not lowered with it.
- **`stop`.** If the player is **playing**, it is **stopped** and started again when ducking ends. The volume is not touched. The stop applies to the whole Sendspin group. A player that is paused, stopped or not connected to a server is left alone, unless it starts playing while ducking is still active: then it is stopped within about a second.
- **`duck`.** If the player is **playing**, the volume of the **whole Sendspin group** is lowered by the duck volume reduction (50 % by default) from its current value and restored when ducking ends. Every player of the group and Music Assistant follow it. A volume change made by someone else while it is ducked is overwritten when ducking ends. A volume set on the media player entity meanwhile becomes the real volume: the group stays ducked relative to it and is restored to it. LVA keeps the volumes before and after ducking in `preferences.json` (`sendspin_ducked_from`, `sendspin_ducked_to`). If LVA starts and finds them, it sets the group volume back once the player answers, but only if it still is the ducked value.

Further details:

- The status is read from the player once a second (`status-kv`), so a change shows up in Home Assistant after up to about a second. The first check runs right when LVA starts.
- Only this status check decides whether the control socket counts as **connected**. Without a Sendspin player the socket does not exist and nothing is controlled through it. If the socket is missing, cannot be opened or the player does not answer within 1 s, the socket counts as not connected, nothing is paused, stopped or mirrored and the entity reports `idle` for Sendspin. LVA logs a critical message once when the socket becomes unreachable (including at startup) and an info message once when it is reachable again. While it is unreachable, the socket is tried less often: every 5 s after 30 s, every 30 s after 120 s and every 60 s after 600 s. `pulse` ducking needs the socket too, to see that the player plays.
- While the socket is not connected (also before the first check), LVA does not try to send anything to it. Every command it would send (play, pause, stop, volume, mute) and every ducking, in every mode, is skipped with an error in the log (`Sendspin command '<command>' not sent: the control socket <path> is not connected`, `Sendspin not ducked now: the control socket <path> is not connected`). A command that fails although the socket counted as connected is logged as a warning and does not change the connection state; the next status check notices it.
- What is still wanted is applied by the status check once the socket is connected again, within about a second: a ducking that is still requested ducks the player if it plays (as in every mode, see above), and a ducking that ended while the socket was not connected is ended then (`stop`: the player is started again, `duck`: the group volume is restored; logged as `Sendspin ducking not ended yet: the control socket <path> is not connected`). Until then LVA counts the player as ducked and does not take over its group volume. In `pulse` mode the stream is restored at once, this needs no control socket. Play, pause, stop, volume and mute that were skipped are not sent later; once the player is reachable, the entity follows its group volume and mute again, see the table above.
- A stop that Music Assistant sends keeps the position, and `sendspin-cli` then reports `paused`. LVA treats everything that is not `playing` as stopped.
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

1. The music is **ducked** (50 % by default, see [Duck volume reduction](#basics-three-audio-channels)), and so is the sound of a ringing timer.
2. An optional pre-announce sound plays, followed by the spoken announcement.
3. The stop word is active while it plays, so you can say "stop" to cut it short.
4. When the announcement ends the music and the sound of a ringing timer are restored to full volume.

If the announcement was started with `start_conversation`, the assistant listens for your answer afterwards, exactly like a continued conversation (the music stays ducked until that conversation ends).

### Media player announcements and TTS (`announce: true`)

Triggered by a `media_player.play_media` call with `announce: true` on the LVA media player, which is also what `tts.speak` with `announce: true` does. The music is **ducked** while the announcement is spoken, like on ESPHome devices, and the media player reports `announcing` until the announcement is over. The sound of a ringing timer is ducked as well, and so is a Sendspin player, see [Sendspin player](#sendspin-player).

| Music state when the announcement arrives | What happens |
|-------------------------------------------|--------------|
| **Playing** | The music is ducked, the announcement plays, then the music returns to full volume. The media player reports `announcing` meanwhile and `playing` afterwards. |
| **Paused** (by you) | The announcement plays, the music stays paused. The media player reports `announcing` meanwhile and `paused` afterwards. |
| **Not playing** | The announcement plays. The media player reports `announcing` meanwhile and `idle` afterwards. |

A second announcement replaces the first one. The announcement also ends when something else plays on the assistant player before it is over, for example a spoken reply of a conversation: the media player then reports the state of the music again (`playing`, `paused` or `idle`) instead of staying `announcing`. A media player announcement asks for the ducking on its own, like a conversation, a ringing timer and a voice announcement do, so the music returns to full volume only when all of them are over. For example, a media player announcement that ends during a voice announcement does not end its ducking. A ringing timer is not affected by an announcement apart from the ducking of its alarm: it keeps ringing.

---

## Timers

Timers are created by voice ("set a timer for 5 minutes") and managed by Home Assistant. LVA keeps its own list of all timers, with the statuses of Home Assistant (`active`, `paused`, `finished`, `cancelled`), counts them down itself and rings them. The list is stored in `preferences.json` on every change, so it outlives a lost connection and a restart of LVA.

To get its timer list back from Home Assistant after a reconnect, the ESPHome option *Allow the device to perform Home Assistant actions* must be turned on, see [Feature: Timer List from Home Assistant](features.md#feature-timer-list-from-home-assistant).

| Event | What happens |
|-------|--------------|
| Timer started / updated | The timer is added to the list or its end time is set again. A timer that Home Assistant reports as paused is kept with the time it had left and does not count down. Peripherals receive `timer_ticking` / `timer_updated` with the remaining time (for example to show a countdown on LEDs). |
| Timer cancelled | The timer is set to `cancelled`. If it was ringing, its ringing stops. Peripherals receive `timer_updated` with 0 seconds left. If no other timer counts down, is paused or rings, the assistant returns to idle. If another one counts down or is paused, peripherals receive `timer_ticking` for it instead (the one that ends first). |
| **Timer finished** (from Home Assistant) | The timer is due now, so it rings at once, see the next line. If it is `finished` already (it rings, or its ringing has ended), nothing happens. |
| **Time is up** | LVA checks its list once a second. A timer whose end time has passed starts ringing, whether Home Assistant is connected or not: the music is **ducked**, the stop word becomes active, peripherals receive `timer_ringing` and the timer sound (`--timer-finished-sound`) plays on repeat on the alarm player with a 1 second pause between repetitions. |
| A second timer finishes while one rings | Peripherals receive `timer_ringing` for it too. The sound keeps playing once, it does not play twice. |
| Timer is ringing and you say the **stop word** | **All** ringing timers stop at once, together with a spoken reply or announcement that is playing. Music is restored. The assistant goes idle, unless the reply asked a follow-up question: it then listens for the answer. |
| Timer is ringing and you say the **wake word** or press the **start-listening button** | All ringing timers stop at once and a normal interaction begins. Not while a conversation is running: the wake word is paused then and the button is ignored. |
| The assistant speaks while a timer rings (reply or announcement) | The timer keeps ringing on the alarm player. Its sound is lowered together with the music (by the duck volume reduction) while the assistant speaks and returns to full volume afterwards. The stop word stays active for the timer when the reply or announcement ends. |
| Timer is ringing and a peripheral sends `stop_timer_ringing` (API v1) or `timer_stop` (API v2) | All ringing timers stop, music is restored, the assistant goes idle. A reply or announcement that is playing is not touched. |
| Timer is ringing and a peripheral sends `stop_pipeline` (API v1) | Like the stop word: all ringing timers stop and a reply or announcement that is playing is cut off. |
| Timer is ringing and a peripheral sends `listening_stop` (API v2) | Only a reply or announcement that is playing is cut off. The timers keep ringing. |
| **Timer ringing** switch turned on in Home Assistant | LVA adds a timer with id `0` (no name, 0 seconds) to its timer list that is due now, so it rings at once like a finished timer: music ducked, stop word active, timer sound on repeat. Everything else is the same as for any timer: peripherals receive `timer_ringing` with the data of this timer (API v1) or `timer_status` `ringing` (API v2), it stops automatically after `--timer-max-ring-seconds`, it rings again after a restart of LVA, and it stays in the list as `finished` until it is deleted 7 days later. An earlier timer `0` is replaced. Does nothing if a timer rings already. |
| **Timer ringing** switch turned off in Home Assistant | Like the stop word for the alarm: all ringing timers stop, music is restored, the assistant goes idle. |
| Nobody reacts | Each timer **stops ringing automatically** `--timer-max-ring-seconds` (default 900 s = 15 minutes, `0` = no limit: the timer rings until someone stops it) after it started ringing. Peripherals receive `timer_auto_stopped` (with how long it rang) for it. When the last ringing timer has stopped, the music is restored and peripherals receive `idle`, so they can show that the timer was not dismissed. |

**Timer ringing switch.** The **Timer ringing** switch on the Home Assistant device page (icon `mdi:timer-alert`) follows the alarm of the device, like the **Mute** switch follows the mute state, and every connected Home Assistant is told when it changes:

- It is **on** while a timer rings, also the timer `0` that the switch adds.
- Turning it **off** in Home Assistant stops the ringing.
- The stop word, the wake word, the start-listening button, `stop_timer_ringing` (API v1), `timer_stop` (API v2) turn it off, because they stop the ringing. It also turns off when the last ringing timer auto-stops after `--timer-max-ring-seconds`.
- Turning it **on** adds the timer `0` that is due now, so the alarm rings also when no timer has finished (see the table above).

A timer that stopped ringing stays `finished` and does not ring again. `finished` and `cancelled` timers are deleted from the list 7 days after they ended, a `paused` timer that Home Assistant did not report in its last list (or if there is no list) 7 days after its last change (info log).

**Without Home Assistant.** When the last Home Assistant client disconnects, the timers keep counting. A ringing timer keeps ringing, the stop word stays active for it and the music stays ducked for it. Conversation and announcement playback (assistant player) and the music are stopped as before, the alarm player is not. While Home Assistant is offline, timers finish and ring as usual, and the stop word, the buttons and the timer commands of the peripherals stop them (`start_listening` only stops the ringing, there is no pipeline to start; `stop_pipeline` only stops the ringing, `listening_stop` does nothing). The wake word is not listened for. Timers cannot be created or cancelled by voice.

**After a restart of LVA.** The stored list is loaded. A timer that was ringing rings again right after the start, for the full `--timer-max-ring-seconds`. A timer whose time ran out while LVA was not running rings right after the start.

**Merge with the list of Home Assistant.** Home Assistant sends no timer list when LVA connects, and the timer events of a disconnect are lost. So after every connect (also at the start of LVA), once Home Assistant accepts actions from the device, LVA asks for its own timer list with the action `timer_list.get_timers` and merges it by timer id:

| Case | What LVA does |
|------|---------------|
| In Home Assistant `active` or `paused`, not in LVA | Taken over. |
| In Home Assistant and in LVA, different | The values of Home Assistant are taken (end time, time left, status). A timer that rang in LVA and is running again in Home Assistant stops ringing. |
| In Home Assistant `finished`, in LVA `active` or `paused` | It rings right away. |
| In Home Assistant `cancelled`, in LVA not | Set to `cancelled`. If it was ringing, its ringing stops. |
| In Home Assistant `finished` or `cancelled`, not in LVA | Ignored. |
| The same in both | Nothing. |
| Not in Home Assistant, in LVA | Kept, because Home Assistant forgets its timers when it restarts. It rings when its time is up. |

If the list changed and no timer rings, peripherals receive `timer_ticking` for the timer that is shown. If Home Assistant cannot perform the action (no `timer_list` yet, or the ESPHome option *Allow the device to perform Home Assistant actions* is off) or does not answer within 10 s, LVA logs a hint once per run (info) and works with its own list and the events only.

**Known limits.**

- Without the merge (see above), LVA only hears about timers through the events Home Assistant sends while it is connected: a timer cancelled in Home Assistant while LVA was not connected still rings in LVA. With the merge, a timer that is created and ends completely while LVA is not connected still does not ring, because Home Assistant reports it as `finished` and finished timers unknown to LVA are ignored.
- A timer cancelled in Home Assistant and evicted from its archive before LVA reconnects looks like one that Home Assistant forgot in a restart. LVA keeps it and rings it.
- After a restart of Home Assistant, the timers still in LVA cannot be cancelled by voice (Home Assistant has forgotten them). They end when they ring and are stopped, or after `--timer-max-ring-seconds` of ringing.
- Stopping a ringing timer is not reported to Home Assistant.
- Sounds of the assistant player (chimes, button sounds, the mute sound) play over a ringing timer without silencing it. Only the stop word, the wake word, the buttons, the peripheral commands and `--timer-max-ring-seconds` end the ringing.

Notes:

- A timer finishing does not stop or pause the music. It is only ducked, so a ringing timer is audible over it.
- While the assistant is muted, the stop word and the wake word do not work. Unmute first, or stop the ringing with a peripheral button. Muting the assistant does not silence a ringing timer (the volume of the media player entity does: at 0 nothing is audible).
- **Time.** The end time of a timer comes from Home Assistant, so LVA compares its timers on the time of Home Assistant. It asks Home Assistant for its time right after connecting and then every 30 s while connected, and keeps the difference to its own clock (accurate to about half a second). The difference is not stored. Until the first answer after a start of LVA, LVA uses its own clock; offline after a connection, it uses the last known difference. If the difference is more than 10 s, an error is logged at every check: the clock of the device is probably not set. If LVA starts without Home Assistant and its clock is not set yet, stored timers ring too early or too late until the clock is set or Home Assistant is connected.

### Ducking, volume and stopping while a timer rings

The timer sound plays on its own player (the **alarm player**), so chimes, spoken replies and announcements of the assistant player never replace it.

| Situation | Music | Timer sound |
|-----------|-------|-------------|
| A timer starts ringing | Ducked by the duck volume reduction, **50 %** by default (or paused with `--mpv-player-duck-mode pause`), as long as at least one timer rings. A Sendspin player is ducked as well. | Plays at the set volume. A ringing timer never ducks its own sound. |
| The assistant speaks or an announcement plays while a timer rings | Stays ducked. | Lowered by the duck volume reduction (always lowered, never paused) while the conversation or announcement lasts, back to full volume when it is over. |
| A conversation is already running when a timer starts ringing | Ducked for the timer as well, it returns to full volume only when the conversation and the timer are both over. | Plays lowered until the conversation is over. |
| Wake word or start-listening button (when no conversation is running) | The conversation takes over the ducking before the timers stop, so the music does not jump back to full volume in between. | Lowered, then stopped with the timers. |
| All ringing timers stop (stop word, peripheral, automatic stop) | Restored, unless a conversation or announcement still wants it ducked. | Stops. |
| Last Home Assistant client disconnects | The ducking of a conversation and an announcement is released, the one of the ringing timer stays. | Keeps ringing, the stop word stays active for it. |
| Volume or mute of the media player entity, volume commands of a peripheral | Applies as described under [Volume](#volume). | The same volume applies (0 is silent). |
| Mute switch of the assistant | Not touched. | Not touched. The stop word does not work while muted. |

A timer that starts ringing does not stop the music or a reply that is playing.

---

## The stop word

The stop word (default model `stop`, configurable with `--stop-model`) is a safety word that is **only listened for when something is audible that you might want to cancel**:

- while a spoken reply (the TTS output of the assistant's answer) is playing,
- while an announcement is playing,
- while a timer is ringing.

At all other times it is ignored, so saying "stop" in a normal conversation does nothing. This avoids accidental triggers. It is also ignored while the thinking sound plays and while the assistant listens or waits for Home Assistant.

The stop model is reset each time it becomes active again, so a word said in the
first fraction of a second (about 0.2 s) of a reply, announcement or ringing timer
may not be heard. Anything after that is detected as usual.

What it does:

| Situation | Effect |
|-----------|--------|
| Timer ringing | Timer silenced, music restored, idle. A reply or announcement that plays at the same time is cut off too. |
| Spoken reply playing | Reply is cut off. The assistant then finishes as if the reply had ended: music is restored and it returns to idle. If the reply had asked a follow-up question, the assistant still starts listening for the answer. |
| Announcement playing | Announcement is cut off, music is restored. |

The stop word does **not** stop music that you started from Home Assistant. Use the media player (or a peripheral button) for that.

The detection sensitivity can be adjusted with the *Stop Word Sensitivity* number in Home Assistant. It is stored in the preferences file. Without a stored value it starts at the cutoff (`probability_cutoff`) of the stop word model, which is stored right away.

---

## Mute

The **Mute** switch (Home Assistant device page) turns the assistant's ears off.

When muted:

- The wake word and the stop word are disabled, and a button cannot start listening.
- No microphone audio is sent to Home Assistant.
- A running spoken reply or announcement is stopped and the mute sound (`--mute-sound`) plays.
- **Music keeps playing.** Mute concerns the voice assistant only.
- **A ringing timer keeps ringing.** Its alarm has its own player, which muting does not stop. While muted, the stop word does not work, so stop it with a peripheral button.
- Peripherals receive a `muted` event (for example to show a red LED).
- The mute state is saved in `preferences.json` and restored after a restart. A device that was muted stays muted: the wake word and the stop word stay disabled and no audio is sent until it is unmuted. No mute sound plays at startup. Home Assistant's **Mute** switch (or **Mute** sensor) and the first peripheral snapshot (`muted` in `snapshot`) show the restored state right away. With `--enable-remote-unmute 0` the restored mute can only be undone by a peripheral.

When unmuted, the unmute sound (`--unmute-sound`) plays and the assistant returns to idle.

**Remote unmute.** `--enable-remote-unmute` (`ENABLE_REMOTE_UNMUTE`, `1` by default) decides who may unmute:

- `1`: Home Assistant's **Mute** switch and peripherals (`mute_mic` / `unmute_mic` in peripheral API version 1, `muted_on` / `muted_off` in version 2) can mute and unmute.
- `0`: only a peripheral can unmute (`unmute_mic` / `muted_off`, for example a physical mute switch). Home Assistant has no **Mute** switch, it shows the mute state in a read-only **Mute** sensor instead.
- The setting is only read at startup and is not saved in `preferences.json`.

Do not confuse this with the **media player mute**, which sets the shared volume to 0, see below.

Some hardware can also mute its microphone itself. That **hardware mute** is separate from this switch: LVA only learns about it from a version 2 peripheral, see [peripheral_api/v2.md](peripheral_api/v2.md#hardware-mute). LVA does not mute because the hardware is muted and the other way round, and Home Assistant sees the hardware mute through the peripheral, not through LVA.

---

## Volume

- There is **one shared volume** for music, for all assistant sounds (chimes, replies) and for the timer alarm. Changing it on the media player entity or with a peripheral's volume buttons changes all of them. By default it is set in LVA's own players; it can be set on the output device in the sound server instead, see below.
- The volume is saved in `preferences.json` and restored after a restart.
- **First start.** If the preferences file does not exist yet, it is created right at startup with the defaults and an info message is logged, instead of on the first change. Startup may write the file again, for example when the default wake words are stored, when no duck volume reduction is stored yet, or when `--enable-thinking-sound`, `--duck-volume-reduction`, `--mic-volume`, `--mic-auto-gain` or `--mic-noise-suppression` is set.
- **Media player mute** (the speaker icon on the media player card) sets the volume to 0 (music, assistant sounds and the timer alarm) and remembers the previous value. Unmuting restores it.
- **Ducking** is temporary and independent of the set volume: it always lowers the current volume by the duck volume reduction (50 % by default), see [Basics](#basics-three-audio-channels).
- **Volume hardware sync (`--enable-volume-hardware-sync 1`, `ENABLE_VOLUME_HARDWARE_SYNC=1`).** By default (`0`) the volume is set in LVA's own players, as described above. With `1` LVA sets its volume on the **sink** of its output device in PulseAudio/PipeWire instead, and its players always play at 100 % (ducking still lowers them by the duck volume reduction). The sink is the one of the active output device (`pulse/<sink>` or `pipewire/<sink>`), the default sink for `pulse` alone, see the selects **Output Device Default** and **Output Device Music**; if the music plays on another sink, both sinks get the volume. An output device that does not play through PulseAudio/PipeWire logs a warning at startup, and the default sink is used for it.
  - Choosing another device in Home Assistant moves the volume with it: LVA sets its volume on the sinks of the new devices and from then on follows those. The old sink keeps the volume it had.
  - A volume set on the media player entity or by a peripheral, and the media player mute (volume 0), are set on the sink. At start, LVA sets the stored volume on the sink as soon as the sound server is reachable.
  - When someone else changes the sink volume (the volume buttons of a USB speaker, `pactl`, a desktop mixer), LVA takes it over as its volume, like a volume set in Home Assistant: the media player entity and the peripherals follow, it is saved in `preferences.json`, and it ends a media player mute. A sink volume above 100 % counts as 100 %. The same happens when LVA connects to the sound server again (for example after it restarted) and the sink volume is not the one LVA set last.
  - The sink volume changes everything that plays on that sink, not only LVA.
  - **Sendspin player.** With volume hardware sync, volume and mute are not synced with the Sendspin group in either direction: LVA sends neither to the group and does not take over the group volume or mute (see [Sendspin player](#sendspin-player)), because a Sendspin player on the same sink would otherwise be lowered twice, by the sink and by its group volume. With the Sendspin bridge on, LVA logs a warning about this at startup. Ducking of the Sendspin player is not affected.
  - If the sound server is not reachable, LVA logs a warning and tries again (after 1 s, then up to every 60 s). The last requested volume is set once it is reachable. A sink that does not exist logs `Cannot set the volume: sink <name> not found in the sound server`.
- A separate **Mic Volume** controls the microphone level. It does not affect playback, see [configuration.md](configuration.md). It is saved in `preferences.json` and restored after a restart. Only an explicitly given `--mic-volume` (0 to 100) overrides the stored value on start. Without it, the stored value is used, or 100 if none is stored yet.

---

## Directories and files at startup

At startup LVA checks every directory and file it needs and creates missing directories: the preferences and encryption key files before it loads the encryption key, the wake word directories before it loads the wake words.

| Path | Needed |
|---|---|
| Wake word directories below `--wake-word-root-dir` (`internal`, `downloaded` and `custom`, each with `microwakeword` and `openwakeword`) | created if missing, readable |
| `downloaded/microwakeword` (wake words downloaded from Home Assistant) | also writable |
| `--preferences-file` | readable and writable; if it does not exist yet, its directory is created if missing and must be writable |
| `--encryption-key-file`, only with `--enable-encryption` | readable (write access is not needed); if it does not exist yet, its directory is created if missing and must be writable |

If a path cannot be used, LVA logs one error per path, then one error saying that it stopped (`Cannot use the preferences or encryption key file, app stopped.` or `Cannot use the wake word directories below <root>, app stopped.`), and exits with a non-zero status before it connects to anything. The error names the path and the problem: it cannot be created, it cannot be read or written, or a file is where a directory is needed (or the other way round). For missing permissions or a read-only file system it also names the user and group LVA runs as and the owner and permissions of the path, or of the nearest existing directory above it, and says how to fix it: in Docker, use the `docker-compose.yml` of the same LVA version as the image, so that the volumes and the `fix-permissions` service match the paths this version uses; without Docker, give the user access.

### Docker Compose version

`docker-compose.yml` and `docker-compose.dev.yml` set `LVA_COMPOSE_VERSION` in the environment of the LVA container. It numbers the layout of the Compose file (volumes, mounts) and goes up when the image needs a changed Compose file. It belongs to the Compose file and is not set in `.env`. A Compose file without it is version 1 (the `docker-compose.yml` up to 1.1.18). The Docker image checks it before LVA starts. When the version is supported, it logs `Compose version: <n> (this image supports <oldest> to <current>)`:

| Compose version | What happens |
|---|---|
| current (2) | LVA starts normally. |
| older, but still supported (1) | LVA starts and logs a warning that `docker-compose.yml` is outdated, with a link to the current one. |
| newer than the image knows | The container logs an error that the Compose file needs a newer image and exits with status 1 before LVA starts. |
| older than the image supports, or not a number | The container logs an error and exits with status 1 before LVA starts. |

**Compose version 1.** Its volume for downloaded wake words is mounted at `/app/local`, and its `fix-permissions` service does not give LVA write access to `/app/wakewords/downloaded`, so LVA would stop with a path error (see above). With compose version 1, no `WAKE_WORD_ROOT_DIR`, `/app/wakewords/downloaded` not writable and `/app/local` writable, the image instead builds a wake word root in `/tmp/lva-wakewords`: `internal` and `custom` point to the directories in `/app/wakewords`, `downloaded` points to the volume at `/app/local`. Wake words that 1.1.18 or older downloaded from Home Assistant (`/app/local/external_wake_words`) are copied to `/app/local/microwakeword`, unless a file of the same name is already there, so they are found again without a new download. They are copied, not moved, so an older image still finds them. The image logs a warning with the number of copied files. The Sendspin control directory is not mounted by compose version 1, so the Sendspin bridge has no control socket there.

---

## Version

LVA logs its version at startup (`Version: <version>`) and reports it to Home Assistant as the version of the device (`project_version` of the ESPHome device info). It is the version of the installed `linux-voice-assistant` package. setuptools-scm derives it from the Git tags when the package is installed (`[tool.setuptools_scm]` in `pyproject.toml`): on a tag it is the version of the tag, on a later commit it is the next version with the number of commits since the tag and the commit.

| Where LVA runs | Version, for example |
|---|---|
| Release image (tag `v2.1.1`, `v1.3.0-alpha1`) | `2.1.1`, `1.3.0a1` |
| `nightly` image (11 commits after `v2.1.1`) | `2.1.2.dev11+g572dec1` |
| Image of pull request 319 | `2.1.2.dev3+gabc1234.pr319` |
| Bare metal, installed with `./script/setup` | Version of the checkout when it was installed. Uncommitted changes add `.d<date>` (`2.1.2.dev11+g572dec1.d20261208`). |
| `docker-compose.dev.yml` | Version of the checkout when the `venv` service installed the package (at every start), read from the `.git` of the checkout, which is mounted read-only, and marked with `development` (`2.1.2.dev26+g9d24569.development`, on a tag `2.1.1+development`). Uncommitted changes add no date. |
| `docker-compose.dev.yml` in a git worktree (its `.git` is only a file pointing to a path of the host) | `0+development` |
| An image built without the build argument `VERSION`, a checkout without Git | `0+unknown` |
| Package not installed (started from the source without installing it) | `unknown` |

The version does not change when the checkout changes later: it is read from the package metadata, so a new commit only shows after the package is installed again.

---

## Microphone failure

If the audio server reports that the microphone stream failed (for example after the device was suspended, unplugged, or PipeWire/PulseAudio restarted), the assistant logs an error naming the microphone and immediately tries to reopen it. If that fails, it waits 2 seconds and tries once more. After a successful reconnect, listening continues without a restart. Both attempts reopen the device chosen at startup (also a monitor source chosen with `--audio-input-device`), not the current default input.

If the second attempt also fails, the assistant logs the error and exits with a non-zero status, so a supervisor such as Docker (`restart: unless-stopped`) or systemd (`Restart=on-failure`) restarts it.

**Unplugged microphone.** When the microphone in use is unplugged (for example a USB microphone or a USB sound board) and the audio server reports the stream as failed, both reconnect attempts fail, because the device is gone. The assistant then stops with exit code 1. Docker or systemd restarts it, if they are set up to do so as above; without such a supervisor it stays stopped. What happens after the restart depends on how the microphone was chosen:

- **Without `--audio-input-device`:** the restarted assistant looks up the default input again. If the USB device is still unplugged, that is whatever the audio server now uses as default input (for example the built-in microphone), and the assistant keeps recording from it. If that default input is a monitor source, it records from the first remaining microphone instead; if no microphone is left, it exits again with exit code 1, see [Monitor sources](#basics-three-audio-channels). When the USB device is plugged in again later, the assistant does not switch back on its own; it uses the USB device again only after the next restart, and only if the audio server makes it the default input again.
- **With `--audio-input-device`:** the restarted assistant looks for that device only. As long as it is unplugged, it logs `No microphone found` and exits with exit code 1 again, so Docker or systemd keeps restarting it until the device is back.
- **With `--output-only`:** in both cases the restarted assistant does not exit when it finds no microphone; it runs without recording, see [Output only without a microphone](#basics-three-audio-channels).

The microphone can also stop delivering audio without the audio server reporting a failure, for example when its source is suspended. The assistant records all the time, also while muted and without a connection to Home Assistant, so this never happens on purpose. The assistant checks this every 5 seconds. If no audio has arrived for 10 to 15 seconds (counted from the moment the assistant started waiting for the microphone, including opening and reconnecting it), it logs an error naming the microphone and exits with a non-zero status in the same way. It does not try to reconnect first, because the stuck recording cannot be interrupted safely. A process that was paused as a whole (for example with `docker pause`) does not count as a stuck microphone.

Not detected: if the microphone disappears and the audio server moves the recording to another source (PulseAudio does this with its module `module-rescue-streams`), audio keeps arriving and the assistant keeps running on that other source. That source can also be a monitor source, so the assistant then hears its own speaker. PipeWire (through WirePlumber) moves the recording in the same way by default. To prevent this with PulseAudio, unload `module-rescue-streams` (remove `load-module module-rescue-streams` from its `default.pa`); the recording then fails when the microphone disappears and the assistant exits as described above.

---

## Peripheral API versions

The peripheral API is versioned. Choosing a version and what LVA does in each version is described in [peripheral_api/readme.md](peripheral_api/readme.md) and the specification of each version.

The peripheral API has no authentication. By default it is bound to `127.0.0.1` (`--peripheral-host`), so only peripherals on the same machine can connect, including containers with `network_mode: host`. A peripheral on another device, or in a container with its own network, needs `--peripheral-host 0.0.0.0` (or another address). When the API is bound to an address other than `127.0.0.1`, `::1` or `localhost`, LVA logs a warning at startup that every device on the network can reach it.

**Entities of version 1 peripherals.** A version 1 peripheral can add a light, a button and a button lock to the device in Home Assistant (`register_*`). Home Assistant only sees an entity when it reads the entity list, which it does when it connects. LVA does not wait for peripherals at startup: it serves Home Assistant right away. LVA and the peripherals tell each other their status (`starting`, `started`, `connected`, `disconnected`, see [v1.md](peripheral_api/v1.md#status-handshake)):

- A peripheral that reports `connected` (it has sent its `register_*` commands) before Home Assistant is connected needs nothing: Home Assistant reads its entities when it connects.
- If it reports `connected` while Home Assistant is connected and misses entities, LVA closes its connections so Home Assistant connects again and reads the entity list. LVA counts how many entities were in the list Home Assistant read last; Home Assistant misses entities when LVA has more now. A peripheral that registers nothing new (for example after it reconnected) causes no reconnect.
- LVA closes the connection at once and logs it as a warning with the number of missing entities. Once Home Assistant has read the entity list again, a further registration or status of the same entities causes no second reconnect.
- There is no limit on how often this happens: every peripheral that adds entities while Home Assistant is connected gets its reconnect. (Before, a second reconnect within a minute was skipped, and so was the first one during the first minute after a boot of the machine, so late entities did not appear.)
- When a peripheral that reported a status disconnects, LVA does the same check, so entities of a peripheral that crashed before it reported `connected` are not lost.
- A peripheral that sends no status keeps the old behavior: every new registration while Home Assistant is connected leads to the same check and reconnect. Its `register_*` commands are no longer bundled: if one arrives after Home Assistant has read the entity list again, Home Assistant is reconnected once more.
- `--peripheral-startup-wait` (`PERIPHERAL_STARTUP_WAIT`) is removed. It is still accepted and ignored with a warning.

How the reconnect works, step by step. The ESPHome protocol has no message that tells Home Assistant to read the entity list again, so LVA closes the connection and Home Assistant reads the list when it connects again:

1. The peripheral sends `peripheral_status` `started`, then its `register_*` commands. LVA adds each entity to its entity list at once. Home Assistant does not see it yet. While the peripheral has a status, a registration does not trigger the check (debug log only).
2. The peripheral sends `peripheral_status` `connected`. LVA checks whether Home Assistant is connected and whether its entity list has more entities than Home Assistant read with its last `ListEntitiesRequest`. If not, nothing happens (debug log with both numbers).
3. If Home Assistant misses entities, LVA logs a warning (`Home Assistant misses <n> entities registered by peripherals (after <trigger>): closing its connection so it reconnects and reads the entity list again`) and closes every client connection at once. This is the same reconnect LVA uses to make Home Assistant read the wake word list again (see "Reloading the wake word list in Home Assistant" in [Talking to the assistant](#talking-to-the-assistant)), without its 1 s wait.
4. Home Assistant sees an unexpected disconnect and connects again at once (reconnect logic of `aioesphomeapi`, no wait after an unexpected disconnect). It reads the entity list, which now holds the new entities, and creates them. LVA stores the number of entities Home Assistant read.
5. A later check (another registration, another `connected`) finds nothing missing and does not reconnect again.

Music of LVA's music player keeps playing during this reconnect, also if Home Assistant does not come back (before, it stopped). Everything else behaves as on any disconnect (see [Connection to Home Assistant](#connection-to-home-assistant)): assistant playback stops, ducking ends, a ringing timer keeps ringing.

**Status of version 2 peripherals.** Version 2 has the same status handshake (see [v2.md](peripheral_api/v2.md#status-handshake)): its `lva_status` has the same four values (`starting`, `started`, `connected`, `disconnected`; before, it was only `connected` or `disconnected`, so a version 2 peripheral now sees `starting` or `started` instead of `disconnected` before Home Assistant connected the first time), and the peripheral reports its own status with the event `peripheral_status`. LVA logs it; nothing else depends on it, because LVA creates no Home Assistant entities for a version 2 peripheral.

---

## Connection to Home Assistant

- LVA is discovered by Home Assistant via mDNS (ESPHome integration). Several clients can be connected at the same time.
- **Without mDNS.** With `--enable-zeroconf 0`, LVA announces nothing on the network, so Home Assistant does not discover it. Add it manually in the ESPHome integration with the host IP address and port `6053` (`--port`). Everything else (ESPHome API, peripheral API, `zeroconf` peripheral events) works as before.
- **Identity.** Home Assistant knows the device by its MAC address, which is also in its name (`lva-<mac>`): by default the network interface's. With `--mac-address` it is that one instead, so the device stays the same in Home Assistant when the machine uses another interface, and several instances on one machine get one identity each.
- **Encryption.** With `--enable-encryption`, the connection is encrypted as on ESPHome devices with an API encryption key. The key is read from `--encryption-key-file` (default: `encryption.key` next to the preferences file): Home Assistant asks for it when adding the device, and clients without it (or with a different one) are refused. Without `--enable-encryption` the connection is plaintext, as before. LVA warns if the key file is accessible by other users (group/other permission bits set), If the key file does not exist, LVA creates it with a new random key (readable only by its user) and logs a warning with the path of the file. The key itself is never logged: read it from the file to enter it in Home Assistant. LVA refuses to start if the key file cannot be read or does not hold 32 bytes of base64.
- **Dead connections.** If a connection goes silent without being closed (a Wi-Fi drop or a DHCP renewal can cause this), LVA lets the kernel close it after about 10 s: 4 s without traffic, then 3 unanswered keepalive probes 2 s apart, or 10 s of unacknowledged data. It is then handled like any other disconnect (see below). The timings are fixed. A network stall longer than 10 s therefore ends the connection, and Home Assistant reconnects. This relies on the socket options of the Linux kernel. LVA sets each option on its own. If the kernel refuses some, the connection still gets keepalive with the options that worked, but may be closed later than 10 s, or not at all if the basic keepalive switch is refused. LVA then logs a warning that names the options that could not be set.
- **Changing network address.** The ESPHome server listens on the IPv4 address of the network interface (`--network-interface`, default: the interface of the default gateway) that LVA had at startup. LVA reads the interface address again whenever **a** client disconnects, even if others stay connected, and every 30 s as a fallback for changes that cause no disconnect. If it is **different**, LVA starts listening on the new address, stops listening on the old one and announces the new address over mDNS (without restarting mDNS). If it is the same, nothing happens.
  - If the interface has **no address** yet, or moving fails, LVA tries again after 1 s, then 2 s, 4 s and so on up to every 60 s, until it succeeds. Without mDNS (`--enable-zeroconf 0`) only the listener moves.
  - With `--host` the address is fixed by the user and is never checked or replaced.
  - A connection that is still open when the address changes is not closed by the move, keepalive ends it if it is dead.
- When Home Assistant **reconnects** (for example after a restart), settings and entities are kept. Playback is not interrupted as long as at least one client is still connected. When a client disconnects while others stay connected (for example an overlapping reconnect of Home Assistant), the most recently connected remaining client takes over, and the wake word keeps working.
- When the **last** client disconnects, LVA **stops music and assistant playback** and goes idle. Music keeps playing when LVA closed the connections itself so Home Assistant reads the device again (wake word list, entities of peripherals). A Sendspin player is not stopped, see [Sendspin player](#sendspin-player). It keeps waiting for Home Assistant to reconnect. A ringing timer is the exception: its alarm player is not stopped and it keeps ringing, see [Timers](#timers).
- Peripherals are told when Home Assistant is connected (`zeroconf` event with status `connected`) and that it is lost (`disconnected`) only when the **last** client disconnects. Another client that connects or disconnects while Home Assistant stays connected does not make LVA report a disconnect (peripheral API version 2: `lva_status` stays `connected`).
- Every connection is logged at debug level with the address of the client and the number of open connections: when it connects, when it authenticates, when it disconnects (with the reason), and which client starts the voice pipelines afterwards.

---

## Voice Incubator mode (experimental)

**This mode requires the [Voice Incubator app](https://github.com/OHF-Voice/voice-incubator).** The app is the counterpart of LVA for everything that is said. Home Assistant stays connected, but it only gets the media player, the microphone and the audio settings and what peripherals register, see **Home Assistant in this mode** below.

`--enable-incubator 1` (`ENABLE_INCUBATOR`) turns LVA into a satellite of the [Voice Incubator](https://github.com/OHF-Voice/voice-incubator) app. **It is off by default.** With `0`, none of this exists: LVA opens no port for the app, announces nothing via mDNS and starts nothing for it, and everything else on this page applies unchanged. The two modes do not run at the same time in one LVA: in this mode the ESPHome connection to Home Assistant is a reduced one (no Assist satellite, no wake word or voice pipeline entities). The parameters are in [configuration.md](configuration.md#voice-incubator-mode-experimental), the protocol and the design in [development/voice_incubator.md](development/voice_incubator.md).

**Who does what.** LVA detects the wake word, records the microphone and plays the audio it receives. The app checks the wake word again, recognizes the speech, decides when the speaker is done, answers, plays text to speech, and owns timers, announcements and intercom. LVA has no speech detection or endpointing of its own in this mode.

**Connection.**

- LVA listens on `--incubator-port` (default `6055`) on the address it uses for the ESPHome server (`--host` or the address of `--network-interface`), and announces the service `_voice-incubator._tcp` via mDNS with the text records `mac` (12 lowercase hex digits) and `protocol`, unless `--enable-zeroconf 0`: then add the satellite in the app by its address and port. If the port cannot be used, LVA tries again every second and stops with status 1 after 15 attempts.
- **One app at a time.** A second app that connects while one is connected is refused: LVA closes that connection (warning in the log) and the first one is not disturbed. When the app is gone, the next one is accepted.
- **HELLO.** LVA sends `HELLO` as soon as an app connects: protocol `3`, its name (`lva-<mac>`), MAC address, LVA's version, the pre-roll it keeps (`--incubator-preroll-ms`), the size of its output buffer and the sample rates it offers (`--incubator-output-rates`, 16000 Hz always). It does not offer features it does not have: no wake word audio format, no echo cancellation reference, no monitor, no intercom and no stop word. The app may then ask for one of the offered rates with `CONFIG`; a rate that was not offered is refused with a warning and LVA stays at 16000 Hz. The rate applies to the connection and is 16000 Hz again for the next one.
- **Dead connections.** The connection has TCP keepalive like every other connection of LVA: a dead one is closed after about 10 s.
- **Peripherals.** The peripheral API works as in the normal mode (all versions), on `--incubator-peripheral-port` (default `6060`) instead of `--peripheral-port`. `lva_status` is `starting` while LVA starts and `started` when it waits for an app. It is `connected` while an app is connected and `disconnected` when it goes away again. (In this mode the status `connected` means the app, not Home Assistant.) LVA refuses to start when `--port`, `--incubator-port` and `--incubator-peripheral-port` are not three different ports.
- **The app goes away.** A call that is open ends (peripherals: `idle`), playback stops, music is restored from ducking, and LVA waits for the next connection.

**Home Assistant in this mode.** LVA is still an ESPHome device: it listens on `--port`, announces itself via mDNS (`_esphomelib._tcp`, unless `--enable-zeroconf 0`), supports `--enable-encryption` and keeps the same device (name, MAC address) as in the normal mode, so Home Assistant sees one device either way. It announces **no voice assistant**: Home Assistant does not show an Assist satellite, and nothing of the Assist pipeline, wake words or timers is offered, that is left to the app. Home Assistant gets:

- the **Media Player**, as in the normal mode,
- the microphone settings **Mute**, **Mic Auto Gain**, **Mic Noise Suppression** and **Mic Volume**,
- the audio settings **Duck volume reduction**, **Output Device Default** and **Output Device Music**,
- what peripherals register (see below): their LED light, **Button Press** and **Disable button controls**.

The entities that exist in both modes have the same names and work as described in [Mute](#mute) and the other sections of this page, with these differences: the **Mute** switch cancels an open call (see **Cancel** below) and a wake word while it is on starts nothing, and **Duck volume reduction** sets how far music is lowered during a call. Home Assistant can play music and media announcements on the media player whether an app is connected or not.

If the connection to Home Assistant is lost, nothing happens to a call that is open. Music from Home Assistant stops when its last connection is gone, as in the normal mode.

**Peripherals in this mode.** The peripheral API (version 1 and version 2) keeps working, so LED rings, buttons and HAT boards need no change:

- A peripheral that registers an LED light (`register_light`), the button press event sensor (`register_button`) or the button lock (`register_button_lock`, version 1) gets its entity on the Home Assistant device page, appended after the entities above so the others keep their identity. When Home Assistant has already read the device, LVA closes the connection once so Home Assistant reads the entity list again (the music keeps playing), exactly as in the normal mode. Registering again changes nothing.
- A light command in Home Assistant reaches the peripheral as `light_command`, button presses of the peripheral (`button_single_press`, ...) arrive as events of **Button Press** (the press sounds play as in the normal mode), and **Disable button controls** is reported as `button_lock_changed`.
- `start_listening` (version 1) and `listening_start` (version 2) open a call without a wake word (wake word `manual`, no pre-roll) when an app is connected, the microphone is not muted and no call is open. `stop_pipeline` (version 1) and `listening_stop` (version 2) end a call that is open (`CALL_END`, reason `cancelled`, see **Cancel** below).
- The mute commands of a peripheral mute and unmute the microphone: the Mute switch in Home Assistant follows, peripherals get `muted` (and `idle` on unmute) and the mute and unmute sounds play. The volume commands and the media player commands work as in the normal mode. No timer rings in this mode, the app owns timers.
- What a peripheral registered is kept while LVA runs. After a restart the peripheral registers again, as in the normal mode.

**A call (one conversation).**

1. The wake word is detected while an app is connected, the microphone is not muted and no call is open. LVA sends `CALL_START` with the wake word, the probability, the maximum probability and the cutoff of the detection (0 to 255), then the **pre-roll**: the microphone audio from before the detection, at most `--incubator-preroll-ms` long (shorter if LVA has not been listening that long, for example only the audio since the microphone was unmuted), ending with the audio block that completed the detection. Live audio follows right away, in order, without gaps or repeats. Audio is 16 kHz, 16-bit, mono, after LVA's own processing (`--mic-volume`, `--mic-auto-gain`, `--mic-noise-suppression`).
2. Music is ducked (as in [Quick reference](#quick-reference-what-happens-to-music)), and peripherals get `wake_word_detected`. LVA plays **no wake sound** and none of the other sounds of the voice pipeline: what is heard is decided by the app. (The step sounds of a peripheral's volume buttons still play.) A wake word during a call is ignored.
3. The app's reply plays while the call is open, peripherals see `tts_speaking` when it starts and `tts_finished` when it has been played. Audio of the app is played as it arrives, at the sample rate the app chose with `CONFIG`. LVA does not resample it, the sound server does if the sound card needs another rate.
4. The call ends when the app hangs up (`HANGUP`). LVA does not echo it. Audio of the reply that is still buffered is played to the end. Music is restored and peripherals get `idle`.
5. **Follow-up.** A `HANGUP` that asks to listen (`listen: true`) opens the microphone again at once for the answer: a new call with the wake word `follow_up`, **no pre-roll, no wake sound**, and music stays ducked. It is ended like any call. If the microphone is muted, the call just ends.
6. **Timeout.** If the app has not hung up `--incubator-call-timeout` seconds (default 30) after the start of a call, LVA ends the call with `CALL_END` (reason `timeout`). The time counts from the start of the call, not from the last audio; a follow-up call starts its own time. What the app still sends is played.
7. **Cancel.** Muting the microphone during a call (Home Assistant, a peripheral or a button) and `stop_pipeline` / `listening_stop` of a peripheral end it with `CALL_END` (reason `cancelled`) and no more audio is sent. The reply that is playing is cut off and the audio the app has already sent is dropped until it ends that stream (the app always answers a cancelled call with `AUDIO_OUT_END`).

**Playback.** The app's audio plays on `--audio-output-device` (a `pulse/...` or `pipewire/...` name is mapped to that sink, any other value plays on the default output), at the volume of LVA (the sink volume with `--enable-volume-hardware-sync 1`). The output buffer is about 1 s; LVA reads from the app only as fast as it can play, so the app is slowed down by TCP instead of LVA buffering without limit. After `AUDIO_OUT_END`, LVA sends `PLAYBACK_DRAINED` only once the audio has actually been played (or at once if there was nothing to play, or it was dropped). Audio outside a call (an alarm, an announcement, intercom) plays the same way, without peripheral events. A new call cuts off whatever is playing. If the sound server cannot be opened, the stream is dropped with a warning, `AUDIO_OUT_END` is still answered.

**Microphone audio that the app cannot take.** LVA never blocks the microphone. If the app or the network takes audio slower than it arrives (more than about 2 s waiting), the audio is dropped, not queued, and LVA logs a warning (at most every 5 s).

**Events.** What the app reports with `EVENT` is passed on to peripherals:

| App event | Peripheral event |
|-----------|------------------|
| `listening` | `listening` |
| `processing` | `thinking` |
| `recognized`, `not_recognized` | `stt_text` (with the text) |
| `responding` | `tts_text` (with the text) |
| `result` with `ok: false` | `pipeline_error` |
| `wake_rejected` | `wake_word_rejected` (version 2 only). This only reports; the call ends with the `HANGUP` the app sends right after |
| any other | ignored |

**Music and Sendspin.** Ducking works as in the normal mode, for a Sendspin player too, with the same owner as a conversation, and the **Duck volume reduction** of Home Assistant applies. The app does not play music through LVA.

**What does not work in this mode yet.** These exist in the normal mode and are planned, not available now; LVA logs what it ignores:

- The stop word, and everything that belongs to the Assist pipeline of Home Assistant (wake word and voice pipeline settings, announcements, timers, the thinking sound): they are left to the app and are not offered to Home Assistant.
- Wake word models sent by the satellite to the app for a second check (`MODEL_*`), wake word reports with audio format `wake_format`, echo cancellation reference audio, monitor and intercom, device events and timer or night events of the app: LVA does not offer them in `HELLO` and ignores them when they arrive (one warning per kind).
- Following a change of the network address: the listener stays on the address it had at start.
- Whether the app's own wake word check accepts the wake words of LVA depends on the app: it verifies some wake words by name (for example `okay_nabu`, `hey_jarvis`, `hey_mycroft`) and accepts any other as detected. This is not tested against a real app on real hardware, and the peripherals were tested with a fake peripheral, not with real LED or button hardware.

---

## Quick reference: what happens to music?

| Situation | Music |
|-----------|-------|
| Wake word detected / button starts listening | Ducked (50 % by default, see the duck volume reduction). While Home Assistant verifies wake words, a wake word ducks only once it accepts it, not at all if it rejects it or does not answer in time; a button still ducks right away |
| Listening, thinking, speaking | Stays ducked |
| Conversation finished | Restored to 100 % of the set volume |
| Follow-up question (continued conversation) | Stays ducked until the conversation ends |
| Voice announcement (`assist_satellite.announce`) | Ducked, restored after |
| Media player announcement / `tts.speak` (`announce: true`), music playing | Ducked during the announcement, restored after |
| Media player announcement, music paused | Stays paused |
| Timer finishes | Ducked while ringing, restored when ringing stops |
| The assistant speaks while a timer rings | Stays ducked, the alarm is lowered too, see [Timers](#timers) |
| Stop word said | Music is not stopped, only restored from ducking |
| Same situations with a Sendspin player | While it plays: its stream lowered (`pulse`, default), stopped (`stop`) or its group volume lowered (`duck`), both by the duck volume reduction, see [Sendspin player](#sendspin-player) |
| Mute switch toggled | Unchanged |
| Voice Incubator mode: wake word, follow-up call | Ducked from `CALL_START`, stays ducked between a call and its follow-up, restored when the call ends or the app disconnects, see [Voice Incubator mode](#voice-incubator-mode-experimental) |
| Media player stop (Home Assistant / peripheral) | Stopped |
| Last Home Assistant client disconnects | Stopped (kept when LVA closed the connections itself so Home Assistant reads the device again) |

> **Note:** This page was written from the program logic. Behavior that depends on audio hardware (exact timing of chimes, ducking audibility) depends on your sound card and audio server.
