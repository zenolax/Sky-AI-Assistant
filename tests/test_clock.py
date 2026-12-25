from datetime import date, datetime

import pytest

from sky import clock


@pytest.mark.parametrize("hour, minute, twelve, all_day", [(0, 5, "12:05 AM", "0:05"), (9, 0, "9:00 AM", "9:00"), (12, 30, "12:30 PM", "12:30"), (17, 14, "5:14 PM", "17:14")])
def test_times_are_written_as_windows_does(monkeypatch, hour, minute, twelve, all_day):
    at = datetime(2026, 12, 24, hour, minute)
    assert clock.time_of(at) == twelve
    monkeypatch.setattr(clock, "counts_to_24", lambda: True)
    assert clock.time_of(at) == all_day


def test_days():
    today = date(2026, 12, 24)
    assert [clock.day_of(date(2026, 12, d), today) for d in (23, 24, 25, 27)] == ["Yesterday", "Today", "Tomorrow", "Sunday, December 27"]
    assert clock.day_of(date(2025, 1, 2), today) == "Thursday, January 2 2025"
