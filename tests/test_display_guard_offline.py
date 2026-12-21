"""Replay foreground transitions without connecting to a device or sending input."""
from types import SimpleNamespace

import numpy as np
import pytest

from gamepilot import compat
from gamepilot.device.adb import Device, DeviceError
from gamepilot.engine import Engine, Stopped


@pytest.fixture
def screen(monkeypatch):
    s = SimpleNamespace(frames=1, display=4, owner="com.taptap", alive=lambda: True,
                        elapsed=0, logs=[], action=lambda: None, stops=False)

    def step(seconds):
        s.elapsed += seconds
        s.action()

    def check_stop():
        if s.stops:
            raise Stopped()

    monkeypatch.setattr(compat, "time", SimpleNamespace(monotonic=lambda: 100 + s.elapsed, sleep=step))
    s.foreground_package = lambda: s.owner
    s.is_running = lambda package: True
    s.guard = compat.FrameGuard(s.logs.append, check_stop)
    s.check = lambda **kw: s.guard.check(s, 0, s, "test.game", **kw)
    return s


@pytest.mark.parametrize("owner,label", [("com.taptap", "TapTap"), ("com.taptap.global", "TapTap"),
                                         ("com.android.systemui", "系统界面"), ("com.taptapfake", "其他应用")])
def test_animated_foreign_app_is_not_the_game(screen, owner, label):
    screen.owner = owner
    screen.action = lambda: setattr(screen, "frames", screen.frames + 1)
    with pytest.raises(DeviceError, match=label) as error:
        screen.check()
    assert owner in screen.logs[0] and owner in str(error.value) and "继续" in str(error.value)
    assert 6 <= screen.elapsed < 6.5
    with pytest.raises(DeviceError, match="失效"):
        screen.check()


def test_game_returns_reacquire_fresh_pixels(screen):
    def advance():
        screen.owner = "test.game"
        screen.frames += 1

    screen.action = advance
    screen.virtual_display = {"width": 8, "height": 4}
    screen.width, screen.height = 8, 4
    screen.latest = lambda: (np.full((4, 8, 3), screen.frames, dtype=np.uint8), 0)
    e = Engine.__new__(Engine)
    e.dev = e.stream = screen
    e.tasks = SimpleNamespace(PACKAGE="test.game")
    e.probing, e._guard, e._scaled = False, screen.guard, (None, None)
    e.ensure_device, e.running = lambda: None, lambda: True
    assert (e.frame() == 3).all()
    assert "继续识别" in screen.logs[-1]


def test_return_without_new_pixels_does_not_resume(screen):
    screen.action = lambda: setattr(screen, "owner", "test.game")
    with pytest.raises(DeviceError, match="未能确认新画面"):
        screen.check()


def test_disappearance_and_another_app_reset_recovery(screen):
    states = iter(["test.game", None, "other.app", "test.game", "test.game"])

    def advance():
        screen.owner = next(states)
        screen.frames += 1

    screen.action = advance
    assert screen.check() and screen.frames == 6
    assert "other.app" in screen.logs[1]


@pytest.mark.parametrize("attr,val,error", [("display", 0, DeviceError), ("stops", True, Stopped),
                                            ("alive", lambda: False, DeviceError)])
def test_interrupted_wait(screen, attr, val, error):
    screen.action = lambda: setattr(screen, attr, val)
    with pytest.raises(error):
        screen.check()
    assert screen.elapsed < 1


def test_never_replay_queued_input_even_during_sample_cooldown(screen):
    screen.owner = "test.game"
    assert not screen.check()
    screen.owner = "com.taptap"

    def advance():
        screen.owner = "test.game"
        screen.frames += 1

    screen.action = advance
    with pytest.raises(DeviceError, match="取消遮挡前"):
        screen.check(before_input=True)


def test_interrupt_during_tap_preflight_cancels_old_coordinates(screen):
    e = Engine.__new__(Engine)
    e._guard = screen.guard

    def advance():
        screen.owner = "test.game"
        screen.frames += 1

    screen.action = advance
    e.frame = screen.check
    with pytest.raises(DeviceError, match="取消遮挡前的点击"):
        e.tap(1, 2)


def test_unknown_owner_cannot_authorize_input(screen):
    screen.owner = None
    assert not screen.check()
    with pytest.raises(DeviceError, match="无法确认"):
        screen.check(before_input=True)


@pytest.mark.parametrize("key", ["topResumedActivity=", "mResumedActivity: "])
def test_only_the_target_display_counts(key):
    dev = Device.__new__(Device)
    dev.display = 4
    dump = ("Display #40 (activities):\n topResumedActivity=record com.taptap/.App\n"
            "Display #4 (activities):\n" + " " + key + "record test.game/.Main\n"
            " ResumedActivity: record com.taptap/.App\n")
    dev.shell = lambda *args, **kwargs: dump
    assert dev.foreground_package() == "test.game"
    dump = dump.replace("test.game/.Main", "null")
    assert dev.foreground_package() is None
