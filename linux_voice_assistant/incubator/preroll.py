"""The audio from just before a wake word, which the app needs to check the wake word a second time."""

import threading
from collections import deque
from typing import Deque


class PreRollBuffer:
    """
    Keeps the most recent audio, up to a number of bytes, so a call can start with what was said before the detection.

    Thread-safe: the audio thread fills it and takes the snapshot, the event loop clears it when the microphone is muted or the app is gone.
    """

    def __init__(self, max_bytes: int) -> None:
        """
        :param max_bytes: How much audio is kept. Older audio is dropped.
        """
        self._max_bytes = max_bytes
        self._chunks: Deque[bytes] = deque()
        self._size = 0
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        """Bytes of audio kept right now."""
        with self._lock:
            return self._size

    def append(self, chunk: bytes) -> None:
        """
        Add audio. The oldest audio is dropped when more than ``max_bytes`` are kept.
        :param chunk: Raw PCM audio.
        """
        if not chunk:
            return
        with self._lock:
            self._chunks.append(chunk)
            self._size += len(chunk)
            while len(self._chunks) > 1 and self._size - len(self._chunks[0]) >= self._max_bytes:
                self._size -= len(self._chunks.popleft())

    def snapshot(self) -> bytes:
        """The kept audio, at most ``max_bytes`` of the newest, oldest first."""
        with self._lock:
            audio = b"".join(self._chunks)
        return audio[-self._max_bytes :] if self._max_bytes else b""

    def clear(self) -> None:
        """Forget everything, so audio from before a pause is never sent."""
        with self._lock:
            self._chunks.clear()
            self._size = 0
