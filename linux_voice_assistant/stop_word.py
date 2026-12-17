"""Stop-word gating for the audio loop.

The stop word is only acted on while something has requested it (a reply, an
announcement or a ringing timer). Running the model at other times costs a full
inference per audio frame for a result that is discarded, which matters on a
single-core board.

Whoever wants the stop word registers with ``StopWordRequests.request()``, together
with what it does when the word is said, and releases the request when it is done.
The stop word is active as long as at least one request is registered.
"""

import logging
import threading
from typing import TYPE_CHECKING, Callable, Dict, List, Tuple

import numpy as np

if TYPE_CHECKING:
    from .models import ServerState

_LOGGER = logging.getLogger(__name__)


class StopWordRequests:
    """Who currently wants the stop word, and what each of them does when it is said. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._on_stop: Dict[str, Callable[[], None]] = {}

    @property
    def active(self) -> bool:
        """True while at least one owner wants the stop word."""
        with self._lock:
            return bool(self._on_stop)

    def request(self, owner: str, on_stop: Callable[[], None]) -> None:
        """
        Ask for the stop word. A second request of the same owner replaces its handler.
        :param owner: Name of the requester, for example ``timer``.
        :param on_stop: Called when the stop word is said. It releases the request of its owner when it is done.
        """
        with self._lock:
            self._on_stop[owner] = on_stop
            count = len(self._on_stop)
        _LOGGER.debug("Stop word requested by '%s' (%d requester(s))", owner, count)

    def release(self, owner: str) -> None:
        """
        Give the request of an owner back. Does nothing if the owner has none.
        :param owner: Name of the requester that is done.
        """
        with self._lock:
            released = self._on_stop.pop(owner, None) is not None
            count = len(self._on_stop)
        if released:
            _LOGGER.debug("Stop word released by '%s' (%d requester(s) left)", owner, count)

    def handle_detection(self) -> None:
        """Tell every owner that the stop word was said. Each one stops what it requested it for."""
        with self._lock:
            handlers = list(self._on_stop.items())
        _LOGGER.debug("Stop word said, notifying %s", [owner for owner, _ in handlers])
        for owner, on_stop in handlers:
            try:
                on_stop()
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Stop word handler of '%s' failed", owner)


def process_stop_word(state: "ServerState", micro_inputs: List[np.ndarray], running: bool) -> Tuple[bool, bool]:
    """
    Run the stop word for one audio chunk.
    :param state: Server state holding the stop word model, its threshold and the stop word requests.
    :param micro_inputs: Micro frontend features of the current audio chunk.
    :param running: Whether the model was already reset and fed since it became reachable.
    :return: ``(stopped, running)``: whether the stop word was detected, and the new value for ``running``.

    The model keeps its feature and probability windows between invokes, so it is
    reset when it becomes reachable again rather than scoring a stale window as
    if it were current. That is the only user-visible cost: a word said in the
    first fraction of a second of a reply can be missed.
    """
    stop_active = state.stop_word_requests.active
    if stop_active and not running:
        state.stop_word.reset()
    elif not stop_active:
        running = False

    stopped = False
    if stop_active:
        # Apply the configured stop word sensitivity threshold
        state.stop_word.probability_cutoff = state.stop_word_threshold
        for micro_input in micro_inputs:
            prob = state.stop_word.process_streaming_prob(micro_input)
            if prob is not None and prob > state.stop_word_threshold:
                _LOGGER.debug("Stop word '%s' activated (probability %.3f exceeded threshold %.3f)", state.stop_word.wake_word, prob, state.stop_word_threshold)
                stopped = True

    return stopped, stop_active
