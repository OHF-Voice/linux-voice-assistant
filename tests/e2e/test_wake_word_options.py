"""Two wake words, no wake word, default wake words, offered names and downloads from Home Assistant (docs/behavior.md, "Talking to the assistant")."""

# pylint: disable=unused-argument, duplicate-code

import asyncio
import hashlib
import json
import shutil
from pathlib import Path

from aioesphomeapi import VoiceAssistantExternalWakeWord

from .audio import play_into_mic
from .fake_ha import FakeHomeAssistant, FixtureServer
from .instances import copy_wake_words, home_assistant_of, read_preferences, restart, running_lva
from .lva import REPO_DIR, LvaProcess
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"
OKAY_NABU = "Internal - MWW - Okay Nabu"
HEY_JARVIS = "Internal - MWW - Hey Jarvis"


async def test_two_active_wake_words_both_start_a_request(fresh_lva: LvaProcess) -> None:
    """With two active wake words each of them starts a voice request with its own phrase."""
    async with home_assistant_of(fresh_lva) as ha:
        await _activate(ha, [OKAY_NABU, HEY_JARVIS])

        await play_into_mic(FIXTURES_DIR / "hey_jarvis.wav")
        assert (await ha.wait_for_start(1, timeout=10)).wake_word_phrase == "Hey Jarvis"
        ha.run_pipeline("never mind", None, None)
        await asyncio.sleep(4.0)

        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        assert (await ha.wait_for_start(2, timeout=10)).wake_word_phrase == "Okay Nabu"
        ha.run_pipeline("never mind", None, None)


async def test_no_active_wake_word_until_restart(tmp_path: Path, fresh_lva: LvaProcess) -> None:
    """With no wake word active nothing starts a request. After a restart the default wake word is active again."""
    async with home_assistant_of(fresh_lva) as ha:
        await _activate(ha, [])
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await asyncio.sleep(1.5)
        assert not ha.starts

    restart(fresh_lva)
    async with home_assistant_of(fresh_lva, settle=False) as ha:
        configuration = await ha.client.get_voice_assistant_configuration(10)
    assert read_preferences(tmp_path)["active_wake_words"][0]["file_id"] == "okay_nabu"
    assert configuration.max_active_wake_words == 2


async def test_second_default_wake_word_is_only_used_on_the_first_start(tmp_path: Path, virtual_audio: object) -> None:
    """--wake-model-2 fills the second slot on the first start, and the stored choice is kept afterwards."""
    with running_lva(tmp_path, "wake-model-2", ["--wake-model-2", "hey_jarvis"]) as lva:
        stored = read_preferences(tmp_path)["active_wake_words"]
        assert [entry["file_id"] for entry in stored] == ["okay_nabu", "hey_jarvis"]
        async with home_assistant_of(lva, settle=False) as ha:
            await _activate(ha, [OKAY_NABU])
        restart(lva)

        assert [entry["file_id"] for entry in read_preferences(tmp_path)["active_wake_words"] if entry] == ["okay_nabu"]


async def test_custom_wake_word_hides_the_internal_one_with_the_same_phrase(tmp_path: Path, virtual_audio: object) -> None:
    """Home Assistant gets one wake word per name, and the custom one wins over the internal one."""
    root = copy_wake_words(tmp_path / "wakewords")
    custom = root / "custom" / "microwakeword"
    custom.mkdir(parents=True)
    for suffix in ("json", "tflite"):
        shutil.copy(REPO_DIR / "wakewords" / "internal" / "microwakeword" / f"hey_jarvis.{suffix}", custom)

    with running_lva(tmp_path, "custom-wake-word", ["--wake-word-root-dir", str(root)]) as lva:
        async with home_assistant_of(lva, settle=False) as ha:
            configuration = await ha.client.get_voice_assistant_configuration(10)

    offered = [wake_word for wake_word in configuration.available_wake_words if wake_word.wake_word == "Hey Jarvis"]
    assert [wake_word.id for wake_word in offered] == ["Custom - MWW - Hey Jarvis"]
    assert "Hey Jarvis (OWW)" in [wake_word.wake_word for wake_word in configuration.available_wake_words]


async def test_wake_word_offered_by_home_assistant_is_downloaded(tmp_path: Path, virtual_audio: object) -> None:
    """A wake word Home Assistant offers is listed for download, downloaded when chosen, and LVA reconnects so the list is read again."""
    root = copy_wake_words(tmp_path / "wakewords")
    served = tmp_path / "served"
    external = _offer(served, "e2e_computer", "E2E Computer")
    server = FixtureServer(served)
    server.start()
    try:
        external = _with_url(external, f"{server.base_url}/e2e_computer.json")
        with running_lva(tmp_path, "download", ["--wake-word-root-dir", str(root)]) as lva:
            await _complete_setup(lva)
            async with home_assistant_of(lva) as ha:
                configuration = await ha.client.get_voice_assistant_configuration(10, [external])
                offered = {wake_word.wake_word: wake_word.id for wake_word in configuration.available_wake_words}

                log = lva.log_mark()
                await ha.client.set_voice_assistant_configuration([offered["Download from HA - E2E Computer"]])

                await lva.wait_for_log_line("Wake word names changed by the download", log, timeout=20)
                await wait_until(lambda: ha.connection_lost, 15, "the reconnect after the download")
            async with home_assistant_of(lva, settle=False) as ha:
                names = [wake_word.wake_word for wake_word in (await ha.client.get_voice_assistant_configuration(10)).available_wake_words]
    finally:
        server.stop()

    assert (root / "downloaded" / "microwakeword" / "e2e_computer.tflite").is_file()
    assert "E2E Computer" in names


async def test_failed_download_keeps_lva_working(tmp_path: Path, virtual_audio: object) -> None:
    """A failed download is logged as a warning, leaves no partial file and the rest of the selection becomes active."""
    root = copy_wake_words(tmp_path / "wakewords")
    served = tmp_path / "served"
    external = _offer(served, "e2e_computer", "E2E Computer")
    server = FixtureServer(served)
    server.start()
    try:
        external = _with_url(external, f"{server.base_url}/missing.json")
        with running_lva(tmp_path, "download-failed", ["--wake-word-root-dir", str(root)]) as lva:
            await _complete_setup(lva)
            async with home_assistant_of(lva) as ha:
                configuration = await ha.client.get_voice_assistant_configuration(10, [external])
                offered = {wake_word.wake_word: wake_word.id for wake_word in configuration.available_wake_words}
                log = lva.log_mark()

                await ha.client.set_voice_assistant_configuration([OKAY_NABU, offered["Download from HA - E2E Computer"]])

                await lva.wait_for_log_line("could not be downloaded and stays inactive", log, timeout=20)
                await asyncio.sleep(1.0)
                await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
                await ha.wait_for_start(1, timeout=10)
                ha.run_pipeline("never mind", None, None)
    finally:
        server.stop()

    assert not list((root / "downloaded" / "microwakeword").iterdir())


async def _complete_setup(lva: LvaProcess) -> None:
    """Do the two handshakes after which a new installation no longer reconnects Home Assistant on its own."""
    async with home_assistant_of(lva, settle=False) as ha:
        await ha.client.get_voice_assistant_configuration(10)
        await wait_until(lambda: ha.connection_lost, 15, "the reconnect for the default wake words")
    async with home_assistant_of(lva, settle=False) as ha:
        await ha.client.get_voice_assistant_configuration(10)


async def _activate(ha: FakeHomeAssistant, wake_word_ids: list) -> None:
    await ha.client.set_voice_assistant_configuration(wake_word_ids)
    # The audio thread loads the new models, which then fill their sliding windows
    await asyncio.sleep(2.0)


def _offer(directory: Path, file_id: str, phrase: str) -> VoiceAssistantExternalWakeWord:
    """Write a copy of an internal model under another phrase and describe it like Home Assistant does."""
    source = REPO_DIR / "wakewords" / "internal" / "microwakeword"
    directory.mkdir(parents=True)
    config = json.loads((source / "hey_jarvis.json").read_text(encoding="utf-8"))
    config.update(wake_word=phrase, model=f"{file_id}.tflite")
    (directory / f"{file_id}.json").write_text(json.dumps(config), encoding="utf-8")
    shutil.copy(source / "hey_jarvis.tflite", directory / f"{file_id}.tflite")
    model = (directory / f"{file_id}.tflite").read_bytes()
    values = {"id": file_id, "wake_word": phrase, "trained_languages": ["en"], "model_type": "micro", "model_size": len(model), "model_hash": hashlib.sha256(model).hexdigest(), "url": ""}
    return VoiceAssistantExternalWakeWord.from_dict(values)


def _with_url(external: VoiceAssistantExternalWakeWord, url: str) -> VoiceAssistantExternalWakeWord:
    return VoiceAssistantExternalWakeWord.from_dict({**external.to_dict(), "url": url})
