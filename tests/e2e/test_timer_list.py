"""LVA's own timer list: counting down, pausing, ringing without Home Assistant, restarts and the merge with Home Assistant (docs/behavior.md, "Timers")."""

# pylint: disable=unused-argument, duplicate-code

import asyncio
import json
import time
from pathlib import Path
from typing import List

from aioesphomeapi import HomeassistantServiceCall, MediaPlayerCommand, VoiceAssistantTimerEventType

from .audio import SpeakerRecorder, play_into_mic
from .fake_ha import FixtureServer
from .instances import home_assistant_of, restart, running_lva
from .lva import LvaProcess
from .music import DUCKED_SHARE, RESTORED_SHARE, music_amplitude, start_music
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"
STARTED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_STARTED
UPDATED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_UPDATED
CANCELLED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED
FINISHED = VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED
RINGS = "Starting timer finished sound"
STOPS = "Stopping timer finished sound"


async def test_timer_rings_when_its_time_is_up(fresh_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """LVA counts a timer down itself and rings it when the time is up, without a finished event of Home Assistant."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        started = time.monotonic()
        ha.timer_event(STARTED, "t1", 4, 4)

        await fresh_lva.wait_for_log_line(RINGS, log, timeout=10)
        assert time.monotonic() - started >= 3.0, "the timer rang before its time was up"
        assert await speaker.wait_for_sound(speaker.mark(), timeout=5), "the timer sound was not played"
        await _stop_by_word(fresh_lva, log)


async def test_paused_and_cancelled_timers_do_not_ring(fresh_lva: LvaProcess) -> None:
    """A paused timer does not count down, and a cancelled timer never rings."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        ha.timer_event(STARTED, "paused", 3, 3)
        ha.client.send_voice_assistant_timer_event(UPDATED, "paused", "e2e timer", 3, 3, False)
        ha.timer_event(STARTED, "cancelled", 3, 3)
        ha.timer_event(CANCELLED, "cancelled", 3, 2)

        await asyncio.sleep(6.0)

        assert RINGS not in fresh_lva.log_since(log)
        ha.timer_event(CANCELLED, "paused", 3, 3)


async def test_cancel_ends_ringing(fresh_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """Cancelling a ringing timer stops its ringing."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        ha.timer_event(FINISHED, "t1", 60, 0)
        await fresh_lva.wait_for_log_line(RINGS, log, timeout=5)

        ha.timer_event(CANCELLED, "t1", 60, 0)

        await fresh_lva.wait_for_log_line(STOPS, log, timeout=5)
        await asyncio.sleep(2.5)
        assert not await speaker.wait_for_sound(speaker.mark(), timeout=2), "the cancelled timer kept ringing"


async def test_stop_word_ends_all_ringing_timers(fresh_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """A second timer that finishes while one rings does not start a second sound, and the stop word ends both."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        ha.timer_event(FINISHED, "first", 60, 0)
        await fresh_lva.wait_for_log_line(RINGS, log, timeout=5)
        ha.timer_event(FINISHED, "second", 60, 0)
        await asyncio.sleep(2.0)
        assert fresh_lva.log_since(log).count(RINGS) == 1

        await _stop_by_word(fresh_lva, log)

        await asyncio.sleep(2.5)
        assert not await speaker.wait_for_sound(speaker.mark(), timeout=2), "a timer kept ringing"


async def test_timers_ring_without_home_assistant(fresh_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """After Home Assistant disconnects, timers keep counting, ring, and the stop word still ends them."""
    async with home_assistant_of(fresh_lva) as ha:
        ha.timer_event(STARTED, "t1", 5, 5)
        await asyncio.sleep(1.0)
        log = fresh_lva.log_mark()

    await fresh_lva.wait_for_log_line(RINGS, log, timeout=10)
    assert await speaker.wait_for_sound(speaker.mark(), timeout=5), "the timer sound was not played"
    await _stop_by_word(fresh_lva, log)


async def test_ringing_timer_keeps_ringing_when_home_assistant_disconnects(fresh_lva: LvaProcess, speaker: SpeakerRecorder) -> None:
    """A timer that rings when the last client disconnects keeps ringing."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        ha.timer_event(FINISHED, "t1", 60, 0)
        await fresh_lva.wait_for_log_line(RINGS, log, timeout=5)

    await asyncio.sleep(2.0)
    assert STOPS not in fresh_lva.log_since(log)
    assert await speaker.wait_for_sound(speaker.mark(), timeout=3), "the timer stopped ringing without Home Assistant"
    await _stop_by_word(fresh_lva, log)


async def test_running_timer_survives_a_restart(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder) -> None:
    """A stored timer still rings after LVA was restarted, and a ringing timer rings again after the next restart."""
    with running_lva(tmp_path, "timer-restart") as lva:
        async with home_assistant_of(lva) as ha:
            ha.timer_event(STARTED, "t1", 8, 8)
            await asyncio.sleep(1.0)

        log = lva.log_mark()
        restart(lva)
        await lva.wait_for_log_line(RINGS, log, timeout=20)
        assert await speaker.wait_for_sound(speaker.mark(), timeout=5), "the stored timer did not ring"

        log = lva.log_mark()
        restart(lva)
        await lva.wait_for_log_line(RINGS, log, timeout=10)
        await _stop_by_word(lva, log)


async def test_timer_list_of_home_assistant_is_merged(fresh_lva: LvaProcess) -> None:
    """After connecting, LVA asks for its timer list. A timer it did not know is taken over and rings, one cancelled there is cancelled."""
    async with home_assistant_of(fresh_lva) as ha:
        log = fresh_lva.log_mark()
        ha.timer_event(STARTED, "known", 5, 5)
        calls: List[HomeassistantServiceCall] = []

        ha.client.subscribe_service_calls(calls.append)
        await wait_until(lambda: any(call.service == "timer_list.get_timers" for call in calls), 10.0, "the timer list request")
        call = next(call for call in calls if call.service == "timer_list.get_timers")
        assert call.wants_response
        timers = [
            {"timer_id": "new", "name": "from Home Assistant", "status": "active", "total_duration": 60, "finishes_at": time.time() + 4},
            {"timer_id": "known", "status": "cancelled", "total_duration": 5},
        ]
        ha.client.send_homeassistant_action_response(call.call_id, True, "", response_data=json.dumps({"timers": timers}).encode())

        await fresh_lva.wait_for_log_line(RINGS, log, timeout=10)
        ha.timer_event(CANCELLED, "new", 60, 0)
        await fresh_lva.wait_for_log_line(STOPS, log, timeout=5)
        await asyncio.sleep(3.0)
        assert fresh_lva.log_since(log).count(RINGS) == 1, "the cancelled timer rang"


async def test_auto_stop_restores_music(tmp_path: Path, virtual_audio: object, speaker: SpeakerRecorder, media_server: FixtureServer) -> None:
    """A ringing timer that nobody stops ends after --timer-max-ring-seconds and the music returns to full volume."""
    with running_lva(tmp_path, "timer-max-ring", ["--timer-max-ring-seconds", "4"]) as lva:
        async with home_assistant_of(lva) as ha:
            normal = await start_music(ha, speaker, media_server)
            log = lva.log_mark()
            ha.timer_event(FINISHED, "t1", 60, 0)
            await lva.wait_for_log_line(RINGS, log, timeout=5)
            await asyncio.sleep(1.5)
            ducked = music_amplitude(speaker)

            await lva.wait_for_log_line("Timer auto-stopped", log, timeout=10)
            await asyncio.sleep(1.5)
            restored = music_amplitude(speaker)
            ha.media_player_command(command=MediaPlayerCommand.STOP)

    assert ducked < normal * DUCKED_SHARE, f"music not ducked: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * RESTORED_SHARE, f"music not restored: {normal:.0f} -> {restored:.0f}"


async def _stop_by_word(lva: LvaProcess, log: int) -> None:
    await asyncio.sleep(0.5)
    await play_into_mic(FIXTURES_DIR / "stop.wav")
    await lva.wait_for_log_line(STOPS, log, timeout=8)
