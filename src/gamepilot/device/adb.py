"""Wireless-adb device layer: find the tablet, take screenshots, send taps.

Nothing here knows about any game. It only looks at the screen and touches it.
"""
from __future__ import annotations

import random
import re
import shlex
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

from .. import unlock as unlock_mod
from ..android_env import system_env

CONNECT_SERVICE = "_adb-tls-connect._tcp"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # no console flashes when run windowless


class DeviceError(RuntimeError):
    pass


class DeviceLocked(DeviceError):
    """手机停在锁屏上，程序解不开（设了密码没填 PIN、PIN 不对……）：点击进不了后台屏幕，这一轮不用再跑。"""


# 手机直连：程序自己就以 shell 身份跑在手机上（手机 App 经 Shizuku 拉起），不需要 adb。
# serial 是这个值时，"adb shell 命令" 直接交给本机 sh，push 就是复制。
DIRECT = "direct"


def direct_cmd(args: tuple[str, ...] | list[str]) -> list[str] | None:
    """The local command an `adb -s direct ...` call stands for; None = nothing to do (forward, connect...)."""
    if args and args[0] in ("shell", "exec-out"):
        return ["sh", "-c", " ".join(args[1:])]
    if args and args[0] == "push":
        return ["cp", args[1], args[2]]
    return None


def _adb(*args: str, serial: str | None = None, timeout: float = 20, binary: bool = False,
         check: bool = True):
    """Run one adb command. check=False for questions whose "no" is an exit code.

    `pidof` and `grep` exit 1 when they find nothing, which is a normal answer
    (game not running, no matching window), not a broken link.
    """
    cmd = ["adb", *(["-s", serial] if serial else []), *args]
    if serial == DIRECT:
        cmd = direct_cmd(args)
        if cmd is None:
            return b"" if binary else ""
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW,
                             env=system_env() if serial == DIRECT else None)
    except subprocess.TimeoutExpired as e:
        raise DeviceError(f"adb timed out: {' '.join(cmd)}") from e
    if check and out.returncode != 0:
        raise DeviceError(f"adb failed: {' '.join(cmd)}: {out.stderr.decode(errors='replace').strip()}")
    return out.stdout if binary else out.stdout.decode(errors="replace")


def discover(guid: str) -> list[str]:
    """Return every ip:port the tablet advertises under its name, newest first.

    adb keeps stale entries from earlier sessions, so the caller has to try each.
    """
    found = []
    for line in _adb("mdns", "services").splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith(guid) and parts[1] == CONNECT_SERVICE:
            found.append(parts[2].strip())
    return found[::-1]


def _open_local_ports(lo: int = 30000, hi: int = 49999) -> list[int]:
    """Ports on this machine that accept a connection (wireless debugging listens on a random one in this range)."""
    found = []
    for port in range(lo, hi + 1):
        with socket.socket() as sk:
            sk.settimeout(0.05)
            if sk.connect_ex(("127.0.0.1", port)) == 0:
                found.append(port)
    return found


@dataclass
class Device:
    guid: str
    width: int
    height: int
    tap_jitter_px: int = 6
    fixed: tuple[str, ...] = ()        # ip:5555 links that survive the tablet turning wireless debugging off
    serial: str | None = None
    # 虚拟屏（可选）：{width: 1280, height: 800, dpi: 200}。写了就不用平板自己的屏幕，游戏开在后台另建的
    # 一块屏上；坐标仍按 width x height（2560x1600）写，这里换算。display 是那块屏的编号，引擎建好后填。
    virtual_display: dict | None = None
    display: int | None = None
    # 本机模式：程序就跑在平板自己身上（Termux），adb 连的是平板自己（127.0.0.1），不需要电脑。
    local: bool = False
    # 手机直连：程序以 shell 身份跑在手机上（手机 App 经 Shizuku 拉起），命令直接交给本机 sh，不用 adb。
    direct: bool = False
    # 画面流用哪个视频编码器（None＝系统默认的硬件编码器；例：c2.android.avc.encoder 是谷歌软件编码器）。
    video_encoder: str | None = None
    stream_fps: int = 15               # 画面流每秒最多几帧（平板自己解码时调低省电）
    # 手机锁屏/熄屏时小米不把点击送进虚拟屏（2026-12-03 实测：输入被 ActivityRecordInputSink 挡掉）。
    # 打开后：往虚拟屏点之前若手机熄屏或停在锁屏，就亮屏并划掉锁屏（只对没设密码的锁屏有效），跑完再熄屏。
    unlock_for_input: bool = False
    woke_for_input: bool = False       # 这一轮是程序把屏幕点亮的：跑完要关回去
    _unlock_checked: float = 0.0
    locked_out: str = ""               # 这一轮解锁失败的原因：不再试，直接抛 DeviceLocked

    @classmethod
    def from_config(cls, path: str | Path = "config/device.yaml") -> "Device":
        path = Path(path)
        if not path.exists() and path.with_name("device.example.yaml").exists():
            path = path.with_name("device.example.yaml")       # a fresh clone: settings not filled in yet (offline tests still run)
        return cls(**yaml.safe_load(path.read_text(encoding="utf-8")))

    # ---- connection -------------------------------------------------
    def connect(self, wait_s: float = 90) -> str:
        """Find the tablet and connect. Safe to call again any time.

        Tries links adb already has open first, then what the tablet advertises on the LAN.
        """
        if self.direct:
            self.serial = DIRECT
            return DIRECT
        if self.local:
            return self._connect_local(wait_s)
        deadline = time.monotonic() + wait_s
        restarted = False
        while True:
            for addr in self._candidates():
                if self._is_ours(addr):
                    self.serial = addr
                    if self.fixed and addr not in self.fixed:
                        self._open_fixed_port()
                    return addr
            if not restarted and time.monotonic() > deadline - wait_s / 2:
                # adb's own background service sometimes stops seeing the LAN; restarting it fixes that
                _adb("kill-server")
                _adb("start-server")
                restarted = True
            if time.monotonic() > deadline:
                raise DeviceError(
                    f"tablet {self.guid} not found; is wireless debugging on and on the same Wi-Fi?")
            time.sleep(2)

    LOCAL = "127.0.0.1:5555"

    def _connect_local(self, wait_s: float) -> str:
        """The program runs on the tablet itself: adb talks to the tablet's own adb service.

        Normal case: the fixed port 5555 (opened earlier with `adb tcpip 5555`) answers at once.
        After the tablet restarted that port is gone; once wireless debugging is switched on again
        in Settings, find its (random) port on this machine, connect, and reopen 5555.
        """
        deadline = time.monotonic() + wait_s
        while True:
            _adb("connect", self.LOCAL, timeout=10, check=False)
            if self._is_ours(self.LOCAL):
                self.serial = self.LOCAL
                return self.LOCAL
            for port in _open_local_ports():
                addr = f"127.0.0.1:{port}"
                _adb("connect", addr, timeout=10, check=False)
                if not self._is_ours(addr):
                    _adb("disconnect", addr, timeout=10, check=False)
                    continue
                _adb("tcpip", "5555", serial=addr, timeout=10, check=False)
                time.sleep(3)                      # adbd restarts on the fixed port
                _adb("disconnect", addr, timeout=10, check=False)
                break
            if time.monotonic() > deadline:
                raise DeviceError("连不上平板自己的 adb：平板重启过的话，到「设置 → 开发者选项」把「无线调试」打开一次")
            time.sleep(2)

    def _open_fixed_port(self) -> None:
        """Android turns wireless debugging off on its own (sleep, Wi-Fi change), and its port changes.
        `adb tcpip 5555` keeps a fixed port listening until the tablet reboots; switch to it if it answers."""
        port = self.fixed[0].rsplit(":", 1)[1]
        try:
            _adb("tcpip", port, serial=self.serial, timeout=10)
            time.sleep(3)
            for addr in self.fixed:
                _adb("connect", addr, timeout=10, check=False)
                if self._is_ours(addr):
                    self.serial = addr
                    return
        except DeviceError:
            pass
        self.connect_wait_after_tcpip()

    def connect_wait_after_tcpip(self) -> None:
        """tcpip restarts adbd, which drops the old link for a few seconds: find any link again."""
        for _ in range(10):
            for addr in self._candidates(with_fixed=False):
                if self._is_ours(addr):
                    self.serial = addr
                    return
            time.sleep(2)

    def _candidates(self, with_fixed: bool = True) -> list[str]:
        open_links = [l.split("	")[0] for l in _adb("devices").splitlines()[1:] if l.endswith("	device")]
        if with_fixed:
            for addr in self.fixed:
                if addr not in open_links:
                    out = _adb("connect", addr, timeout=10, check=False)
                    if "connected" in out and "cannot" not in out:
                        open_links.insert(0, addr)
        advertised = discover(self.guid)
        for addr in advertised:
            if addr not in open_links:
                try:
                    _adb("connect", addr, timeout=10)
                except DeviceError:
                    pass
        # prefer plain ip:port serials: the mdns-named ones go stale without notice
        open_links.sort(key=lambda a: (a not in self.fixed, not re.fullmatch(r"[\d.]+:\d+", a)))
        return list(dict.fromkeys([*open_links, *advertised]))

    def _is_ours(self, serial: str) -> bool:
        """The guid embeds the hardware serial number, which identifies the tablet for sure."""
        try:
            sn = _adb("shell", "getprop", "ro.serialno", serial=serial, timeout=8).strip()
        except DeviceError:
            return False
        return bool(sn) and sn in self.guid

    def _run(self, *args: str, **kw):
        """Run an adb command, reconnecting once if the link dropped."""
        if not self.serial:
            self.connect()
        try:
            return _adb(*args, serial=self.serial, **kw)
        except DeviceError:
            self.connect()
            return _adb(*args, serial=self.serial, **kw)

    def shell(self, command: str, timeout: float = 20, check: bool = True) -> str:
        return self._run("shell", command, timeout=timeout, check=check)

    # ---- eyes -------------------------------------------------------
    def screenshot(self) -> np.ndarray:
        """Full-resolution BGR image of what is on screen right now."""
        png = self._run("exec-out", "screencap", "-p", binary=True, timeout=30)
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise DeviceError("screenshot could not be decoded")
        return img

    # ---- hands ------------------------------------------------------
    def tap(self, x: int, y: int, jitter: bool = True) -> tuple[int, int]:
        if jitter and self.tap_jitter_px:
            x += random.randint(-self.tap_jitter_px, self.tap_jitter_px)
            y += random.randint(-self.tap_jitter_px, self.tap_jitter_px)
        x = min(max(x, 0), self.width - 1)
        y = min(max(y, 0), self.height - 1)
        self.shell(f"input {self._d()}tap {self._px(x, y)}")
        return x, y

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 600) -> None:
        self.shell(f"input {self._d()}swipe {self._px(x1, y1)} {self._px(x2, y2)} {ms}")

    def back(self) -> None:
        self.shell(f"input {self._d()}keyevent KEYCODE_BACK")

    check_input = None  # Engine installs this only while a virtual display is attached.
    panel_guard = None  # An already unlocked unattended run must not unlock again after interruption.

    def _d(self) -> str:
        if self.virtual_display and (self.display is None or self.display <= 0):
            raise DeviceError("后台屏幕不存在，已取消输入")
        if self.display is None:
            return ""
        if self.panel_guard:
            self.panel_guard()
        elif self.unlock_for_input:
            self.keep_unlocked()
        if self.check_input:
            self.check_input()
        return f"-d {self.display} "

    def keep_unlocked(self, every_s: float = 5) -> None:
        """Screen on and no lock screen, or taps never reach the virtual display (Xiaomi). Checked at most every few seconds.

        解不开就抛 DeviceLocked，并且这一轮不再试（失败即停：PIN 连着输错系统会锁定手机）；引擎每轮开头清掉。"""
        if self.locked_out:
            raise DeviceLocked(self.locked_out)
        if time.monotonic() - self._unlock_checked < every_s:
            return
        self._unlock_checked = time.monotonic()
        res = unlock_mod.unlock(lambda cmd: self.shell(cmd, check=False))
        if res.woke:
            self.woke_for_input = True
        if not res.unlocked:
            self.locked_out = res.message
            raise DeviceLocked(res.message)

    def _px(self, x: int, y: int) -> str:
        """Base coordinates (width x height) to the pixels of the screen the game is really on."""
        if self.display is None:
            return f"{x} {y}"
        v = self.virtual_display
        return f"{round(x * v['width'] / self.width)} {round(y * v['height'] / self.height)}"

    # ---- apps -------------------------------------------------------
    def start_app(self, package: str) -> None:
        if self.display is None:
            self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1")
            return
        if self.foreground_package() == package:
            return
        if self.is_running(package):    # open on another screen: a running game cannot be moved over
            self.stop_app(package)
        self.mute_app(package, True)    # 虚拟屏上跑的游戏不出声（平板上的人可能在玩别的）
        activity = self.shell(f"cmd package resolve-activity --brief {package}").strip().splitlines()[-1]
        self.shell(f"am start-activity --display {self.display} -n {activity}")

    def move_to_main(self, package: str) -> bool:
        """Move the game from the virtual display to the device's own screen as it is (same process, still logged in).
        True only if the same process ended up on display 0 (on the tablet the game quit when moved, 2026-12-01)."""
        return self.move_to(package, 0)

    def move_to(self, package: str, display: int) -> bool:
        """`am display move-stack` the game's task to that display; True only if the same process is now on top there."""
        pid = self.shell(f"pidof {package}", check=False).strip()
        m = re.search(rf"taskId=(\d+): {re.escape(package)}/", self.shell("am stack list", check=False))
        if not pid or not m:
            return False
        self.shell(f"am display move-stack {m.group(1)} {display}", check=False)
        time.sleep(3)
        if self.shell(f"pidof {package}", check=False).strip() != pid:
            return False
        out = self.shell("dumpsys activity activities | grep -E '^Display #|ResumedActivity'", check=False)
        block = re.search(rf"^Display #{display} .*?(?=^Display #|\Z)", out, re.M | re.S)
        return bool(block and f" {package}/" in block.group(0))

    def reclaim(self, package: str) -> bool:
        """交还（2026-12-04）：接管后游戏开在手机自己的屏幕上，原样搬回这块虚拟屏，不重新登录。
        False = nothing to move (no virtual display, game not running, or already here) or the move failed."""
        if self.display is None or not self.is_running(package) or self.foreground_package() == package:
            return False
        if not self.move_to(package, self.display):
            return False
        self.mute_app(package, True)
        return True

    def mute_app(self, package: str, muted: bool) -> None:
        """Silence just this app (Android's per-app "play audio" / "vibrate" switches); other apps keep theirs.
        Vibration too: a game on the virtual display still buzzes the phone in the user's hand (2026-12-03)."""
        mode = "ignore" if muted else "allow"
        self.shell(f"cmd appops set {package} PLAY_AUDIO {mode}; cmd appops set {package} VIBRATE {mode}", check=False)

    def notify(self, tag: str, title: str, text: str) -> None:
        """在手机通知栏发一条（shell 身份的 `cmd notification post`，同一个 tag 会覆盖上一条）。"""
        q = shlex.quote
        self.shell(f"cmd notification post -S bigtext -t {q(title)} {q(tag)} {q(text)}", check=False)

    def stop_app(self, package: str) -> None:
        self.shell(f"am force-stop {package}")

    def is_installed(self, package: str) -> bool:
        # 新手机上可能只装了 App、还没装游戏（2026-12-11）：pm path 找不到时退出码 1，空＝没装
        return bool(self.shell(f"pm path {package}", check=False).strip())

    def is_running(self, package: str) -> bool:
        # pidof exits 1 when the app is not running: "none" is an answer, not a failure
        return bool(self.shell(f"pidof {package}", check=False).strip())

    def foreground_package(self) -> str | None:
        if self.display is not None:    # the app on top of the virtual display, not of the tablet's own screen
            out = self.shell("dumpsys activity activities | grep -E '^Display #|ResumedActivity'", check=False)
            # Stay inside the requested display. Never use the unqualified global ResumedActivity.
            block = re.search(rf"^Display #{self.display}(?=\D|$).*?(?=^Display #|\Z)", out, re.M | re.S)
            if not block:
                return None
            section = block.group(0)
            key = "topResumedActivity" if "topResumedActivity" in section else "mResumedActivity"
            m = re.search(rf"^\s*{key}\s*[:=].*? ([\w.]+)/", section, re.M)
            return m.group(1) if m else None
        m = re.search(r"mCurrentFocus=.*?\s([\w.]+)/",
                      self.shell("dumpsys window | grep mCurrentFocus", check=False))
        return m.group(1) if m else None

    def screen_on(self) -> bool:
        # grep exits 1 on a dump without the line: unknown reads as "not awake"
        return "mWakefulness=Awake" in self.shell("dumpsys power | grep mWakefulness=", check=False)

    def wake(self) -> None:
        self.shell("input keyevent KEYCODE_WAKEUP")

    def sleep_screen(self) -> None:
        """Screen off (KEYCODE_SLEEP only ever turns it off, unlike the power key which toggles)."""
        self.shell("input keyevent KEYCODE_SLEEP")
