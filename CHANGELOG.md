<a id="v2.2.1"></a>
# [v2.2.1](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v2.2.1) - 2026-12-10

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Breaking Changes 🛠
* Revert "Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end" by [@omaramin-2000](https://github.com/omaramin-2000) in [#752](https://github.com/OHF-Voice/linux-voice-assistant/pull/752)
### Exciting New Features 🎉
* Sync LVA's volume with the sink volume in PulseAudio/PipeWire by [@florian-asche](https://github.com/florian-asche) in [#726](https://github.com/OHF-Voice/linux-voice-assistant/pull/726)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.2.0...v2.2.1


## Breaking change migration

#### [#752](https://github.com/OHF-Voice/linux-voice-assistant/issues/752) Revert "Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end"

The `--start-listening-sound` (environment variable `START_LISTENING_SOUND`) that plays when a peripheral api sends the `start_listening` command is back.

All migration notes: [breaking_change.md](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.2.1/breaking_change.md)


[Changes][v2.2.1]


<a id="v2.2.0"></a>
# [v2.2.0](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v2.2.0) - 2026-12-09

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Breaking Changes 🛠
* Bind the peripheral API to 127.0.0.1 by default by [@florian-asche](https://github.com/florian-asche) in [#717](https://github.com/OHF-Voice/linux-voice-assistant/pull/717)
* Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end by [@florian-asche](https://github.com/florian-asche) in [#729](https://github.com/OHF-Voice/linux-voice-assistant/pull/729)
### Exciting New Features 🎉
* 2nd-Wake-Word Verification: Send the audio before a wake word so Home Assistant can verify it by [@omaramin-2000](https://github.com/omaramin-2000) in [#549](https://github.com/OHF-Voice/linux-voice-assistant/pull/549)
* Track the peripheral status in the peripheral API version 2 by [@florian-asche](https://github.com/florian-asche) in [#724](https://github.com/OHF-Voice/linux-voice-assistant/pull/724)
* Derive the version from the Git tags with setuptools-scm by [@florian-asche](https://github.com/florian-asche) in [#725](https://github.com/OHF-Voice/linux-voice-assistant/pull/725)
* Expose the Timer ringing switch in Home Assistant by [@omaramin-2000](https://github.com/omaramin-2000) in [#713](https://github.com/OHF-Voice/linux-voice-assistant/pull/713)
### Other Changes
* Let the Sendspin status loop decide whether the player is connected by [@florian-asche](https://github.com/florian-asche) in [#718](https://github.com/OHF-Voice/linux-voice-assistant/pull/718)
* Fix the changelog workflow failing on root-owned git files by [@florian-asche](https://github.com/florian-asche) in [#708](https://github.com/OHF-Voice/linux-voice-assistant/pull/708)
* Accept wrapped checkbox lines in the PR type check by [@Jane0899](https://github.com/Jane0899) in [#710](https://github.com/OHF-Voice/linux-voice-assistant/pull/710)
* Bump aioesphomeapi from 46.31.0 to 46.33.0 by [@dependabot](https://github.com/dependabot)[bot] in [#711](https://github.com/OHF-Voice/linux-voice-assistant/pull/711)
* Raise the end-to-end job timeout to 40 minutes by [@florian-asche](https://github.com/florian-asche) in [#714](https://github.com/OHF-Voice/linux-voice-assistant/pull/714)
* Warn when the peripheral API binds to a non-loopback address by [@sappafrancesco](https://github.com/sappafrancesco) in [#420](https://github.com/OHF-Voice/linux-voice-assistant/pull/420)
* Read the mpv output device list with a time limit and debug logs by [@florian-asche](https://github.com/florian-asche) in [#719](https://github.com/OHF-Voice/linux-voice-assistant/pull/719)
* Keep the satellite slot when a secondary connection drops by [@luca180a](https://github.com/luca180a) in [#427](https://github.com/OHF-Voice/linux-voice-assistant/pull/427)
* Bump websockets from 12 to 17.4 by [@dependabot](https://github.com/dependabot)[bot] in [#535](https://github.com/OHF-Voice/linux-voice-assistant/pull/535)
* Replace the peripheral startup wait with a status handshake by [@florian-asche](https://github.com/florian-asche) in [#720](https://github.com/OHF-Voice/linux-voice-assistant/pull/720)
* Report the peripheral status in the example peripherals and the web console by [@florian-asche](https://github.com/florian-asche) in [#721](https://github.com/OHF-Voice/linux-voice-assistant/pull/721)
* Prefix the VS Code task labels with LVA by [@florian-asche](https://github.com/florian-asche) in [#728](https://github.com/OHF-Voice/linux-voice-assistant/pull/728)
* Move the voice pipeline out of the satellite into its own package by [@florian-asche](https://github.com/florian-asche) in [#730](https://github.com/OHF-Voice/linux-voice-assistant/pull/730)
* Note the Voice Support bug of Home Assistant stable in the README by [@florian-asche](https://github.com/florian-asche) in [#706](https://github.com/OHF-Voice/linux-voice-assistant/pull/706)
* Rename files inside the wake word folder by [@omaramin-2000](https://github.com/omaramin-2000) in [#731](https://github.com/OHF-Voice/linux-voice-assistant/pull/731)
* Add an overview picture to the README by [@florian-asche](https://github.com/florian-asche) in [#740](https://github.com/OHF-Voice/linux-voice-assistant/pull/740)
* Use a lowercase image name in the release workflow by [@florian-asche](https://github.com/florian-asche) in [#741](https://github.com/OHF-Voice/linux-voice-assistant/pull/741)

## New Contributors
* [@Jane0899](https://github.com/Jane0899) made their first contribution in [#710](https://github.com/OHF-Voice/linux-voice-assistant/pull/710)
* [@sappafrancesco](https://github.com/sappafrancesco) made their first contribution in [#420](https://github.com/OHF-Voice/linux-voice-assistant/pull/420)
* [@luca180a](https://github.com/luca180a) made their first contribution in [#427](https://github.com/OHF-Voice/linux-voice-assistant/pull/427)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.1.1...v2.2.0


## Breaking change migration

#### [#729](https://github.com/OHF-Voice/linux-voice-assistant/issues/729) Start and stop the voice pipeline from a peripheral like the wake word and the pipeline end

The option `--start-listening-sound` (environment variable `START_LISTENING_SOUND`) is removed. LVA still starts with it, but ignores it and logs a warning. A conversation started by a peripheral button now plays the wake sound, like a wake word. To change that sound, set `--wakeup-sound` (`WAKEUP_SOUND`); it applies to the wake word and the button alike. You can remove `START_LISTENING_SOUND` from your `.env` or systemd unit.

All migration notes: [breaking_change.md](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.2.0/breaking_change.md)


[Changes][v2.2.0]


<a id="v2.1.1"></a>
# [v2.1.1](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v2.1.1) - 2026-12-07

<!-- Release notes generated using configuration in .github/release.yml at v2.1.1 -->

## What's Changed
### Other Changes
* Move the note about the ESPHome actions option to the feature docs by [@florian-asche](https://github.com/florian-asche) in [#703](https://github.com/OHF-Voice/linux-voice-assistant/pull/703)
* Ring timers on their own alarm player by [@omaramin-2000](https://github.com/omaramin-2000) in [#693](https://github.com/OHF-Voice/linux-voice-assistant/pull/693)
* Remove the thinking sound from the stop word cases in behavior.md by [@florian-asche](https://github.com/florian-asche) in [#704](https://github.com/OHF-Voice/linux-voice-assistant/pull/704)
* Move wake word modules into a wake_word folder by [@omaramin-2000](https://github.com/omaramin-2000) in [#689](https://github.com/OHF-Voice/linux-voice-assistant/pull/689)
* Run the PR workflows without pull_request_target by [@florian-asche](https://github.com/florian-asche) in [#705](https://github.com/OHF-Voice/linux-voice-assistant/pull/705)
* Add end-to-end tests for untested behavior and peripheral API v2 by [@florian-asche](https://github.com/florian-asche) in [#688](https://github.com/OHF-Voice/linux-voice-assistant/pull/688)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.1.0...v2.1.1


## Breaking change migration

#### [#717](https://github.com/OHF-Voice/linux-voice-assistant/issues/717) Bind the peripheral API to 127.0.0.1 by default

The peripheral API now only accepts connections from the same machine by default. If a peripheral (or the peripheral web console) connects to LVA from another device, or from a container with its own Docker network instead of `network_mode: host`, start LVA with `--peripheral-host 0.0.0.0` (Docker: `PERIPHERAL_HOST="0.0.0.0"` in `.env`). The API has no authentication, so only do this in a trusted network.

#### [#690](https://github.com/OHF-Voice/linux-voice-assistant/issues/690) Look for the Sendspin control socket in /run/sendspin-cli/socket

LVA now looks for the control socket of a Sendspin player in `/run/sendspin-cli/socket`. A player that creates its socket in `/run/sendspin-cli` is not found any more: update the player, or set `SENDSPIN_CONTROL_DIR="/run/sendspin-cli"`. If you use the Local Audio Compose project from `docs/docker/local-audio/`, start again from its new `.env.example`: `LOCAL_AUDIO_CONTROL_DIR` is now `LOCAL_AUDIO_SOCKET_DIR`, and `LOCAL_AUDIO_USER_ID`/`LOCAL_AUDIO_USER_GROUP` are now `SENDSPIN_USER_ID`/`SENDSPIN_USER_GROUP`.

The same project: the data volume of the player is renamed from `data` to `local-audio-data`. The player starts with an empty volume, so it gets a new identity and shows up in Music Assistant as a new player: set up its settings and groups again. The old volume stays on the disk and is not used any more.

All migration notes: [breaking_change.md](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.1.1/breaking_change.md)


[Changes][v2.1.1]


<a id="v2.1.0"></a>
# [v2.1.0](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v2.1.0) - 2026-12-05

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Breaking Changes 🛠
* Look for the Sendspin control socket in /run/sendspin-cli/socket by [@omaramin-2000](https://github.com/omaramin-2000) in [#690](https://github.com/OHF-Voice/linux-voice-assistant/pull/690)
### Exciting New Features 🎉
* Play a sound when the mic re-opens for a follow-up question by [@ChrisB85](https://github.com/ChrisB85) in [#429](https://github.com/OHF-Voice/linux-voice-assistant/pull/429)
### Other Changes
* Generate the changelog when a prerelease becomes a release and allow manual runs by [@florian-asche](https://github.com/florian-asche) in [#686](https://github.com/OHF-Voice/linux-voice-assistant/pull/686)
* Close the unreleased breaking changes as v2.0.0 by [@florian-asche](https://github.com/florian-asche) in [#685](https://github.com/OHF-Voice/linux-voice-assistant/pull/685)
* Bump aioesphomeapi from 46.30.1 to 46.31.0 by [@dependabot](https://github.com/dependabot)[bot] in [#682](https://github.com/OHF-Voice/linux-voice-assistant/pull/682)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.0.0...v2.1.0

[Changes][v2.1.0]


<a id="v2.0.0"></a>
# [v2.0.0](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v2.0.0) - 2026-12-01

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Breaking Changes 🛠
* Wake word directory layout with internal, downloaded and custom by [@florian-asche](https://github.com/florian-asche) in [#591](https://github.com/OHF-Voice/linux-voice-assistant/pull/591)
More info for breaking changes here: https://github.com/OHF-Voice/linux-voice-assistant/blob/main/breaking_change.md

### Exciting New Features 🎉
* [3/8] Control a Sendspin player through its control socket and duck its PulseAudio stream by [@florian-asche](https://github.com/florian-asche) in [#638](https://github.com/OHF-Voice/linux-voice-assistant/pull/638)
* Expose the detection score and slot in the wake_word_detected event by [@florian-asche](https://github.com/florian-asche) in [#504](https://github.com/OHF-Voice/linux-voice-assistant/pull/504)
* Add 32-bit ARM (armv7) support by [@mzramna](https://github.com/mzramna) in [#344](https://github.com/OHF-Voice/linux-voice-assistant/pull/344)
* Dual audio channel enhancement (sent to HA) by [@omaramin-2000](https://github.com/omaramin-2000) in [#515](https://github.com/OHF-Voice/linux-voice-assistant/pull/515)
* Add ESPHome API encryption by [@miguelangel-nubla](https://github.com/miguelangel-nubla) in [#488](https://github.com/OHF-Voice/linux-voice-assistant/pull/488)
* Gate idle stop-word inference behind active_wake_words by [@Joldiges](https://github.com/Joldiges) in [#526](https://github.com/OHF-Voice/linux-voice-assistant/pull/526)
* Pause wake word detection during a pipeline and extract it into its own module by [@florian-asche](https://github.com/florian-asche) in [#573](https://github.com/OHF-Voice/linux-voice-assistant/pull/573)
* Save the preferences file on the first start by [@florian-asche](https://github.com/florian-asche) in [#577](https://github.com/OHF-Voice/linux-voice-assistant/pull/577)
* Add a hint to the incorrect preamble log on the ESPHome API port by [@florian-asche](https://github.com/florian-asche) in [#581](https://github.com/OHF-Voice/linux-voice-assistant/pull/581)
* Duck the music for media player announcements instead of pausing it by [@florian-asche](https://github.com/florian-asche) in [#602](https://github.com/OHF-Voice/linux-voice-assistant/pull/602)
* Offer wake words to Home Assistant by their plain phrase by [@florian-asche](https://github.com/florian-asche) in [#644](https://github.com/OHF-Voice/linux-voice-assistant/pull/644)
* Add --wake-model-2 to select the second default wake word by [@florian-asche](https://github.com/florian-asche) in [#575](https://github.com/OHF-Voice/linux-voice-assistant/pull/575)
* Add option to disable mDNS discovery by [@florian-asche](https://github.com/florian-asche) in [#585](https://github.com/OHF-Voice/linux-voice-assistant/pull/585)
* Version the peripheral API and add version 2 by [@florian-asche](https://github.com/florian-asche) in [#614](https://github.com/OHF-Voice/linux-voice-assistant/pull/614)
* Add option to pause the music instead of lowering it while ducking by [@florian-asche](https://github.com/florian-asche) in [#603](https://github.com/OHF-Voice/linux-voice-assistant/pull/603)

### Other Changes
* Change the default Sendspin control directory to /run/sendspin-cli by [@florian-asche](https://github.com/florian-asche) in [#653](https://github.com/OHF-Voice/linux-voice-assistant/pull/653)
* Bump docker/login-action from 4.7.0 to 4.8.0 by [@dependabot](https://github.com/dependabot)[bot] in [#507](https://github.com/OHF-Voice/linux-voice-assistant/pull/507)
* Fix the default image of fix-permissions in docker-compose.dev.yml by [@florian-asche](https://github.com/florian-asche) in [#517](https://github.com/OHF-Voice/linux-voice-assistant/pull/517)
* Document who ends audio streaming to Home Assistant by [@florian-asche](https://github.com/florian-asche) in [#520](https://github.com/OHF-Voice/linux-voice-assistant/pull/520)
* Do not log the API encryption key when its file is created by [@miguelangel-nubla](https://github.com/miguelangel-nubla) in [#518](https://github.com/OHF-Voice/linux-voice-assistant/pull/518)
* Remove the build cache from the image build workflows by [@florian-asche](https://github.com/florian-asche) in [#524](https://github.com/OHF-Voice/linux-voice-assistant/pull/524)
* Extend Dependabot to Docker, Compose and example peripherals by [@florian-asche](https://github.com/florian-asche) in [#529](https://github.com/OHF-Voice/linux-voice-assistant/pull/529)
* Limit Dependabot to the repository root by [@florian-asche](https://github.com/florian-asche) in [#547](https://github.com/OHF-Voice/linux-voice-assistant/pull/547)
* Bump pymicro-wakeword from 2.4.1 to 2.5.0 by [@dependabot](https://github.com/dependabot)[bot] in [#536](https://github.com/OHF-Voice/linux-voice-assistant/pull/536)
* Bump docker/login-action from 4.7.0 to 4.8.0 by [@dependabot](https://github.com/dependabot)[bot] in [#525](https://github.com/OHF-Voice/linux-voice-assistant/pull/525)
* Build the armv7 Docker image in a separate job by [@florian-asche](https://github.com/florian-asche) in [#555](https://github.com/OHF-Voice/linux-voice-assistant/pull/555)
* Document MUSIC_OUTPUT_DEVICE in .env.example and debugging guide by [@florian-asche](https://github.com/florian-asche) in [#571](https://github.com/OHF-Voice/linux-voice-assistant/pull/571)
* Add code structure guidance for new logic to CLAUDE.md by [@florian-asche](https://github.com/florian-asche) in [#572](https://github.com/OHF-Voice/linux-voice-assistant/pull/572)
* Ignore the local .claude folder by [@florian-asche](https://github.com/florian-asche) in [#574](https://github.com/OHF-Voice/linux-voice-assistant/pull/574)
* Keep the stored Mic Volume unless --mic-volume is given by [@florian-asche](https://github.com/florian-asche) in [#579](https://github.com/OHF-Voice/linux-voice-assistant/pull/579)
* Add a communication and process overview document by [@florian-asche](https://github.com/florian-asche) in [#580](https://github.com/OHF-Voice/linux-voice-assistant/pull/580)
* Document PipeWire clock rate, pipewire group and WirePlumber setup by [@florian-asche](https://github.com/florian-asche) in [#582](https://github.com/OHF-Voice/linux-voice-assistant/pull/582)
* Convert bundled FLAC sounds to 44.1 kHz by [@florian-asche](https://github.com/florian-asche) in [#583](https://github.com/OHF-Voice/linux-voice-assistant/pull/583)
* Revert "Show the Mute switch under Controls in Home Assistant ([#587](https://github.com/OHF-Voice/linux-voice-assistant/issues/587))" by [@florian-asche](https://github.com/florian-asche) in [#588](https://github.com/OHF-Voice/linux-voice-assistant/pull/588)
* Document how the wake word is named towards Home Assistant by [@florian-asche](https://github.com/florian-asche) in [#593](https://github.com/OHF-Voice/linux-voice-assistant/pull/593)
* Collect breaking change migration notes in breaking_change.md by [@florian-asche](https://github.com/florian-asche) in [#594](https://github.com/OHF-Voice/linux-voice-assistant/pull/594)
* Document where the default of a CLI option belongs by [@florian-asche](https://github.com/florian-asche) in [#596](https://github.com/OHF-Voice/linux-voice-assistant/pull/596)
* Keep the music ducked until every reason for ducking is over by [@florian-asche](https://github.com/florian-asche) in [#598](https://github.com/OHF-Voice/linux-voice-assistant/pull/598)
* Name the mpv players in the log and log the effective volume by [@florian-asche](https://github.com/florian-asche) in [#597](https://github.com/OHF-Voice/linux-voice-assistant/pull/597)
* Route peripheral volume and media commands through the media player entity by [@florian-asche](https://github.com/florian-asche) in [#599](https://github.com/OHF-Voice/linux-voice-assistant/pull/599)
* Add a bug report issue template by [@florian-asche](https://github.com/florian-asche) in [#610](https://github.com/OHF-Voice/linux-voice-assistant/pull/610)
* Ignore commands for other entities silently in the media player entity by [@florian-asche](https://github.com/florian-asche) in [#609](https://github.com/OHF-Voice/linux-voice-assistant/pull/609)
* Forbid AI agents from ticking the tested-locally checkbox by [@florian-asche](https://github.com/florian-asche) in [#605](https://github.com/OHF-Voice/linux-voice-assistant/pull/605)
* Forbid AI agents from committing or pushing directly to main by [@florian-asche](https://github.com/florian-asche) in [#612](https://github.com/OHF-Voice/linux-voice-assistant/pull/612)
* Fix the link to the license file in the README by [@florian-asche](https://github.com/florian-asche) in [#613](https://github.com/OHF-Voice/linux-voice-assistant/pull/613)
* Add end-to-end tests with virtual audio and a fake Home Assistant by [@florian-asche](https://github.com/florian-asche) in [#607](https://github.com/OHF-Voice/linux-voice-assistant/pull/607)
* Rename the Unit Tests workflow to Unit-Tests by [@florian-asche](https://github.com/florian-asche) in [#615](https://github.com/OHF-Voice/linux-voice-assistant/pull/615)
* Wait 30 s for LVA in the end-to-end tests and show failures readably in the summary by [@florian-asche](https://github.com/florian-asche) in [#616](https://github.com/OHF-Voice/linux-voice-assistant/pull/616)
* Cancel a running nightly build when a newer push to main arrives by [@florian-asche](https://github.com/florian-asche) in [#617](https://github.com/OHF-Voice/linux-voice-assistant/pull/617)
* Raise the LVA start timeout in the end-to-end tests to 3 minutes by [@florian-asche](https://github.com/florian-asche) in [#618](https://github.com/OHF-Voice/linux-voice-assistant/pull/618)
* Recover the Home Assistant connection after a Wi-Fi drop or an address change by [@florian-asche](https://github.com/florian-asche) in [#604](https://github.com/OHF-Voice/linux-voice-assistant/pull/604)
* Add a remote mute for peripherals by [@miguelangel-nubla](https://github.com/miguelangel-nubla) in [#489](https://github.com/OHF-Voice/linux-voice-assistant/pull/489)
* Save the mute state in the preferences and restore it at startup by [@florian-asche](https://github.com/florian-asche) in [#622](https://github.com/OHF-Voice/linux-voice-assistant/pull/622)
* Call the remote unmute feature in the README a software mute by [@florian-asche](https://github.com/florian-asche) in [#623](https://github.com/OHF-Voice/linux-voice-assistant/pull/623)
* List more existing features in the README feature list by [@florian-asche](https://github.com/florian-asche) in [#627](https://github.com/OHF-Voice/linux-voice-assistant/pull/627)
* Cancel the running PR image build when a new commit arrives by [@florian-asche](https://github.com/florian-asche) in [#629](https://github.com/OHF-Voice/linux-voice-assistant/pull/629)
* Rework the README installation section and restructure the documentation by [@florian-asche](https://github.com/florian-asche) in [#628](https://github.com/OHF-Voice/linux-voice-assistant/pull/628)
* Bump aioesphomeapi from 45.3.1 to 46.30.1 by [@dependabot](https://github.com/dependabot)[bot] in [#570](https://github.com/OHF-Voice/linux-voice-assistant/pull/570)
* Update actions/upload-artifact to v7 to run on Node.js 24 by [@florian-asche](https://github.com/florian-asche) in [#634](https://github.com/OHF-Voice/linux-voice-assistant/pull/634)
* Run the end-to-end tests on pull_request instead of pull_request_target by [@florian-asche](https://github.com/florian-asche) in [#633](https://github.com/OHF-Voice/linux-voice-assistant/pull/633)
* Update documentation for aioesphomeapi 46.30.1 by [@florian-asche](https://github.com/florian-asche) in [#635](https://github.com/OHF-Voice/linux-voice-assistant/pull/635)
* Keep an own timer list that follows the Home Assistant timer_list by [@omaramin-2000](https://github.com/omaramin-2000) in [#417](https://github.com/OHF-Voice/linux-voice-assistant/pull/417)
* Download wake words from Home Assistant without blocking LVA by [@florian-asche](https://github.com/florian-asche) in [#643](https://github.com/OHF-Voice/linux-voice-assistant/pull/643)
* Remove container_name from the Compose files by [@florian-asche](https://github.com/florian-asche) in [#647](https://github.com/OHF-Voice/linux-voice-assistant/pull/647)
* Stop the Fontconfig cache errors in the Docker log by [@florian-asche](https://github.com/florian-asche) in [#648](https://github.com/OHF-Voice/linux-voice-assistant/pull/648)
* Log end-to-end test changes in the PR template by [@florian-asche](https://github.com/florian-asche) in [#645](https://github.com/OHF-Voice/linux-voice-assistant/pull/645)
* Stop loading .env into the VS Code terminal and document the Compose files by [@florian-asche](https://github.com/florian-asche) in [#658](https://github.com/OHF-Voice/linux-voice-assistant/pull/658)
* Send audio settings when starting a voice pipeline so Home Assistant does not mute the audio by [@florian-asche](https://github.com/florian-asche) in [#656](https://github.com/OHF-Voice/linux-voice-assistant/pull/656)
* Add a Docker Compose smoke test to the pull request pipeline by [@florian-asche](https://github.com/florian-asche) in [#663](https://github.com/OHF-Voice/linux-voice-assistant/pull/663)
* Add VS Code tasks to stop and start the Docker dev setup by [@florian-asche](https://github.com/florian-asche) in [#661](https://github.com/OHF-Voice/linux-voice-assistant/pull/661)
* Merge the duplicate bug entry and add an issue template for finished features by [@florian-asche](https://github.com/florian-asche) in [#668](https://github.com/OHF-Voice/linux-voice-assistant/pull/668)
* Explain the ESPHome option needed for the timer list request by [@florian-asche](https://github.com/florian-asche) in [#659](https://github.com/OHF-Voice/linux-voice-assistant/pull/659)
* Finish short sounds when their audio has been played out by [@florian-asche](https://github.com/florian-asche) in [#654](https://github.com/OHF-Voice/linux-voice-assistant/pull/654)
* Say what a spoken reply is in the stop word section by [@florian-asche](https://github.com/florian-asche) in [#673](https://github.com/OHF-Voice/linux-voice-assistant/pull/673)
* Stop playing silence around every sound in the mpv players by [@florian-asche](https://github.com/florian-asche) in [#660](https://github.com/OHF-Voice/linux-voice-assistant/pull/660)
* Test ducking a Sendspin player in pulse mode end to end by [@florian-asche](https://github.com/florian-asche) in [#678](https://github.com/OHF-Voice/linux-voice-assistant/pull/678)
* Add end-to-end scenarios for spoken replies, announcements and continued conversation by [@florian-asche](https://github.com/florian-asche) in [#679](https://github.com/OHF-Voice/linux-voice-assistant/pull/679)
* Take missing wake word sensitivities from the model files and replace them when the wake word changes by [@florian-asche](https://github.com/florian-asche) in [#683](https://github.com/OHF-Voice/linux-voice-assistant/pull/683)
* Keep the docker-compose.yml of 1.1.18 working and check the Compose version at start by [@florian-asche](https://github.com/florian-asche) in [#684](https://github.com/OHF-Voice/linux-voice-assistant/pull/684)

## New Contributors
* [@mzramna](https://github.com/mzramna) made their first contribution in [#344](https://github.com/OHF-Voice/linux-voice-assistant/pull/344)
* [@Joldiges](https://github.com/Joldiges) made their first contribution in [#526](https://github.com/OHF-Voice/linux-voice-assistant/pull/526)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.18...v2.0.0


## Breaking change migration

#### [#591](https://github.com/OHF-Voice/linux-voice-assistant/issues/591) Wake word directory layout with internal, downloaded and custom

Wake words are now read from `wakewords/internal`, `wakewords/downloaded` and `wakewords/custom`, each with a `microwakeword` and an `openwakeword` folder. `WAKE_WORD_DIR` (`--wake-word-dir`) and `DOWNLOAD_DIR` (`--download-dir`) are replaced by `WAKE_WORD_ROOT_DIR` (`--wake-word-root-dir`). `WAKE_WORD_DIR` and the command line options are ignored with a warning in the log, `DOWNLOAD_DIR` is ignored without one, and LVA starts with the bundled wake words. Move your own wake words to `custom/microwakeword` or `custom/openwakeword` (in Docker the volume `wakeword_custom`). In your own compose file, replace the volume `wakeword_data` (`/app/local`) with `wakeword_downloaded:/app/wakewords/downloaded`. Wake words that Home Assistant sent before are downloaded again. In Home Assistant the wake words have new names such as `Internal - MWW - Hey Jarvis`. Home Assistant remembers the text of its wake word selects itself, so a select may show "No wake word" or an old name although LVA has the wake word active. Choose the wake word again in each select. If a select keeps showing the old name, set it to "No wake word" once and then choose the wake word.

All migration notes: [breaking_change.md](https://github.com/OHF-Voice/linux-voice-assistant/blob/v2.0.0/breaking_change.md)


[Changes][v2.0.0]


<a id="v1.1.18"></a>
# [v1.1.18](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.18) - 2026-10-29

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Link the feature planning discussion in the README by [@florian-asche](https://github.com/florian-asche) in [#503](https://github.com/OHF-Voice/linux-voice-assistant/pull/503)
### Other Changes
* Default the audio output device to pulse by [@florian-asche](https://github.com/florian-asche) in [#496](https://github.com/OHF-Voice/linux-voice-assistant/pull/496)
* Log a clear error when the configured audio input device is not found by [@florian-asche](https://github.com/florian-asche) in [#497](https://github.com/OHF-Voice/linux-voice-assistant/pull/497)
* Log a clear error when the configured audio output device is not found by [@florian-asche](https://github.com/florian-asche) in [#498](https://github.com/OHF-Voice/linux-voice-assistant/pull/498)
* Log startup information through the logger instead of print by [@florian-asche](https://github.com/florian-asche) in [#500](https://github.com/OHF-Voice/linux-voice-assistant/pull/500)
* Don't play the pipeline ended sound after a run that stopped following speech recognition by [@florian-asche](https://github.com/florian-asche) in [#502](https://github.com/OHF-Voice/linux-voice-assistant/pull/502)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.17...v1.1.18

[Changes][v1.1.18]


<a id="v1.1.17"></a>
# [v1.1.17](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.17) - 2026-10-28

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Make docs/behavior.md binding for contributors and agents by [@florian-asche](https://github.com/florian-asche) in [#480](https://github.com/OHF-Voice/linux-voice-assistant/pull/480)
* feat: add pipeline ended sound by [@dmarkey](https://github.com/dmarkey) in [#267](https://github.com/OHF-Voice/linux-voice-assistant/pull/267)
* build(docker): add standard oci image labels by [@florian-asche](https://github.com/florian-asche) in [#307](https://github.com/OHF-Voice/linux-voice-assistant/pull/307)
* Mount the sounds directory in the dev docker-compose by [@florian-asche](https://github.com/florian-asche) in [#485](https://github.com/OHF-Voice/linux-voice-assistant/pull/485)
* Add `--mac-address` by [@miguelangel-nubla](https://github.com/miguelangel-nubla) in [#490](https://github.com/OHF-Voice/linux-voice-assistant/pull/490)
### Other Changes
* Resolve active wake word ids from model dict keys by [@florian-asche](https://github.com/florian-asche) in [#470](https://github.com/OHF-Voice/linux-voice-assistant/pull/470)
* Build slimmer Docker image with multi-stage build by [@florian-asche](https://github.com/florian-asche) in [#472](https://github.com/OHF-Voice/linux-voice-assistant/pull/472)
* perf(satellite): unload wake word models that are no longer active by [@florian-asche](https://github.com/florian-asche) in [#454](https://github.com/OHF-Voice/linux-voice-assistant/pull/454)
* Disable video in LibMpvPlayer by [@florian-asche](https://github.com/florian-asche) in [#486](https://github.com/OHF-Voice/linux-voice-assistant/pull/486)
* Ignore unknown keys when loading preferences.json by [@florian-asche](https://github.com/florian-asche) in [#448](https://github.com/OHF-Voice/linux-voice-assistant/pull/448)
* Correct misleading audio-stream-silence comment in LibMpvPlayer by [@florian-asche](https://github.com/florian-asche) in [#471](https://github.com/OHF-Voice/linux-voice-assistant/pull/471)
* Document the audio input pipeline and require English documentation by [@florian-asche](https://github.com/florian-asche) in [#482](https://github.com/OHF-Voice/linux-voice-assistant/pull/482)
* perf(audio): convert mic samples to PCM16 with fewer temporaries by [@florian-asche](https://github.com/florian-asche) in [#456](https://github.com/OHF-Voice/linux-voice-assistant/pull/456)
* Document stale Docker image pitfall in CLAUDE.md by [@florian-asche](https://github.com/florian-asche) in [#481](https://github.com/OHF-Voice/linux-voice-assistant/pull/481)
* perf(satellite): hash external wake word models in chunks by [@florian-asche](https://github.com/florian-asche) in [#455](https://github.com/OHF-Voice/linux-voice-assistant/pull/455)
* Bump docker/build-push-action from 7.3.0 to 7.4.0 by [@dependabot](https://github.com/dependabot)[bot] in [#424](https://github.com/OHF-Voice/linux-voice-assistant/pull/424)
* Keep wake word phrase on continued conversation by [@ChrisB85](https://github.com/ChrisB85) in [#430](https://github.com/OHF-Voice/linux-voice-assistant/pull/430)
* Bump actions/setup-python from 5 to 7 by [@dependabot](https://github.com/dependabot)[bot] in [#369](https://github.com/OHF-Voice/linux-voice-assistant/pull/369)
* Bump docker/login-action from 4.6.0 to 4.7.0 by [@dependabot](https://github.com/dependabot)[bot] in [#487](https://github.com/OHF-Voice/linux-voice-assistant/pull/487)
* Reconnect the microphone after a failed stream and exit if it does not recover by [@florian-asche](https://github.com/florian-asche) in [#491](https://github.com/OHF-Voice/linux-voice-assistant/pull/491)
* Fix outdated tooling docs and unify docstring style by [@florian-asche](https://github.com/florian-asche) in [#445](https://github.com/OHF-Voice/linux-voice-assistant/pull/445)
* Don't play the pipeline ended sound on a satellite that lost the wake word by [@ChrisB85](https://github.com/ChrisB85) in [#492](https://github.com/OHF-Voice/linux-voice-assistant/pull/492)

## New Contributors
* [@dmarkey](https://github.com/dmarkey) made their first contribution in [#267](https://github.com/OHF-Voice/linux-voice-assistant/pull/267)
* [@ChrisB85](https://github.com/ChrisB85) made their first contribution in [#430](https://github.com/OHF-Voice/linux-voice-assistant/pull/430)
* [@miguelangel-nubla](https://github.com/miguelangel-nubla) made their first contribution in [#490](https://github.com/OHF-Voice/linux-voice-assistant/pull/490)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.16...v1.1.17

[Changes][v1.1.17]


<a id="v1.1.16"></a>
# [v1.1.16](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.16) - 2026-10-24

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Peripheral volume display by [@omaramin-2000](https://github.com/omaramin-2000) in [#411](https://github.com/OHF-Voice/linux-voice-assistant/pull/411)
* Add unit tests for PeripheralAPIServer by [@omaramin-2000](https://github.com/omaramin-2000) in [#413](https://github.com/OHF-Voice/linux-voice-assistant/pull/413)
* perf(player): limit mpv demuxer cache to 16 MiB by [@florian-asche](https://github.com/florian-asche) in [#453](https://github.com/OHF-Voice/linux-voice-assistant/pull/453)
* Add timestamps to log output by [@florian-asche](https://github.com/florian-asche) in [#460](https://github.com/OHF-Voice/linux-voice-assistant/pull/460)
* Expose remaining CLI options as environment variables by [@florian-asche](https://github.com/florian-asche) in [#447](https://github.com/OHF-Voice/linux-voice-assistant/pull/447)
### Other Changes
* Enhance Satellite1 HAT Board volume button functionality with hold-repeat by [@omaramin-2000](https://github.com/omaramin-2000) in [#415](https://github.com/OHF-Voice/linux-voice-assistant/pull/415)
* Fix peripheral volume_muted state by [@omaramin-2000](https://github.com/omaramin-2000) in [#403](https://github.com/OHF-Voice/linux-voice-assistant/pull/403)
* Fix a slight typo in README.md by [@dovy6](https://github.com/dovy6) in [#402](https://github.com/OHF-Voice/linux-voice-assistant/pull/402)
* Restore stop word sensitivity from preferences on startup by [@ryanfelder](https://github.com/ryanfelder) in [#394](https://github.com/OHF-Voice/linux-voice-assistant/pull/394)
* docs: remove obsolete option from pipewire aec by [@dankamongmen](https://github.com/dankamongmen) in [#416](https://github.com/OHF-Voice/linux-voice-assistant/pull/416)
* Add an option to disable peripheral buttons by [@omaramin-2000](https://github.com/omaramin-2000) in [#423](https://github.com/OHF-Voice/linux-voice-assistant/pull/423)
* Tell peripherals when a timer is cancelled by [@iamamoose](https://github.com/iamamoose) in [#431](https://github.com/OHF-Voice/linux-voice-assistant/pull/431)
* Document player/libmpv.py in AGENTS.md key components by [@florian-asche](https://github.com/florian-asche) in [#446](https://github.com/OHF-Voice/linux-voice-assistant/pull/446)
* refactor: remove unused audio_queue from ServerState by [@florian-asche](https://github.com/florian-asche) in [#457](https://github.com/OHF-Voice/linux-voice-assistant/pull/457)
* Add CLAUDE.md with a codebase guide for AI agents by [@florian-asche](https://github.com/florian-asche) in [#449](https://github.com/OHF-Voice/linux-voice-assistant/pull/449)
* Reset player state to idle when playback is stopped by [@cpruijsen](https://github.com/cpruijsen) in [#452](https://github.com/OHF-Voice/linux-voice-assistant/pull/452)
* Keep music paused after an announcement by [@florian-asche](https://github.com/florian-asche) in [#459](https://github.com/OHF-Voice/linux-voice-assistant/pull/459)
* Invoke the done callback after the audio has been played out by [@florian-asche](https://github.com/florian-asche) in [#462](https://github.com/OHF-Voice/linux-voice-assistant/pull/462)
* Skip Docker image builds for documentation-only changes by [@florian-asche](https://github.com/florian-asche) in [#466](https://github.com/OHF-Voice/linux-voice-assistant/pull/466)
* Add behavior guide describing user-facing functionality by [@florian-asche](https://github.com/florian-asche) in [#465](https://github.com/OHF-Voice/linux-voice-assistant/pull/465)
* Complete playback when mpv ends with an error by [@florian-asche](https://github.com/florian-asche) in [#463](https://github.com/OHF-Voice/linux-voice-assistant/pull/463)

## New Contributors
* [@dovy6](https://github.com/dovy6) made their first contribution in [#402](https://github.com/OHF-Voice/linux-voice-assistant/pull/402)
* [@ryanfelder](https://github.com/ryanfelder) made their first contribution in [#394](https://github.com/OHF-Voice/linux-voice-assistant/pull/394)
* [@dankamongmen](https://github.com/dankamongmen) made their first contribution in [#416](https://github.com/OHF-Voice/linux-voice-assistant/pull/416)
* [@iamamoose](https://github.com/iamamoose) made their first contribution in [#431](https://github.com/OHF-Voice/linux-voice-assistant/pull/431)
* [@cpruijsen](https://github.com/cpruijsen) made their first contribution in [#452](https://github.com/OHF-Voice/linux-voice-assistant/pull/452)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.15...v1.1.16

[Changes][v1.1.16]


<a id="v1.1.15"></a>
# [v1.1.15](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.15) - 2026-08-02

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Hotfix
* Fix variable handling in docker entrypoint script

### Exciting New Features 🎉
* Add --music-output-device to route music separately from voice by [@matthewdva](https://github.com/matthewdva) in [#350](https://github.com/OHF-Voice/linux-voice-assistant/pull/350)

### Other Changes
* Update Jabra Speak DOCS.md  by [@mrbubble62](https://github.com/mrbubble62) in [#387](https://github.com/OHF-Voice/linux-voice-assistant/pull/387)
* Bump docker/login-action from 4.5.1 to 4.6.0 by [@dependabot](https://github.com/dependabot)[bot] in [#386](https://github.com/OHF-Voice/linux-voice-assistant/pull/386)
* Documentation Improvements by [@omaramin-2000](https://github.com/omaramin-2000) in [#385](https://github.com/OHF-Voice/linux-voice-assistant/pull/385)

## New Contributors
* [@mrbubble62](https://github.com/mrbubble62) made their first contribution in [#387](https://github.com/OHF-Voice/linux-voice-assistant/pull/387)
* [@matthewdva](https://github.com/matthewdva) made their first contribution in [#350](https://github.com/OHF-Voice/linux-voice-assistant/pull/350)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.14...v1.1.15

[Changes][v1.1.15]


<a id="v1.1.14"></a>
# [v1.1.14](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.14) - 2026-07-28

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Colored Debug Logging and move Voice Event to Info level in logger by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#271](https://github.com/OHF-Voice/linux-voice-assistant/pull/271)
### Other Changes
* build(dev): enhance local development environment and setup workflow by [@florian-asche](https://github.com/florian-asche) in [#358](https://github.com/OHF-Voice/linux-voice-assistant/pull/358)
* docs(github): establish repository governance and automation workflows by [@florian-asche](https://github.com/florian-asche) in [#359](https://github.com/OHF-Voice/linux-voice-assistant/pull/359)
* Bump docker/build-push-action from 5.3.0 to 7.3.0 by [@dependabot](https://github.com/dependabot)[bot] in [#364](https://github.com/OHF-Voice/linux-voice-assistant/pull/364)
* Bump actions/attest-build-provenance from 1 to 4 by [@dependabot](https://github.com/dependabot)[bot] in [#363](https://github.com/OHF-Voice/linux-voice-assistant/pull/363)
* Bump docker/metadata-action from 5.5.1 to 6.2.0 by [@dependabot](https://github.com/dependabot)[bot] in [#362](https://github.com/OHF-Voice/linux-voice-assistant/pull/362)
* Bump docker/setup-qemu-action from 3 to 4 by [@dependabot](https://github.com/dependabot)[bot] in [#361](https://github.com/OHF-Voice/linux-voice-assistant/pull/361)
* Bump docker/login-action from 3.1.0 to 4.4.0 by [@dependabot](https://github.com/dependabot)[bot] in [#360](https://github.com/OHF-Voice/linux-voice-assistant/pull/360)
* chore(ci): update github actions and docker dependencies by [@florian-asche](https://github.com/florian-asche) in [#368](https://github.com/OHF-Voice/linux-voice-assistant/pull/368)
* fix Respeaker USB Mic Array v2 LEDs by [@litinoveweedle](https://github.com/litinoveweedle) in [#357](https://github.com/OHF-Voice/linux-voice-assistant/pull/357)
* Update install.md - Fixed log path by [@maximilianovermeyer](https://github.com/maximilianovermeyer) in [#372](https://github.com/OHF-Voice/linux-voice-assistant/pull/372)
* Bump docker/setup-buildx-action from 3 to 4 by [@dependabot](https://github.com/dependabot)[bot] in [#371](https://github.com/OHF-Voice/linux-voice-assistant/pull/371)
* fix race condition between LVA registration to the HA and peripheral … by [@litinoveweedle](https://github.com/litinoveweedle) in [#373](https://github.com/OHF-Voice/linux-voice-assistant/pull/373)
* Bump actions/checkout from 4 to 7 by [@dependabot](https://github.com/dependabot)[bot] in [#370](https://github.com/OHF-Voice/linux-voice-assistant/pull/370)
* feat(ai): integrate Kilo agent framework and coding instructions by [@florian-asche](https://github.com/florian-asche) in [#366](https://github.com/OHF-Voice/linux-voice-assistant/pull/366)
* Bump docker/login-action from 4.4.0 to 4.5.0 by [@dependabot](https://github.com/dependabot)[bot] in [#375](https://github.com/OHF-Voice/linux-voice-assistant/pull/375)
* docs: add realtime scheduling tuning for constrained hardware Closes [#164](https://github.com/OHF-Voice/linux-voice-assistant/issues/164) by [@SpiliosDimakopoulos](https://github.com/SpiliosDimakopoulos) in [#376](https://github.com/OHF-Voice/linux-voice-assistant/pull/376)
* Bump docker/login-action from 4.5.0 to 4.5.1 by [@dependabot](https://github.com/dependabot)[bot] in [#377](https://github.com/OHF-Voice/linux-voice-assistant/pull/377)

## New Contributors
* [@dependabot](https://github.com/dependabot)[bot] made their first contribution in [#364](https://github.com/OHF-Voice/linux-voice-assistant/pull/364)
* [@litinoveweedle](https://github.com/litinoveweedle) made their first contribution in [#357](https://github.com/OHF-Voice/linux-voice-assistant/pull/357)
* [@maximilianovermeyer](https://github.com/maximilianovermeyer) made their first contribution in [#372](https://github.com/OHF-Voice/linux-voice-assistant/pull/372)
* [@SpiliosDimakopoulos](https://github.com/SpiliosDimakopoulos) made their first contribution in [#376](https://github.com/OHF-Voice/linux-voice-assistant/pull/376)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.13...v1.1.14

[Changes][v1.1.14]


<a id="v1.1.13"></a>
# [v1.1.13](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.13) - 2026-07-18

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* (Temporary workaround) Switch between MWW/OWW models from the UI by [@omaramin-2000](https://github.com/omaramin-2000) in [#348](https://github.com/OHF-Voice/linux-voice-assistant/pull/348)
* Leds and buttons events by [@omaramin-2000](https://github.com/omaramin-2000) in [#266](https://github.com/OHF-Voice/linux-voice-assistant/pull/266)
* Add Tests For LVA by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#312](https://github.com/OHF-Voice/linux-voice-assistant/pull/312)
* feat: add --listen-during-wake-sound argument by [@wangwillian0](https://github.com/wangwillian0) in [#273](https://github.com/OHF-Voice/linux-voice-assistant/pull/273)
### Other Changes
* perf(player): limit cache to 32 MiB by [@florian-asche](https://github.com/florian-asche) in [#309](https://github.com/OHF-Voice/linux-voice-assistant/pull/309)
* Allow using python versions above 3.11 by [@omaramin-2000](https://github.com/omaramin-2000) in [#345](https://github.com/OHF-Voice/linux-voice-assistant/pull/345)
* Modify USB control transfer settings in respeaker_usb_mic_array.py by [@omaramin-2000](https://github.com/omaramin-2000) in [#349](https://github.com/OHF-Voice/linux-voice-assistant/pull/349)
* Broadcast entity state to all API clients; don't desync on a second connection by [@JSRossie](https://github.com/JSRossie) in [#329](https://github.com/OHF-Voice/linux-voice-assistant/pull/329)
* Fix lint_mypy by [@omaramin-2000](https://github.com/omaramin-2000) in [#352](https://github.com/OHF-Voice/linux-voice-assistant/pull/352)

## New Contributors
* [@JSRossie](https://github.com/JSRossie) made their first contribution in [#329](https://github.com/OHF-Voice/linux-voice-assistant/pull/329)
* [@wangwillian0](https://github.com/wangwillian0) made their first contribution in [#273](https://github.com/OHF-Voice/linux-voice-assistant/pull/273)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.12...v1.1.13

[Changes][v1.1.13]


<a id="v1.1.12"></a>
# [v1.1.12](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.12) - 2026-06-22

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Enable dual audio input channel by [@omaramin-2000](https://github.com/omaramin-2000) in [#334](https://github.com/OHF-Voice/linux-voice-assistant/pull/334)
* Add delay to continue conversation before listening by [@omaramin-2000](https://github.com/omaramin-2000) in [#342](https://github.com/OHF-Voice/linux-voice-assistant/pull/342)
### Other Changes
* Revise Assist Satellite installation instructions by [@Hedda](https://github.com/Hedda) in [#338](https://github.com/OHF-Voice/linux-voice-assistant/pull/338)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.11...v1.1.12

[Changes][v1.1.12]


<a id="v1.1.11"></a>
# [v1.1.11](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.11) - 2026-06-11

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Other Changes
* docs(readme): restructure requirements and hardware section by [@florian-asche](https://github.com/florian-asche) in [#321](https://github.com/OHF-Voice/linux-voice-assistant/pull/321)
* App for HAOS by [@omaramin-2000](https://github.com/omaramin-2000) in [#325](https://github.com/OHF-Voice/linux-voice-assistant/pull/325)
* Add volume arg to parser by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#335](https://github.com/OHF-Voice/linux-voice-assistant/pull/335)
* Enhance wake word documentation by [@omaramin-2000](https://github.com/omaramin-2000) in [#336](https://github.com/OHF-Voice/linux-voice-assistant/pull/336)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.10...v1.1.11

[Changes][v1.1.11]


<a id="v1.1.10"></a>
# [v1.1.10](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.10) - 2026-04-23

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Add support for WebRTC Auto Gain and Noise Suppression by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#250](https://github.com/OHF-Voice/linux-voice-assistant/pull/250)
* Add Instructions for enabling AEC by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#254](https://github.com/OHF-Voice/linux-voice-assistant/pull/254)
* Discover project version from Git tags by [@mweinelt](https://github.com/mweinelt) in [#270](https://github.com/OHF-Voice/linux-voice-assistant/pull/270)
* Output only satellite by [@jaminh](https://github.com/jaminh) in [#182](https://github.com/OHF-Voice/linux-voice-assistant/pull/182)
* Wake word sensitivity by [@florian-asche](https://github.com/florian-asche)  in [#207](https://github.com/OHF-Voice/linux-voice-assistant/pull/207)
### Other Changes
* Revise intro to Linux-Voice-Assistant in README by [@Hedda](https://github.com/Hedda) in [#223](https://github.com/OHF-Voice/linux-voice-assistant/pull/223)
* small typo inside the .env file by [@nielsnl68](https://github.com/nielsnl68) in [#235](https://github.com/OHF-Voice/linux-voice-assistant/pull/235)
* Move examples by [@jaminh](https://github.com/jaminh) in [#193](https://github.com/OHF-Voice/linux-voice-assistant/pull/193)
* Hotfix/build pipeline by [@florian-asche](https://github.com/florian-asche) in [#253](https://github.com/OHF-Voice/linux-voice-assistant/pull/253)
* Cleanup mac address by [@nielsnl68](https://github.com/nielsnl68) in [#249](https://github.com/OHF-Voice/linux-voice-assistant/pull/249)
* Fix double _tts_finished() call when stop word interrupts TTS by [@interkelstar](https://github.com/interkelstar) in [#256](https://github.com/OHF-Voice/linux-voice-assistant/pull/256)
* Add debug logging for stop word detection by [@interkelstar](https://github.com/interkelstar) in [#257](https://github.com/OHF-Voice/linux-voice-assistant/pull/257)
* Add maximum seconds for ringing timer by [@omaramin-2000](https://github.com/omaramin-2000) in [#261](https://github.com/OHF-Voice/linux-voice-assistant/pull/261)
* Fix lint formatting by [@omaramin-2000](https://github.com/omaramin-2000) in [#262](https://github.com/OHF-Voice/linux-voice-assistant/pull/262)
* Update README removing colon signs section headers by [@Hedda](https://github.com/Hedda) in [#265](https://github.com/OHF-Voice/linux-voice-assistant/pull/265)
* Update package inclusion to include subpackages: Python Module Hotfix by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#245](https://github.com/OHF-Voice/linux-voice-assistant/pull/245)
* Fixed PipeWire setup  by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#258](https://github.com/OHF-Voice/linux-voice-assistant/pull/258)
* Expose linux-voice-assistant console script by [@mweinelt](https://github.com/mweinelt) in [#268](https://github.com/OHF-Voice/linux-voice-assistant/pull/268)
* Start listening after stopping ringing timer using wake word  by [@omaramin-2000](https://github.com/omaramin-2000) in [#275](https://github.com/OHF-Voice/linux-voice-assistant/pull/275)
* fix(docker): simplify PulseAudio cookie file creation by [@florian-asche](https://github.com/florian-asche) in [#276](https://github.com/OHF-Voice/linux-voice-assistant/pull/276)
* docs(config): document timer max ring seconds configuration by [@florian-asche](https://github.com/florian-asche) in [#277](https://github.com/OHF-Voice/linux-voice-assistant/pull/277)
* Output only satellite - part 2 by [@florian-asche](https://github.com/florian-asche) in [#278](https://github.com/OHF-Voice/linux-voice-assistant/pull/278)
* Add the ability to control microphone volume by [@omaramin-2000](https://github.com/omaramin-2000) in [#287](https://github.com/OHF-Voice/linux-voice-assistant/pull/287)
* Fix audio cuts and playback issues by [@omaramin-2000](https://github.com/omaramin-2000) in [#296](https://github.com/OHF-Voice/linux-voice-assistant/pull/296)
* docs(install): clarify linger is required on headless systems by [@genericJE](https://github.com/genericJE) in [#299](https://github.com/OHF-Voice/linux-voice-assistant/pull/299)
* Fix README.md typo by [@AlecJDavidson](https://github.com/AlecJDavidson) in [#303](https://github.com/OHF-Voice/linux-voice-assistant/pull/303)
* Allow option to have docker use nightly build by [@lowlyocean](https://github.com/lowlyocean) in [#302](https://github.com/OHF-Voice/linux-voice-assistant/pull/302)
* feat(docker): add custom image and tag env configuration by [@florian-asche](https://github.com/florian-asche) in [#306](https://github.com/OHF-Voice/linux-voice-assistant/pull/306)
* Downgrade to Python 3.12 for quicker webrtc builds by [@aryanhasgithub](https://github.com/aryanhasgithub) in [#305](https://github.com/OHF-Voice/linux-voice-assistant/pull/305)

## New Contributors
* [@nielsnl68](https://github.com/nielsnl68) made their first contribution in [#235](https://github.com/OHF-Voice/linux-voice-assistant/pull/235)
* [@aryanhasgithub](https://github.com/aryanhasgithub) made their first contribution in [#254](https://github.com/OHF-Voice/linux-voice-assistant/pull/254)
* [@interkelstar](https://github.com/interkelstar) made their first contribution in [#256](https://github.com/OHF-Voice/linux-voice-assistant/pull/256)
* [@mweinelt](https://github.com/mweinelt) made their first contribution in [#270](https://github.com/OHF-Voice/linux-voice-assistant/pull/270)
* [@genericJE](https://github.com/genericJE) made their first contribution in [#299](https://github.com/OHF-Voice/linux-voice-assistant/pull/299)
* [@AlecJDavidson](https://github.com/AlecJDavidson) made their first contribution in [#303](https://github.com/OHF-Voice/linux-voice-assistant/pull/303)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.9...v1.1.10

[Changes][v1.1.10]


<a id="v1.1.9"></a>
# [v1.1.9](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.9) - 2026-03-11

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Other Changes
* Cookie file and other default parameters by [@florian-asche](https://github.com/florian-asche) in [#231](https://github.com/OHF-Voice/linux-voice-assistant/pull/231)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.8...v1.1.9

[Changes][v1.1.9]


<a id="v1.1.8"></a>
# [v1.1.8](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.8) - 2026-03-11

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Other Changes
* Add changelog generator based on release information by [@florian-asche](https://github.com/florian-asche) in [#226](https://github.com/OHF-Voice/linux-voice-assistant/pull/226)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.7...v1.1.8

[Changes][v1.1.8]


<a id="v1.1.7"></a>
# [v1.1.7](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.7) - 2026-03-11

<!-- Release notes generated using configuration in .github/release.yml at main -->

## What's Changed
### Exciting New Features 🎉
* Add linting scripts and pipeline by [@florian-asche](https://github.com/florian-asche) in [#201](https://github.com/OHF-Voice/linux-voice-assistant/pull/201)
### Other Changes
* add build flag option for low end devices by [@florian-asche](https://github.com/florian-asche) in [#189](https://github.com/OHF-Voice/linux-voice-assistant/pull/189)
* replaced branch build by PR build only by [@florian-asche](https://github.com/florian-asche) in [#203](https://github.com/OHF-Voice/linux-voice-assistant/pull/203)
* Change when lint pipeline will start by [@florian-asche](https://github.com/florian-asche) in [#204](https://github.com/OHF-Voice/linux-voice-assistant/pull/204)
* fix(script): use os.environ instead of subprocess.environ in setup script by [@florian-asche](https://github.com/florian-asche) in [#205](https://github.com/OHF-Voice/linux-voice-assistant/pull/205)
* docs: add documentation for low power device setup and improve setup script by [@florian-asche](https://github.com/florian-asche) in [#206](https://github.com/OHF-Voice/linux-voice-assistant/pull/206)
* fix: cookie error ([#127](https://github.com/OHF-Voice/linux-voice-assistant/issues/127)) by [@florian-asche](https://github.com/florian-asche) in [#210](https://github.com/OHF-Voice/linux-voice-assistant/pull/210)
* fix(config): remove unix: prefix from default pulseaudio socket path … by [@florian-asche](https://github.com/florian-asche) in [#221](https://github.com/OHF-Voice/linux-voice-assistant/pull/221)
* Update the changelog file automatically on each release by [@omaramin-2000](https://github.com/omaramin-2000) in [#224](https://github.com/OHF-Voice/linux-voice-assistant/pull/224)
* Enhance hardware compatibility details in README by [@Hedda](https://github.com/Hedda) in [#222](https://github.com/OHF-Voice/linux-voice-assistant/pull/222)
* add changelog based on release notes by [@florian-asche](https://github.com/florian-asche) in [#225](https://github.com/OHF-Voice/linux-voice-assistant/pull/225)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.6...v1.1.7

[Changes][v1.1.7]


<a id="v1.1.6"></a>
# [v1.1.6](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.6) - 2026-03-04

## What's Changed
* Bugfix: start listening after wakeup sound by [@florian-asche](https://github.com/florian-asche) in [#185](https://github.com/OHF-Voice/linux-voice-assistant/pull/185)
* added default sample rate to pulse documentation by [@florian-asche](https://github.com/florian-asche) in [#190](https://github.com/OHF-Voice/linux-voice-assistant/pull/190)
* Bugfix: Prevent wake word from interrupting active voice pipeline by [@ekiczek](https://github.com/ekiczek) in [#151](https://github.com/OHF-Voice/linux-voice-assistant/pull/151)
* Bugfix: ensure wake word state is set after the wake sound by [@florian-asche](https://github.com/florian-asche) in [#198](https://github.com/OHF-Voice/linux-voice-assistant/pull/198)
* Improvement: script/run error handling and return code consistency by [@florian-asche](https://github.com/florian-asche) in [#186](https://github.com/OHF-Voice/linux-voice-assistant/pull/186)
* Improvement: move portcheck into python application by [@florian-asche](https://github.com/florian-asche) in [#187](https://github.com/OHF-Voice/linux-voice-assistant/pull/187)
* Improvement: help output on application parameters by [@florian-asche](https://github.com/florian-asche) in [#188](https://github.com/OHF-Voice/linux-voice-assistant/pull/188)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.5...v1.1.6

[Changes][v1.1.6]


<a id="v1.1.5"></a>
# [v1.1.5](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.5) - 2026-02-27

## What's Changed
* Improve documentation by [@florian-asche](https://github.com/florian-asche) in [#166](https://github.com/OHF-Voice/linux-voice-assistant/pull/166)
* Add version and hash to docker container by [@florian-asche](https://github.com/florian-asche) in [#167](https://github.com/OHF-Voice/linux-voice-assistant/pull/167)
* Fix timer finished sound not looping by [@ekiczek](https://github.com/ekiczek) in [#159](https://github.com/OHF-Voice/linux-voice-assistant/pull/159)
* Volume persistence across restarts by [@omaramin-2000](https://github.com/omaramin-2000) in [#168](https://github.com/OHF-Voice/linux-voice-assistant/pull/168)
* docs: add info about reboot by [@florian-asche](https://github.com/florian-asche) in [#175](https://github.com/OHF-Voice/linux-voice-assistant/pull/175)
* Enhance play method for playlist support by [@omaramin-2000](https://github.com/omaramin-2000) in [#172](https://github.com/OHF-Voice/linux-voice-assistant/pull/172)
* Allow portainer stack to point directly to docker-compose.yml by [@lowlyocean](https://github.com/lowlyocean) in [#177](https://github.com/OHF-Voice/linux-voice-assistant/pull/177)
* Fix: Suppress spurious end-file event when starting playback by [@florian-asche](https://github.com/florian-asche) in [#179](https://github.com/OHF-Voice/linux-voice-assistant/pull/179)
* Fix: tts.speak and announce by [@florian-asche](https://github.com/florian-asche) in [#179](https://github.com/OHF-Voice/linux-voice-assistant/pull/179)
* Fix: duck unduck on timers by [@florian-asche](https://github.com/florian-asche) in [#179](https://github.com/OHF-Voice/linux-voice-assistant/pull/179)

## New Contributors
* [@ekiczek](https://github.com/ekiczek) made their first contribution in [#159](https://github.com/OHF-Voice/linux-voice-assistant/pull/159)
* [@lowlyocean](https://github.com/lowlyocean) made their first contribution in [#177](https://github.com/OHF-Voice/linux-voice-assistant/pull/177)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.4...v1.1.5

[Changes][v1.1.5]


<a id="v1.1.4"></a>
# [v1.1.4](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.4) - 2026-02-20

## What's Changed
* Documentation: Correct LVA_USER_ID variable name where wrong by [@giobber](https://github.com/giobber) in [#155](https://github.com/OHF-Voice/linux-voice-assistant/pull/155)
* Documentation by [@florian-asche](https://github.com/florian-asche) in [#162](https://github.com/OHF-Voice/linux-voice-assistant/pull/162)
* Added custom paths to docker for wakeword and sounds  by [@florian-asche](https://github.com/florian-asche) in [#165](https://github.com/OHF-Voice/linux-voice-assistant/pull/165)
* Changed default pipewire configuration by [@florian-asche](https://github.com/florian-asche) in [#165](https://github.com/OHF-Voice/linux-voice-assistant/pull/165)
* Added wake-word-dir variable by [@florian-asche](https://github.com/florian-asche) in [#165](https://github.com/OHF-Voice/linux-voice-assistant/pull/165)
* Updated documentation regarding wakeword and sounds and some other things. by [@florian-asche](https://github.com/florian-asche) in [#165](https://github.com/OHF-Voice/linux-voice-assistant/pull/165)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.3...v1.1.4

[Changes][v1.1.4]


<a id="v1.1.3"></a>
# [v1.1.3](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.3) - 2026-02-14

## Hotfix:
Fixed a bug where the application crashes when the new network-interface parameter is used.

## What's Changed
* Update documentation, correcting typo by [@giobber](https://github.com/giobber) in [#144](https://github.com/OHF-Voice/linux-voice-assistant/pull/144)
* Hotfix: Typo in network-interface output order by [@florian-asche](https://github.com/florian-asche) in [#146](https://github.com/OHF-Voice/linux-voice-assistant/pull/146)

## New Contributors
* [@giobber](https://github.com/giobber) made their first contribution in [#144](https://github.com/OHF-Voice/linux-voice-assistant/pull/144)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.2...v1.1.3

[Changes][v1.1.3]


<a id="v1.1.2"></a>
# [v1.1.2](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.2) - 2026-02-13

## Breaking Change
* A previous bug in the MAC address detection could have resulted in a device being created with an incorrect address. After installing the new version, it may be necessary to remove and re-add the device in Home Assistant.
* The docker-compose.yml and .env.example files were updated. Please review and adapt your configuration if required.

## What's Changed
* Add open home foundation badge to readme by [@omaramin-2000](https://github.com/omaramin-2000) in [#138](https://github.com/OHF-Voice/linux-voice-assistant/pull/138)
* Update README.md by [@Hedda](https://github.com/Hedda) in [#31](https://github.com/OHF-Voice/linux-voice-assistant/pull/31)
* Changes EXTRA_ARGS variable to bash array to better handle  variable expansion by [@Ziris85](https://github.com/Ziris85) in [#136](https://github.com/OHF-Voice/linux-voice-assistant/pull/136)
* change client-name validation (no spaces allowed) and fix example configuration by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* add first version of docker-compose for developers by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* add variable for network-interface with auto-detection enabled by default by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* add mac-address autodetection based on detected or specified network-interface by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* switch from listening on all ip-addresses to binding to the ip-address of the default interface by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* add missing variables and fix variable names by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* fix non-working variables (e.g. sound-files) by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* move auto-name creation from shell to python (name is now optional and auto-generated if not provided) by [@florian-asche](https://github.com/florian-asche) in [#139](https://github.com/OHF-Voice/linux-voice-assistant/pull/139)
* Change download link for docker-compose setup to latest version by [@florian-asche](https://github.com/florian-asche) in [#141](https://github.com/OHF-Voice/linux-voice-assistant/pull/141)

## New Contributors
* [@Hedda](https://github.com/Hedda) made their first contribution in [#31](https://github.com/OHF-Voice/linux-voice-assistant/pull/31)
* [@Ziris85](https://github.com/Ziris85) made their first contribution in [#136](https://github.com/OHF-Voice/linux-voice-assistant/pull/136)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.1...v1.1.2

[Changes][v1.1.2]


<a id="v1.1.1"></a>
# [v1.1.1](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.1) - 2026-02-10

## What's Changed
* media_player: handle STOP command correctly (fixes [#128](https://github.com/OHF-Voice/linux-voice-assistant/issues/128)) by [@pgrafe](https://github.com/pgrafe) in [#129](https://github.com/OHF-Voice/linux-voice-assistant/pull/129)
* changed github workflow naming by [@florian-asche](https://github.com/florian-asche) in [#132](https://github.com/OHF-Voice/linux-voice-assistant/pull/132)


**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.0...v1.1.1

[Changes][v1.1.1]


<a id="v1.1.0"></a>
# [v1.1.0](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.1.0) - 2026-02-10

## What's Changed
* Fix PEP 508 dependency operator: `=>` -> `>=` by [@ms1design](https://github.com/ms1design) in [#14](https://github.com/OHF-Voice/linux-voice-assistant/pull/14)
* Support custom/external wake words by [@synesthesiam](https://github.com/synesthesiam) in [#55](https://github.com/OHF-Voice/linux-voice-assistant/pull/55)
* Add an option to play thinking sound by [@omaramin-2000](https://github.com/omaramin-2000) in [#30](https://github.com/OHF-Voice/linux-voice-assistant/pull/30)
* Add mute/unmute sounds by [@omaramin-2000](https://github.com/omaramin-2000) in [#82](https://github.com/OHF-Voice/linux-voice-assistant/pull/82)
* Fix issues [#98](https://github.com/OHF-Voice/linux-voice-assistant/issues/98) and [#87](https://github.com/OHF-Voice/linux-voice-assistant/issues/87) by [@omaramin-2000](https://github.com/omaramin-2000) in [#100](https://github.com/OHF-Voice/linux-voice-assistant/pull/100)
* Merge beta changes by [@omaramin-2000](https://github.com/omaramin-2000) in [#112](https://github.com/OHF-Voice/linux-voice-assistant/pull/112)
* Add sound customization by [@omaramin-2000](https://github.com/omaramin-2000) in [#116](https://github.com/OHF-Voice/linux-voice-assistant/pull/116)
* Fix some format and linting issues by [@jaminh](https://github.com/jaminh) in [#120](https://github.com/OHF-Voice/linux-voice-assistant/pull/120)
* removed disconnected log message in process_packet function by [@florian-asche](https://github.com/florian-asche) in [#124](https://github.com/OHF-Voice/linux-voice-assistant/pull/124)
* Handle announcement separately from the media player by [@omaramin-2000](https://github.com/omaramin-2000) in [#125](https://github.com/OHF-Voice/linux-voice-assistant/pull/125)
* Don't require name for list commands by [@jaminh](https://github.com/jaminh) in [#67](https://github.com/OHF-Voice/linux-voice-assistant/pull/67)
* Fix mpv pause state when loading new media by [@pgrafe](https://github.com/pgrafe) in [#123](https://github.com/OHF-Voice/linux-voice-assistant/pull/123)
* Add docker build pipeline and compose files by [@florian-asche](https://github.com/florian-asche) in [#118](https://github.com/OHF-Voice/linux-voice-assistant/pull/118)

## New Contributors
* [@ms1design](https://github.com/ms1design) made their first contribution in [#14](https://github.com/OHF-Voice/linux-voice-assistant/pull/14)
* [@synesthesiam](https://github.com/synesthesiam) made their first contribution in [#55](https://github.com/OHF-Voice/linux-voice-assistant/pull/55)
* [@omaramin-2000](https://github.com/omaramin-2000) made their first contribution in [#30](https://github.com/OHF-Voice/linux-voice-assistant/pull/30)
* [@jaminh](https://github.com/jaminh) made their first contribution in [#120](https://github.com/OHF-Voice/linux-voice-assistant/pull/120)
* [@florian-asche](https://github.com/florian-asche) made their first contribution in [#124](https://github.com/OHF-Voice/linux-voice-assistant/pull/124)

**Full Changelog**: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.0.0...v1.1.0

[Changes][v1.1.0]


<a id="v1.0.0"></a>
# [v1.0.0](https://github.com/OHF-Voice/linux-voice-assistant/releases/tag/v1.0.0) - 2025-09-16

Initial release

[Changes][v1.0.0]


[v2.2.1]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.2.0...v2.2.1
[v2.2.0]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.1.1...v2.2.0
[v2.1.1]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.1.0...v2.1.1
[v2.1.0]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v2.0.0...v2.1.0
[v2.0.0]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.18...v2.0.0
[v1.1.18]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.17...v1.1.18
[v1.1.17]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.16...v1.1.17
[v1.1.16]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.15...v1.1.16
[v1.1.15]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.14...v1.1.15
[v1.1.14]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.13...v1.1.14
[v1.1.13]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.12...v1.1.13
[v1.1.12]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.11...v1.1.12
[v1.1.11]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.10...v1.1.11
[v1.1.10]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.9...v1.1.10
[v1.1.9]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.8...v1.1.9
[v1.1.8]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.7...v1.1.8
[v1.1.7]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.6...v1.1.7
[v1.1.6]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.5...v1.1.6
[v1.1.5]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.4...v1.1.5
[v1.1.4]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.3...v1.1.4
[v1.1.3]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.2...v1.1.3
[v1.1.2]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.1...v1.1.2
[v1.1.1]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.1.0...v1.1.1
[v1.1.0]: https://github.com/OHF-Voice/linux-voice-assistant/compare/v1.0.0...v1.1.0
[v1.0.0]: https://github.com/OHF-Voice/linux-voice-assistant/tree/v1.0.0

<!-- Generated by https://github.com/rhysd/changelog-from-release v3.9.1 -->
