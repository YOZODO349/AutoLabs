"""Android 17: app_process must resolve libjxl from Android, not the Python runtime."""
import io
import os
from unittest.mock import Mock

import pytest

from gamepilot import app, blackout
from gamepilot.android_env import system_env
from gamepilot.device import adb, stream

LIBS = "/data/local/tmp/gamepilot/usr/lib"


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", LIBS)
    monkeypatch.setenv("ANDROID_ROOT", "/system")
    monkeypatch.setenv("CLASSPATH", "parent")
    yield
    assert os.environ["LD_LIBRARY_PATH"] == LIBS
    assert os.environ["CLASSPATH"] == "parent"


def check_env(call, direct=True):
    env = call.kwargs.get("env")
    if direct:
        assert env is not None and "LD_LIBRARY_PATH" not in env
        assert env["ANDROID_ROOT"] == "/system"
    else:
        assert env is None


def test_no_runtime_path(monkeypatch):
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    assert system_env() == dict(os.environ)


@pytest.mark.parametrize("serial", [adb.DIRECT, "remote"])
def test_virtual_display_and_commands(runtime, monkeypatch, serial):
    direct = serial == adb.DIRECT
    runner = Mock()
    runner.run.return_value = Mock(returncode=0, stdout=b"ok\n")
    runner.Popen.return_value = Mock(stdout=io.BytesIO(
        b'CANNOT LINK EXECUTABLE "app_process": cannot locate symbol "JxlResizableParallelRunner" '
        b'referenced by "/system/lib64/libdng_sdk.so"\n'))
    runner.Popen.return_value.poll.return_value = 1
    monkeypatch.setattr(adb, "subprocess", runner)
    monkeypatch.setattr(stream, "subprocess", runner)
    assert adb._adb("shell", "wm size", serial=serial) == "ok\n"
    feed = stream.ScreenStream(serial, 2560, 1600, new_display="1920x1200/300")
    with pytest.raises(stream.StreamStartError) as error:
        feed.start(timeout=0.1)
    assert "JxlResizableParallelRunner" in error.value.diagnostic
    for call in runner.run.call_args_list:
        check_env(call, direct)
    check_env(runner.Popen.call_args, direct)
    if direct:
        cmd = runner.Popen.call_args.args[0]
        assert cmd[:2] == ["sh", "-c"]
        assert cmd[2].startswith("CLASSPATH=" + stream.SERVER_REMOTE + " exec app_process ")


def test_android_properties(runtime, monkeypatch):
    runner = Mock()
    runner.run.return_value.stdout = "17\n"
    monkeypatch.setattr(app, "MOBILE", True)
    monkeypatch.setattr(app, "subprocess", runner)
    assert app._getprop("ro.build.version.release") == "17"
    check_env(runner.run.call_args)


def test_blackout_separates_python_helper_from_system_process(runtime, monkeypatch, tmp_path):
    runner = Mock()
    runner.run.return_value.stdout = b"Display 42 (HWC display 0): port=0\n"
    runner.Popen.return_value.stdout.readline.return_value = b"off\n"
    monkeypatch.setattr(blackout, "subprocess", runner)
    monkeypatch.setattr(blackout.select, "select", lambda *a: ([True], [], []))
    blackout.Panel(test=True).start()
    check_env(runner.run.call_args)
    # The separate Python helper must still inherit the runtime libraries.
    assert runner.Popen.call_args.kwargs.get("env") is None
    monkeypatch.setattr(blackout, "ROOT", tmp_path)
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/scrcpy-server-5.0.1-gp").write_bytes(b"sample")
    runner.Popen.return_value.poll.return_value = 1
    ctrl = blackout._Controller()
    try:
        with pytest.raises(RuntimeError):
            ctrl.start()
        call = runner.Popen.call_args
        check_env(call)
        assert call.args[0][0] == "app_process"
        assert call.kwargs["env"]["CLASSPATH"] == ctrl.jar
    finally:
        if ctrl.jar:
            os.chmod(ctrl.jar, 0o600)
        ctrl.close()
