"""Android alarm contract. All clock values use the scheduler's Beijing day."""
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from gamepilot import daily, mobile


def test_wake_keeps_the_version_of_the_running_process(monkeypatch):
    versions = iter(["0.1.20+22@22-1", "0.1.21+23@23-2"])
    monkeypatch.setattr(mobile.panel, "app_version", lambda: next(versions))
    monkeypatch.setattr(mobile, "wake_plan", lambda: {"active": False, "due": False, "next_ms": 42})
    old = mobile.wake_endpoint()
    fresh = mobile.wake_endpoint()
    assert old()["engine_version"] == "0.1.20+22@22-1"
    assert fresh() == {"active": False, "due": False, "next_ms": 42, "engine_version": "0.1.21+23@23-2"}


@pytest.fixture
def clock(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile, "ROOT", tmp_path)
    monkeypatch.setattr(mobile, "FIRED", tmp_path / "fired.json")
    monkeypatch.setattr(mobile.panel, "engine", SimpleNamespace(running=lambda: False, probing=False))
    slots = [{"id": "a", "pack": "p", "time": "23:50"}, {"id": "b", "pack": "q", "time": "00:15"}]
    monkeypatch.setattr(mobile, "all_slots", lambda: slots)
    monkeypatch.setattr(mobile.panel, "timer_event", threading.Event())
    return datetime(2026, 12, 22, 23, 49, 59, tzinfo=daily.BJ)


def test_nearest_alarm_and_cross_midnight_recovery(clock):
    first = clock + timedelta(seconds=1)
    assert mobile.wake_plan(clock) == {"active": False, "due": False, "next_ms": int(first.timestamp()*1000)}
    later = first + timedelta(minutes=15)
    assert mobile.wake_plan(later) == {"active": False, "due": True, "next_ms": int((first.timestamp()+1500)*1000)}
    assert mobile.panel.timer_event.is_set()
    slot, stamp = mobile.due(later, {})[0]
    mobile._remember({}, slot, stamp)
    assert not mobile.wake_plan(later)["due"]
    assert not mobile.due(first + timedelta(hours=1), {"q/b": "2026-12-23 00:15"})


def test_pause_suppresses_alarm_but_keeps_current_task(clock):
    daily.save_paused(mobile.ROOT, True)
    assert mobile.wake_plan(clock) == {"active": False, "due": False, "next_ms": 0}
    mobile.panel.engine.running = lambda: True
    assert mobile.wake_plan(clock)["active"]
    assert not mobile.panel.timer_event.is_set()


def test_no_automatic_slots_or_changed_time(clock):
    slots = mobile.all_slots()
    slots[0]["time"] = "02:30"
    assert mobile.wake_plan(clock)["next_ms"] == int((clock.timestamp()+1501)*1000)
    slots.clear()
    assert mobile.wake_plan(clock)["next_ms"] == 0


def test_resume_does_not_catch_up_paused_slot(clock, monkeypatch):
    now = clock + timedelta(seconds=60)
    monkeypatch.setattr(mobile, "datetime", type("Frozen", (datetime,), {"now": lambda tz: now}))
    mobile.skip_paused()
    assert mobile.load_fired() == {"p/a": "2026-12-22 23:50"}
    assert not mobile.wake_plan(now)["due"]
