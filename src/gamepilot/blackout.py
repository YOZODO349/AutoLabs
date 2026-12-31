"""Optional physical-panel blanking for a single unattended virtual display.

The helper owns the control socket. Closing the engine pipe or timing out
restores the screen (self-test) or requests system sleep (scheduled run).
It never reads credentials, unlocks the device, or mirrors physical content.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time

if __package__:
    from .android_env import system_env
else:  # Panel starts this file directly in a separate Python process.
    from android_env import system_env

ROOT = Path(__file__).resolve().parents[2]
OFF, ON = bytes((10, 0)), bytes((10, 1))  # scrcpy 5 SET_DISPLAY_POWER


def _shell(cmd):
    return subprocess.run(["sh", "-c", cmd], env=system_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=3, check=True).stdout.decode(errors="replace")


def physical_id(text):
    ids = re.findall(r"^Display (\d+) \(HWC display \d+\)", text, re.M)
    if len(ids) != 1:
        raise RuntimeError("仅支持单块实体屏幕")
    return ids[0]


def panel_mode(display):
    if not display.isdecimal():
        raise ValueError("Invalid display")
    data = _shell("dumpsys SurfaceFlinger | grep -A60 '^Display " + display + "$' | head -61")
    block = re.split(r"\nDisplay ", data, maxsplit=1)[0]
    mode = re.search(r"^\s*powerMode=(\w+)", block, re.M)
    return mode[1] if mode else ""


def _wait_mode(display, expected):
    for _ in range(6):
        if panel_mode(display) == expected:
            return True
        time.sleep(.14)
    return False


class _Controller:
    proc = sock = jar = None

    def start(self):
        # scrcpy cleanup unlinks its own executable. Only give it a disposable copy.
        fd, self.jar = tempfile.mkstemp(suffix=".jar")
        with os.fdopen(fd, "wb") as dst, (ROOT / "vendor/scrcpy-server-5.0.1-gp").open("rb") as src:
            shutil.copyfileobj(src, dst)
        os.chmod(self.jar, 0o444)
        sid = "%08x" % secrets.randbelow(0x7fffffff)
        self.proc = subprocess.Popen([
            "app_process", "/", "com.genymobile.scrcpy.Server", "5.0.1", "scid=" + sid,
            "tunnel_forward=true", "audio=false", "video=false", "control=true", "power_on=false",
            "cleanup=true", "clipboard_autosync=false", "send_device_meta=false", "send_dummy_byte=false",
        ], env={**system_env(), "CLASSPATH": self.jar}, stdin=subprocess.DEVNULL,
           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 4
        while self.proc.poll() is None and time.monotonic() < deadline:
            if not self.sock:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(1)
                try:
                    s.connect("\0scrcpy_" + sid)
                    self.sock = s
                except OSError:
                    s.close()
            if self.sock and not os.path.exists(self.jar):
                return
            time.sleep(.08)
        raise RuntimeError("无法启动主屏控制")

    def close(self):
        if self.sock:
            self.sock.close()
        if self.proc:
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
        if self.jar:
            Path(self.jar).unlink(missing_ok=True)


def _serve(test):
    ctrl = _Controller()
    attempted = dark = False
    command = ""
    try:
        display = physical_id(_shell("dumpsys SurfaceFlinger --display-id"))
        ctrl.start()
        if panel_mode(display) != "On":
            return
        attempted = True
        ctrl.sock.sendall(OFF)
        if not _wait_mode(display, "Off"):
            return
        dark = True
        print("off", flush=True)
        deadline = time.monotonic() + (35 if test else 3600)
        while ctrl.proc.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if select.select([sys.stdin], [], [], min(3, remaining))[0]:
                command = sys.stdin.readline().strip()
                break
            if panel_mode(display) != "Off":
                break
    finally:
        try:
            if attempted and dark and not test and command != "show":
                _shell("input keyevent KEYCODE_SLEEP")
                time.sleep(.8)
            elif attempted and ctrl.sock:
                ctrl.sock.sendall(ON)
                _wait_mode(display, "On")
        finally:
            ctrl.close()


class Panel:
    def __init__(self, test=False):
        self.test = test
        self.proc = None

    def start(self):
        from .device.adb import DeviceError
        try:
            self.display = physical_id(_shell("dumpsys SurfaceFlinger --display-id"))
            self.proc = subprocess.Popen(
                [sys.executable, "-B", "-u", str(Path(__file__).resolve()), "test" if self.test else "run"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
            if select.select([self.proc.stdout], [], [], 10)[0] and self.proc.stdout.readline() == b"off\n":
                return
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            pass
        self.finish(show=True)
        raise DeviceError("无法确认主屏关闭，已退出黑屏模式")

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def check(self):
        from .device.adb import DeviceError
        try:
            if self.alive() and panel_mode(self.display) == "Off":
                return
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            pass
        raise DeviceError("主屏状态变化，已停止黑屏操作")

    def finish(self, show=False):
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            if p.poll() is None:
                p.stdin.write(b"show\n" if self.test or show else b"lock\n")
        except OSError:
            pass
        finally:
            p.stdin.close()
            try:
                p.wait(timeout=9)
            except subprocess.TimeoutExpired:
                try:
                    p.terminate()
                except OSError:
                    pass
            p.stdout.close()


if __name__ == "__main__" and sys.argv[1:] in (["test"], ["run"]):
    _serve(sys.argv[1] == "test")
