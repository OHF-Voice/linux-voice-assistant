"""Unit tests for the pre-roll buffer of the Voice Incubator mode."""

import threading

import pytest

from linux_voice_assistant.incubator.preroll import PreRollBuffer


class TestPreRollBuffer:
    def test_empty(self):
        buffer = PreRollBuffer(100)
        assert buffer.snapshot() == b""
        assert buffer.size == 0

    def test_keeps_everything_while_below_the_limit(self):
        buffer = PreRollBuffer(100)
        buffer.append(b"a" * 30)
        buffer.append(b"b" * 30)
        assert buffer.snapshot() == b"a" * 30 + b"b" * 30

    def test_snapshot_is_exactly_the_newest_max_bytes(self):
        buffer = PreRollBuffer(100)
        for index in range(10):
            buffer.append(bytes([index]) * 30)
        snapshot = buffer.snapshot()
        assert len(snapshot) == 100
        assert snapshot.endswith(bytes([9]) * 30)
        assert snapshot.startswith(bytes([6]) * 10)

    def test_ends_with_the_last_chunk_that_was_added(self):
        buffer = PreRollBuffer(2048)
        for index in range(100):
            buffer.append(bytes([index]) * 512)
        assert buffer.snapshot()[-512:] == bytes([99]) * 512

    def test_memory_is_bounded(self):
        buffer = PreRollBuffer(1000)
        for _ in range(500):
            buffer.append(bytes(300))
        assert 1000 <= buffer.size < 1300

    def test_a_chunk_bigger_than_the_buffer_keeps_its_tail(self):
        buffer = PreRollBuffer(10)
        buffer.append(bytes(range(25)))
        assert buffer.snapshot() == bytes(range(15, 25))

    def test_empty_chunks_are_ignored(self):
        buffer = PreRollBuffer(10)
        buffer.append(b"")
        assert buffer.size == 0

    def test_clear_forgets_audio_from_before_a_pause(self):
        buffer = PreRollBuffer(100)
        buffer.append(b"x" * 50)
        buffer.clear()
        assert buffer.snapshot() == b""
        assert buffer.size == 0

    def test_a_buffer_of_no_size_keeps_nothing(self):
        buffer = PreRollBuffer(0)
        buffer.append(b"abc")
        buffer.append(b"def")
        assert buffer.snapshot() == b""

    def test_snapshot_does_not_change_what_is_kept(self):
        buffer = PreRollBuffer(100)
        buffer.append(b"x" * 40)
        assert buffer.snapshot() == buffer.snapshot()

    @pytest.mark.parametrize("threads", [4])
    def test_the_audio_thread_and_the_loop_can_use_it_at_the_same_time(self, threads):
        buffer = PreRollBuffer(4096)
        stop = threading.Event()
        errors = []

        def fill():
            try:
                while not stop.is_set():
                    buffer.append(bytes(512))
            except Exception as err:  # pylint: disable=broad-except
                errors.append(err)

        def read():
            try:
                for _ in range(2000):
                    assert len(buffer.snapshot()) <= 4096
                    buffer.clear()
            except Exception as err:  # pylint: disable=broad-except
                errors.append(err)

        workers = [threading.Thread(target=fill) for _ in range(threads - 1)] + [threading.Thread(target=read)]
        for worker in workers:
            worker.start()
        workers[-1].join()
        stop.set()
        for worker in workers[:-1]:
            worker.join()
        assert errors == []
