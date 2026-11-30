"""A Sendspin player next to LVA: how each --sendspin-player-duck-mode ducks it while the assistant listens."""

import asyncio
from pathlib import Path

from .audio import SpeakerRecorder, play_into_mic
from .conftest import SETTLE_SECONDS, SendspinSetup
from .fake_ha import FakeHomeAssistant
from .fake_sendspin import STREAM_TONE_HZ, FakeSendspinStream
from .waiting import wait_until

FIXTURES_DIR = Path(__file__).parent / "fixtures"


async def test_stop_mode_stops_sendspin_while_assistant_listens(sendspin_stop: SendspinSetup) -> None:
    """In stop mode a playing Sendspin player is stopped when the assistant starts listening and started again when the conversation is over."""
    await _converse(sendspin_stop, ducked=["stop"], restored=["stop", "play"])


async def test_duck_mode_lowers_the_sendspin_group_volume_while_assistant_listens(sendspin_duck: SendspinSetup) -> None:
    """In duck mode the group volume of a playing Sendspin player is lowered to 50 % while the assistant listens and restored afterwards."""
    await _converse(sendspin_duck, ducked=["vol 40"], restored=["vol 40", "vol 80"])


async def test_pulse_mode_lowers_the_sendspin_stream_while_assistant_listens(sendspin_pulse: SendspinSetup, speaker: SpeakerRecorder) -> None:
    """In pulse mode (the default) the stream of a playing Sendspin player is lowered in the sound server while the assistant listens and restored afterwards, without a command to its group."""
    stream = FakeSendspinStream()
    stream.start()
    try:
        ha = await _connect(sendspin_pulse)
        try:
            assert await speaker.wait_for_tone(speaker.mark(), STREAM_TONE_HZ, timeout=5), "the stream of the Sendspin player is not heard"
            await asyncio.sleep(1.0)
            normal = speaker.recent_amplitude(STREAM_TONE_HZ)

            log = sendspin_pulse.lva.log_mark()
            await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
            await ha.wait_for_start(1, timeout=10)
            await sendspin_pulse.lva.wait_for_log_line("(ducking requested)", log, timeout=5)
            await asyncio.sleep(1.0)
            ducked = speaker.recent_amplitude(STREAM_TONE_HZ)

            ha.run_pipeline("never mind", None, None)
            await sendspin_pulse.lva.wait_for_log_line("TTS response finished", log)
            await sendspin_pulse.lva.wait_for_log_line("(ducking ended)", log, timeout=5)
            await asyncio.sleep(1.0)
            restored = speaker.recent_amplitude(STREAM_TONE_HZ)
        finally:
            await ha.disconnect()
    finally:
        stream.stop()

    assert normal > 1000
    # PulseAudio volumes are cubic: 50 % volume is 0.5³ = 0.125 of the amplitude. The stream keeps playing, so the tone stays audible.
    assert normal * 0.05 < ducked < normal * 0.5, f"stream not lowered to 50 %: {normal:.0f} -> {ducked:.0f}"
    assert restored > normal * 0.85, f"stream not restored: {normal:.0f} -> {restored:.0f}"
    assert not sendspin_pulse.player.commands(), f"commands sent to the Sendspin group: {sendspin_pulse.player.commands()}"


async def test_pulse_mode_without_a_stream_ducks_nothing(sendspin_pulse: SendspinSetup) -> None:
    """In pulse mode a playing Sendspin player without a stream in the sound server is not ducked: LVA logs an error and does not switch to another duck mode."""
    ha = await _connect(sendspin_pulse)
    try:
        log = sendspin_pulse.lva.log_mark()
        commands_before = sendspin_pulse.player.commands()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        await sendspin_pulse.lva.wait_for_log_line("Cannot duck: no stream of sendspin-cli found in the sound server", log, timeout=5)

        ha.run_pipeline("never mind", None, None)
        await sendspin_pulse.lva.wait_for_log_line("TTS response finished", log)
        await asyncio.sleep(1.0)
        assert sendspin_pulse.player.commands() == commands_before, f"commands sent to the Sendspin group: {sendspin_pulse.player.commands()}"
    finally:
        await ha.disconnect()


async def _converse(setup: SendspinSetup, ducked: list, restored: list) -> None:
    """Wake LVA, check the commands sent to the player while it listens and after the conversation."""
    ha = await _connect(setup)
    try:
        await wait_until(lambda: setup.player.volume == 80 and not setup.player.commands(), timeout=1, description="no command before the wake word")

        log = setup.lva.log_mark()
        await play_into_mic(FIXTURES_DIR / "okay_nabu.wav")
        await ha.wait_for_start(1, timeout=10)
        await wait_until(lambda: setup.player.commands() == ducked, timeout=5, description=f"{ducked} while the assistant listens, got {setup.player.commands()}")

        ha.run_pipeline("never mind", None, None)
        await setup.lva.wait_for_log_line("TTS response finished", log)
        await wait_until(lambda: setup.player.commands() == restored, timeout=5, description=f"{restored} after the conversation, got {setup.player.commands()}")
    finally:
        await ha.disconnect()


async def _connect(setup: SendspinSetup) -> FakeHomeAssistant:
    """Connect a fake Home Assistant and wait until LVA has read the status of the player and the wake word refractory period is over."""
    ha = FakeHomeAssistant()
    await ha.connect(setup.lva.api_port)
    await asyncio.sleep(SETTLE_SECONDS)
    await wait_until(lambda: setup.player.polled, timeout=10, description="LVA reading the status of the Sendspin player")
    return ha
