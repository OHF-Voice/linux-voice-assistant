"""Encryption and running without a microphone (docs/behavior.md)."""

# pylint: disable=unused-argument, duplicate-code

import base64
from pathlib import Path

import pytest
from aioesphomeapi import APIClient, APIConnectionError

from .audio import TTS_TONE_HZ, SpeakerRecorder
from .fake_ha import FixtureServer
from .instances import home_assistant_of, running_lva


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


async def test_output_only_runs_without_a_microphone(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """With --output-only and no microphone LVA warns, keeps running and plays announcements."""
    with running_lva(tmp_path, "output-only", ["--output-only", "--audio-input-device", "no-such-microphone"]) as lva:
        assert "No microphone found" in lva.full_log()
        async with home_assistant_of(lva, settle=False) as ha:
            mark = speaker.mark()
            ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav", announcement=True)
            assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=8), "the announcement was not played"
