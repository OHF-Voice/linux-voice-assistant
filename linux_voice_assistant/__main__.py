#!/usr/bin/env python3
import argparse
import asyncio
import errno
import json
import logging
import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import List, NoReturn, Optional, Tuple

import numpy as np
import soundcard as sc
from aioesphomeapi.api_pb2 import NumberStateResponse  # type: ignore  # pylint: disable=no-name-in-module
from pymicro_wakeword import MicroWakeWordFeatures
from pyopen_wakeword import OpenWakeWord, OpenWakeWordFeatures

from .ducking import startup_duck_volume_reduction
from .encryption import encryption_key_path, read_or_create_encryption_key
from .incubator.options import check_ports, incubator_settings
from .incubator.runtime import run_incubator
from .microphone import (
    MicrophoneActivity,
    ReconnectingRecorder,
    find_input_device,
    input_device_lines,
    select_default_microphone,
    split_input_devices,
    watch_microphone,
)
from .migrations import migrate_preferences
from .models import Preferences, ServerState, initial_stop_word_threshold
from .mpv_player import MpvMediaPlayer
from .network import EsphomeEndpoint, follow_interface_address
from .peripheral_api import LVAEvent, PeripheralAPIServer
from .pipeline.choice import stored_pipeline_choice
from .player.output_choice import music_player_device, startup_music_output_device, startup_output_device
from .player.output_devices import OutputDevice, OutputDeviceList, list_output_devices, output_device_exists
from .player.system_volume import apply_startup_volume, create_system_volume, start_system_volume
from .satellite import VoiceSatelliteProtocol
from .sendspin.bridge import create_sendspin_player, start_sendspin_bridge
from .startup_paths import check_paths, log_path_errors, required_paths
from .stop_word import process_stop_word
from .timers import TimerList
from .util import (
    get_default_interface,
    get_default_ipv4,
    get_esphome_version,
    get_version,
    resolve_mac_address,
    warn_about_removed_options,
)
from .voice_frontend import voice_frontend
from .wake_word.detection import ActiveWakeWord, apply_sensitivities, gate_wake_words, process_wake_words, select_active_wake_words, stored_slot_sensitivities, wake_words_need_refresh
from .wake_word.names import replace_hidden_wake_words
from .wake_word.wake_word import load_available_wake_words, load_stop_model, load_wake_models, wake_word_ids_for_selections, wake_word_selections_for_ids
from .webrtc import WebRTCProcessor
from .zeroconf import start_discovery

_LOGGER = logging.getLogger(__name__)

_LOG_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)s:%(name)s:%(message)s"
_LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_MODULE_DIR = Path(__file__).parent
_REPO_DIR = _MODULE_DIR.parent
_WAKEWORDS_DIR = _REPO_DIR / "wakewords"
_SOUNDS_DIR = _REPO_DIR / "sounds"


# -----------------------------------------------------------------------------


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--name",
        help="Real name for the device",
    )
    parser.add_argument(
        "--audio-input-device",
        help="Name (or a part of it) of the audio input device, see --list-input-devices. Microphones are searched first, then monitor sources. "
        "Without it, the default input of the audio server is used, or the first microphone if the default input is a monitor source",
    )
    parser.add_argument(
        "--list-input-devices",
        action="store_true",
        help="List audio input devices (microphones and monitor sources separately) and exit",
    )
    parser.add_argument(
        "--audio-input-block-size",
        type=int,
        default=1024,
    )
    parser.add_argument(
        "--audio-output-device",
        default="pulse",
        help="Name for the audio output device, use a pulse/... name (see --list-output-devices)",
    )
    parser.add_argument(
        "--music-output-device",
        help="mpv name for the music/media output device (defaults to --audio-output-device)",
    )
    parser.add_argument(
        "--enable-volume-hardware-sync",
        type=int,
        default=0,
        choices=(0, 1),
        help="1 sets LVA's volume on the sink of the audio (and music) output device in PulseAudio/PipeWire instead of in its own players, "
        "and takes over changes of that sink volume (for example from the volume buttons of a USB speaker); the players then stay at 100 %%. "
        "0 sets the volume in LVA's own players (default: %(default)s)",
    )
    parser.add_argument(
        "--mpv-player-duck-mode",
        default="duck",
        choices=("duck", "pause"),
        help="What the music player does while the assistant talks, an announcement plays or a timer rings: "
        "duck lowers the volume by --duck-volume-reduction, pause pauses the music and resumes it afterwards (default: %(default)s)",
    )
    parser.add_argument(
        "--duck-volume-reduction",
        type=int,
        default=None,
        choices=list(range(101)),
        metavar="0-100",
        help="Percent by which ducking lowers the music, the timer alarm and a Sendspin player (pulse and duck mode): 0 leaves the volume unchanged, "
        "50 halves it, 100 silences it. Sets the number 'Duck volume reduction' on every start and stores it. "
        "Not set: the stored value is kept (50 until changed in Home Assistant)",
    )
    parser.add_argument(
        "--enable-sendspin-bridge",
        type=int,
        default=1,
        choices=(0, 1),
        help="1 controls a Sendspin player (sendspin-cli, e.g. the Music Assistant Local Audio add-on) through its control socket: "
        "ducking, media player state, play/pause/stop, volume and mute. 0 turns it off (default: %(default)s)",
    )
    parser.add_argument(
        "--sendspin-control-dir",
        default="/run/sendspin-cli/socket",
        help="Directory that holds control.sock, the control socket of the Sendspin player. Nothing is controlled through the socket while it does not exist " "(default: %(default)s)",
    )
    parser.add_argument(
        "--sendspin-player-duck-mode",
        default="pulse",
        choices=("pulse", "stop", "duck"),
        help="What happens to the Sendspin player while the assistant talks, an announcement plays or a timer rings: pulse lowers its sound stream "
        "in PulseAudio/PipeWire by --duck-volume-reduction (the Local Audio add-on passes this on to its Sendspin group), stop stops it and starts it again afterwards, duck lowers "
        "the volume of the whole Sendspin group by --duck-volume-reduction (default: %(default)s)",
    )
    parser.add_argument(
        "--list-output-devices",
        action="store_true",
        help="List audio output devices and exit",
    )
    parser.add_argument(
        "--mic-volume",
        type=int,
        default=None,
        choices=list(range(101)),
        help="Microphone volume level (0 to 100), overrides the stored value on every start. If not given, the stored value is used, or 100 if none is stored",
    )
    parser.add_argument("--mic-auto-gain", type=int, default=0, choices=list(range(32)))
    parser.add_argument("--mic-noise-suppression", type=int, default=0, choices=(0, 1, 2, 3, 4))
    parser.add_argument(
        "--audio-input-channels",
        type=int,
        default=1,
        choices=(1, 2),
        help="Number of mic channels to capture (1=mono, 2=mic + AEC reference channel); what is streamed to Home Assistant does not depend on it",
    )
    parser.add_argument(
        "--wake-word-root-dir",
        default=_WAKEWORDS_DIR,
        help="Root directory of the wake word layout: <origin>/<engine> with origin internal, downloaded or custom and engine microwakeword or openwakeword",
    )
    parser.add_argument(
        "--wake-word-dir",
        default=None,
        help="Removed and ignored, use --wake-word-root-dir",
    )
    parser.add_argument(
        "--download-dir",
        default=None,
        help="Removed and ignored, downloaded wake words are stored in <--wake-word-root-dir>/downloaded",
    )
    parser.add_argument(
        "--wake-model",
        default="okay_nabu",
        help="File name of the first active wake model",
    )
    parser.add_argument(
        "--wake-model-2",
        default="",
        help="File name of the second active wake model, used only when no wake words are stored yet (empty = no second wake word)",
    )
    parser.add_argument(
        "--stop-model",
        default="stop",
        help="File name of the stop model",
    )
    parser.add_argument(
        "--refractory-seconds",
        default=0.0,
        type=float,
        help="Seconds after an accepted wake word during which further detections are blocked (0 = off)",
    )
    parser.add_argument(
        "--continue-conversation-delay",
        type=float,
        default=0.5,
        help="Seconds to wait after TTS finishes before opening the mic for continued conversation (default: 0.5)",
    )
    parser.add_argument(
        "--wakeup-sound",
        default=str(_SOUNDS_DIR / "wake_word_triggered.flac"),
        help="Directory and file name for wake sound (when you say the wake word)",
    )
    parser.add_argument(
        "--start-listening-sound",
        default=str(_SOUNDS_DIR / "start_listening_button.flac"),
        help="Directory and file name and sound for start listening button (when you press button to talk)",
    )
    parser.add_argument(
        "--timer-finished-sound",
        default=str(_SOUNDS_DIR / "timer_finished.flac"),
        help="Directory and file name for timer finished sound",
    )
    parser.add_argument(
        "--processing-sound",
        default=str(_SOUNDS_DIR / "processing.wav"),
        help="Short sound to play while assistant is processing (thinking)",
    )
    parser.add_argument(
        "--mute-sound",
        default=str(_SOUNDS_DIR / "mute_switch_on.flac"),
        help="Sound to play when muting the assistant",
    )
    parser.add_argument(
        "--unmute-sound",
        default=str(_SOUNDS_DIR / "mute_switch_off.flac"),
        help="Sound to play when unmuting the assistant",
    )
    parser.add_argument(
        "--pipeline-ended-sound",
        default=str(_SOUNDS_DIR / "pipeline_ended_low.flac"),
        help="Sound to play when the voice pipeline ends without a response (e.g. no speech detected)",
    )
    parser.add_argument(
        "--continue-conversation-sound",
        default=str(_SOUNDS_DIR / "wake_word_triggered.flac"),
        help="Sound to play when the microphone re-opens for a follow-up question, if enabled with --enable-continue-conversation-sound 1",
    )
    parser.add_argument(
        "--button-double-press-sound",
        default=str(_SOUNDS_DIR / "button_double_press.flac"),
        help="Sound to play for button double press",
    )
    parser.add_argument(
        "--button-triple-press-sound",
        default=str(_SOUNDS_DIR / "button_triple_press.flac"),
        help="Sound to play for button triple press",
    )
    parser.add_argument(
        "--button-long-press-sound",
        default=str(_SOUNDS_DIR / "button_long_press.flac"),
        help="Sound to play for button long press",
    )
    parser.add_argument(
        "--preferences-file",
        default=_REPO_DIR / "preferences.json",
        help="Directory and file name for the preferences JSON file",
    )
    parser.add_argument(
        "--host",
        help="Optional host IP address to bind to (default: auto-detected by network interface)",
    )
    parser.add_argument(
        "--network-interface",
        help="Network interface the application listens on (default: auto-detected by gateway)",
    )
    parser.add_argument(
        "--mac-address",
        help="MAC address the device is known by in Home Assistant, e.g. 02:00:00:00:00:01 "
        "(default: the network interface's). Set it to keep one identity across interfaces, "
        "or to run several instances on one machine",
    )
    # Note that default port is also set in docker-entrypoint.sh
    parser.add_argument(
        "--port",
        type=int,
        default=6053,
        help="Port the application is listening on (default: 6053)",
    )
    parser.add_argument(
        "--enable-encryption",
        action="store_true",
        help="Encrypt the ESPHome API with the key from --encryption-key-file; Home Assistant then needs the same key, clients without it are refused",
    )
    parser.add_argument(
        "--encryption-key-file",
        help="File holding the encryption key (32 bytes, base64; for example from: openssl rand -base64 32). Default: encryption.key next to the preferences file. Created with a new random key if it does not exist",
    )
    parser.add_argument(
        "--enable-thinking-sound",
        action="store_true",
        help="Enable thinking sound on startup",
    )
    parser.add_argument(
        "--enable-continue-conversation-sound",
        type=int,
        default=0,
        choices=(0, 1),
        help="1 plays --continue-conversation-sound when the microphone re-opens for a follow-up question, 0 does not (default: %(default)s)",
    )
    parser.add_argument(
        "--voice-pipeline",
        default=None,
        choices=("standard", "second_verification"),
        help=(
            "Sets the select 'Voice pipeline' at startup and stores it. second_verification only runs while Home Assistant asks "
            "for wake word audio, otherwise the standard pipeline runs. "
            "Not set: the stored value is kept (standard until changed)"
        ),
    )
    parser.add_argument(
        "--wake-word-verification-timeout",
        type=_positive_seconds,
        default=2.0,
        metavar="SECONDS",
        help=(
            "Seconds to wait for Home Assistant to accept or reject a wake word in the second_verification pipeline, counted from the "
            "start request. Then the run is aborted. Must be above 0 (default: %(default)s)"
        ),
    )
    # ------------------------------------------------------------------
    # Voice Incubator (experimental, an alternative to Home Assistant's voice pipeline)
    # ------------------------------------------------------------------
    parser.add_argument(
        "--enable-incubator",
        type=int,
        default=0,
        choices=(0, 1),
        help="1 runs LVA as a satellite of the Voice Incubator app, which needs to be installed. Home Assistant still connects over the ESPHome API, but only gets the "
        "media player, the microphone settings with the mute switch and the audio settings: the voice assistant is the app. 0 is the normal mode (default: %(default)s). Experimental",
    )
    parser.add_argument(
        "--incubator-port",
        type=int,
        default=6055,
        help="TCP port the Voice Incubator app connects to, with --enable-incubator 1 (default: %(default)s)",
    )
    parser.add_argument(
        "--incubator-peripheral-port",
        type=int,
        default=6060,
        help="Port of the peripheral WebSocket API with --enable-incubator 1, it replaces --peripheral-port in this mode (default: %(default)s)",
    )
    parser.add_argument(
        "--incubator-preroll-ms",
        type=int,
        default=1500,
        help="Milliseconds of microphone audio from before the wake word that are sent to the Voice Incubator app, 0 to 5000. The app needs about 1500 "
        "to check the wake word (default: %(default)s)",
    )
    parser.add_argument(
        "--incubator-output-rates",
        default="16000,48000",
        help="Sample rates in Hz, separated by commas, that the satellite offers the Voice Incubator app for the audio it plays. 16000 is always offered, "
        "the app uses the highest one it knows (default: %(default)s)",
    )
    parser.add_argument(
        "--incubator-call-timeout",
        type=float,
        default=30.0,
        help="Seconds after which a call is ended when the Voice Incubator app does not hang up, 0 = no limit (default: %(default)s)",
    )
    # ------------------------------------------------------------------
    # Peripheral API (LEDs, buttons, HAT boards)
    # ------------------------------------------------------------------
    parser.add_argument(
        "--peripheral-host",
        default="127.0.0.1",
        help="Bind address for the peripheral WebSocket API. The default accepts connections from this machine only, 0.0.0.0 accepts them from every device on the network (the API has no authentication) (default: %(default)s)",
    )
    parser.add_argument(
        "--peripheral-port",
        type=int,
        default=6055,
        help="Port for the peripheral WebSocket API. With --enable-incubator 1 --incubator-peripheral-port is used instead (default: 6055)",
    )
    parser.add_argument(
        "--peripheral-volume-step",
        type=float,
        default=PeripheralAPIServer.DEFAULT_VOLUME_STEP,
        metavar="STEP",
        help="Volume change per button press, 0.0–1.0 (default: %(default)s)",
    )
    parser.add_argument(
        "--enable-remote-unmute",
        type=int,
        choices=(0, 1),
        default=1,
        help="1: Home Assistant can mute and unmute, like a peripheral (default: %(default)s). 0: only a peripheral can unmute; Home Assistant only shows the mute state.",
    )
    parser.add_argument(
        "--disable-peripheral-api",
        action="store_true",
        help="Disable the peripheral WebSocket API entirely",
    )
    parser.add_argument(
        "--enable-zeroconf",
        type=int,
        choices=(0, 1),
        default=1,
        help="Announce LVA via mDNS (default: %(default)s). Set 0 to not announce it: Home Assistant then no longer discovers it automatically, add it manually with the host IP address and --port.",
    )
    parser.add_argument(
        "--peripheral-startup-wait",
        default=None,
        metavar="SECONDS",
        help="Removed and ignored, LVA no longer waits for peripherals at startup",
    )
    # ------------------------------------------------------------------
    parser.add_argument(
        "--timer-max-ring-seconds",
        type=float,
        default=900.0,  # 15 minutes
        help="Seconds before a ringing timer auto-stops, 0 = ring until stopped (default: 900)",
    )
    parser.add_argument(
        "--listen-during-wake-sound",
        action="store_true",
        help="Start listening immediately after wake word detection, without waiting for the wake sound to finish",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Add this to enable debug logging",
    )
    parser.add_argument(
        "--colored-debug",
        action="store_true",
        help="Add this to enable colored debug logging",
    )
    parser.add_argument(
        "--output-only",
        action="store_true",
        help="Enable output only mode. The microphone is optional: without one, LVA runs without recording (no wake word, no stop word)",
    )
    args = parser.parse_args()

    if args.colored_debug:
        args.debug = True
        _setup_logging(args)
    elif args.debug:
        logging.basicConfig(level=logging.DEBUG, format=_LOG_FORMAT, datefmt=_LOG_DATE_FORMAT)
    else:
        logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT, datefmt=_LOG_DATE_FORMAT)

    _LOGGER.debug(args)

    # Voice Incubator mode: check its options first, nothing has started yet
    peripheral_port = args.peripheral_port
    if args.enable_incubator == 1:
        peripheral_port = args.incubator_peripheral_port
        try:
            base_incubator_settings = incubator_settings(
                args.incubator_port, args.incubator_preroll_ms, args.incubator_output_rates, args.incubator_call_timeout, output_device=args.audio_output_device
            )
            check_ports(args.incubator_port, peripheral_port, args.port, not args.disable_peripheral_api)
        except ValueError as err:
            _LOGGER.error("%s, app stopped.", err)
            sys.exit(1)
        _LOGGER.info(
            "Voice Incubator mode: the voice assistant is the Voice Incubator app, Home Assistant only gets the media player, the microphone and the audio settings. Peripheral API on port %s",
            peripheral_port,
        )

    if args.list_input_devices:
        print("Audio Input devices:")
        print("=" * 13)
        for line in input_device_lines(split_input_devices(sc.all_microphones(include_loopback=True))):
            print(line)
        return

    if args.list_output_devices:
        output_devices = _read_output_devices().devices
        if output_devices is None:
            sys.exit(1)
        print("Audio output devices:")
        print("=" * 14)

        for speaker in output_devices:
            print(speaker["name"] + ":", speaker["description"])
        return

    # Resolve network interface for mac-address detection
    if not args.network_interface:
        _LOGGER.info("No network interface specified, try to detect default interface")
        network_interface = get_default_interface()
        _LOGGER.info("Default interface detected: %s", network_interface)
    else:
        _LOGGER.info("Network interface specified")
        network_interface = args.network_interface
        _LOGGER.info("Using network interface: %s", network_interface)

    # Resolve ip_address where the application will be listening
    if not args.host:
        _LOGGER.info("No host (ip-address) specified, try to detect IP-Address")
        host_ip_address = get_default_ipv4(network_interface)
        _LOGGER.info("IP-Address detected: %s", host_ip_address)
    else:
        _LOGGER.info("Custom Host specified")
        _LOGGER.info("Using host: %s", args.host)
        host_ip_address = args.host

    # Resolve mac
    try:
        mac_address = resolve_mac_address(args.mac_address, network_interface)
    except ValueError as err:
        _LOGGER.error("%s, app stopped.", err)
        sys.exit(1)
    if args.mac_address:
        _LOGGER.info("Using custom MAC address: %s", mac_address)
    mac_address_clean = mac_address.replace(":", "").lower()

    # Resolve name
    if not args.name:
        _LOGGER.info("No friendly name specified, try to autogenerate name")
        friendly_name = f"LVA - {mac_address_clean}"
        _LOGGER.info("Friendly name autogenerated: %s", friendly_name)
    else:
        _LOGGER.info("Friendly name specified")
        _LOGGER.info("Using custom friendly name: %s", args.name)
        friendly_name = args.name

    device_name = f"lva-{mac_address_clean}"

    # Resolve and check the preferences and encryption key paths
    preferences_path = Path(args.preferences_file)
    key_path = encryption_key_path(args.encryption_key_file, preferences_path)

    path_errors = check_paths(
        required_paths(
            preferences_path=preferences_path,
            encryption_enabled=args.enable_encryption,
            encryption_key_path=key_path,
        )
    )
    if path_errors:
        log_path_errors(path_errors)
        _LOGGER.error("Cannot use the preferences or encryption key file, app stopped.")
        sys.exit(1)

    # Resolve encryption key
    noise_psk: Optional[bytes] = None
    if args.enable_encryption:
        noise_psk = read_or_create_encryption_key(key_path)
        if noise_psk is None:
            _LOGGER.error("Cannot use the encryption key file %s, app stopped.", key_path)
            sys.exit(1)
        _LOGGER.info("API encryption: enabled (key file %s)", key_path)
    else:
        _LOGGER.info("API encryption: disabled (plaintext)")

    _LOGGER.info("Device name: %s", device_name)

    # Resolve version
    version = get_version()
    _LOGGER.info("Version: %s", version)
    warn_about_removed_options(args.wake_word_dir, args.download_dir, peripheral_startup_wait=args.peripheral_startup_wait)

    # Resolve esphome version
    esphome_version = get_esphome_version()
    _LOGGER.info("ESPHome api version: %s", esphome_version)

    # Resolve microphone
    if args.audio_input_device is not None:
        try:
            args.audio_input_device = int(args.audio_input_device)
        except ValueError:
            pass

        mic = find_input_device(args.audio_input_device, sc.get_microphone, required=not args.output_only)
    else:
        mic = select_default_microphone(_default_input(), split_input_devices(sc.all_microphones(include_loopback=True)), required=not args.output_only)
    if mic is None and not args.output_only:
        _exit_with_input_devices()

    # Validate output devices, mpv silently accepts unknown names
    output_devices = _read_output_devices().devices
    _check_output_devices([device for device in (args.audio_output_device, args.music_output_device) if device], output_devices)

    # Load available wake words
    wake_word_root = Path(args.wake_word_root_dir)
    loaded_wake_words = load_available_wake_words(wake_word_root, args.stop_model)
    if loaded_wake_words is None:
        _LOGGER.error("Cannot use the wake word directories below %s, app stopped.", wake_word_root)
        sys.exit(1)

    available_wake_words = loaded_wake_words.available

    # Load preferences
    if preferences_path.exists():
        _LOGGER.debug("Loading preferences: %s", preferences_path)
        with open(preferences_path, "r", encoding="utf-8") as preferences_file:
            preferences_dict = json.load(preferences_file)
            preferences = Preferences.from_dict(preferences_dict)
    else:
        _LOGGER.info("No preferences file found, creating it with the defaults: %s", preferences_path)
        preferences = Preferences()
        preferences.save(preferences_path)

    migrated_preferences = migrate_preferences(preferences, available_wake_words)
    if migrated_preferences != preferences:
        preferences = migrated_preferences
        preferences.save(preferences_path)

    # Load volume from preferences on startup, and ensure it's between 0.0 and 1.0
    initial_volume = preferences.volume if preferences.volume is not None else 1.0
    initial_volume = max(0.0, min(1.0, float(initial_volume)))
    preferences.volume = initial_volume

    # Load button-lock state from preferences on startup. This must happen
    # before ServerState is constructed (and therefore before the peripheral
    # WebSocket server can accept any connection), because the very first
    # snapshot sent to a (re)connecting peripheral must already reflect the
    # persisted value — peripherals only learn the lock state from that
    # snapshot or a later button_lock_changed event, and nothing re-sends
    # a corrected snapshot after the fact.
    initial_button_controls_locked = bool(preferences.button_controls_locked)

    # The stored mute state must be in place before the first peripheral snapshot and the Mute switch are built, for the same reason.
    initial_muted = bool(preferences.muted)

    if args.enable_thinking_sound:
        preferences.thinking_sound = 1

    preferences.voice_pipeline = stored_pipeline_choice(preferences.voice_pipeline, args.voice_pipeline).value
    duck_volume_reduction_stored = preferences.duck_volume_reduction is not None
    preferences.duck_volume_reduction = startup_duck_volume_reduction(preferences.duck_volume_reduction, args.duck_volume_reduction)

    if args.mic_auto_gain or args.mic_noise_suppression:
        try:
            import webrtc_noise_gain  # type: ignore[import-untyped] # noqa: F401
        except ImportError:
            _LOGGER.exception("Extras for webrtc are not installed")
            sys.exit(1)

    if args.mic_volume is not None:
        preferences.mic_volume = args.mic_volume
    if args.mic_auto_gain > 0:
        preferences.mic_auto_gain = args.mic_auto_gain

    if args.mic_noise_suppression > 0:
        preferences.mic_noise_suppression = args.mic_noise_suppression

    stored_wake_word_ids = wake_word_ids_for_selections(preferences.active_wake_words, available_wake_words)
    active_wake_word_ids = replace_hidden_wake_words(stored_wake_word_ids, available_wake_words)
    if active_wake_word_ids != stored_wake_word_ids:
        preferences.active_wake_words = wake_word_selections_for_ids(active_wake_word_ids, available_wake_words)
        preferences.save(preferences_path)

    # Load wake/stop models
    wake_models, wake_word_slots, default_wake_words_loaded = load_wake_models(
        available_wake_words,
        [word for word in active_wake_word_ids if word is not None],
        first_default_wake_word_id=args.wake_model,
        second_default_wake_word_id=args.wake_model_2,
    )

    if default_wake_words_loaded:
        preferences.default_wake_words_pending = True

    # TODO: allow openWakeWord for "stop"
    stop_model = load_stop_model(list(reversed(loaded_wake_words.dirs)), args.stop_model)
    assert stop_model is not None

    # Sensitivities come from the preferences; missing ones are taken from the model files and stored
    initial_threshold = initial_stop_word_threshold(preferences.stop_word_sensitivity, stop_model.probability_cutoff)
    wake_word_layout: List[Optional[str]] = list(wake_word_slots) if default_wake_words_loaded else active_wake_word_ids
    first_sensitivity, second_sensitivity = stored_slot_sensitivities(
        active_wake_word_ids,
        wake_word_layout,
        available_wake_words,
        first_sensitivity=preferences.wake_word_1_sensitivity,
        second_sensitivity=preferences.wake_word_2_sensitivity,
    )
    sensitivities = (initial_threshold, first_sensitivity, second_sensitivity)
    if sensitivities != (preferences.stop_word_sensitivity, preferences.wake_word_1_sensitivity, preferences.wake_word_2_sensitivity):
        preferences.stop_word_sensitivity, preferences.wake_word_1_sensitivity, preferences.wake_word_2_sensitivity = sensitivities
        preferences.save(preferences_path)

    audio_output_device = startup_output_device(args.audio_output_device, preferences.audio_output_device, output_devices)
    music_output_device = startup_music_output_device(args.music_output_device, preferences.music_output_device, output_devices)
    sendspin_player, sendspin_stream_ducker = create_sendspin_player(args.enable_sendspin_bridge == 1, args.sendspin_control_dir, args.sendspin_player_duck_mode, preferences)

    state = ServerState(
        name=device_name,
        friendly_name=friendly_name,
        network_interface=network_interface,
        mac_address=mac_address,
        ip_address=host_ip_address,
        version=version,
        esphome_version=esphome_version,
        entities=[],
        available_wake_words=available_wake_words,
        wake_words=wake_models,
        active_wake_words=set(wake_word_slots),
        stop_word=stop_model,
        music_player=MpvMediaPlayer(device=music_player_device(music_output_device, audio_output_device), name="music"),
        tts_player=MpvMediaPlayer(device=audio_output_device, name="tts"),
        alarm_player=MpvMediaPlayer(device=audio_output_device, name="alarm"),
        sendspin_player=sendspin_player,
        sendspin_stream_ducker=sendspin_stream_ducker,
        system_volume=create_system_volume(
            args.enable_volume_hardware_sync == 1, (audio_output_device, music_player_device(music_output_device, audio_output_device)), sendspin_bridge=sendspin_player is not None
        ),
        wakeup_sound=args.wakeup_sound,
        start_listening_sound=args.start_listening_sound,
        timer_finished_sound=args.timer_finished_sound,
        processing_sound=args.processing_sound,
        mute_sound=args.mute_sound,
        noise_psk=noise_psk,
        unmute_sound=args.unmute_sound,
        pipeline_ended_sound=args.pipeline_ended_sound,
        button_double_press_sound=args.button_double_press_sound,
        button_triple_press_sound=args.button_triple_press_sound,
        button_long_press_sound=args.button_long_press_sound,
        continue_conversation_sound=args.continue_conversation_sound,
        continue_conversation_sound_enabled=args.enable_continue_conversation_sound == 1,
        preferences=preferences,
        audio_output_device=audio_output_device,
        configured_audio_output_device=args.audio_output_device,
        output_devices=output_devices,
        output_device_lister=_read_output_devices,
        music_output_device=music_output_device,
        configured_music_output_device=args.music_output_device,
        preferences_path=preferences_path,
        timers=TimerList.from_dicts(preferences.timers),
        refractory_seconds=args.refractory_seconds,
        continue_conversation_delay=args.continue_conversation_delay,
        output_only=args.output_only,
        wake_word_root=wake_word_root,
        volume=initial_volume,
        stop_word_threshold=initial_threshold,
        button_controls_locked=initial_button_controls_locked,
        muted=initial_muted,
        voice_pipeline=preferences.voice_pipeline,
        wake_word_verification_timeout=args.wake_word_verification_timeout,
        duck_volume_reduction=preferences.duck_volume_reduction,
        music_duck_mode=args.mpv_player_duck_mode,
        sendspin_duck_mode=args.sendspin_player_duck_mode,
        remote_unmute_enabled=args.enable_remote_unmute == 1,
        mic_volume=preferences.mic_volume,
        mic_auto_gain=preferences.mic_auto_gain,
        mic_noise_suppression=preferences.mic_noise_suppression,
        audio_input_channels=args.audio_input_channels,
        timer_max_ring_seconds=args.timer_max_ring_seconds,
        listen_during_wake_sound=args.listen_during_wake_sound,
    )

    if default_wake_words_loaded:
        # Fallback to the default model was used, save as active wake words
        _LOGGER.debug("Default wake words loaded, saving them in the preferences")
        state.preferences.active_wake_words = wake_word_selections_for_ids(list(wake_word_slots), available_wake_words)
        state.active_wake_words = set(wake_word_slots)
        state.wake_words = wake_models
        state.preferences.save(state.preferences_path)
        state.wake_words_changed = True

    if (
        args.enable_thinking_sound
        or args.voice_pipeline is not None
        or args.duck_volume_reduction is not None
        or not duck_volume_reduction_stored
        or args.mic_volume is not None
        or args.mic_auto_gain
        or args.mic_noise_suppression
    ):
        state.preferences.save(state.preferences_path)

    apply_startup_volume(initial_volume, (state.music_player, state.tts_player, state.alarm_player), state.system_volume)

    # ------------------------------------------------------------------
    # Peripheral API (optional – LEDs, buttons, HAT boards)
    # ------------------------------------------------------------------
    peripheral_api: Optional[PeripheralAPIServer] = None
    if not args.disable_peripheral_api:
        peripheral_api = PeripheralAPIServer(
            host=args.peripheral_host,
            port=peripheral_port,
            volume_step=args.peripheral_volume_step,
        )
        peripheral_api.set_state(state)
        state.peripheral_api = peripheral_api

    loop = asyncio.get_running_loop()

    if args.enable_incubator == 1:
        await run_incubator(
            state,
            replace(base_incubator_settings, host=host_ip_address),
            args.port,
            args.enable_zeroconf == 1,
            peripheral_api,
            lambda: _start_audio(state, mic, args.audio_input_block_size, loop),
        )
        return

    # ------------------------------------------------------------------
    # ESPHome TCP server (with retry on EADDRINUSE)
    # ------------------------------------------------------------------
    max_attempts = 15
    attempt = 1
    server = None

    # Validate VoiceSatelliteProtocol initialization BEFORE starting server
    # This catches errors like missing imports or broken initialization immediately
    # instead of failing silently only when first client connects
    _LOGGER.debug("Validating VoiceSatelliteProtocol initialization...")
    try:
        # Create test instance to run complete __init__ code path
        test_protocol = VoiceSatelliteProtocol(state)
        # Cleanup state reference
        test_protocol.state.satellite = None
        del test_protocol
        _LOGGER.debug("✅ VoiceSatelliteProtocol validation successful")
    except Exception:
        _LOGGER.critical("❌ FATAL ERROR in VoiceSatelliteProtocol initialization!", exc_info=True)
        _LOGGER.critical("Program will exit immediately - fix the error above first!")
        sys.exit(1)

    while attempt <= max_attempts:
        try:
            server = await loop.create_server(
                lambda: VoiceSatelliteProtocol(state),
                host=host_ip_address,
                port=args.port,
            )
            break  # connection successful, exit the loop
        except OSError as err:
            message = err.strerror or str(err)
            if err.errno == errno.EADDRINUSE:
                message = "address already in use"
            if attempt < max_attempts:
                _LOGGER.warning(
                    "Attempt %d/%d failed to bind on address (%s, %s): %s. Retrying in 1 second...",
                    attempt,
                    max_attempts,
                    host_ip_address,
                    args.port,
                    message,
                )
                await asyncio.sleep(1)
                attempt += 1
            else:
                _LOGGER.exception(
                    "All %d attempts failed to bind on address (%s, %s): %s",
                    max_attempts,
                    host_ip_address,
                    args.port,
                    message,
                )
                sys.exit(1)

    # ------------------------------------------------------------------
    # Audio processing thread
    # ------------------------------------------------------------------
    process_audio_thread, microphone_watchdog = _start_audio(state, mic, args.audio_input_block_size, loop)

    # Auto discovery (zeroconf, mDNS)
    discovery = await start_discovery(
        enabled=args.enable_zeroconf == 1,
        port=args.port,
        name=state.name,
        mac_address=state.mac_address,
        host_ip_address=host_ip_address,
        encrypted=noise_psk is not None,
    )

    # ------------------------------------------------------------------
    # Start peripheral API and signal "getting started" to peripherals
    # ------------------------------------------------------------------
    if peripheral_api is not None:
        await peripheral_api.start()
        await peripheral_api.emit_event(LVAEvent.ZEROCONF, {"status": "getting_started"})
        if not state.connected:
            # The ESPHome server already serves, so Home Assistant may have connected before the peripheral API started
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "starting"})

    countdown = loop.create_task(state.timer_alarm.run_countdown())
    sendspin_stream_ducking = start_sendspin_bridge(state)
    system_volume_following = start_system_volume(state)

    endpoint = EsphomeEndpoint(
        state=state,
        bound_ip=host_ip_address,
        server=server,  # type: ignore[arg-type]
        discovery=discovery,
        listen=lambda ip_address: loop.create_server(lambda: VoiceSatelliteProtocol(state), host=ip_address, port=args.port),
    )

    try:
        _LOGGER.info("Server started (host=%s, port=%s)", host_ip_address, args.port)
        if peripheral_api is not None and not state.connected:
            await peripheral_api.emit_event(LVAEvent.LVA_STATUS, {"status": "started"})
        if network_interface and not args.host:
            await follow_interface_address(
                interface=network_interface,
                bound_ip=host_ip_address,
                client_disconnected=state.client_disconnected,
                apply=endpoint.apply,
            )
        else:
            await server.serve_forever()  # type: ignore[union-attr]
    except KeyboardInterrupt:
        pass
    finally:
        if microphone_watchdog is not None:
            microphone_watchdog.cancel()
        countdown.cancel()
        if sendspin_stream_ducking is not None:
            sendspin_stream_ducking.cancel()
        if system_volume_following is not None:
            system_volume_following.cancel()
        await endpoint.close()
        if process_audio_thread is not None:
            process_audio_thread.join()
        if peripheral_api is not None:
            await peripheral_api.stop()

    _LOGGER.debug("Server stopped")


# -----------------------------------------------------------------------------
def _start_audio(state: ServerState, mic, block_size: int, loop: asyncio.AbstractEventLoop) -> Tuple[Optional[threading.Thread], Optional[asyncio.Task]]:
    """
    Start recording from the microphone and the watchdog that ends LVA when the microphone stalls.
    :param state: Shared server state.
    :param mic: soundcard microphone to record from, None without one (``--output-only``).
    :param block_size: Frames per recorded block.
    :param loop: The running event loop, for the watchdog.
    :return: The audio thread and the task of the watchdog, both None without a microphone.
    """
    if mic is None:
        return None, None
    microphone_activity = MicrophoneActivity()
    audio_thread = threading.Thread(target=process_audio, args=(state, mic, block_size, microphone_activity), daemon=True)
    audio_thread.start()
    return audio_thread, loop.create_task(watch_microphone(microphone_activity, mic.name, _exit_without_microphone))


def _read_output_devices() -> OutputDeviceList:
    """Ask mpv for its audio output devices (blocking, at most the time limit of :py:func:`list_output_devices`)."""
    from mpv import MPV

    return list_output_devices(MPV)


def _check_output_devices(devices: List[str], output_devices: Optional[List[OutputDevice]]) -> None:
    """
    Exit with status 1 if mpv does not know one of the output devices. Skips the check with a warning if mpv does not report its devices.
    :param devices: Device names of --audio-output-device and --music-output-device that are set.
    :param output_devices: Devices mpv reported, None if it did not report them.
    """
    if not devices:
        return
    if output_devices is None:
        _LOGGER.warning("Cannot check the audio output devices %s, starting without the check", devices)
        return
    for device in devices:
        if not output_device_exists(device, output_devices):
            _LOGGER.error("Audio output device %r not found.", device)
            _LOGGER.error("Available output devices:")
            for idx, speaker in enumerate(output_devices):
                _LOGGER.error("  [%d] %s: %s", idx, speaker["name"], speaker["description"])
            sys.exit(1)


def _setup_logging(args: argparse.Namespace) -> None:
    COLORS = {
        logging.DEBUG: "\033[36m",
        logging.INFO: "\033[32m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[35m",
    }
    RESET = "\033[0m"

    original_format = logging.Formatter.format

    def colored_format(self, record: logging.LogRecord) -> str:
        color = COLORS.get(record.levelno, RESET)
        return f"{color}{original_format(self, record)}{RESET}"

    logging.Formatter.format = colored_format  # type: ignore

    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s.%(msecs)03d %(levelname)s %(name)s: %(message)s",
            datefmt="%H:%M:%S",
        )
    )
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        handlers=[handler],
    )


# -----------------------------------------------------------------------------


def process_audio(state: ServerState, mic, block_size: int, microphone_activity: MicrophoneActivity):
    """
    Process audio chunks from the microphone.
    :param state: Shared server state.
    :param mic: soundcard microphone to record from.
    :param block_size: Frames per recorded block.
    :param microphone_activity: Receives every wait for the microphone, for the microphone watchdog.
    """
    n_channels = state.audio_input_channels

    wake_words: List[ActiveWakeWord] = []
    wake_words_refreshed = False
    micro_features: Optional[MicroWakeWordFeatures] = None
    micro_inputs: List[np.ndarray] = []

    oww_features: Optional[OpenWakeWordFeatures] = None
    oww_inputs: List[np.ndarray] = []
    has_oww = False

    last_active: Optional[float] = None
    webrtc: Optional[WebRTCProcessor] = None
    stop_word_running = False
    wake_word_running = False

    try:
        _LOGGER.debug("Opening audio input device: %s", mic.name)
        with ReconnectingRecorder(mic, n_channels, block_size, microphone_activity) as mic_in:
            while True:
                # Shape: (block_size, n_channels) for stereo, (block_size, 1) for mono.
                raw = mic_in.record(block_size)  # float32, range [-1, 1]
                mic_vol_scalar = max(0.1, min(1.0, state.mic_volume / 100.0))

                # Build per-channel byte arrays.  Channel 0 is the primary
                # microphone; channel 1 (when present) is the reference/speaker
                # feed used for server-side AEC.
                channel_chunks: list[bytes] = []
                for ch in range(n_channels):
                    col = raw[:, ch] if n_channels > 1 else raw.reshape(-1)
                    channel_chunks.append(_float_to_pcm16(col, mic_vol_scalar))

                # Primary channel drives WebRTC and wake-word detection.
                audio_chunk = channel_chunks[0]
                # Save raw before any processing
                audio_chunk_unprocessed = channel_chunks[0]
                agc = state.preferences.mic_auto_gain or 0
                ns = state.preferences.mic_noise_suppression or 0

                if agc > 0 or ns > 0:
                    if webrtc is None:
                        webrtc = WebRTCProcessor(agc_level=agc, ns_level=ns)
                    else:
                        webrtc.update_settings(agc, ns)
                    audio_chunk = webrtc.process(audio_chunk)
                    if not audio_chunk:
                        continue

                # Without a voice pipeline (no Home Assistant connected) only the stop word of a ringing timer is listened for
                frontend = voice_frontend(state)
                if frontend is None and not state.timer_alarm.ringing:
                    continue

                # WAKE WORD
                if wake_words_need_refresh(state, wake_words_refreshed):
                    # Update list of wake word models to process
                    state.wake_words_changed = False
                    wake_words = select_active_wake_words(state)
                    wake_words_refreshed = True

                    apply_sensitivities(state, wake_words)
                    has_oww = any(isinstance(word.model, OpenWakeWord) for word in wake_words)

                    # Sync entity states after threshold values were updated
                    if state.satellite is not None:
                        _LOGGER.debug("Updating WebUI entities with new threshold values")

                        # Wake Word 1
                        if state.satellite.state.sensitivity_1_number_entity is not None:
                            _LOGGER.debug("  → Syncing Wake Word 1 entity to value %.3f", state.wake_word_1_threshold)
                            state.satellite.state.sensitivity_1_number_entity.sync_with_state()
                            _LOGGER.debug("  ✅ Wake Word 1 entity now has value %.3f", state.satellite.state.sensitivity_1_number_entity.value)

                        # Wake Word 2
                        if state.satellite.state.sensitivity_2_number_entity is not None:
                            _LOGGER.debug("  → Syncing Wake Word 2 entity to value %.3f", state.wake_word_2_threshold)
                            state.satellite.state.sensitivity_2_number_entity.sync_with_state()
                            _LOGGER.debug("  ✅ Wake Word 2 entity now has value %.3f", state.satellite.state.sensitivity_2_number_entity.value)

                        # Stop Word
                        if state.satellite.state.stop_sensitivity_number_entity is not None:
                            _LOGGER.debug("  → Syncing Stop Word entity to value %.3f", state.stop_word_threshold)
                            state.satellite.state.stop_sensitivity_number_entity.sync_with_state()
                            _LOGGER.debug("  ✅ Stop Word entity now has value %.3f", state.satellite.state.stop_sensitivity_number_entity.value)

                        _LOGGER.debug("All sensitivity entities synced successfully")

                        # Force push new state to connected Home Assistant instance
                        if state.satellite is not None:
                            try:
                                _LOGGER.debug("Pushing updated state values to Home Assistant")
                                for entity in [
                                    state.satellite.state.sensitivity_1_number_entity,
                                    state.satellite.state.sensitivity_2_number_entity,
                                    state.satellite.state.stop_sensitivity_number_entity,
                                ]:
                                    if entity is not None:
                                        state.satellite.send_messages([NumberStateResponse(key=entity.key, state=entity.value)])  # type: ignore[attr-defined]
                                        _LOGGER.debug("  → Pushed value %.3f for entity %d", entity.value, entity.key)
                            except Exception as e:
                                _LOGGER.debug("Could not push state (no client connected yet): %s", e)

                    # TODO: Save settings: At this moment settings are only saved when changed in the UI. Means that the default value can change while updating since its not saved in preferences.

                    if micro_features is None:
                        micro_features = MicroWakeWordFeatures()

                    if has_oww and (oww_features is None):
                        oww_features = OpenWakeWordFeatures.from_builtin()

                try:
                    # data=ch0 (after WebRTC gain/noise suppression), data2=ch0 before any WebRTC processing
                    audio_chunk_2 = audio_chunk_unprocessed
                    if frontend is not None:
                        frontend.handle_audio(audio_chunk, audio_chunk_2)

                    assert micro_features is not None
                    micro_inputs.clear()
                    micro_inputs.extend(micro_features.process_streaming(audio_chunk))

                    wake_word_running = gate_wake_words(wake_words, oww_features, frontend is None or frontend.active, wake_word_running)
                    if wake_word_running and frontend is not None:
                        if has_oww:
                            assert oww_features is not None
                            oww_inputs.clear()
                            oww_inputs.extend(oww_features.process_streaming(audio_chunk))

                        now = time.monotonic()
                        detections, last_active = process_wake_words(state, wake_words, micro_inputs, oww_inputs, last_active, now)
                        for wake_word, detection in detections:
                            frontend.wakeup(wake_word, detection)

                    stopped, stop_word_running = process_stop_word(state, micro_inputs, stop_word_running)

                    if stopped and state.stop_word_requests.active and not state.muted:
                        _LOGGER.debug("Stop word detected")
                        state.stop_word_requests.handle_detection()
                except Exception:  # pylint: disable=broad-except
                    _LOGGER.exception("Unexpected error handling audio")
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Unexpected error processing audio, stopping because no audio can be recorded anymore")
        _exit_without_microphone()


# -----------------------------------------------------------------------------


def _float_to_pcm16(samples: np.ndarray, scalar: float) -> bytes:
    """
    Scale float samples in [-1, 1] and convert them to little-endian 16-bit PCM bytes.
    :param samples: Float32 samples of a single channel.
    :param scalar: Gain applied before clipping.
    """
    scaled = samples * scalar
    np.clip(scaled, -1.0, 1.0, out=scaled)
    scaled *= 32767.0
    pcm: bytes = scaled.astype("<i2").tobytes()
    return pcm


def _default_input():
    """Default input of the audio server, or None if it reports none (no input devices, or the default is gone)."""
    try:
        return sc.default_microphone()
    except Exception as err:  # pylint: disable=broad-except
        _LOGGER.debug("The audio server reports no usable default input: %r", err)
        return None


def _exit_with_input_devices() -> NoReturn:
    """Log the available input devices and exit, so that Docker or systemd tries again."""
    _LOGGER.error("Available input devices:")
    for line in input_device_lines(split_input_devices(sc.all_microphones(include_loopback=True))):
        _LOGGER.error("%s", line)
    sys.exit(1)


def _exit_without_microphone() -> None:
    """Exit the whole process at once, so that Docker or systemd restarts it with a working microphone."""
    logging.shutdown()
    os._exit(1)  # pylint: disable=protected-access


def run():
    asyncio.run(main())


def _positive_seconds(value: str) -> float:
    """
    Parse a duration given on the command line.
    :param value: Seconds as text.
    :return: The seconds, a finite number above 0.
    """
    seconds = float(value)
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError(f"must be a number of seconds above 0, not {value}")
    return seconds


if __name__ == "__main__":
    run()
