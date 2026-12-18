"""Local selection rules. No network calls or Tk objects on worker threads."""
from datetime import datetime, timedelta, timezone
import threading
import time

BEIJING = timezone(timedelta(hours=8))


def now():
    return datetime.now(BEIJING)


def slot_start(slot):
    return datetime.fromisoformat(f"{slot.date}T{slot.time.split('-')[0]}").replace(tzinfo=BEIJING)


class SlotPolicy:
    def __init__(self, ordered=(), activated=None, cutoff_minutes=0):
        self.ordered = list(ordered)
        self.activated = dict(activated or {})
        self.cutoff_minutes = max(0, int(cutoff_minutes))

    def allows(self, slot, moment=None):
        moment = moment or now()
        start = slot_start(slot)
        if moment >= start - timedelta(minutes=self.cutoff_minutes):
            return False
        activation = self.activated.get(slot.time)
        if activation:
            # Activation is an absolute Beijing reservation-operation timestamp.
            enabled = datetime.fromisoformat(activation)
            if enabled.tzinfo is None:
                enabled = enabled.replace(tzinfo=BEIJING)
            if moment < enabled:
                return False
        return True

    def choose(self, slots, day, times, priority="latest", moment=None, *, use_order=True):
        candidates = [s for s in slots if s.date == day and s.time in times
                      and s.remaining > 0 and self.allows(s, moment)]
        if use_order and self.ordered:
            rank = {value: i for i, value in enumerate(self.ordered)}
            return min(candidates, key=lambda s: (rank.get(s.time, len(rank)), s.time), default=None)
        return (min if priority == "earliest" else max)(candidates, key=lambda s: s.time, default=None)


class SubmissionGuard:
    """Rechecked by booking at every cancellation boundary, including before HTTP."""
    def __init__(self, event, slot, stopped, policy, clock=now, day_versions=None):
        self.event, self.slot, self.stopped = event, slot, stopped
        self.policy, self.clock = policy, clock
        self.day_versions = day_versions
        self.version = (day_versions or {}).get(slot.date, 0)

    def is_set(self):
        return self.event.is_set() or self.slot.date in self.stopped or (self.day_versions is not None and self.day_versions.get(self.slot.date, 0) != self.version) or not self.policy.allows(self.slot, self.clock())

    def set(self):
        self.event.set()

    def wait(self, timeout=None):
        """Wait for any cancellation condition, checking local rules every 20 ms.

        The underlying Event wakes global stops immediately. Date/version/cutoff
        checks are local only and do not issue school requests.
        """
        if self.is_set():return True
        deadline=None if timeout is None else time.monotonic()+max(0,float(timeout))
        while True:
            if self.is_set():return True
            remaining=None if deadline is None else deadline-time.monotonic()
            if remaining is not None and remaining<=0:return self.is_set()
            self.event.wait(.02 if remaining is None else min(.02,remaining))
