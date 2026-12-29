"""Version 2 of the peripheral API against a real LVA (docs/peripheral_api/v2.md)."""

# pylint: disable=redefined-outer-name, unused-argument, duplicate-code

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Iterator

import pytest
import websockets
from aioesphomeapi import MediaPlayerCommand, MediaPlayerState, VoiceAssistantEventType, VoiceAssistantTimerEventType

from ..audio import TTS_TONE_HZ, SpeakerRecorder
from ..fake_ha import FakeHomeAssistant, FixtureServer
from ..instances import home_assistant_of, running_lva
from ..lva import LvaProcess
from ..waiting import wait_until
from .v2_client import V2Client

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"
STARTED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_STARTED
CANCELLED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED
FINISHED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED


@dataclass
class Session:
    lva: LvaProcess
    ha: FakeHomeAssistant
    peripheral: V2Client


@pytest.fixture(scope="module")
def v2_lva(virtual_audio: object, tmp_path_factory: pytest.TempPathFactory) -> Iterator[LvaProcess]:
    """An LVA with a marker tone as double press sound, a ringing time of 8 s and remote mute on."""
    args = ["--button-double-press-sound", str(FIXTURES_DIR / "tts_marker.wav"), "--timer-max-ring-seconds", "8", "--enable-remote-mute", "1"]
    with running_lva(tmp_path_factory.mktemp("lva-v2"), "peripheral-v2", args) as process:
        yield process


@pytest.fixture
async def session(v2_lva: LvaProcess) -> AsyncIterator[Session]:
    async with home_assistant_of(v2_lva) as ha:
        peripheral = V2Client()
        await peripheral.connect(v2_lva.peripheral_port)
        try:
            yield Session(v2_lva, ha, peripheral)
        finally:
            await peripheral.disconnect()


async def test_new_client_gets_hello_and_the_whole_status(session: Session) -> None:
    """A new client gets hello and then every status once, in the order of the specification. No entities are created."""
    messages = session.peripheral.messages
    assert messages[0] == {"event": "hello", "data": {"api_version": "v2", "supported_versions": ["v1", "v2"]}}
    assert [message["event"] for message in messages[1:10]] == V2Client.FIRST_STATUS
    status = {message["event"]: message["data"] for message in messages[1:10]}
    assert status["lva_status"] == {"status": "connected"}
    assert status["state"] == {"state": "idle"}
    assert status["mute_status"] == {"status": "unmuted"}
    assert status["timer_status"] == {"status": "idle", "auto_stopped": False}
    assert status["media_player_status"] == {"status": "idle"}
    assert "Button Press" not in [entity.name for entity in session.ha.entities]


async def test_unsupported_version_is_refused(v2_lva: LvaProcess) -> None:
    """A path that is not a supported version is refused."""
    with pytest.raises(websockets.exceptions.InvalidStatus):
        await websockets.connect(f"ws://127.0.0.1:{v2_lva.peripheral_port}/v9")


async def test_conversation_states(session: Session, media_server: FixtureServer) -> None:
    """A conversation started with listening_start goes listening, speech_detected, thinking, tts, idle."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()

    await peripheral.command("listening_start")
    await ha.wait_for_start(1, timeout=10)
    await peripheral.wait_for("state", mark, state="speech_detected")
    ha.run_pipeline("what time is it", "It is noon", f"{media_server.base_url}/tts_marker.wav")
    await peripheral.wait_for("state", mark, state="idle", timeout=20)

    assert peripheral.values("state", "state", mark) == ["listening", "speech_detected", "thinking", "tts", "idle"]


async def test_pipeline_error_is_followed_by_idle(session: Session) -> None:
    """A pipeline error is reported as a state that is followed by idle at once."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    await peripheral.command("listening_start")
    await ha.wait_for_start(1, timeout=10)

    ha.send_error("stt-no-text-recognized", "No text recognized")

    await peripheral.wait_for("state", mark, state="pipeline_error")
    await peripheral.wait_for("state", mark, state="idle", timeout=3)
    states = peripheral.values("state", "state", mark)
    assert states[states.index("pipeline_error") + 1] == "idle", states
    ha.client.send_voice_assistant_event(VoiceAssistantEventType.VOICE_ASSISTANT_RUN_END, None)
    await asyncio.sleep(2.0)


async def test_listening_stop_ends_a_reply(session: Session, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """listening_stop cuts off a spoken reply."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    await peripheral.command("listening_start")
    await ha.wait_for_start(1, timeout=10)
    ha.run_pipeline("tell me a story", "Once upon a time", f"{media_server.base_url}/tts_marker_long.wav")
    await peripheral.wait_for("state", mark, state="tts")
    assert await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=5)

    await peripheral.command("listening_stop")

    await peripheral.wait_for("state", mark, state="idle", timeout=8)
    await asyncio.sleep(0.5)
    assert not await speaker.wait_for_tone(speaker.mark(), TTS_TONE_HZ, timeout=1.5), "the reply kept playing"


async def test_announcements_are_reported(session: Session, media_server: FixtureServer) -> None:
    """A voice announcement and a media player announcement are reported as announce."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    await ha.announce(f"{media_server.base_url}/tts_marker.wav", "Dinner is ready")
    await peripheral.wait_for("state", mark, state="announce")
    await peripheral.wait_for("state", mark, state="idle")

    mark = peripheral.mark()
    ha.media_player_command(url=f"{media_server.base_url}/tts_marker.wav", announcement=True)
    await peripheral.wait_for("state", mark, state="announce")
    await peripheral.wait_for("state", mark, state="idle")
    assert not peripheral.values("media_player_status", "status", mark), "the media player status changed during an announcement"


async def test_mute_commands_and_events(session: Session) -> None:
    """muted_on and muted_off change the Mute switch, listening_start is ignored while muted, and Home Assistant's switch is reported."""
    ha, peripheral = session.ha, session.peripheral
    mute = ha.entity_by_name("Mute").key
    mark = peripheral.mark()

    await peripheral.command("muted_on")
    await peripheral.wait_for("mute_status", mark, status="muted")
    await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="mute switch on")
    await peripheral.command("listening_start")
    await asyncio.sleep(1.5)
    assert not ha.starts
    await peripheral.command("muted_off")
    await peripheral.wait_for("mute_status", mark, status="unmuted")

    mark = peripheral.mark()
    ha.client.switch_command(mute, True)
    await peripheral.wait_for("mute_status", mark, status="muted")
    ha.client.switch_command(mute, False)
    await peripheral.wait_for("mute_status", mark, status="unmuted")


async def test_hardware_mute_shows_on_the_mute_switch_but_not_in_lva(session: Session) -> None:
    """A reported hardware mute turns the Mute switch on in Home Assistant, but not LVA's own mute, and it is off again after the hardware is switched back."""
    ha, peripheral = session.ha, session.peripheral
    mute = ha.entity_by_name("Mute").key
    mark = peripheral.mark()

    await peripheral.event("hardware_mute_type", {"type": "changeable"})
    await peripheral.event("hardware_mute_status", {"status": "muted"})
    await wait_until(lambda: mute in ha.states and ha.states[mute].state is True, description="mute switch on with the hardware mute")

    assert not peripheral.values("mute_status", "status", mark)
    assert not [message for message in peripheral.messages[mark:] if "command" in message]
    await peripheral.event("hardware_mute_status", {"status": "unmuted"})
    await wait_until(lambda: ha.states[mute].state is False, description="mute switch off with the hardware mute")


async def test_volume_commands(session: Session) -> None:
    """The volume commands change the shared volume, which Home Assistant sees, and clamp values outside 0 to 100."""
    ha, peripheral = session.ha, session.peripheral
    player = ha.entity_by_name("Media Player").key

    for command, data, expected in (("volume_set", {"volume": 50}, 50), ("volume_up", None, 55), ("volume_down", None, 50), ("volume_silent", None, 0), ("volume_set", {"volume": 250}, 100)):
        mark = peripheral.mark()
        await peripheral.command(command, data)
        await peripheral.wait_for("volume_status", mark, volume=expected)
        await _wait_for_volume(ha, player, expected)


async def test_media_player_status(session: Session, media_server: FixtureServer) -> None:
    """The music player is reported as playing, silent at volume 0, pause and idle."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    ha.media_player_command(url=f"{media_server.base_url}/music_first.wav")
    await peripheral.wait_for("media_player_status", mark, status="playing")
    await peripheral.command("volume_silent")
    await peripheral.wait_for("media_player_status", mark, status="silent")
    await peripheral.command("volume_set", {"volume": 100})

    ha.media_player_command(command=MediaPlayerCommand.PAUSE)
    await peripheral.wait_for("media_player_status", mark, status="pause")
    ha.media_player_command(command=MediaPlayerCommand.STOP)
    await peripheral.wait_for("media_player_status", mark, status="idle")
    await ha.wait_for_media_state(MediaPlayerState.IDLE)


async def test_button_press_sound_and_invalid_input(session: Session, speaker: SpeakerRecorder) -> None:
    """Invalid input is ignored with the connection kept open, and a double press plays its sound."""
    peripheral = session.peripheral
    await peripheral.send_raw("not json")
    await peripheral.command("no_such_command")
    await peripheral.command("volume_set", {"volume": "loud"})
    mark = speaker.mark()

    await peripheral.command("button_pressed", {"press": "double"})

    assert await speaker.wait_for_tone(mark, TTS_TONE_HZ, timeout=5), "the double press sound was not played"


async def test_timer_status_and_timer_stop(session: Session) -> None:
    """A timer is reported active with its remaining time, ringing, and idle after timer_stop."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    ha.timer_event(STARTED, "v2", 60, 60)
    await peripheral.wait_for("timer_status", mark, status="active")
    await wait_until(lambda: len(peripheral.values("timer_remaining_time", "seconds", mark)) >= 3, 5, "the countdown once a second")
    full = await peripheral.wait_for("timer_full_data_set", mark)
    assert [(timer["id"], timer["status"], timer["total_seconds"]) for timer in full["timers"]] == [("v2", "active", 60)]

    ha.timer_event(FINISHED, "v2", 60, 0)
    await peripheral.wait_for("timer_status", mark, status="ringing")
    mark = peripheral.mark()
    await peripheral.command("timer_stop")

    assert await peripheral.wait_for("timer_status", mark, status="idle") == {"status": "idle", "auto_stopped": False}


async def test_listening_start_silences_a_ringing_timer(session: Session) -> None:
    """listening_start ends a ringing timer and starts listening."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    ha.timer_event(FINISHED, "button", 60, 0)
    await peripheral.wait_for("timer_status", mark, status="ringing")

    await peripheral.command("listening_start")

    await peripheral.wait_for("timer_status", mark, status="idle")
    await ha.wait_for_start(1, timeout=10)
    ha.run_pipeline("never mind", None, None)
    await peripheral.wait_for("state", mark, state="idle", timeout=20)


async def test_auto_stopped_timer_is_flagged(session: Session) -> None:
    """When the last ringing timer ends on its own, timer_status has auto_stopped true."""
    ha, peripheral = session.ha, session.peripheral
    mark = peripheral.mark()
    ha.timer_event(FINISHED, "auto", 60, 0)
    await peripheral.wait_for("timer_status", mark, status="ringing")

    await peripheral.wait_for("timer_status", mark, status="idle", auto_stopped=True, timeout=15)


async def test_lost_home_assistant_is_reported(v2_lva: LvaProcess) -> None:
    """lva_status follows the connection to Home Assistant."""
    peripheral = V2Client()
    async with home_assistant_of(v2_lva, settle=False):
        await asyncio.sleep(0.5)
        await peripheral.connect(v2_lva.peripheral_port)
        mark = peripheral.mark()
    try:
        await peripheral.wait_for("lva_status", mark, status="disconnected")
    finally:
        await peripheral.disconnect()


async def _wait_for_volume(ha: FakeHomeAssistant, player: int, percent: int) -> None:
    await wait_until(lambda: player in ha.states and round(ha.states[player].volume * 100) == percent, description=f"media player volume {percent}")
