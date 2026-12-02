"""Encryption, remote unmute, startup with unusable paths or without a microphone (docs/behavior.md)."""

# pylint: disable=unused-argument, duplicate-code

import base64
from pathlib import Path

import pytest
from aioesphomeapi import APIClient, APIConnectionError, BinarySensorInfo, SwitchInfo

from .audio import SPEAKER_SINK, TTS_TONE_HZ, SpeakerRecorder
from .fake_ha import FixtureServer
from .instances import home_assistant_of, run_until_exit, running_lva
from .waiting import wait_until


async def test_encryption_creates_a_key_and_requires_it(tmp_path: Path, virtual_audio: object) -> None:
    """With --enable-encryption a key file is created. Clients with the key connect, clients without it or with another one are refused."""
    with running_lva(tmp_path, "encryption", ["--enable-encryption"]) as lva:
        key_file = tmp_path / "encryption.key"
        key = key_file.read_text(encoding="utf-8").strip()
        assert len(base64.b64decode(key)) == 32
        assert key_file.stat().st_mode & 0o077 == 0
        assert key not in lva.full_log(), "the key was logged"

        client = APIClient("127.0.0.1", lva.api_port, None, noise_psk=key)
        await client.connect(login=True)
        assert (await client.device_info()).name == "lva-020000000001"
        await client.disconnect()

        for wrong_key in (None, base64.b64encode(bytes(32)).decode()):
            refused = APIClient("127.0.0.1", lva.api_port, None, noise_psk=wrong_key)
            with pytest.raises(APIConnectionError):
                await refused.connect(login=True)
            await refused.disconnect(force=True)


async def test_disabled_remote_unmute_shows_a_read_only_sensor(tmp_path: Path, virtual_audio: object) -> None:
    """With --enable-remote-unmute 0 Home Assistant has a Mute sensor instead of a switch."""
    with running_lva(tmp_path, "no-remote-unmute", ["--enable-remote-unmute", "0"]) as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            mute = ha.entity_by_name("Mute")
            assert isinstance(mute, BinarySensorInfo) and not isinstance(mute, SwitchInfo)
            await wait_until(lambda: mute.key in ha.states and ha.states[mute.key].state is False, description="mute sensor state")


def test_unknown_microphone_stops_lva(tmp_path: Path, virtual_audio: object) -> None:
    """A microphone name that matches no device ends LVA with exit code 1."""
    result = run_until_exit(tmp_path, ["--audio-input-device", "no-such-microphone"])

    assert result.returncode == 1, result.stdout
    assert "No microphone found" in result.stdout


def test_unusable_preferences_path_stops_lva(tmp_path: Path, virtual_audio: object) -> None:
    """A preferences path that cannot be used ends LVA with an error before it serves anything."""
    blocker = tmp_path / "file"
    blocker.write_text("not a directory", encoding="utf-8")

    result = run_until_exit(tmp_path, ["--preferences-file", str(blocker / "preferences.json")])

    assert result.returncode != 0, result.stdout
    assert "Cannot use the preferences or encryption key file, app stopped." in result.stdout
    assert "Server started" not in result.stdout


async def test_output_only_runs_without_a_microphone(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """With --output-only and no microphone LVA warns, keeps running and plays announcements."""
    with running_lva(tmp_path, "output-only", ["--output-only", "--audio-input-device", "no-such-microphone"]) as lva:
        assert "No microphone found" in lva.full_log()
        async with home_assistant_of(lva, settle=False) as ha:
            mark = speaker.mark()
            ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav", announcement=True)
            assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=8), "the announcement was not played"


def test_monitor_source_chosen_on_purpose_is_warned_about(tmp_path: Path, virtual_audio: object) -> None:
    """A monitor source can be chosen with --audio-input-device, with a warning that a speaker output is recorded."""
    with running_lva(tmp_path, "monitor-source", ["--audio-input-device", f"{SPEAKER_SINK}.monitor"]) as lva:
        assert "monitor" in lva.full_log().lower()
        assert "WARNING" in lva.full_log()
