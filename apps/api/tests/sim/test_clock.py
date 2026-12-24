from datetime import UTC, date, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from driftline.sim.clock import Window, locate

WINDOW = Window(date(2018, 5, 1), 56)
STARTED = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
wall_seconds = st.floats(min_value=0, max_value=10 * 86_400, allow_nan=False)
speeds = st.floats(min_value=1, max_value=10_000, allow_nan=False)


def test_the_clock_starts_at_the_window_and_runs_at_its_speed() -> None:
    assert locate(WINDOW, 60, STARTED, STARTED).position == WINDOW.begins
    one_minute = locate(WINDOW, 60, STARTED, STARTED + timedelta(minutes=1))
    assert one_minute.position == WINDOW.begins + timedelta(hours=1)
    assert one_minute.epoch == 1


def test_after_a_full_window_the_replay_starts_again() -> None:
    lap = timedelta(seconds=WINDOW.seconds / 60)

    exactly = locate(WINDOW, 60, STARTED, STARTED + lap)
    assert (exactly.epoch, exactly.position) == (2, WINDOW.begins)
    after = locate(WINDOW, 60, STARTED, STARTED + lap + timedelta(minutes=1))
    assert after.epoch == 2
    assert after.position == WINDOW.begins + timedelta(hours=1)


def test_a_clock_read_before_it_started_is_at_the_start() -> None:
    assert locate(WINDOW, 60, STARTED, STARTED - timedelta(hours=1)).position == WINDOW.begins


@given(wall_seconds, speeds)
def test_the_position_is_always_inside_the_window(seconds: float, speed: float) -> None:
    located = locate(WINDOW, speed, STARTED, STARTED + timedelta(seconds=seconds))

    assert WINDOW.begins <= located.position < WINDOW.ends
    assert located.epoch >= 1


@given(wall_seconds, wall_seconds, speeds)
def test_time_never_runs_backwards(a: float, b: float, speed: float) -> None:
    early, late = sorted((a, b))
    first = locate(WINDOW, speed, STARTED, STARTED + timedelta(seconds=early))
    second = locate(WINDOW, speed, STARTED, STARTED + timedelta(seconds=late))

    assert (first.epoch, first.position) <= (second.epoch, second.position)
