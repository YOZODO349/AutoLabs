"""The same switch must be safe without an Android device or a game pack."""
import io
import threading
from types import SimpleNamespace

import pytest

from gamepilot import blackout as b, compat
from gamepilot.device.adb import Device, DeviceError


def test_only_unambiguous_physical_display(monkeypatch):
    raw = 'Display 42 (HWC display 0): port=0\n'
    assert b.physical_id(raw) == "42"
    for layout in ("", raw + raw.replace("42", "44")):
        with pytest.raises(RuntimeError):
            b.physical_id(layout)
    monkeypatch.setattr(b, "_shell", lambda _: "Display 42\n  powerMode=Off\nDisplay 43\n powerMode=On")
    assert b.panel_mode("42") == "Off"
    with pytest.raises(ValueError):
        b.panel_mode("42;echo")


@pytest.mark.parametrize("test,command,show", [
    (True, "", True), (True, "show", True), (False, "lock", False),
    (False, "", False), (False, "show", True)])
def test_finish_and_engine_pipe_failure(monkeypatch, test, command, show):
    events = []
    ctrl = SimpleNamespace(start=lambda: None, close=lambda: events.append("close"),
                           proc=SimpleNamespace(poll=lambda: None),
                           sock=SimpleNamespace(sendall=events.append))
    monkeypatch.setattr(b, "_Controller", lambda: ctrl)
    monkeypatch.setattr(b, "_shell", lambda c: "Display 42 (HWC display 0)" if c.startswith("dumpsys") else events.append(c))
    monkeypatch.setattr(b, "panel_mode", lambda _: "On")
    monkeypatch.setattr(b, "_wait_mode", lambda *a: True)
    monkeypatch.setattr(b, "select", SimpleNamespace(select=lambda *a: ([True], [], [])))
    monkeypatch.setattr(b, "sys", SimpleNamespace(stdin=io.StringIO(command)))
    monkeypatch.setattr(b.time, "sleep", lambda _: None)
    b._serve(test)
    assert events == [b.OFF, b.ON if show else "input keyevent KEYCODE_SLEEP", "close"]


def test_never_unlock_or_click_after_interruption(monkeypatch):
    dev = Device("test", 2560, 1600, display=51, direct=True, unlock_for_input=True,
                 virtual_display=dict(width=1920, height=1200, dpi=300))
    guard = b.Panel()
    guard.proc = SimpleNamespace(poll=lambda: None)
    guard.display = "42"
    dev.panel_guard = guard.check
    dev.keep_unlocked = lambda: pytest.fail("no second unlock")
    dev.shell = lambda *a: pytest.fail("no input")
    monkeypatch.setattr(b, "panel_mode", lambda _: "On")
    with pytest.raises(DeviceError):
        dev.tap(1, 1)


def test_enable_only_after_current_profile_passes(monkeypatch, tmp_path):
    from fastapi import HTTPException
    from gamepilot import app
    dev = Device("test", 2560, 1600, direct=True, display=33,
                 virtual_display=dict(width=1920, height=1200, dpi=300))
    eng = SimpleNamespace(dev=dev, running=lambda: False, probing=False, handed_over=False,
                          _ocr=None, _ocr_eco=False, lock=threading.RLock(), dev_lock=threading.RLock(),
                          release_device=lambda: None)
    monkeypatch.setattr(app, "engine", eng)
    monkeypatch.setattr(app, "ROOT", tmp_path)

    def call(action, key="standard"):
        return app.display_action(app.DisplayRequest(action=action, profile=key))["blackout"]

    result = {"eco-light": {"ok": True}, "standard-black": {"ok": True, "hits": 4}}
    for hits in (0, 4):
        result["standard-black"]["hits"] = hits
        compat.save(tmp_path / "runs/display-test.json", result)
        with pytest.raises(HTTPException):
            call("enable")
    result["standard-black"]["hits"] = 5
    compat.save(tmp_path / "runs/display-test.json", result)
    assert not app.display_status()["blackout"]
    with pytest.raises(HTTPException):
        call("enable", "eco")
    assert call("enable") and not call("disable")
    assert call("enable") and not call("apply", "eco")
    assert not call("apply", "standard")
    assert not eng.probing
