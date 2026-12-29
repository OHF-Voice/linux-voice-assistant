"""Unit tests for player/output_devices.py and the output device check in __main__.py."""

import logging
import sys
import threading
from unittest.mock import MagicMock

import pytest

from linux_voice_assistant.player.output_devices import OutputDeviceList, list_output_devices, output_device_exists

DEVICES = [
    {"name": "auto", "description": "Autoselect device"},
    {"name": "pulse/e2e_speaker", "description": "E2E Speaker"},
]


class FakePlayer:
    """Stands in for mpv.MPV: reports DEVICES, optionally blocks while reading the list or terminating."""

    def __init__(self, block_list: threading.Event | None = None, block_terminate: threading.Event | None = None, **options) -> None:
        self.options = options
        self._block_list = block_list
        self._block_terminate = block_terminate
        self.terminated = threading.Event()

    @property
    def audio_device_list(self):
        if self._block_list is not None:
            self._block_list.wait(5)
        return DEVICES

    def terminate(self) -> None:
        if self._block_terminate is not None:
            self._block_terminate.wait(5)
        self.terminated.set()


class TestOutputDeviceExists:
    def test_exact_name(self):
        assert output_device_exists("pulse/e2e_speaker", DEVICES)

    def test_driver_name_matches_its_devices(self):
        assert output_device_exists("pulse", DEVICES)

    def test_unknown_name(self):
        assert not output_device_exists("pulse/missing", DEVICES)
        assert not output_device_exists("alsa", DEVICES)


class TestListOutputDevices:
    def test_returns_the_devices_and_terminates_mpv(self):
        players = []

        def create(**options):
            players.append(FakePlayer(**options))
            return players[-1]

        result = list_output_devices(create)

        assert result == OutputDeviceList(devices=DEVICES, step="list read")
        assert players[0].terminated.wait(1)

    def test_mpv_is_created_without_video_and_with_its_log_at_verbose_level(self):
        players = []

        def create(**options):
            players.append(FakePlayer(**options))
            return players[-1]

        list_output_devices(create)

        assert players[0].options["video"] is False
        assert players[0].options["audio_display"] is False
        assert players[0].options["loglevel"] == "v"
        assert callable(players[0].options["log_handler"])

    def test_mpv_log_goes_to_the_debug_log(self, caplog):
        players = []

        def create(**options):
            players.append(FakePlayer(**options))
            return players[-1]

        list_output_devices(create)
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.player.output_devices"):
            players[0].options["log_handler"]("v", "ao/pulse", "connected\n")

        assert "mpv [v] ao/pulse: connected" in caplog.messages

    def test_steps_and_result_are_logged(self, caplog):
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.player.output_devices"):
            list_output_devices(FakePlayer)

        assert "Output device list: create mpv instance" in caplog.messages
        assert "Output device list: read audio-device-list" in caplog.messages
        assert any(message.startswith("mpv listed 2 audio output devices in ") and "'pulse/e2e_speaker'" in message for message in caplog.messages)

    def test_hanging_list_returns_none_with_the_step(self, caplog):
        release = threading.Event()
        try:
            with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.player.output_devices"):
                result = list_output_devices(lambda **options: FakePlayer(block_list=release, **options), timeout=0.1)
        finally:
            release.set()

        assert result == OutputDeviceList(devices=None, step="read audio-device-list")
        assert "mpv did not list the audio output devices within 0.1 s (hung at step: read audio-device-list)" in caplog.messages

    def test_hanging_terminate_does_not_hold_the_result_back(self):
        release = threading.Event()
        player = FakePlayer(block_terminate=release)
        try:
            result = list_output_devices(lambda **options: player, timeout=1)
            assert result.devices == DEVICES
            assert not player.terminated.is_set()
        finally:
            release.set()

    def test_terminate_is_logged(self, caplog):
        player = FakePlayer()
        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.player.output_devices"):
            list_output_devices(lambda **options: player)
            assert player.terminated.wait(1)
            for _ in range(100):
                if any("terminated in" in message for message in caplog.messages):
                    break
                threading.Event().wait(0.01)

        assert any(message.startswith("mpv instance for the device list terminated in ") for message in caplog.messages)

    def test_mpv_error_returns_none(self, caplog):
        def create(**options):
            raise OSError("libmpv missing")

        with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.player.output_devices"):
            result = list_output_devices(create)

        assert result == OutputDeviceList(devices=None, step="create mpv instance")
        assert "mpv failed to list the audio output devices (step: create mpv instance)" in caplog.messages


class TestCheckOutputDevices:
    @pytest.fixture(autouse=True)
    def _stub_soundcard(self, monkeypatch):
        """Importing soundcard connects to PulseAudio, which is absent on CI runners."""
        monkeypatch.setitem(sys.modules, "soundcard", MagicMock())

    def _check(self, devices, output_devices):
        from linux_voice_assistant import __main__ as main_module

        main_module._check_output_devices(devices, output_devices)  # pylint: disable=protected-access

    def test_known_devices_pass(self):
        self._check(["pulse/e2e_speaker", "pulse"], DEVICES)

    def test_no_devices_set_needs_no_list(self, caplog):
        with caplog.at_level(logging.WARNING):
            self._check([], None)

        assert not caplog.messages

    def test_unknown_device_exits_with_the_list(self, caplog):
        with caplog.at_level(logging.ERROR), pytest.raises(SystemExit) as exit_info:
            self._check(["pulse/missing"], DEVICES)

        assert exit_info.value.code == 1
        assert "Audio output device 'pulse/missing' not found." in caplog.messages
        assert "  [1] pulse/e2e_speaker: E2E Speaker" in caplog.messages

    def test_missing_list_starts_without_the_check(self, caplog):
        with caplog.at_level(logging.WARNING):
            self._check(["pulse/e2e_speaker"], None)

        assert "Cannot check the audio output devices ['pulse/e2e_speaker'], starting without the check" in caplog.messages


class TestReadOutputDevices:
    @pytest.fixture(autouse=True)
    def _stub_soundcard(self, monkeypatch):
        """Importing soundcard connects to PulseAudio, which is absent on CI runners."""
        monkeypatch.setitem(sys.modules, "soundcard", MagicMock())

    def test_asks_mpv(self, monkeypatch):
        from linux_voice_assistant import __main__ as main_module

        result = OutputDeviceList(devices=DEVICES, step="list read")
        lister = MagicMock(return_value=result)
        monkeypatch.setattr(main_module, "list_output_devices", lister)

        assert main_module._read_output_devices() is result  # pylint: disable=protected-access
        lister.assert_called_once()
