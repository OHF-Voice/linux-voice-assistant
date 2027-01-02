"""Unit tests for running LVA as a Voice Incubator satellite."""

import asyncio
import errno
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from linux_voice_assistant.incubator.controls import IncubatorControls
from linux_voice_assistant.incubator.protocol import FrameDecoder, MessageType
from linux_voice_assistant.incubator.runtime import bind_with_retries, run_incubator
from linux_voice_assistant.incubator.satellite import IncubatorSettings
from linux_voice_assistant.peripheral_api import LVAEvent
from tests.unit.conftest import make_state


class TestBindWithRetries:
    async def test_the_first_attempt_is_enough(self):
        start = AsyncMock()
        assert await bind_with_retries(start, 6055, attempts=3, delay=0) is True
        start.assert_awaited_once()

    async def test_a_port_that_is_in_use_is_tried_again(self, caplog):
        start = AsyncMock(side_effect=[OSError(errno.EADDRINUSE, "Address already in use"), OSError(errno.EADDRINUSE, "Address already in use"), None])
        assert await bind_with_retries(start, 6055, attempts=5, delay=0) is True
        assert start.await_count == 3
        assert "address already in use" in caplog.text

    async def test_giving_up(self, caplog):
        start = AsyncMock(side_effect=OSError(errno.EADDRINUSE, "Address already in use"))
        assert await bind_with_retries(start, 6055, attempts=3, delay=0) is False
        assert start.await_count == 3
        assert "All 3 attempts" in caplog.text

    async def test_the_delay_is_waited_between_attempts_only(self):
        start = AsyncMock(side_effect=[OSError(errno.EADDRINUSE, "in use"), None])
        with patch("linux_voice_assistant.incubator.runtime.asyncio.sleep", new=AsyncMock()) as sleep:
            await bind_with_retries(start, 6055, attempts=3, delay=2.5)
        sleep.assert_awaited_once_with(2.5)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def make_peripheral_api():
    api = MagicMock()
    api.start = AsyncMock()
    api.stop = AsyncMock()
    api.emit_event = AsyncMock()
    return api


@pytest.fixture
def discovery():
    with (
        patch("linux_voice_assistant.incubator.runtime.IncubatorZeroconf") as zeroconf_class,
        patch("linux_voice_assistant.incubator.runtime.start_discovery", new_callable=AsyncMock) as esphome_discovery,
    ):
        instance = MagicMock()
        instance.register = AsyncMock()
        instance.close = AsyncMock()
        zeroconf_class.return_value = instance
        esphome_discovery.return_value = MagicMock(close=AsyncMock())
        zeroconf_class.esphome = esphome_discovery
        yield zeroconf_class, instance


async def wait_for(condition, timeout=3.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.01)


async def start_running(state, settings, api, discovery_enabled=True, start_audio=None, esphome_port=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    start_audio = start_audio or MagicMock(return_value=(None, None))
    esphome_port = esphome_port or free_port()
    task = asyncio.create_task(run_incubator(state, settings, esphome_port, discovery_enabled, api, start_audio))
    await wait_for(lambda: state.incubator is not None and state.incubator._server is not None and start_audio.called)
    return task, start_audio


async def stop_running(task):
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class TestRunIncubator:
    async def test_the_app_finds_a_satellite_that_says_hello(self, tmp_path, discovery):
        zeroconf_class, instance = discovery
        state = make_state(tmp_path)
        api = make_peripheral_api()
        task, start_audio = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), api)
        try:
            port = state.incubator._server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            frames = FrameDecoder().feed(await asyncio.wait_for(reader.read(4096), 3))
            assert frames[0].type == MessageType.HELLO and frames[0].json()["name"] == "lva-test"
            writer.close()
            start_audio.assert_called_once_with()
            zeroconf_class.assert_called_once_with("lva-test", "aa:bb:cc:dd:ee:ff", "127.0.0.1", 0)
            instance.register.assert_awaited_once()
        finally:
            await stop_running(task)

    @pytest.mark.usefixtures("discovery")
    async def test_peripherals_hear_starting_then_started(self, tmp_path):
        state = make_state(tmp_path)
        api = make_peripheral_api()
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), api)
        try:
            await wait_for(lambda: api.emit_event.await_count == 2)
            assert [call.args for call in api.emit_event.await_args_list] == [(LVAEvent.LVA_STATUS, {"status": "starting"}), (LVAEvent.LVA_STATUS, {"status": "started"})]
            api.start.assert_awaited_once()
        finally:
            await stop_running(task)

    @pytest.mark.usefixtures("discovery")
    async def test_the_peripheral_api_finds_the_controls_where_it_looks_for_the_connection_to_home_assistant(self, tmp_path):
        state = make_state(tmp_path)
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), make_peripheral_api())
        try:
            assert isinstance(state.satellite, IncubatorControls)
            assert state.satellite.pipeline is state.incubator
        finally:
            await stop_running(task)

    async def test_everything_is_given_back_when_it_ends(self, tmp_path, discovery):
        _, instance = discovery
        state = make_state(tmp_path)
        api = make_peripheral_api()
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), api)
        satellite = state.incubator
        await stop_running(task)
        assert state.incubator is None
        assert state.satellite is None
        assert satellite._server is None
        instance.close.assert_awaited_once()
        api.stop.assert_awaited_once()

    @pytest.mark.usefixtures("discovery")
    async def test_the_watchdog_of_the_microphone_is_cancelled(self, tmp_path):
        state = make_state(tmp_path)
        watchdog = asyncio.get_running_loop().create_future()
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), make_peripheral_api(), start_audio=MagicMock(return_value=(MagicMock(), watchdog)))
        await stop_running(task)
        assert watchdog.cancelled()

    async def test_without_mdns_nothing_is_announced(self, tmp_path, discovery):
        zeroconf_class, _ = discovery
        state = make_state(tmp_path)
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), None, discovery_enabled=False)
        await stop_running(task)
        zeroconf_class.assert_not_called()

    async def test_a_port_that_stays_in_use_ends_the_process(self, tmp_path, discovery):
        zeroconf_class, _ = discovery
        state = make_state(tmp_path)
        api = make_peripheral_api()
        start_audio = MagicMock(return_value=(None, None))
        with patch("linux_voice_assistant.incubator.runtime.bind_with_retries", new=AsyncMock(return_value=False)):
            with pytest.raises(SystemExit) as exit_info:
                await run_incubator(state, IncubatorSettings(port=6055, host="127.0.0.1"), 6053, True, api, start_audio)
        assert exit_info.value.code == 1
        start_audio.assert_not_called()
        zeroconf_class.assert_not_called()
        api.stop.assert_awaited_once()
        assert state.incubator is None


class TestHomeAssistantServer:
    async def test_home_assistant_finds_the_esphome_api_next_to_the_satellite(self, tmp_path, discovery):
        zeroconf_class, _ = discovery
        state = make_state(tmp_path)
        esphome_port = free_port()
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), make_peripheral_api(), esphome_port=esphome_port)
        try:
            _, writer = await asyncio.open_connection("127.0.0.1", esphome_port)
            writer.close()
            zeroconf_class.esphome.assert_awaited_once()
            assert zeroconf_class.esphome.await_args.kwargs["port"] == esphome_port
            assert zeroconf_class.esphome.await_args.kwargs["enabled"] is True
            assert zeroconf_class.esphome.await_args.kwargs["encrypted"] is False
        finally:
            await stop_running(task)

    async def test_the_esphome_server_and_its_announcement_end_with_the_mode(self, tmp_path, discovery):
        zeroconf_class, _ = discovery
        state = make_state(tmp_path)
        esphome_port = free_port()
        task, _ = await start_running(state, IncubatorSettings(port=0, host="127.0.0.1"), make_peripheral_api(), esphome_port=esphome_port)
        await stop_running(task)
        zeroconf_class.esphome.return_value.close.assert_awaited_once()
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", esphome_port)

    async def test_an_esphome_port_that_stays_in_use_ends_the_process_before_audio_starts(self, tmp_path, discovery):
        zeroconf_class, _ = discovery
        state = make_state(tmp_path)
        start_audio = MagicMock(return_value=(None, None))
        with patch("linux_voice_assistant.incubator.runtime.bind_with_retries", new=AsyncMock(return_value=False)) as bind:
            with pytest.raises(SystemExit):
                await run_incubator(state, IncubatorSettings(port=0, host="127.0.0.1"), 6053, True, None, start_audio)
        assert bind.await_count == 1
        start_audio.assert_not_called()
        zeroconf_class.assert_not_called()
