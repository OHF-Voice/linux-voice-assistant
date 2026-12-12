"""The list of voice timers that LVA keeps on its own.

Home Assistant keeps the timers of a device in a ``timer_list`` entity and tells the satellite about every change, but only while it is
connected. LVA keeps its own list with the same statuses, so a timer still rings while Home Assistant is offline and survives a restart
of LVA. The functions take the timers and the clock as parameters and return the result. They start no threads and do no I/O.
``TimerList`` holds the current timers. ``TimerAlarm`` carries the list out: it plays the timer sound on repeat on the alarm player, ducks
the music, requests the stop word, sends the timer events of the peripheral API and stores the list. It lives in ``ServerState``, so timers
count down and ring whether Home Assistant is connected or not. ``TimerSync`` reads the timer list that Home Assistant answers a request with.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple

from aioesphomeapi.api_pb2 import HomeassistantActionRequest  # type: ignore[attr-defined]  # pylint: disable=no-name-in-module
from aioesphomeapi.model import VoiceAssistantTimerEventType

if TYPE_CHECKING:
    from .models import ServerState
    from .peripheral_api import LVAEvent

_LOGGER = logging.getLogger(__name__)

_STOP_WORD_OWNER = "timer"

ARCHIVE_SECONDS = 7 * 24 * 60 * 60
COUNTDOWN_INTERVAL_SECONDS = 1.0
SOUND_PAUSE_SECONDS = 1.0
GET_TIMERS_ACTION = "timer_list.get_timers"
# Id of the timer that the "Timer ringing" switch adds. Home Assistant gives its timers other ids (hex strings).
SWITCH_TIMER_ID = "0"
GET_TIMERS_TIMEOUT_SECONDS = 10.0
_DURATION_TEXT = re.compile(r"^(?:(\d+)\s+days?,\s*)?(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")


class TimerStatus(str, Enum):
    """Status of a timer, with the values of the Home Assistant ``timer_list`` entity."""

    ACTIVE = "active"
    PAUSED = "paused"
    FINISHED = "finished"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class Timer:
    """
    One timer of the list. All times are wall-clock seconds on the clock the caller passes as ``now``.

    ``finishes_at`` is set only while ``active``, ``paused_remaining`` only while ``paused``, ``ended_at`` once it is ``finished`` or
    ``cancelled``. ``ringing_since`` is only known locally: it is set while the timer rings.
    """

    timer_id: str
    name: str
    total_seconds: int
    status: TimerStatus
    changed_at: float
    finishes_at: Optional[float] = None
    paused_remaining: Optional[float] = None
    ended_at: Optional[float] = None
    ringing_since: Optional[float] = None

    @property
    def ringing(self) -> bool:
        """True while the timer rings."""
        return self.ringing_since is not None


@dataclass(frozen=True)
class TimerEvent:
    """A timer event of Home Assistant (``VoiceAssistantTimerEventResponse``)."""

    event_type: VoiceAssistantTimerEventType
    timer_id: str
    name: str
    total_seconds: int
    seconds_left: int
    is_active: bool


def apply_timer_event(timers: Mapping[str, Timer], event: TimerEvent, now: float) -> Dict[str, Timer]:
    """
    Apply a timer event of Home Assistant to the timers.
    :param timers: The timers before the event, by timer id.
    :param event: The event.
    :param now: Current time.
    :return: The timers after the event.

    ``started`` and ``updated`` set the end time from the seconds left, ``updated`` with ``is_active`` false pauses the timer. ``cancelled``
    ends it silently. ``finished`` makes it due now, so the countdown rings it, unless it is ``finished`` already (ringing or not, Home
    Assistant sends ``finished`` once per timer). Unknown timers are added, except by ``cancelled``.
    """
    updated = dict(timers)
    current = timers.get(event.timer_id)
    event_type = event.event_type

    if event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED:
        if current is None:
            _LOGGER.debug("Timer '%s' cancelled, but it is not in the list", event.timer_id)
            return updated
        updated[event.timer_id] = _cancelled(current, now)
        _LOGGER.debug("Timer '%s' (%s) cancelled", event.timer_id, event.name)
        return updated

    if event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_FINISHED:
        if current is not None and current.ringing:
            _LOGGER.debug("Timer '%s' (%s) finished, but it rings already", event.timer_id, event.name)
            return updated
        if current is not None and current.status == TimerStatus.FINISHED:
            _LOGGER.debug("Timer '%s' (%s) finished, but it finished already, it does not ring again", event.timer_id, event.name)
            return updated
        updated[event.timer_id] = _active(event, finishes_at=now, now=now)
        _LOGGER.debug("Timer '%s' (%s) finished in Home Assistant, it is due now", event.timer_id, event.name)
        return updated

    if event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_UPDATED and not event.is_active:
        updated[event.timer_id] = Timer(event.timer_id, event.name, event.total_seconds, TimerStatus.PAUSED, now, paused_remaining=float(event.seconds_left))
        _LOGGER.debug("Timer '%s' (%s) paused with %d s left", event.timer_id, event.name, event.seconds_left)
        return updated

    updated[event.timer_id] = _active(event, finishes_at=now + event.seconds_left, now=now)
    _LOGGER.debug("Timer '%s' (%s) %s, finishes in %d s", event.timer_id, event.name, "started" if current is None else "updated", event.seconds_left)
    return updated


def due_timers(timers: Mapping[str, Timer], now: float) -> Tuple[str, ...]:
    """
    Find the timers whose time is up.
    :param timers: The timers by timer id.
    :param now: Current time.
    :return: Ids of the ``active`` timers whose end time has passed, the earliest first.
    """
    due = [timer for timer in timers.values() if timer.status == TimerStatus.ACTIVE and timer.finishes_at is not None and timer.finishes_at <= now]
    return tuple(timer.timer_id for timer in sorted(due, key=lambda timer: timer.finishes_at or 0.0))


def start_ringing(timers: Mapping[str, Timer], timer_ids: Iterable[str], now: float) -> Dict[str, Timer]:
    """
    Mark timers as ringing.
    :param timers: The timers by timer id.
    :param timer_ids: The timers that start ringing. Unknown ids are skipped.
    :param now: Current time, stored as the start of the ringing and as the end of the timer.
    :return: The timers, the given ones ``finished`` and ringing.
    """
    updated = dict(timers)
    for timer_id in timer_ids:
        timer = timers.get(timer_id)
        if timer is None:
            continue
        updated[timer_id] = replace(timer, status=TimerStatus.FINISHED, finishes_at=None, paused_remaining=None, ended_at=now, ringing_since=now, changed_at=now)
        _LOGGER.debug("Timer '%s' (%s) starts ringing", timer_id, timer.name)
    return updated


def add_switch_timer(timers: Mapping[str, Timer], now: float) -> Dict[str, Timer]:
    """
    Add the timer of the "Timer ringing" switch, due now, so the countdown rings it like any other timer.
    :param timers: The timers by timer id.
    :param now: Current time, stored as the end time of the timer.
    :return: The timers with the timer ``SWITCH_TIMER_ID``. An earlier timer with that id is replaced.
    """
    updated = dict(timers)
    updated[SWITCH_TIMER_ID] = Timer(SWITCH_TIMER_ID, "", 0, TimerStatus.ACTIVE, now, finishes_at=now)
    _LOGGER.debug("Timer '%s' added by the Timer ringing switch, it is due now", SWITCH_TIMER_ID)
    return updated


def ringing_timers(timers: Mapping[str, Timer]) -> Tuple[str, ...]:
    """
    Find the timers that ring.
    :param timers: The timers by timer id.
    :return: Ids of the ringing timers, the one that rings longest first.
    """
    ringing = [timer for timer in timers.values() if timer.ringing]
    return tuple(timer.timer_id for timer in sorted(ringing, key=lambda timer: timer.ringing_since or 0.0))


def stop_ringing(timers: Mapping[str, Timer], timer_ids: Iterable[str], now: float) -> Dict[str, Timer]:
    """
    End the ringing of timers. They stay ``finished`` and never ring again.
    :param timers: The timers by timer id.
    :param timer_ids: The timers whose ringing ends. Ids that are unknown or do not ring are skipped.
    :param now: Current time.
    :return: The timers after the ringing ended.
    """
    updated = dict(timers)
    for timer_id in timer_ids:
        timer = timers.get(timer_id)
        if timer is None or not timer.ringing:
            continue
        updated[timer_id] = replace(timer, ringing_since=None, changed_at=now)
        _LOGGER.debug("Timer '%s' (%s) stops ringing after %.1f s", timer_id, timer.name, now - (timer.ringing_since or now))
    return updated


def auto_stopped_timers(timers: Mapping[str, Timer], now: float, max_ring_seconds: float) -> Tuple[str, ...]:
    """
    Find the timers that have rung long enough.
    :param timers: The timers by timer id.
    :param now: Current time.
    :param max_ring_seconds: How long a timer rings at most, counted from the start of its ringing. 0 (or less) means no limit.
    :return: Ids of the ringing timers that started ringing at least ``max_ring_seconds`` ago, none if there is no limit.
    """
    if max_ring_seconds <= 0:
        return ()
    stopped = []
    for timer_id in ringing_timers(timers):
        rung = now - (timers[timer_id].ringing_since or now)
        if rung >= max_ring_seconds:
            _LOGGER.debug("Timer '%s' rang for %.1f s, stopping it on its own (limit %.1f s)", timer_id, rung, max_ring_seconds)
            stopped.append(timer_id)
    return tuple(stopped)


def restart_ringing(timers: Mapping[str, Timer], now: float) -> Dict[str, Timer]:
    """
    Let the timers that rang before a restart of LVA ring again for the full time.
    :param timers: The timers as they were stored.
    :param now: Current time, stored as the new start of the ringing.
    :return: The timers, the ringing ones with their ringing starting now.
    """
    updated = dict(timers)
    for timer_id in ringing_timers(timers):
        updated[timer_id] = replace(timers[timer_id], ringing_since=now, changed_at=now)
        _LOGGER.debug("Timer '%s' rang before the restart, it rings again", timer_id)
    return updated


def merge_timers(local: Mapping[str, Timer], remote: Iterable[Timer], now: float) -> Dict[str, Timer]:
    """
    Merge the timer list of Home Assistant into the local one.
    :param local: The local timers by timer id.
    :param remote: The timers Home Assistant reports.
    :param now: Current time.
    :return: The merged timers.

    A remote ``active`` or ``paused`` timer is taken over with its values. A remote ``finished`` timer that runs locally becomes due, so the
    countdown rings it. A remote ``cancelled`` timer is cancelled locally. Remote ``finished`` or ``cancelled`` timers that are not local are
    ignored. Local timers that Home Assistant does not report are kept, because Home Assistant loses its timers on a restart.
    """
    merged = dict(local)
    for theirs in remote:
        ours = local.get(theirs.timer_id)
        result = _merged_timer(ours, theirs, now)
        if result is None or result == ours:
            continue
        merged[theirs.timer_id] = result
        _LOGGER.debug("Timer '%s' (%s) merged from Home Assistant: %s", theirs.timer_id, theirs.name, result.status.value)
    return merged


def cleanup_timers(timers: Mapping[str, Timer], now: float, known_to_home_assistant: Optional[Set[str]]) -> Dict[str, Timer]:
    """
    Delete timers that are no longer needed.
    :param timers: The timers by timer id.
    :param now: Current time.
    :param known_to_home_assistant: Ids in the last timer list of Home Assistant, None if there is none.
    :return: The timers without ``finished`` or ``cancelled`` timers that ended more than 7 days ago, and without ``paused`` timers that
        Home Assistant does not know and that have not changed for 7 days. Ringing timers are kept.
    """
    kept = {}
    known = known_to_home_assistant or set()
    for timer_id, timer in timers.items():
        if timer.status in (TimerStatus.FINISHED, TimerStatus.CANCELLED) and not timer.ringing and now - (timer.ended_at or now) > ARCHIVE_SECONDS:
            _LOGGER.debug("Timer '%s' (%s) deleted, it ended %.0f s ago (limit %d s)", timer_id, timer.name, now - (timer.ended_at or now), ARCHIVE_SECONDS)
            continue
        if timer.status == TimerStatus.PAUSED and timer_id not in known and now - timer.changed_at > ARCHIVE_SECONDS:
            _LOGGER.info("Paused timer '%s' (%s) deleted, Home Assistant does not know it and it did not change for %.0f s", timer_id, timer.name, now - timer.changed_at)
            continue
        kept[timer_id] = timer
    return kept


def display_timer(timers: Mapping[str, Timer]) -> Optional[Timer]:
    """
    Choose the timer to show.
    :param timers: The timers by timer id.
    :return: The ringing timer that rings longest, else the ``active`` timer that ends first, else the ``paused`` timer with the least
        time left, else None.
    """
    ringing = ringing_timers(timers)
    if ringing:
        return timers[ringing[0]]
    active = [timer for timer in timers.values() if timer.status == TimerStatus.ACTIVE and timer.finishes_at is not None]
    if active:
        return min(active, key=lambda timer: timer.finishes_at or 0.0)
    paused = [timer for timer in timers.values() if timer.status == TimerStatus.PAUSED]
    if paused:
        return min(paused, key=lambda timer: timer.paused_remaining or 0.0)
    return None


def timers_to_dicts(timers: Mapping[str, Timer]) -> List[Dict[str, Any]]:
    """
    Convert the timers for ``preferences.json``.
    :param timers: The timers by timer id.
    """
    return [{**asdict(timer), "status": timer.status.value} for timer in timers.values()]


def timers_from_dicts(items: Iterable[Mapping[str, Any]]) -> Dict[str, Timer]:
    """
    Read the timers stored in ``preferences.json``.
    :param items: The stored timers.
    :return: The timers by timer id. An entry that cannot be read is skipped with a warning.
    """
    timers = {}
    for item in items:
        try:
            timer = Timer(**{**item, "status": TimerStatus(item["status"])})
        except (KeyError, TypeError, ValueError) as error:
            _LOGGER.warning("Ignoring stored timer that cannot be read (%s): %s", error, item)
            continue
        timers[timer.timer_id] = timer
    return timers


class TimerList:
    """
    Holds the current timers. Safe to use from several threads.

    Every method that changes the list returns True if it changed, so the caller knows when to store it.
    """

    def __init__(self, timers: Optional[Mapping[str, Timer]] = None) -> None:
        """
        :param timers: The timers to start with, by timer id.
        """
        self._timers: Dict[str, Timer] = dict(timers or {})
        self._lock = threading.Lock()

    @classmethod
    def from_dicts(cls, items: Iterable[Mapping[str, Any]]) -> "TimerList":
        """
        Build the list from the timers stored in ``preferences.json``.
        :param items: The stored timers.
        """
        return cls(timers_from_dicts(items))

    @property
    def timers(self) -> Dict[str, Timer]:
        """A copy of the timers by timer id."""
        with self._lock:
            return dict(self._timers)

    def to_dicts(self) -> List[Dict[str, Any]]:
        """The timers for ``preferences.json``."""
        return timers_to_dicts(self.timers)

    def apply_event(self, event: TimerEvent, now: float) -> bool:
        """
        Apply a timer event of Home Assistant, see ``apply_timer_event()``.
        :param event: The event.
        :param now: Current time.
        """
        with self._lock:
            return self._update(apply_timer_event(self._timers, event, now))

    def due_timers(self, now: float) -> Tuple[str, ...]:
        """
        Ids of the ``active`` timers whose end time has passed, the earliest first.
        :param now: Current time.
        """
        return due_timers(self.timers, now)

    def start_ringing(self, timer_ids: Iterable[str], now: float) -> bool:
        """
        Mark timers as ringing and ``finished``.
        :param timer_ids: The timers that start ringing.
        :param now: Current time.
        """
        with self._lock:
            return self._update(start_ringing(self._timers, timer_ids, now))

    def add_switch_timer(self, now: float) -> bool:
        """
        Add the timer of the "Timer ringing" switch, due now, see ``add_switch_timer()``.
        :param now: Current time.
        """
        with self._lock:
            return self._update(add_switch_timer(self._timers, now))

    def ringing_timers(self) -> Tuple[str, ...]:
        """Ids of the ringing timers, the one that rings longest first."""
        return ringing_timers(self.timers)

    def stop_ringing(self, now: float, timer_ids: Optional[Iterable[str]] = None) -> bool:
        """
        End the ringing of timers.
        :param now: Current time.
        :param timer_ids: The timers whose ringing ends. None ends the ringing of all timers.
        """
        with self._lock:
            ids = ringing_timers(self._timers) if timer_ids is None else timer_ids
            return self._update(stop_ringing(self._timers, ids, now))

    def auto_stopped_timers(self, now: float, max_ring_seconds: float) -> Tuple[str, ...]:
        """
        Ids of the ringing timers that started ringing at least ``max_ring_seconds`` ago.
        :param now: Current time.
        :param max_ring_seconds: How long a timer rings at most.
        """
        return auto_stopped_timers(self.timers, now, max_ring_seconds)

    def restart_ringing(self, now: float) -> bool:
        """
        Let the timers that rang before a restart of LVA ring again for the full time.
        :param now: Current time.
        """
        with self._lock:
            return self._update(restart_ringing(self._timers, now))

    def merge(self, remote: Iterable[Timer], now: float) -> bool:
        """
        Merge the timer list of Home Assistant, see ``merge_timers()``.
        :param remote: The timers Home Assistant reports.
        :param now: Current time.
        """
        with self._lock:
            return self._update(merge_timers(self._timers, remote, now))

    def cleanup(self, now: float, known_to_home_assistant: Optional[Set[str]]) -> bool:
        """
        Delete timers that are no longer needed, see ``cleanup_timers()``.
        :param now: Current time.
        :param known_to_home_assistant: Ids in the last timer list of Home Assistant, None if there is none.
        """
        with self._lock:
            return self._update(cleanup_timers(self._timers, now, known_to_home_assistant))

    def display_timer(self) -> Optional[Timer]:
        """The timer to show, see ``display_timer()``."""
        return display_timer(self.timers)

    def _update(self, timers: Dict[str, Timer]) -> bool:
        if timers == self._timers:
            return False
        self._timers = timers
        return True


class TimerAlarm:
    """
    Rings the timers of ``state.timers``. Safe to use from several threads.

    ``run_countdown()`` checks the list once a second. Events of Home Assistant go through ``handle_event()``, everything that stops a
    ringing timer (stop word, wake word, buttons, peripherals) calls ``stop_ringing()``.
    """

    def __init__(self, state: "ServerState", clock: Optional[Callable[[], float]] = None) -> None:
        """
        :param state: The server state with the timer list, the players and the peripheral API.
        :param clock: Wall clock in seconds that the times in the timer list are measured on. None uses the time of Home Assistant: the
            own clock plus ``state.home_assistant_time_offset``.
        """
        # Imported here because peripheral_api imports this module
        from .peripheral_api import LVAEvent  # pylint: disable=import-outside-toplevel

        self._events = LVAEvent
        self._state = state
        self._clock = clock or (lambda: time.time() + state.home_assistant_time_offset)
        self._lock = threading.RLock()
        self._ringing = False
        # Each ringing gets its own round, so a sound repeat that is still pending from an earlier ringing does not play.
        self._round = 0

    @property
    def ringing(self) -> bool:
        """True while at least one timer rings."""
        return self._ringing

    def add_switch_timer(self) -> bool:
        """
        Add a timer that is due now (id ``SWITCH_TIMER_ID``), for the "Timer ringing" switch. It rings, stops and auto-stops like any other timer.
        :return: True if the timer was added, False if a timer rings already.
        """
        with self._lock:
            if self._ringing:
                _LOGGER.debug("Timer ringing switch turned on, but a timer rings already")
                return False
            now = self.now()
            if self._state.timers.add_switch_timer(now):
                self._state.persist_timers()
            self._update(now, report_idle=False)
            return True

    def now(self) -> float:
        """Current time on the clock of the timer list."""
        return self._clock()

    def handle_event(self, event: TimerEvent) -> None:
        """
        Apply a timer event of Home Assistant and tell the peripherals.
        :param event: The event.
        """
        with self._lock:
            now = self.now()
            if self._state.timers.apply_event(event, now):
                self._state.persist_timers()
            self._update(now, report_idle=False)
            self._report_event(event, now)

    def merge(self, remote: List[Timer]) -> None:
        """
        Merge the timer list of Home Assistant, ring the timers that became due and tell the peripherals.
        :param remote: The timers Home Assistant reports.
        """
        with self._lock:
            now = self.now()
            changed = self._state.timers.merge(remote, now)
            if changed:
                self._state.persist_timers()
            self._update(now, report_idle=True)
            if not changed:
                return
            shown = self._state.timers.display_timer()
            if shown is not None and not self._ringing:
                self._emit(self._events.TIMER_TICKING, _event_data(shown, now))
            api = self._state.peripheral_api
            if api is not None:
                api.refresh_status_sync()

    def tick(self) -> None:
        """Ring the timers whose time is up, stop the ones that rang long enough and delete old ones."""
        with self._lock:
            self._update(self.now(), report_idle=True)

    def stop_ringing(self, report_idle: bool = True) -> bool:
        """
        Stop all ringing timers. A timer that finishes later rings again.
        :param report_idle: Send ``idle`` to the peripherals. False if the caller goes on with an interaction of its own.
        :return: True if a timer rang.
        """
        with self._lock:
            if not self._ringing:
                return False
            if self._state.timers.stop_ringing(self.now()):
                self._state.persist_timers()
            self._end_ringing(report_idle)
            return True

    def restore(self) -> None:
        """After a start of LVA, let the timers that rang before ring again for the full time."""
        with self._lock:
            now = self.now()
            if not self._state.timers.restart_ringing(now):
                return
            self._state.persist_timers()
            for timer_id in self._state.timers.ringing_timers():
                self._emit(self._events.TIMER_RINGING, _event_data(self._state.timers.timers[timer_id], now))
            self._start_ringing()

    async def run_countdown(self) -> None:
        """Restore the ringing of a previous run, then check the timer list once a second until cancelled."""
        self.restore()
        while True:
            try:
                self.tick()
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected error in the timer countdown")
            await asyncio.sleep(COUNTDOWN_INTERVAL_SECONDS)

    def _update(self, now: float, report_idle: bool) -> None:
        timers = self._state.timers
        changed = False

        due = timers.due_timers(now)
        if due:
            changed |= timers.start_ringing(due, now)
            for timer_id in due:
                self._emit(self._events.TIMER_RINGING, _event_data(timers.timers[timer_id], now))

        auto_stopped = timers.auto_stopped_timers(now, self._state.timer_max_ring_seconds)
        if auto_stopped:
            rung = {timer_id: now - (timers.timers[timer_id].ringing_since or now) for timer_id in auto_stopped}
            changed |= timers.stop_ringing(now, auto_stopped)
            for timer_id, seconds in rung.items():
                _LOGGER.info("Timer auto-stopped after %.0f seconds (max=%.0f)", seconds, self._state.timer_max_ring_seconds)
                self._emit(self._events.TIMER_AUTO_STOPPED, {"seconds": round(seconds)})

        changed |= timers.cleanup(now, self._state.timer_sync.known_timer_ids)
        if changed:
            self._state.persist_timers()

        ringing = bool(timers.ringing_timers())
        if ringing and not self._ringing:
            self._start_ringing()
        elif not ringing and self._ringing:
            self._end_ringing(report_idle=report_idle or bool(auto_stopped))

    def _report_event(self, event: TimerEvent, now: float) -> None:
        data = {"id": event.timer_id, "name": event.name, "total_seconds": event.total_seconds, "seconds_left": event.seconds_left}
        if event.event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_STARTED:
            self._emit(self._events.TIMER_TICKING, data)
        elif event.event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_UPDATED:
            self._emit(self._events.TIMER_UPDATED, data)
        elif event.event_type == VoiceAssistantTimerEventType.VOICE_ASSISTANT_TIMER_CANCELLED:
            # Report the cancel as a zeroed update. Every shipped peripheral already reads `seconds_left` from `timer_updated`, and none of
            # them treats zero as "ringing", that is `timer_ringing`, so the countdown clears without any peripheral having to learn a
            # new event.
            self._emit(self._events.TIMER_UPDATED, {**data, "seconds_left": 0})
            if self._ringing:
                return
            shown = self._state.timers.display_timer()
            if shown is None:
                self._emit(self._events.IDLE)
            else:
                _LOGGER.debug("Timer '%s' cancelled, timer '%s' still runs", event.timer_id, shown.timer_id)
                self._emit(self._events.TIMER_TICKING, _event_data(shown, now))

    def _start_ringing(self) -> None:
        _LOGGER.debug("Starting timer finished sound")
        self._ringing = True
        self._round += 1
        self._state.stop_word_requests.request(_STOP_WORD_OWNER, self._stop_for_stop_word)
        self._state.ducking.duck(owner="timer")
        self._play_sound(self._round)
        self._report_ringing_to_home_assistant()

    def _end_ringing(self, report_idle: bool) -> None:
        _LOGGER.debug("Stopping timer finished sound")
        self._ringing = False
        self._round += 1
        self._state.stop_word_requests.release(_STOP_WORD_OWNER)
        self._state.alarm_player.stop()
        self._state.ducking.unduck(owner="timer")
        self._report_ringing_to_home_assistant()
        if report_idle:
            self._emit(self._events.IDLE)

    def _report_ringing_to_home_assistant(self) -> None:
        """Send the state of the "Timer ringing" switch to every connected client."""
        entity = self._state.timer_ringing_entity
        if entity is None:
            return
        entity.sync_with_state()
        self._state.broadcast([entity.state_message()])

    def _play_sound(self, sound_round: int) -> None:
        with self._lock:
            if not self._ringing or sound_round != self._round:
                return
            self._state.alarm_player.play(self._state.timer_finished_sound, done_callback=lambda: self._repeat_sound(sound_round))

    def _repeat_sound(self, sound_round: int) -> None:
        # Runs on a thread of the player or the caller of stop(), so the pause must not block it.
        repeat = threading.Timer(SOUND_PAUSE_SECONDS, self._play_sound, args=(sound_round,))
        repeat.daemon = True
        repeat.start()

    def _stop_for_stop_word(self) -> None:
        self.stop_ringing()

    def _emit(self, event: LVAEvent, data: Optional[Dict[str, Any]] = None) -> None:
        api = self._state.peripheral_api
        if api is not None:
            api.emit_event_sync(event, data)


class TimerSync:
    """
    Reads the timer list of Home Assistant and keeps track of the requests for it. Safe to use from the event loop only.

    Home Assistant sends no timer list when a device connects, and drops the timer events while it is disconnected. So LVA asks for the list
    with the action ``timer_list.get_timers`` after every connect and merges it into its own (``merge_timers()``). Home Assistant answers a
    device with the timers of that device only. The format of the answer is not fixed in the specification yet, so it is read tolerantly:
    times as ISO 8601 text or as seconds since the epoch, durations as seconds, ``HH:MM:SS`` or a dict of days, hours, minutes and seconds.

    The caller sends the request that ``start_request()`` returns the id for and passes the answer to ``handle_response()``. If no answer
    arrives in time, it calls ``give_up()``. The class sends nothing itself.
    """

    def __init__(self) -> None:
        self._last_call_id = 0
        self._pending: Optional[int] = None
        self._hint_logged = False
        self.known_timer_ids: Optional[Set[str]] = None

    def start_request(self) -> int:
        """Return the id for a new request. An answer to an earlier request is ignored from now on."""
        self._last_call_id += 1
        self._pending = self._last_call_id
        _LOGGER.debug("Asking Home Assistant for its timer list (call %d)", self._pending)
        return self._pending

    def handle_response(self, call_id: int, success: bool, error_message: str, response_data: bytes, now: float) -> Optional[List[Timer]]:
        """
        Take the answer of Home Assistant to a request.
        :param call_id: Id of the request the answer belongs to.
        :param success: Whether Home Assistant could perform the action.
        :param error_message: Why it could not.
        :param response_data: The answer, JSON.
        :param now: Current time on the clock of the timer list.
        :return: The timers of Home Assistant to merge, or None if the answer belongs to no open request or carries no list.
        """
        if call_id != self._pending:
            _LOGGER.debug("Ignoring the answer of Home Assistant to call %d, the open call is %s", call_id, self._pending)
            return None
        self._pending = None
        if not success:
            self._log_hint(f"Home Assistant could not perform {GET_TIMERS_ACTION}: {error_message or 'no reason given'}")
            return None
        timers = self.parse_timer_list(response_data, now)
        if timers is None:
            return None
        self.known_timer_ids = {timer.timer_id for timer in timers}
        _LOGGER.debug("Home Assistant reports %d timer(s): %s", len(timers), sorted(self.known_timer_ids))
        return timers

    def give_up(self, call_id: int) -> None:
        """
        End a request that got no answer in time.
        :param call_id: Id of the request.
        """
        if call_id != self._pending:
            return
        self._pending = None
        self._log_hint(f"Home Assistant did not answer {GET_TIMERS_ACTION} within {GET_TIMERS_TIMEOUT_SECONDS:.0f} s")

    @staticmethod
    def get_timers_request(call_id: int) -> HomeassistantActionRequest:
        """
        Build the request for the timer list of this device.
        :param call_id: Id that the answer of Home Assistant carries.
        """
        return HomeassistantActionRequest(service=GET_TIMERS_ACTION, wants_response=True, call_id=call_id)

    @staticmethod
    def parse_timer_list(response_data: bytes, now: float) -> Optional[List[Timer]]:
        """
        Read the timers from the answer of Home Assistant.
        :param response_data: ``response_data`` of ``HomeassistantActionResponse``, JSON.
        :param now: Current time on the clock of the timer list, stored as the time of the last change.
        :return: The timers, or None if the answer is not JSON. Items that cannot be read are skipped with a warning.
        """
        try:
            data = json.loads(response_data.decode("utf-8")) if response_data else {}
        except (UnicodeDecodeError, ValueError) as error:
            _LOGGER.warning("Ignoring the timer list of Home Assistant, it is not JSON (%s): %.200r", error, response_data)
            return None

        timers = []
        for item in TimerSync._timer_items(data):
            timer = TimerSync.timer_from_item(item, now)
            if timer is None:
                _LOGGER.warning("Ignoring a timer of Home Assistant that cannot be read: %s", item)
            else:
                timers.append(timer)
        return timers

    @staticmethod
    def timer_from_item(item: Mapping[str, Any], now: float) -> Optional[Timer]:
        """
        Read one item of the timer list of Home Assistant.
        :param item: The item, with at least ``timer_id`` and ``status``.
        :param now: Current time on the clock of the timer list, stored as the time of the last change.
        :return: The timer, or None if the item lacks its id, has an unknown status or lacks the time its status needs.
        """
        try:
            status = TimerStatus(str(item.get("status", "")))
        except ValueError:
            return None
        timer_id = item.get("timer_id")
        if not timer_id:
            return None

        duration = TimerSync.parse_duration(item.get("total_duration"))
        if duration is None:
            duration = TimerSync.parse_duration(item.get("created_duration"))
        finishes_at = TimerSync.parse_time(item.get("finishes_at"))
        paused_remaining = TimerSync.parse_duration(item.get("paused_remaining"))
        if paused_remaining is None and status == TimerStatus.PAUSED:
            paused_remaining = TimerSync.parse_duration(item.get("remaining"))
        ended_at = TimerSync.parse_time(item.get("ended_at"))

        if status == TimerStatus.ACTIVE and finishes_at is None:
            return None
        if status == TimerStatus.PAUSED and paused_remaining is None:
            return None
        return Timer(
            str(timer_id),
            str(item.get("name") or ""),
            math.ceil(duration or 0.0),
            status,
            now,
            finishes_at=finishes_at if status == TimerStatus.ACTIVE else None,
            paused_remaining=paused_remaining if status == TimerStatus.PAUSED else None,
            ended_at=ended_at if status in (TimerStatus.FINISHED, TimerStatus.CANCELLED) else None,
        )

    @staticmethod
    def parse_time(value: Any) -> Optional[float]:
        """
        Read a point in time.
        :param value: Seconds since the epoch, or ISO 8601 text (UTC if it has no offset).
        :return: Seconds since the epoch, or None if the value is missing or cannot be read.
        """
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str) and value:
            try:
                moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.timestamp()
        return None

    @staticmethod
    def parse_duration(value: Any) -> Optional[float]:
        """
        Read a duration.
        :param value: Seconds, ``[D day[s], ]HH:MM:SS[.f]`` text, or a dict of ``days``, ``hours``, ``minutes`` and ``seconds``.
        :return: Seconds, or None if the value is missing or cannot be read.
        """
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            match = _DURATION_TEXT.match(value.strip())
            if match is not None:
                days, hours, minutes, seconds = match.groups()
                return int(days or 0) * 86400 + int(hours) * 3600 + int(minutes) * 60 + float(seconds)
            try:
                return float(value)
            except ValueError:
                return None
        if isinstance(value, Mapping):
            try:
                return sum(float(value.get(unit, 0)) * factor for unit, factor in (("days", 86400), ("hours", 3600), ("minutes", 60), ("seconds", 1)))
            except (TypeError, ValueError):
                return None
        return None

    def _log_hint(self, reason: str) -> None:
        if self._hint_logged:
            _LOGGER.debug("%s. LVA keeps its own timer list", reason)
            return
        self._hint_logged = True
        _LOGGER.info(
            "%s. LVA keeps its own timer list and follows the timer events of Home Assistant. This is expected if Home Assistant has no "
            "timer list for voice timers yet, or if the ESPHome option 'Allow the device to perform Home Assistant actions' is off",
            reason,
        )

    @staticmethod
    def _timer_items(data: Any) -> Iterator[Mapping[str, Any]]:
        """Find the timer items in the answer, wherever they are nested."""
        if isinstance(data, Mapping):
            if "timer_id" in data:
                yield data
                return
            for value in data.values():
                yield from TimerSync._timer_items(value)
        elif isinstance(data, list):
            for value in data:
                yield from TimerSync._timer_items(value)


def _active(event: TimerEvent, finishes_at: float, now: float) -> Timer:
    return Timer(event.timer_id, event.name, event.total_seconds, TimerStatus.ACTIVE, now, finishes_at=finishes_at)


def _cancelled(timer: Timer, now: float) -> Timer:
    return replace(timer, status=TimerStatus.CANCELLED, finishes_at=None, paused_remaining=None, ended_at=now, ringing_since=None, changed_at=now)


def _merged_timer(ours: Optional[Timer], theirs: Timer, now: float) -> Optional[Timer]:
    if ours is None:
        if theirs.status in (TimerStatus.ACTIVE, TimerStatus.PAUSED):
            return replace(theirs, ringing_since=None, changed_at=now)
        return None
    if _content(ours) == _content(theirs):
        return ours
    if theirs.status == TimerStatus.CANCELLED:
        return ours if ours.status == TimerStatus.CANCELLED else _cancelled(ours, now)
    if theirs.status == TimerStatus.FINISHED:
        if ours.status in (TimerStatus.ACTIVE, TimerStatus.PAUSED):
            return replace(ours, status=TimerStatus.ACTIVE, finishes_at=theirs.ended_at if theirs.ended_at is not None else now, paused_remaining=None, changed_at=now)
        return ours
    return replace(theirs, ringing_since=None, changed_at=now)


def _content(timer: Timer) -> Tuple[Any, ...]:
    return (timer.name, timer.total_seconds, timer.status, timer.finishes_at, timer.paused_remaining)


def _event_data(timer: Timer, now: float) -> Dict[str, Any]:
    if timer.status == TimerStatus.ACTIVE and timer.finishes_at is not None:
        seconds_left = max(0, math.ceil(timer.finishes_at - now))
    elif timer.status == TimerStatus.PAUSED and timer.paused_remaining is not None:
        seconds_left = math.ceil(timer.paused_remaining)
    else:
        seconds_left = 0
    return {"id": timer.timer_id, "name": timer.name, "total_seconds": timer.total_seconds, "seconds_left": seconds_left}
