"""Unit tests for microphone.py: choosing the input device, reconnecting recorder and detection of a microphone that stops delivering audio."""

import asyncio
import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest


@pytest.fixture
def microphone(monkeypatch):
    """The microphone module with a fresh soundcard mock, because importing soundcard connects to PulseAudio, which is absent on CI runners."""
    monkeypatch.setitem(sys.modules, "soundcard", MagicMock())
    from linux_voice_assistant import microphone as module

    monkeypatch.setattr(module, "sc", MagicMock())
    return module


def make_audio_chunk(samples: int = 1024, value: float = 0.0) -> np.ndarray:
    return np.full(samples, value, dtype=np.float32)


# ---------------------------------------------------------------------------
# ReconnectingRecorder: recovery from a failed microphone stream
# ---------------------------------------------------------------------------


class TestReconnectingRecorder:
    @staticmethod
    def _make_mic(*recorders):
        mic = MagicMock()
        mic.name = "Test Mic"
        mic.id = "test-mic-id"
        mic.recorder.side_effect = list(recorders)
        return mic

    @staticmethod
    def _make_recorder(**kwargs):
        recorder = MagicMock()
        recorder.configure_mock(**kwargs)
        return recorder

    def test_record_passes_through_when_healthy(self, microphone):
        block = make_audio_chunk()
        recorder = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(recorder)

        with microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity()) as rec:
            assert rec.record(1024) is block

        mic.recorder.assert_called_once_with(samplerate=16000, channels=1, blocksize=1024)
        recorder.__exit__.assert_called_once()

    def test_reopens_stream_after_failure(self, microphone, monkeypatch):
        monkeypatch.setattr(microphone.time, "sleep", lambda _s: None)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id, **_kwargs: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity()) as rec:
            assert rec.record(1024) is block

        failed.__exit__.assert_called_once()
        assert mic.recorder.call_count == 2

    def test_retries_until_open_succeeds(self, microphone, monkeypatch):
        monkeypatch.setattr(microphone.time, "sleep", lambda _s: None)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id, **_kwargs: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, OSError("device busy"), healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity()) as rec:
            assert rec.record(1024) is block

        assert mic.recorder.call_count == 3

    def test_first_retry_is_immediate_second_waits(self, microphone, monkeypatch):
        sleeps = []
        monkeypatch.setattr(microphone.time, "sleep", sleeps.append)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id, **_kwargs: mic)

        block = make_audio_chunk()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        healthy = self._make_recorder(**{"record.return_value": block})
        mic = self._make_mic(failed, OSError("device busy"), healthy)

        with microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity()) as rec:
            assert rec.record(1024) is block

        assert sleeps == [2.0]

    def test_raises_after_two_failed_reconnects(self, microphone, monkeypatch):
        sleeps = []
        monkeypatch.setattr(microphone.time, "sleep", sleeps.append)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id, **_kwargs: mic)

        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        mic = self._make_mic(failed, OSError("gone"), OSError("still gone"))

        with microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity()) as rec:
            with pytest.raises(RuntimeError, match="Test Mic.*did not recover"):
                rec.record(1024)

        assert sleeps == [2.0]
        assert mic.recorder.call_count == 3

    def test_reports_pending_read_while_recording(self, microphone):
        activity = microphone.MicrophoneActivity()
        seen = []
        recorder = self._make_recorder(**{"record.side_effect": lambda _frames: seen.append(activity.pending_read) or make_audio_chunk()})
        mic = self._make_mic(recorder)

        with microphone.ReconnectingRecorder(mic, 1, 1024, activity) as rec:
            rec.record(1024)
            rec.record(1024)

        assert seen == [2, 3]
        assert activity.pending_read is None

    def test_reports_pending_read_while_opening(self, microphone):
        activity = microphone.MicrophoneActivity()
        seen = []
        recorder = self._make_recorder(**{"__enter__.side_effect": lambda: seen.append(activity.pending_read)})
        mic = self._make_mic(recorder)

        with microphone.ReconnectingRecorder(mic, 1, 1024, activity):
            assert activity.pending_read is None

        assert seen == [1]

    def test_clears_pending_read_when_recording_fails(self, microphone, monkeypatch):
        monkeypatch.setattr(microphone.time, "sleep", lambda _s: None)
        monkeypatch.setattr(microphone.sc, "get_microphone", lambda mic_id, **_kwargs: mic)

        activity = microphone.MicrophoneActivity()
        failed = self._make_recorder(**{"record.side_effect": RuntimeError("Recording failed, stream is in status FAILED")})
        mic = self._make_mic(failed, OSError("gone"), OSError("still gone"))

        with microphone.ReconnectingRecorder(mic, 1, 1024, activity) as rec:
            with pytest.raises(RuntimeError):
                rec.record(1024)

        assert activity.pending_read is None

    def test_keeps_old_mic_object_without_id(self, microphone, monkeypatch):
        get_mic = MagicMock()
        monkeypatch.setattr(microphone.sc, "get_microphone", get_mic)

        mic = MagicMock(spec=["name", "recorder"])
        mic.name = "Test Mic"
        mic.recorder.return_value = self._make_recorder()

        microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity())._refresh_mic()

        get_mic.assert_not_called()

    def test_refresh_finds_monitor_source_again(self, microphone, monkeypatch):
        get_mic = MagicMock()
        monkeypatch.setattr(microphone.sc, "get_microphone", get_mic)

        mic = MagicMock(spec=["name", "id", "recorder"])
        mic.id = "alsa_output.usb.analog-stereo.monitor"

        recorder = microphone.ReconnectingRecorder(mic, 1, 1024, microphone.MicrophoneActivity())
        recorder._refresh_mic()  # pylint: disable=protected-access

        get_mic.assert_called_once_with("alsa_output.usb.analog-stereo.monitor", include_loopback=True)


# ---------------------------------------------------------------------------
# MicrophoneActivity
# ---------------------------------------------------------------------------


def test_activity_has_no_pending_read_at_start(microphone):
    assert microphone.MicrophoneActivity().pending_read is None


def test_activity_reports_pending_read_until_finished(microphone):
    activity = microphone.MicrophoneActivity()
    activity.start_read()
    assert activity.pending_read == 1
    activity.finish_read()
    assert activity.pending_read is None


def test_activity_numbers_every_read(microphone):
    activity = microphone.MicrophoneActivity()
    activity.start_read()
    activity.finish_read()
    activity.start_read()
    assert activity.pending_read == 2


# ---------------------------------------------------------------------------
# check_microphone / is_microphone_stalled
# ---------------------------------------------------------------------------


def test_check_counts_same_pending_read(microphone):
    check = microphone.check_microphone(microphone.MicrophoneCheck(pending_read=4, checks=2), 4)
    assert check == microphone.MicrophoneCheck(pending_read=4, checks=3)


def test_check_starts_again_for_new_read(microphone):
    check = microphone.check_microphone(microphone.MicrophoneCheck(pending_read=4, checks=9), 5)
    assert check == microphone.MicrophoneCheck(pending_read=5, checks=0)


def test_check_starts_again_when_not_waiting(microphone):
    check = microphone.check_microphone(microphone.MicrophoneCheck(pending_read=4, checks=9), None)
    assert check == microphone.MicrophoneCheck(pending_read=None, checks=0)


def test_waited_seconds_counts_checks(microphone):
    assert microphone.MicrophoneCheck(pending_read=1, checks=3).waited_seconds(0.5) == 1.5


@pytest.mark.parametrize(
    ("pending_read", "checks", "stalled"),
    [
        (1, 1, False),
        (1, 2, True),
        (None, 2, False),
    ],
)
def test_stalled_only_when_same_read_reaches_timeout(microphone, pending_read, checks, stalled):
    check = microphone.MicrophoneCheck(pending_read=pending_read, checks=checks)
    assert microphone.is_microphone_stalled(check, interval=5.0, timeout=10.0) is stalled


# ---------------------------------------------------------------------------
# watch_microphone
# ---------------------------------------------------------------------------


@pytest.fixture
def instant_sleep(microphone, monkeypatch):
    """Let the watchdog loop run without waiting, but still yield to the event loop."""
    real_sleep = asyncio.sleep
    monkeypatch.setattr(microphone.asyncio, "sleep", lambda _s: real_sleep(0))


@pytest.mark.usefixtures("instant_sleep")
async def test_watchdog_calls_on_stall_and_logs_once(microphone, caplog):
    activity = microphone.MicrophoneActivity()
    activity.start_read()
    on_stall = MagicMock()

    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.microphone"):
        await asyncio.wait_for(microphone.watch_microphone(activity, "Test Mic", on_stall, interval=1.0, timeout=3.0), timeout=1)

    on_stall.assert_called_once_with()
    assert "Microphone watchdog started for 'Test Mic' (check every 1.0 s, timeout 3.0 s)" in caplog.text
    errors = [record.getMessage() for record in caplog.records if record.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].startswith("No audio from microphone 'Test Mic' for at least 3.0 s (timeout 3.0 s).")


@pytest.mark.usefixtures("instant_sleep")
async def test_watchdog_keeps_running_while_reads_finish(microphone):
    activity = microphone.MicrophoneActivity()
    on_stall = MagicMock()
    task = asyncio.create_task(microphone.watch_microphone(activity, "Test Mic", on_stall, interval=1.0, timeout=3.0))

    for _ in range(20):
        activity.start_read()
        await asyncio.sleep(0)
        activity.finish_read()
        await asyncio.sleep(0)

    assert not task.done()
    on_stall.assert_not_called()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_watchdog_counts_checks_not_clock_time(microphone, monkeypatch):
    """Each check counts once, however long the process was frozen in between, so a paused process does not look stalled."""
    sleeps = []

    async def sleep_that_may_have_been_frozen(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(microphone.asyncio, "sleep", sleep_that_may_have_been_frozen)
    activity = microphone.MicrophoneActivity()
    activity.start_read()
    on_stall = MagicMock()

    with pytest.raises(asyncio.CancelledError):
        await microphone.watch_microphone(activity, "Test Mic", on_stall, interval=1.0, timeout=3.0)

    assert sleeps == [1.0, 1.0, 1.0, 1.0]
    on_stall.assert_not_called()


async def test_watchdog_checks_every_5_seconds_by_default(microphone, monkeypatch, caplog):
    sleeps = []

    async def recording_sleep(seconds):
        sleeps.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(microphone.asyncio, "sleep", recording_sleep)

    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.microphone"):
        with pytest.raises(asyncio.CancelledError):
            await microphone.watch_microphone(microphone.MicrophoneActivity(), "Test Mic", MagicMock())

    assert sleeps == [5.0]
    assert "Microphone watchdog started for 'Test Mic' (check every 5.0 s, timeout 10.0 s)" in caplog.text


# ---------------------------------------------------------------------------
# Choosing the input device: microphones and monitor sources
# ---------------------------------------------------------------------------

MIC = SimpleNamespace(name="Built-in Audio Analog Stereo", isloopback=False)
USB_MIC = SimpleNamespace(name="USB Microphone Mono", isloopback=False)
MONITOR = SimpleNamespace(name="Monitor of Built-in Audio Analog Stereo", isloopback=True)


def _lookup(devices):
    """Stand-in for soundcard's get_microphone: substring match, monitors only with include_loopback."""

    def lookup(requested, include_loopback=False):
        for device in devices:
            if device.isloopback and not include_loopback:
                continue
            if requested in device.name:
                return device
        raise IndexError(f"no soundcard with id {requested}")

    return lookup


def test_is_monitor(microphone):
    assert microphone.is_monitor(MONITOR)
    assert not microphone.is_monitor(MIC)


def test_is_monitor_without_flag_is_microphone(microphone):
    assert not microphone.is_monitor(SimpleNamespace(name="x"))


def test_split_input_devices_keeps_order(microphone):
    devices = microphone.split_input_devices([MONITOR, MIC, USB_MIC])

    assert devices == microphone.InputDevices(microphones=(MIC, USB_MIC), monitors=(MONITOR,))


def test_input_device_lines_lists_kinds_separately(microphone):
    lines = microphone.input_device_lines(microphone.InputDevices(microphones=(MIC, USB_MIC), monitors=(MONITOR,)))

    assert lines == [
        "Microphones:",
        "  [0] Built-in Audio Analog Stereo",
        "  [1] USB Microphone Mono",
        "Monitor sources (record what a speaker plays, only used when chosen with --audio-input-device):",
        "  [0] Monitor of Built-in Audio Analog Stereo",
    ]


def test_input_device_lines_marks_empty_kinds(microphone):
    lines = microphone.input_device_lines(microphone.InputDevices(microphones=(), monitors=()))

    assert lines[1] == "  (none)"
    assert lines[3] == "  (none)"


def test_find_input_device_prefers_microphone(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    device = microphone.find_input_device("Built-in Audio", _lookup([MONITOR, MIC]))

    assert device is MIC
    assert "Input device 'Built-in Audio' matched microphone 'Built-in Audio Analog Stereo'" in caplog.text


def test_find_input_device_falls_back_to_monitor(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    device = microphone.find_input_device("Monitor of", _lookup([MIC, MONITOR]))

    assert device is MONITOR
    assert "Input device 'Monitor of' is the monitor source 'Monitor of Built-in Audio Analog Stereo'" in caplog.text
    assert caplog.records[-1].levelno == logging.WARNING


def test_find_input_device_not_found(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    assert microphone.find_input_device("default", _lookup([MIC, MONITOR])) is None
    assert "No microphone found: input device 'default' matches neither a microphone nor a monitor source" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


def test_find_input_device_numeric_value_is_not_a_device(microphone, caplog):
    """A number (the shape `--list-input-devices` prints) is no device name: the normal not-found path, not a TypeError."""
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    assert microphone.find_input_device(0, _lookup([MIC, MONITOR])) is None
    assert "No microphone found: input device 0 matches neither a microphone nor a monitor source" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


def test_default_input_microphone_is_used(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")
    devices = microphone.InputDevices(microphones=(USB_MIC, MIC), monitors=(MONITOR,))

    assert microphone.select_default_microphone(MIC, devices) is MIC
    assert "Using the default input 'Built-in Audio Analog Stereo' as microphone" in caplog.text


def test_default_monitor_is_skipped_for_first_microphone(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")
    devices = microphone.InputDevices(microphones=(USB_MIC, MIC), monitors=(MONITOR,))

    assert microphone.select_default_microphone(MONITOR, devices) is USB_MIC
    assert (
        "The default input 'Monitor of Built-in Audio Analog Stereo' is a monitor source (it records what a speaker plays) and is not used, using the first microphone 'USB Microphone Mono' instead"
        in caplog.text
    )
    assert caplog.records[-1].levelno == logging.WARNING


def test_default_monitor_without_microphone_is_refused(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")
    devices = microphone.InputDevices(microphones=(), monitors=(MONITOR,))

    assert microphone.select_default_microphone(MONITOR, devices) is None
    assert "No microphone found: the audio server offers no microphone (1 monitor sources" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


def test_no_default_input_uses_first_microphone(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")
    devices = microphone.InputDevices(microphones=(USB_MIC, MIC), monitors=())

    assert microphone.select_default_microphone(None, devices) is USB_MIC
    assert "The audio server reports no default input, using the first microphone 'USB Microphone Mono'" in caplog.text


def test_no_input_devices_is_refused(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    assert microphone.select_default_microphone(None, microphone.InputDevices(microphones=(), monitors=())) is None
    assert "No microphone found: the audio server offers no microphone (0 monitor sources" in caplog.text
    assert caplog.records[-1].levelno == logging.ERROR


def test_no_default_microphone_is_allowed_for_output_only(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")
    devices = microphone.InputDevices(microphones=(), monitors=(MONITOR,))

    assert microphone.select_default_microphone(MONITOR, devices, required=False) is None
    assert "No microphone found: the audio server offers no microphone (1 monitor sources" in caplog.text
    assert "Running without a microphone (output only): no wake word and no stop word" in caplog.text
    assert caplog.records[-1].levelno == logging.WARNING


def test_missing_input_device_is_allowed_for_output_only(microphone, caplog):
    caplog.set_level(logging.DEBUG, logger="linux_voice_assistant.microphone")

    assert microphone.find_input_device("USB", _lookup([MIC, MONITOR]), required=False) is None
    assert "No microphone found: input device 'USB' matches neither a microphone nor a monitor source. Running without a microphone" in caplog.text
    assert caplog.records[-1].levelno == logging.WARNING
