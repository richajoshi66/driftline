"""Where the replay is, computed from the wall clock alone.

The world advances lazily (design decision 3): nothing runs between visits. When
a tick arrives, the clock works out which dataset instant the wall time
corresponds to, and the tick applies every event up to it. The replay loops over
its window; each pass is an *epoch*.

    dataset elapsed = (wall now - wall started) x speed
    epoch           = 1 + floor(dataset elapsed / window length)
    position        = window start + (dataset elapsed mod window length)
"""

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta


@dataclass(frozen=True)
class Window:
    start: date
    days: int

    @property
    def begins(self) -> datetime:
        return datetime(self.start.year, self.start.month, self.start.day)

    @property
    def ends(self) -> datetime:
        return self.begins + timedelta(days=self.days)

    @property
    def seconds(self) -> float:
        return self.days * 86_400.0


@dataclass(frozen=True)
class Located:
    epoch: int
    position: datetime


def locate(window: Window, speed: float, wall_started_at: datetime, wall_now: datetime) -> Located:
    """The epoch and dataset instant that ``wall_now`` corresponds to."""
    elapsed = max(0.0, (wall_now - wall_started_at).total_seconds()) * speed
    laps = math.floor(elapsed / window.seconds)
    into = elapsed - laps * window.seconds
    return Located(epoch=laps + 1, position=window.begins + timedelta(seconds=into))
