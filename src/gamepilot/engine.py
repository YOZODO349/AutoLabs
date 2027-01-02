"""The engine: runs a game pack's daily flow step by step, with no AI involved.

It only looks at the screen (video stream) and taps. Every step checks what it
sees afterwards; when something is not as expected it stops that segment, saves
a "fault packet" (screenshot + context) and reports it, instead of tapping on.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import yaml

from . import daily
from . import deadlines
from . import packs
from . import power as power_mod
from . import compat, vision
from .recognition import Reader
from .device.adb import Device, DeviceError, DeviceLocked
from .device.stream import ScreenStream, StreamStartError

ROOT = Path(__file__).resolve().parents[2]


class GameNotInstalled(Exception):
    """手机上没装这个游戏。"""


class Stopped(Exception):
    """The user pressed stop."""


class StepFailed(Exception):
    """The screen did not show what the step expected."""


class NetworkStuck(Exception):
    """The loading spinner stayed on screen past the limit."""


class SpendBlocked(Exception):
    """防误触充值 / 花钻（用户 2026-12-13）：这一下会落在充值、购买、花钻石的按钮上。没点，这一轮停下。
    故意不是 StepFailed：tasks.py 里接 StepFailed 的地方不能把它吞掉接着点。"""


class HomeLost(StepFailed):
    """go_home 试了一圈还是回不到主页（游戏卡在不认识的画面）：引擎强制重启游戏，回到主页后重做这一段。"""


class GameMaintenance(StepFailed):
    """游戏在停服维护（樱境：标题页弹「系统资讯 / 系统维护中」，2026-12-09 08:10）：不是程序的错，不重启游戏、不存故障包，
    这一轮停下，没做的段照旧记下（维护结束后续接或等下一次定时顺带补），并给手机发一条通知告诉用户。"""
    not_a_fault = True


_R = 150
_yy, _xx = np.mgrid[-_R:_R, -_R:_R]
_dist = np.hypot(_xx, _yy)
_RING = (_dist > 48) & (_dist < 92)
_ANGLE = ((np.degrees(np.arctan2(_yy, _xx)) + 360) % 360).astype(int)[_RING]
_ANGLE_COUNT = np.bincount(_ANGLE, minlength=360)


def spinner_visible(frame: np.ndarray) -> bool:
    """The game's network spinner: 8 dark spokes with glowing outlines around the screen centre.

    It rotates and sits on top of any background, so a picture match is unreliable.
    Instead we walk once around the centre and measure brightness by angle: the
    spokes make it rise and fall 16 times per turn, and nothing else on screen does.
    (Measured on saved frames: spinner 0.16-0.20, everything else under 0.04.)
    """
    h, w = frame.shape[:2]
    cy, cx = h // 2, w // 2
    g = frame[cy - _R:cy + _R, cx - _R:cx + _R].min(axis=2).astype(np.float32)
    profile = np.bincount(_ANGLE, weights=g[_RING], minlength=360) / _ANGLE_COUNT
    spectrum = np.abs(np.fft.rfft(profile - profile.mean()))
    return bool(spectrum[16] / (spectrum[1:40].sum() + 1e-6) > 0.09 and 2 * spectrum[16] / 360 > 10)


class Engine:
    SPINNER_LIMIT_S = 180      # spinner longer than this = network is stuck
    DIM = 0.75                 # a match darker than this is behind an overlay: do not tap

    def __init__(self, pack: str, device_config: str | Path = ROOT / "config" / "device.yaml"):
        self.data_root = ROOT
        self.pack_dir = packs.pack_dir(pack)
        self.dev = Device.from_config(device_config)
        if self.dev.direct and self.dev.virtual_display and compat.profile(ROOT) == "eco":
            compat.configure(self.dev, "eco")
        self.stream: ScreenStream | None = None
        self._scaled = (None, None)
        self.lock = threading.RLock()          # guards state shown to the UI
        self.dev_lock = threading.RLock()      # one thread talks to the tablet at a time
        self.log_lines: deque[dict] = deque(maxlen=400)
        self.status = "idle"                   # idle | running | done | incomplete | stopped
        self.message = ""
        self.maintenance = ""                  # 这一轮撞上游戏停服维护：写原因（面板、schedule.log 的结束语用它）
        self.started_at = self.finished_at = None
        self.fault: dict | None = None
        self.run_dir: Path | None = None
        self.run_label = ""                    # which run this is: "05:05 定时" / "手动" / "续接", for the daily overview
        self.run_slot = ""                     # the scheduled login (flow.yaml schedule id) it was started for, if any
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._takeover = False                 # 接管：这一轮收尾时把游戏搬到手机屏幕上，而不是关掉
        self.close_game_after_run = False
        self.game_closed = False
        self.probing = False                   # 正在做连接诊断（probe.py）：这时候不开跑，免得两边抢同一块后台屏幕
        self.handed_over = False               # 接管过、游戏还在手机屏幕上：面板显示「交还」
        self._ocr = None
        self._ocr_eco = False
        self._shot_no = 0
        self.attempted: set[str] = set()       # 本场已发出的一次性操作，段重试时不清空
        self._only_items: dict[str, str] = {}  # 单项运行时，每段允许执行的任务行
        self._restarts = 0                     # 这一轮因为回不到主页强制重启过几次游戏（保底，见 _run_segment）
        self.popups_cleared = 0                # 关过几次全局弹窗（只增不减）
        self._in_popup = False                 # 正在关全局弹窗（tasks.clear_popup 里自己也要点，别再套一层）
        self.spend_blocked = ""                # 这一轮被防误触拦下过：写原因，之后这一轮一下都不再点
        self._spend_ok = ""                    # 正在做玩家自己在面板里选了要花钻的那一步（allow_spend）
        self.shots: list[dict] = []            # 这一轮完成前 / 完成后的截图（选项 status_shots，见 _status_shots）
        self._shot_run: dict[str, dict] = {}   # 这一轮要截的每处：{item, seen（改得动它的段开跑了几个）, clean（最后一次改动之后截过）}
        self.tablet_asleep = False             # we turned the tablet screen off after a run; don't wake it for the preview
        self.day_reset_hour = 11               # the game's "new day" hour, per pack
        self.options_spec: list[dict] = []     # what the panel offers to set, from flow.yaml
        self.options: dict = {}                # the chosen values
        self._daily_file = ROOT / "runs" / f"daily_state_{pack}.json"
        self._counts_file = ROOT / "runs" / f"daily_counts_{pack}.json"
        self._pending_file = ROOT / "runs" / f"pending_{pack}.json"
        self._inherit_legacy_daily(pack)
        self.load_pack()

    def _inherit_legacy_daily(self, pack: str) -> None:
        """One-off: before packs were split per game, today's marks lived in daily_state.json.

        Without this the first run of a renamed pack forgets e.g. "blessing already done"
        and spends the once-a-day resource a second time.
        """
        legacy = ROOT / "runs" / "daily_state.json"
        if pack != "rise_of_eros" or self._daily_file.exists() or not legacy.exists():
            return
        try:
            state = json.loads(legacy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if state.get("day") == self._game_day():
            shutil.copyfile(legacy, self._daily_file)

    # ---- pack -------------------------------------------------------
    def load_pack(self) -> None:
        cfg = yaml.safe_load((self.pack_dir / "templates.yaml").read_text(encoding="utf-8"))
        self.pages = cfg.pop("pages", {})
        self.alts = cfg.pop("alts", {})     # 同一个东西的另一种样子（半透明按钮透出的底图换了）：{名字: [别的模板名]}，认不出本尊就试这些
        self.templates = {n: (vision.load(self.pack_dir / "templates" / f"{n}.png"), tuple(v["roi"]))
                          for n, v in cfg.items()}
        self.thresholds = {n: float(v["threshold"]) for n, v in cfg.items() if "threshold" in v}
        self.stroke_templates = {n for n, v in cfg.items() if v.get("strokes")}     # 只比亮色笔画、不看底图（标题页每个版本换背景）
        spec = importlib.util.spec_from_file_location(f"pack_{self.pack_dir.name}", self.pack_dir / "tasks.py")
        self.tasks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.tasks)
        flow = yaml.safe_load((self.pack_dir / "flow.yaml").read_text(encoding="utf-8"))
        self.game_name = flow["game"]
        self.game_title = flow.get("title") or flow["game"]     # 给人看的名字；game_name 是存进 result.json 认游戏用的
        self.day_reset_hour = int(flow.get("day_reset_hour", 11))
        self.options_spec = list(flow.get("options", []))
        self.flow_schedule = list(flow.get("schedule", []))
        self.flow = flow
        self.schedule = daily.effective_schedule(self.pack_dir.name, ROOT, flow)   # the daily logins (Beijing time, panel can move them; 手动模式＝一次「一键做完今天」), see tools/run_slot.py
        self.options = self._load_options()
        self.segments = [{
            "id": s["id"], "name": s["name"], "note": s.get("note", ""), "tip": s.get("tip", ""),
            "implemented": s["id"] in self.tasks.HANDLERS, "status": "pending", "detail": "",
            "steps": [{"id": k, "name": v, "status": "pending", "detail": ""} for k, v in s["steps"].items()],
        } for s in flow["segments"]]

    # ---- per-game options (shown in the panel) ----------------------
    def _options_file(self) -> Path:
        return ROOT / "config" / f"options_{self.pack_dir.name}.json"

    def _load_options(self) -> dict:
        """Defaults from flow.yaml, overridden by whatever the user set in the panel."""
        values = {o["id"]: o.get("default") for o in self.options_spec}
        path = self._options_file()
        self.legacy_text = {}
        private = [o["id"] for o in self.options_spec if o.get("private") and
                   o.get("type", "text") == "text" and not o.get("diamond")]
        previous = daily.previous_options(self.pack_dir.name, path.parent) if private else None
        if previous:
            old = compat.read_json(previous)
            self.legacy_text = {k: old[k] for k in private if isinstance(old.get(k), str) and old[k].strip()}
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            saved = {}
        except (OSError, ValueError):
            return values
        # A saved blank may be deliberate. Only fill missing keys automatically.
        if isinstance(saved, dict) and "status_shots" not in values:
            saved.pop("status_shots", None)
        options = {**values, **self.legacy_text, **saved} if isinstance(saved, dict) else values
        for spec in self.options_spec:
            if spec.get("type") == "plan":
                key = spec["id"]
                options[key] = deadlines.current_plan(spec, options[key])
        return options

    def option(self, key: str, fallback=None):
        return self.options.get(key, fallback)

    def save_options(self, values: dict) -> dict:
        """Persist only the keys this pack declares, and only values of the declared type."""
        with self.lock:
            return self._save_options(values)

    def _save_options(self, values: dict) -> dict:
        updated = dict(self.options)
        spec = {o["id"]: o for o in self.options_spec}
        for key, value in values.items():
            if key not in spec:
                continue
            kind = spec[key].get("type", "text")
            if kind == "int":
                value = max(0, int(value))
                if spec[key].get("max") is not None:
                    value = min(value, int(spec[key]["max"]))
            elif kind == "bool":
                value = bool(value)
            elif kind == "choice":
                choices = [c[0] for c in spec[key].get("choices", [])]
                # 旧配置码里的布尔开关迁为单选项时，面板用小写字符串表示原来的两档。
                if isinstance(value, bool) and str(value).lower() in choices:
                    value = str(value).lower()
                if value not in choices:
                    continue
            elif kind == "plan":            # 有序清单（如樱境降临要扫的关卡），每项是一个小字典，游戏包自己解释
                if not isinstance(value, list):
                    continue
                value = deadlines.current_plan(spec[key], [dict(v) for v in value if isinstance(v, dict)])
            else:
                value = str(value)
            updated[key] = value
        compat.save(self._options_file(), updated)
        self.options = updated
        return dict(self.options)

    # ---- device -----------------------------------------------------
    def ensure_device(self) -> None:
        """Connect, wake the screen and (re)start the video stream if needed."""
        with self.dev_lock:
            if self.stream and self.stream.alive():
                return
            if self.stream and self.dev.virtual_display and self.running():
                raise DeviceError("后台画面流已断开，已停止本轮操作")
            if self.stream:
                self.stream.stop()
                self.stream = None
            self.dev.connect(wait_s=12)
            if not self.dev.virtual_display:    # 虚拟屏不用平板自己的屏幕：不点亮它（半夜跑也不亮屏）
                self.dev.wake()
            vd = self.dev.virtual_display
            eco = compat.eco_enabled(self.dev)
            stream = ScreenStream(self.dev.serial, self.dev.width, self.dev.height, bit_rate=2_000_000 if eco else 4_000_000,
                                  max_fps=min(6, self.dev.stream_fps) if eco else self.dev.stream_fps,
                                  new_display=f"{vd['width']}x{vd['height']}/{vd['dpi']}" if vd else None,
                                  encoder=self.dev.video_encoder)
            stream.start()
            self.stream, self.dev.display = stream, stream.display_id
            if vd:
                self._guard = compat.FrameGuard(self.log, self.check_stop)
                self.dev.check_input = self._check_input
                if not self.dev.display or self.dev.display < 0:
                    self.release_device()
                    raise DeviceError("未取得后台屏幕，已停止操作")
                if self.dev.direct and not self.probing:
                    info = compat.inspect(self.dev)
                    self.log(f"后台屏幕 {vd['width']}×{vd['height']}，系统返回 {info}")
                    if info.get("group") == 0:
                        self.log("后台屏幕跟随主屏供电，保留亮屏解锁", "warn")
                    if info.get("rotation", 0) != 0:
                        self.release_device()
                        raise DeviceError("后台屏幕发生旋转，已停止操作")

    def _check_input(self):
        stream = self.stream
        if not stream or not stream.alive():
            raise DeviceError("后台画面流已断开，已取消输入")
        img, age = stream.latest()
        if img is None:
            raise DeviceError("后台还没有画面，已取消输入")
        compat.check_size(self.dev.virtual_display, img.shape[1], img.shape[0])
        if not self.probing:
            self._guard.check(stream, age, self.dev, self.tasks.PACKAGE, before_input=True)

    def release_device(self, *, restore_audio: bool = True) -> None:
        with self.dev_lock:
            if self.stream:
                self.stream.stop()
                self.stream = None
            if restore_audio and self.dev.display is not None:
                try:                    # 虚拟屏上是静音跑的：收场时把声音还回去，免得以后自己开游戏没声音
                    self.dev.mute_app(self.tasks.PACKAGE, False)
                except (DeviceError, RuntimeError, OSError):
                    pass
            self._scaled = (None, None)
            if self._ocr is not None:
                self._ocr.clear()
            self.dev.check_input = None
            self.dev.display = None     # the virtual display (and the game on it) goes away with the stream

    @property
    def dev_word(self) -> str:
        return "手机" if self.dev.direct else "平板"

    def takeover(self) -> tuple[bool, str]:
        """接管：停掉这一轮，把虚拟屏上的游戏原样搬到手机自己的屏幕上、恢复声音，交给玩家。没做完的段照常记进「续接」。

        2026-12-04 手机（HyperOS）实测：`am display move-stack` 搬过去还是同一个进程、不用重新登录。
        平板（2026-12-01）上搬屏会让游戏界面重建、游戏自己退出，所以搬不过去（进程没了）时退回老办法：在主屏上重新打开。
        搬屏在这一轮的线程收尾时做（_hand_over），不能等它收尾完再做：收尾会关掉虚拟屏，游戏跟着被关。
        主屏模式下游戏本来就在眼前，只停止。
        """
        if not self.dev.virtual_display:
            self.stop()
            return False, f"游戏就在{self.dev_word}屏幕上，已停止自动操作"
        if not self.running():
            return False, "现在没有在跑，游戏不在后台的屏幕上"
        self._takeover = True
        self.stop()
        return True, f"已停止自动操作，正在把游戏搬到{self.dev_word}屏幕上（不用重新登录）"

    def _hand_over(self) -> None:
        """At the end of the run that was taken over: move the game to the phone's own screen, then drop the virtual display."""
        self._takeover = False
        pkg, moved = self.tasks.PACKAGE, False
        with self.dev_lock:                 # the preview must not make a new virtual display in between
            try:
                self.dev.mute_app(pkg, False)
                self.dev.shell("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard", check=False)
                moved = self.dev.display is not None and self.dev.move_to_main(pkg)
            except (DeviceError, RuntimeError, OSError) as e:
                self.log(f"接管：搬屏出错：{e}", "warn")
            self.release_device()           # the virtual display goes away; the game is no longer on it
            if not moved:
                self.log("接管：游戏没能原样搬过来，改为在屏幕上重新打开（要重新加载）", "warn")
                try:
                    self.dev.start_app(pkg)     # no virtual display now: opens on the device's own screen
                except (DeviceError, RuntimeError, OSError) as e:
                    self.log(f"接管：游戏没能开到{self.dev_word}屏幕上：{e}", "error")
                    return
        self.handed_over = True
        self.log(f"接管：游戏已在{self.dev_word}屏幕上" + ("（原样搬过来的，右下角「重启获得最佳显示」是系统按钮，别点，点了要重新登录）" if moved else "")
                 + "；玩完点面板上的「交还」", "warn")

    def give_back(self) -> tuple[bool, str]:
        """交还：把接管时搬到手机屏幕上的游戏原样搬回后台屏幕，接着做今天没做完的（续接）；没有没做完的就只搬回去再收尾。"""
        ids = self.pending_ids() or [getattr(self.tasks, "BOOT", "boot")]
        if not self.start(ids, label="交还"):
            return False, "已经在运行中"
        return True, "正在把游戏搬回后台屏幕" + ("，接着做没做完的" if len(ids) > 1 else "")

    def _close_finished_game(self) -> bool:
        """Only stop the game on our own display, before releasing the stream or locking the phone."""
        with self.dev_lock:
            pkg = self.tasks.PACKAGE
            if (pkg != self.flow.get("package") or not re.fullmatch(r"\w+(?:\.\w+)+", pkg)
                    or pkg.startswith("com.android.") or pkg in {"com.gamepilot.app", "moe.shizuku.privileged.api"}):
                self.log("无法确认目标游戏，未关闭应用", "warn")
                return False
            try:
                if (self.dev.virtual_display and self.dev.display is None) or self.dev.foreground_package() != pkg:
                    self.log("无法确认游戏仍在任务屏幕上，未关闭游戏", "warn")
                    return False
                if self._takeover or self._stop.is_set():
                    return False
                self.dev.stop_app(pkg)
                for attempt in range(4):
                    if attempt:
                        time.sleep(.2)
                    if not self.dev.is_running(pkg):
                        self.log("任务完成，已关闭游戏")
                        return True
                self.log("关闭后游戏进程仍在运行", "warn")
            except (DeviceError, RuntimeError, OSError) as exc:
                self.log(f"无法确认游戏已关闭：{exc}", "warn")
            return False

    def sleep_tablet(self) -> None:
        """Stop the stream. Only turn the screen off when running on the tablet's own screen."""
        with self.dev_lock:
            self.release_device()
            if self.dev.virtual_display:    # 虚拟屏：平板自己的屏幕可能有人在用，不去关它
                return
            try:
                self.dev.sleep_screen()
            except (DeviceError, RuntimeError, OSError) as e:
                self.log(f"平板息屏没成功：{e}", "warn")
                return
            self.tablet_asleep = True
        self.log("已让平板息屏省电（下次运行会自动亮屏）")

    def frame(self) -> np.ndarray:
        self.ensure_device()
        img, age = self.stream.latest()
        vd = self.dev.virtual_display
        if vd:
            if img is None:     # nothing has been started on the virtual display yet
                return np.zeros((self.dev.height, self.dev.width, 3), np.uint8)
            compat.check_size(vd, img.shape[1], img.shape[0])
            if self.running() and not self.probing and self._guard.check(self.stream, age, self.dev, self.tasks.PACKAGE):
                img, _ = self.stream.latest()
                if img is None:
                    raise DeviceError("后台画面流已断开，已停止本轮操作")
                compat.check_size(vd, img.shape[1], img.shape[0])
            # ScreenStream replaces an ndarray on each new frame. Reuse only that exact object.
            source, scaled = self._scaled
            if source is not img:
                scaled = cv2.resize(img, (self.dev.width, self.dev.height), interpolation=cv2.INTER_CUBIC)
                self._scaled = (img, scaled)
            return scaled
        return img

    # ---- reporting --------------------------------------------------
    def log(self, text: str, level: str = "info") -> None:
        with self.lock:
            self.log_lines.append({"t": datetime.now(self.GAME_TZ).strftime("%H:%M:%S"), "level": level, "text": text})
        if self.run_dir:
            with open(self.run_dir / "run.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now(self.GAME_TZ):%H:%M:%S} [{level}] {text}\n")

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "game": self.game_name, "pack": self.pack_dir.name, "label": self.run_label, "slot": self.run_slot, "status": self.status, "message": self.message,
                "started_at": self.started_at, "finished_at": self.finished_at,
                "run": self.run_dir.name if self.run_dir else "",
                "segments": json.loads(json.dumps(self.segments)),
                "log": list(self.log_lines), "fault": self.fault, "pending": self.pending(),
                "handed_over": self.handed_over, "shots": json.loads(json.dumps(self.shots)),
            }

    def _save_frame(self, tag: str) -> None:
        """Keep one picture per step: this becomes the replay library for testing later changes."""
        if not (self.run_dir and self.stream):
            return
        img, _ = self.stream.latest()
        if img is not None:
            self._shot_no += 1
            cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(
                str(self.run_dir / "frames" / f"{self._shot_no:03d}_{tag}.jpg"))

    def _save_fault(self, seg: dict, step: dict | None, reason: str) -> None:
        name = f"fault_{seg['id']}_{step['id'] if step else 'x'}"
        img = self.frame()
        cv2.imencode(".png", img)[1].tofile(str(self.run_dir / f"{name}.png"))
        info = {"segment": seg["name"], "step": step["name"] if step else None, "reason": reason,
                "time": datetime.now().isoformat(timespec="seconds"),
                "image": f"/runs/{self.run_dir.name}/{name}.png",
                "folder": str(self.run_dir),
                "recent_log": [l["text"] for l in list(self.log_lines)[-15:]]}
        (self.run_dir / f"{name}.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.lock:
            self.fault = info

    # ---- what handlers use ------------------------------------------
    def check_stop(self) -> None:
        if self._stop.is_set():
            raise Stopped()

    def sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check_stop()
            time.sleep(min(0.1, max(0.0, end - time.monotonic())))

    def see(self, name: str, frame: np.ndarray | None = None, threshold: float | None = None) -> vision.Match | None:
        """Is this template (or page = several templates at once) on screen? Returns the first match."""
        frame = self.frame() if frame is None else frame
        if name in self.pages:
            found = [self.see(n, frame, threshold) for n in self.pages[name]]
            if not all(found):
                return None
            return min(found, key=lambda m: m.brightness)
        tpl, roi = self.templates[name]
        if threshold is None:   # templates.yaml may set a stricter per-template threshold
            threshold = self.thresholds.get(name, 0.8)
        m = vision.find(frame, tpl, roi, threshold, name in self.stroke_templates)
        for alt in () if m else self.alts.get(name, ()):
            m = m or self.see(alt, frame, threshold)
        return m

    def wait(self, names: str | list[str], timeout: float = 30, what: str = "") -> tuple[str, vision.Match]:
        """Wait until one of the named things is clearly on screen (not dimmed, no spinner).

        Time spent under the network spinner does not count towards the timeout.
        On timeout the step fails and a fault package is saved for an agent to read.
        """
        names = [names] if isinstance(names, str) else names
        waited = spin = 0.0
        closed = 0
        last = time.monotonic()
        announced = False
        while True:
            self.check_stop()
            frame = self.frame()
            now = time.monotonic()
            if self.busy(frame):
                spin += now - last
                if not announced:
                    self.log("画面在转圈（网络等待），只等不点")
                    announced = True
                if spin > self.SPINNER_LIMIT_S:
                    raise NetworkStuck(f"转圈超过 {self.SPINNER_LIMIT_S} 秒")
            else:
                if announced:
                    self.log(f"转圈结束（等了 {spin:.0f} 秒）")
                    announced = False
                waited += now - last
                spin = 0.0
                for n in names:
                    m = self.see(n, frame)
                    if m and m.brightness > self.DIM:
                        return n, m
                if self.clear_popup(frame):
                    closed += 1
                    if closed > 8:
                        raise NetworkStuck("断线弹窗反复出现")
                    last = time.monotonic()
                    continue
                # nothing we wait for is there: is a known pop-up in the way? (global rules)
                for n, label in getattr(self.tasks, "INTERRUPTS", []):
                    m = self.see(n, frame, 0.85)
                    if m and n not in names:
                        check = getattr(self.tasks, "check_maintenance", None)
                        if check:                       # 维护弹窗和断线弹窗长得一样（同一个「确认」），点之前先看是不是维护
                            check(self, frame)
                        self.guard_tap(m.x, m.y, label, frame)
                        with self.dev_lock:
                            self.dev.tap(m.x, m.y)
                        closed += 1
                        if closed > 4:
                            raise NetworkStuck(f"{label}反复出现")
                        self.log(f"关掉挡路的弹窗：{label}", "warn")
                        self._save_frame(f"interrupt_{n}")
                        time.sleep(1.5)
                        break
                if waited > timeout:
                    reason = f"等了 {timeout:.0f} 秒，没有看到{what or '、'.join(names)}"
                    raise StepFailed(reason)
            last = now
            time.sleep(0.2)

    def clear_popup(self, frame: np.ndarray | None = None) -> tuple[int, int] | None:
        """Global pop-ups that can show up at any moment (tasks.clear_popup; 樱境 2026-12-11 user: the disconnect window).
        Checked before every tap, before reading text and first thing when a segment gets stuck.
        Returns where the pop-up was tapped away, or None when there was none."""
        hook = getattr(self.tasks, "clear_popup", None)
        if not hook or self._in_popup:
            return None
        self._in_popup = True
        try:
            hit = hook(self, self.frame() if frame is None else frame)
            if hit:
                self.popups_cleared += 1        # 调用的地方可以比前后的数，知道刚才那一下是不是被弹窗吃了
            return hit
        finally:
            self._in_popup = False

    def tap(self, x: int, y: int, label: str = "") -> None:
        """Tap, but never while the spinner is showing, and never into a global pop-up (closed first)."""
        t0 = time.monotonic()
        guard = getattr(self, "_guard", None)
        generation = guard.recoveries if guard else 0
        cleared = 0
        while True:
            frame = self.frame()
            if guard and guard.recoveries != generation:
                raise DeviceError("游戏已返回，已取消遮挡前的点击，请点「继续」重新识别")
            if self.busy(frame):
                self.check_stop()
                if time.monotonic() - t0 > self.SPINNER_LIMIT_S:
                    raise NetworkStuck(f"转圈超过 {self.SPINNER_LIMIT_S} 秒")
                time.sleep(0.3)
                continue
            hit = self.clear_popup(frame)
            if not hit:
                break
            cleared += 1
            if cleared > 8:
                raise NetworkStuck("断线弹窗反复出现")
            if abs(x - hit[0]) < 300 and abs(y - hit[1]) < 150:
                return                          # 这一下本来就是去点弹窗按钮的，已经点过了
        self.guard_tap(x, y, label, frame)
        with self.dev_lock:
            px, py = self.dev.tap(x, y)
        self.log(f"点击{label}（{px}, {py}）")

    # ---- 防误触充值 / 花钻（用户 2026-12-13，学 cherrytale-auto 的两层护栏）：一直开着，面板里没有开关 ----
    # 每个游戏在 tasks.SPEND_GUARD 里写自己的规则（两个游戏的画面不一样，不共用）：
    #   zones      禁区：(x, y, w, h) 落在里面就不点（顶栏货币旁的「+」这类只通向购买的按钮）；
    #              (x, y, w, h, 标题框, 字) ＝只在标题框里认得出那个字时才算禁区（某个弹窗里的某几格）
    #   words      落点复核：点之前认一遍落点所在的那一条按钮（左右各 GUARD_STRIP[0]、上下各 GUARD_STRIP[1]），
    #              认出这些字（正则）就不点；同一条里有 free 的字（「免费」）不算
    #   confirm / body_roi / body_words   落点是「确认」这类按钮时，再认一遍弹窗正文，正文里有花钱的字也不点
    # 拦下＝存一张标了落点的截图、这一轮停下、发通知；玩家自己在面板里选了要花钻的步骤用 `with e.allow_spend("…")` 放行。
    GUARD_STRIP = (300, 55)

    @contextmanager
    def allow_spend(self, why: str):
        """玩家在面板里选了要花钻的那一步（买体力、买次数、宴席邀好友…）：这里面的点击不过防误触。"""
        before, self._spend_ok = self._spend_ok, why
        try:
            yield
        finally:
            self._spend_ok = before

    def guard_verdict(self, x: int, y: int, frame: np.ndarray) -> tuple[str, tuple[int, int, int, int]] | None:
        """这一下该不该拦：返回（原因, 画在截图上的框）；不用拦返回 None。"""
        rules = getattr(self.tasks, "SPEND_GUARD", None)
        if not rules:
            return None
        for zone in rules.get("zones", ()):
            zx, zy, zw, zh = zone[:4]
            if not (zx <= x < zx + zw and zy <= y < zy + zh):
                continue
            if len(zone) == 4:
                return "落点在购买入口的禁区里", (zx, zy, zw, zh)
            if zone[5] in re.sub(r"\s", "", self.ocr_spots([zone[4]], frame)):
                return f"落点在「{zone[5]}」窗的禁区里", (zx, zy, zw, zh)
        dx, dy = self.GUARD_STRIP
        h0, w0 = frame.shape[:2]
        x0, y0 = max(0, x - dx), max(0, y - dy)
        strip = (x0, y0, min(w0, x + dx) - x0, min(h0, y + dy) - y0)
        text = re.sub(r"\s", "", self.ocr_spots([strip], frame))
        hit = re.search(rules["words"], text) if rules.get("words") else None
        if hit and not (rules.get("free") and re.search(rules["free"], text)):
            return f"落点的按钮上认出「{hit.group(0)}」", strip
        if rules.get("confirm") and rules.get("body_roi") and re.search(rules["confirm"], text):
            body = re.sub(r"\s", "", self.ocr_spots([rules["body_roi"]], frame))
            hit = re.search(rules["body_words"], body)
            if hit:
                return f"确认窗的正文里认出「{hit.group(0)}」", tuple(rules["body_roi"])
        return None

    def guard_tap(self, x: int, y: int, label: str, frame: np.ndarray) -> None:
        """点之前过一遍防误触；该拦就存图、记下、抛 SpendBlocked（这一轮之后一下都不再点）。"""
        if self.spend_blocked:
            raise SpendBlocked(self.spend_blocked)
        if self._spend_ok:
            return
        verdict = self.guard_verdict(x, y, frame)
        if not verdict:
            return
        why, (bx, by, bw, bh) = verdict
        self.spend_blocked = f"防误触：要点{label or '这一下'}（{x}, {y}），{why}，没有点，这一轮停下"
        if self.run_dir:
            img = frame.copy()
            cv2.rectangle(img, (bx, by), (bx + bw, by + bh), (0, 0, 255), 4)
            cv2.drawMarker(img, (x, y), (0, 0, 255), cv2.MARKER_CROSS, 60, 4)
            cv2.imencode(".png", img)[1].tofile(str(self.run_dir / "spend_blocked.png"))
        self.log(self.spend_blocked, "error")
        raise SpendBlocked(self.spend_blocked)

    def busy(self, frame: np.ndarray) -> bool:
        """The game is waiting on the network: taps are ignored. The spinner, plus the pack's own
        loading picture if it has one (tasks.BUSY, e.g. a mascot animation shown while the network is slow)."""
        pack_busy = getattr(self.tasks, "BUSY", None)
        return spinner_visible(frame) or bool(pack_busy and pack_busy(frame))

    def settled_frame(self) -> np.ndarray:
        """A frame with no loading picture on it; reading text under one finds nothing."""
        t0 = time.monotonic()
        announced = False
        cleared = 0
        while True:
            frame = self.frame()
            if not self.busy(frame):
                if cleared < 3 and self.clear_popup(frame):
                    cleared += 1                 # 最多关 3 次：关不掉就把这一帧交回去，由调用的地方按读不到字处理
                    continue
                if announced:
                    self.log(f"加载结束（等了 {time.monotonic() - t0:.0f} 秒）")
                return frame
            if not announced:
                self.log("画面在加载（网络卡），只等不点")
                announced = True
            if time.monotonic() - t0 > self.SPINNER_LIMIT_S:
                raise NetworkStuck(f"加载超过 {self.SPINNER_LIMIT_S} 秒")
            self.check_stop()
            time.sleep(0.4)

    def _reader(self) -> Reader:
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            self._ocr_eco = compat.eco_enabled(self.dev)
            opts = {"intra_op_num_threads": 3, "inter_op_num_threads": 1} if self._ocr_eco else {}
            self._ocr = Reader(RapidOCR(**opts))
        return self._ocr

    def ocr_text(self, roi: tuple[int, int, int, int], frame: np.ndarray | None = None) -> str:
        """Read the text inside a screen area (OCR = optical character recognition)."""
        frame = self.settled_frame() if frame is None else frame
        x, y, w, h = roi
        result = self._reader().read(frame[y:y + h, x:x + w], enlarge=True)
        return " ".join(r[1] for r in result) if result else ""

    def ocr_upright(self, roi: tuple[int, int, int, int], frame: np.ndarray | None = None) -> str:
        """固定正向的数字栏，避免方向分类把 0/9 翻成 6/0、99999 翻成 66666。"""
        frame = self.settled_frame() if frame is None else frame
        x, y, w, h = roi
        result = self._reader().read(frame[y:y + h, x:x + w], enlarge=True, upright=True)
        return " ".join(r[1] for r in result) if result else ""

    def ocr_boxes(self, roi: tuple[int, int, int, int], frame: np.ndarray | None = None) -> list[tuple[str, int, int]]:
        """Each piece of text found in the area, with the screen position of its centre."""
        frame = self.settled_frame() if frame is None else frame
        x, y, w, h = roi
        result = self._reader().read(frame[y:y + h, x:x + w])
        return [(text, x + int(sum(p[0] for p in box) / 4), y + int(sum(p[1] for p in box) / 4))
                for box, text, _ in (result or [])]

    SPOTS_MIN_SIDE = 160

    def ocr_spots(self, rois, frame: np.ndarray | None = None) -> str:
        """Read a few small areas in one pass instead of the whole screen: for the big, clear words of
        pop-ups and page titles (small digits still go through ocr_text / ocr_ints).

        2026-12-06: reading the whole screen costs the phone 6.5 s and 24 s of CPU, and the loops that
        look for pop-ups did it every round. The areas are cut out, put under each other and read once,
        at the size they are: the text finder normally enlarges a picture until its short side is 736 px,
        which makes a thin strip cost half as much as the whole screen.
        """
        frame = self.settled_frame() if frame is None else frame
        result = self._reader().read(self.stack_crops(frame, rois), short_side=self.SPOTS_MIN_SIDE)
        return " ".join(r[1] for r in result) if result else ""

    def read_counts(self, items: list[dict], frame: np.ndarray) -> dict[str, str]:
        """道具前后对比（用户 2026-12-07）：每样道具的数字框拼成一张认一次（手机上一处 0.5–1 秒），按上下位置分回各样。

        数字照原样留「/」「~」（体力 6/200、名次 11~50），去掉逗号和「+」「场」这类字；text: True 的原样留文字。
        读不出的给空字符串。顺带记下每样数字最左边在画面上的 x（`count_lefts`，tools/cut_item_icons.py 剪图标时用）。"""
        self.count_lefts: dict[str, int] = {}
        if not items:
            return {}
        h0, w0 = frame.shape[:2]
        bands, y = [], 0
        for it in items:
            x, y1, w, h = it["num"]
            hh = max(0, min(h0, y1 + h) - max(0, y1))
            bands.append((y, y + hh))
            y += hh + 12
        found: dict[int, list[tuple[float, str]]] = {}
        # 写了 bar 的（欲神顶栏：整条靠右排，哪个数字位数一变，它左边的全跟着挪）：写死的数字框会切掉前几位
        # （2026-12-07：水晶 15749 读成 5749、红钻 20 读成 0，图标也跟着剪歪）。整条认一次，从左到右第几串数字就是第几样。
        for bar in dict.fromkeys(it["bar"] for it in items if it.get("bar")):
            idx = [i for i, it in enumerate(items) if it.get("bar") == bar]
            groups = self._bar_groups(frame, bar)
            if len(groups) == len(idx):
                for i, g in zip(idx, groups):
                    found[i] = [(l - items[i]["num"][0], r - items[i]["num"][0], t) for l, r, t in g]
        by_bar = set(found)
        if len(by_bar) < len(items):
            result = self._reader().read(self.stack_crops(frame, [it["num"] for it in items]))
            for box, text, _ in result or []:
                cy = sum(p[1] for p in box) / 4
                i = next((i for i, (t, b) in enumerate(bands) if t - 6 <= cy < b + 6), None)
                if i is not None and i not in by_bar:
                    found.setdefault(i, []).append((min(p[0] for p in box), max(p[0] for p in box), text))
        out = {}
        for i, it in enumerate(items):
            spans = sorted(found.get(i, []))
            raw = "".join(t for _, _, t in spans).replace(" ", "")
            digits = [l for l, _, t in spans if re.search(r"\d", t)]
            if digits:
                self.count_lefts[it["id"]] = max(0, it["num"][0]) + int(digits[0])
            if it.get("text"):
                out[it["id"]] = raw.replace("川", "III")
                continue
            nums = self._merge_overlaps([(l, r, re.sub(r"[^\d/~]", "", t.replace(",", ""))) for l, r, t in spans])
            if not nums and it.get("dash") and (set(raw) <= set("-—–一_") if raw else self._only_a_dash(frame, it["num"])):
                out[it["id"]] = it["dash"]           # 「我的排名  -」或干脆空着＝没上榜
                continue
            # 「33 / 180」常被认成「33」「180」两块、斜杠丢了：几块数字之间补回「/」
            out[it["id"]] = "/".join(nums) if len(nums) > 1 and not any("/" in n for n in nums) else "".join(nums)
        return out

    def _bar_groups(self, frame: np.ndarray, bar: tuple[int, int, int, int], join: int = 60) -> list[list[tuple[float, float, str]]]:
        """一条顶栏里的几串数字，从左到右；每串是几块 (左, 右, 字)，坐标是整幅画面的 x。
        只留带数字或「/」「~」的块（图标、「+」认出来的字不要）；左右隔不到 join 像素的算同一串（「33」「/」「180」）。"""
        x, y, w, h = bar
        result = self._reader().read(frame[max(0, y):y + h, max(0, x):x + w])
        spans = sorted((min(p[0] for p in box) + x, max(p[0] for p in box) + x, text) for box, text, _ in result or []
                       if re.search(r"[\d/~]", text))
        groups: list[list] = []
        for sp in spans:
            if groups and sp[0] - groups[-1][-1][1] < join:
                groups[-1].append(sp)
            else:
                groups.append([sp])
        return [g for g in groups if any(re.search(r"\d", t) for _, _, t in g)]

    @staticmethod
    def _only_a_dash(frame: np.ndarray, roi: tuple[int, int, int, int]) -> bool:
        """框里空着，或只有一小横（找字器认不出「-」）：亮点围成的范围扁而矮。"""
        x, y, w, h = roi
        ys, xs = np.nonzero(cv2.cvtColor(frame[max(0, y):y + h, max(0, x):x + w], cv2.COLOR_BGR2GRAY) > 200)
        if len(xs) < 6:
            return True
        bw, bh = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1
        return bh <= h * 0.25 and bw >= 2 * bh and bw <= w * 0.25

    @staticmethod
    def _merge_overlaps(spans: list[tuple[float, float, str]]) -> list[str]:
        """找字器有时把一串数字认成左右重叠的两块（「3 / 1」+「180」、「105」+「5/200」，半尺寸放大的图上常见）：
        两块左右重叠时，前一块的尾巴和后一块的开头相同的那几个字只留一份。"""
        out: list[list] = []
        for l, r, t in spans:
            if not t:
                continue
            if out and l < out[-1][1] - 4:
                prev = out[-1][2]
                k = next((k for k in range(min(len(prev), len(t)), 0, -1) if prev.endswith(t[:k])), 0)
                out[-1][2], out[-1][1] = prev + t[k:], max(out[-1][1], r)
            else:
                out.append([l, r, t])
        return [t for _, _, t in out]

    def ocr_ints(self, roi: tuple[int, int, int, int], frame: np.ndarray | None = None) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", self.ocr_text(roi, frame).replace(",", ""))]

    # ---- 活动结束倒计时（用户 2026-12-06）：tasks.py 路过活动页时把官方显示的时间读出来，面板按它倒数 ----
    def note_deadline(self, key: str, name: str, roi: tuple[int, int, int, int] | None, kind: str, frame: np.ndarray | None = None,
                      label: str = "", raw: str | None = None, expect: float | None = None) -> float | None:
        """Read the game's own countdown (kind "left": 「13d 03:21:25」) or period (kind "period":
        「2026/11/10 11:00～2026/12/08 10:59」) inside roi and remember when the activity ends.
        Never fails the step: unreadable = one log line. Returns the end (timestamp) or None.
        label: what is being counted down to when it is not "the activity ends" (shown on the panel, e.g. 距开始).
        raw: the text, when the caller has already read it (then roi is not read again).
        expect: the end the catalog says; a reading that agrees with it replaces an old one at once (deadlines.record)."""
        try:
            now = time.time()
            raw = (self.ocr_text(roi, frame) if raw is None else raw).strip()
            what = label.removesuffix("还剩").removeprefix("距") or "结束"
            if kind == "left":
                left = deadlines.parse_left(raw)
                end = now + left if left is not None else None
            else:
                end = deadlines.parse_period(raw)
            if end is None:
                self.log(f"活动倒计时没读出来「{name}」：{raw[:40] or '（空）'}", "warn")
                return None
            how = deadlines.record(self.pack_dir.name, ROOT, key, name, end, raw, kind, now, label, expect)
            when = datetime.fromtimestamp(end, self.GAME_TZ).strftime("%m-%d %H:%M")
            if how == "doubt":
                self.log(f"活动倒计时「{name}」这次读到「{raw}」（{when} {what}），和之前记的差得多，先不改，下次再读到一样的才改", "warn")
            elif how != "same":
                self.log(f"活动倒计时「{name}」：游戏里显示「{raw}」→ {when} {what}")
            return end
        except Exception as e:                         # 只是顺手读一眼，出什么错都不能耽误这一段
            self.log(f"活动倒计时没读成「{name}」：{e}", "warn")
            return None

    def forget_deadline(self, key: str) -> None:
        """Drop a countdown that no longer applies (樱境荣耀之巅：开赛后拿掉「距开始」那条)."""
        deadlines.forget(self.pack_dir.name, ROOT, key)

    # ---- once-a-day memory, for actions the game itself does not count ----
    GAME_TZ = timezone(timedelta(hours=8))   # GMT+8, the server's clock, whatever this PC's is
    _daily_file: Path                        # set per pack in __init__ (runs/daily_state_<pack>.json)

    def _game_day(self) -> str:
        return (datetime.now(self.GAME_TZ) - timedelta(hours=self.day_reset_hour)).strftime("%Y-%m-%d")

    def done_today(self, key: str) -> bool:
        try:
            state = json.loads(self._daily_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return state.get("day") == self._game_day() and key in state.get("done", [])

    def mark_today(self, key: str) -> None:
        done = []
        try:
            state = json.loads(self._daily_file.read_text(encoding="utf-8"))
            if state.get("day") == self._game_day():
                done = state.get("done", [])
        except (OSError, ValueError):
            pass
        # 消耗操作依赖当日记录，先写临时文件再替换，防止中断时抹掉此前的标记。
        compat.save(self._daily_file, {"day": self._game_day(), "done": sorted({*done, key})})

    # ---- per-day tallies (e.g. sweeps per stage), kept for the last 30 game days ----
    def _all_counts(self) -> dict:
        try:
            return json.loads(self._counts_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def counts_today(self) -> dict:
        return self._all_counts().get(self._game_day(), {})

    def add_count(self, key: str, n: int) -> int:
        """Add n to today's tally for key; returns today's total."""
        data = self._all_counts()
        day = data.setdefault(self._game_day(), {})
        day[key] = day.get(key, 0) + n
        data = dict(sorted(data.items())[-30:])
        self._counts_file.parent.mkdir(exist_ok=True)
        self._counts_file.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return day[key]

    # ---- unfinished work: a run stopped or failed part-way is remembered until the game day ends ----
    PENDING_WHY = {"pending": "没轮到", "running": "被停止", "stopped": "被停止", "failed": "失败"}

    def pending(self) -> dict | None:
        """What earlier runs this game day left undone, or None.

        {"day", "since", "labels": [which runs], "segments": [{"id", "name", "why"}]}
        """
        try:
            data = json.loads(self._pending_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        known = {s["id"] for s in self.segments}
        off = daily.load_items_off(self.pack_dir.name, ROOT, self.flow)
        known -= daily.switches(self.flow, off)[0]   # 配置里后来不勾了的不再算没做完
        data["segments"] = [s for s in data.get("segments", [])
                            if s.get("id") in known and s.get("only_item") not in off]
        if data["segments"] and all("origin" in s for s in data["segments"]):
            self._pending_summary(data)
        return data if data.get("day") == self._game_day() and data["segments"] else None

    def _pending_summary(self, data: dict) -> None:
        remaining = sorted(data["segments"], key=lambda s: daily.slot_pos(s["since"][-5:], self.day_reset_hour))
        data["since"] = remaining[0]["since"]
        data["labels"] = list(dict.fromkeys(s["origin"] for s in remaining if s["origin"]))

    def pending_ids(self) -> list[str]:
        """Segments that finish today's leftovers; the boot segment goes first so the game is open."""
        p = self.pending()
        if not p:
            return []
        ids = [s["id"] for s in p["segments"]]
        boot = getattr(self.tasks, "BOOT", "boot")
        if boot not in ids and any(s["id"] == boot for s in self.segments):
            ids.insert(0, boot)
        return ids

    def mark_attempted(self, segment: str) -> None:
        """Save the guard before tapping, including for a crash followed by an explicit resume."""
        self.attempted.add(segment)
        pending = self.pending()
        if not pending:
            return
        for item in pending["segments"]:
            if item["id"] == segment:
                item["attempted"] = True
                compat.save(self._pending_file, pending)
                break

    def clear_pending(self) -> None:
        self._pending_file.unlink(missing_ok=True)

    def _remember_pending(self, segment_ids: list[str], label: str) -> None:
        """After a run: today's leftovers = earlier leftovers this run did not touch + what this run left undone."""
        old = self.pending() or {}
        left = {}
        for s in self.segments:
            if s["id"] in segment_ids and s["status"] in self.PENDING_WHY:
                why = self.PENDING_WHY[s["status"]]
                if s["status"] == "failed" and s["detail"]:
                    why += f"（{s['detail']}）"
                left[s["id"]] = {"id": s["id"], "name": s["name"], "why": why}
                if key := self._only_items.get(s["id"]):
                    left[s["id"]]["only_item"] = key
                if s["id"] in self.attempted:
                    left[s["id"]]["attempted"] = True
        if left:
            # 领奖类的段（樱境：任务）排在没做完的段后面：续接把那些做完后会多出能领的，所以也留进续接再做一次
            first_left = min(segment_ids.index(i) for i in left)
            for i in getattr(self.tasks, "REDO_AFTER_LEFTOVERS", ()):
                seg = next((s for s in self.segments if s["id"] == i), None)
                if seg and i in segment_ids and i not in left and segment_ids.index(i) > first_left:
                    left[i] = {"id": i, "name": seg["name"], "why": "前面有段没做完，续接做完后再领一次"}
        merged = {**{s["id"]: s for s in old.get("segments", []) if s["id"] not in segment_ids}, **left}
        if not merged:
            self.clear_pending()
            return
        order = [s["id"] for s in self.segments]
        now = datetime.now(self.GAME_TZ).strftime("%m-%d %H:%M")
        # 重试仍归首次未完成的场次；旧格式没有逐段来源，不能把所有旧场次都挂到新任务上。
        previous = {s["id"]: s for s in old.get("segments", [])}
        labels = old.get("labels", [])
        for sid, seg in merged.items():
            prior = previous.get(sid)
            if prior is None:
                seg.update(origin=label, since=now)
            else:
                seg.update(origin=prior.get("origin", labels[0] if len(labels) == 1 else ""),
                           since=prior.get("since", old.get("since", now)))
        data = {"day": self._game_day(), "updated": now,
                "segments": sorted(merged.values(), key=lambda s: order.index(s["id"]))}
        self._pending_summary(data)
        self._pending_file.parent.mkdir(exist_ok=True)
        compat.save(self._pending_file, data)

    def turn_on_item(self, key: str, why: str = "") -> bool:
        """Tick an item of the 配置 column back on ("<category>/<item>") and let this run do its steps too
        (樱境荣耀之巅 2026-12-11: un-ticked during the off-season, the new season went two days unplayed). True if it was off."""
        pack = self.pack_dir.name
        off = daily.load_items_off(pack, ROOT, self.flow)
        if key not in off:
            return False
        daily.save_items_off(pack, ROOT, self.flow, [k for k in off if k != key])
        _, skip = daily.switches(self.flow, daily.load_items_off(pack, ROOT, self.flow), self._only_items)
        with self.lock:
            for seg in self.segments:
                if seg["status"] == "off":
                    continue
                for st in seg["steps"]:
                    if st["status"] == "off" and st["id"] not in skip.get(seg["id"], ()):
                        st["status"] = "pending"
        self.log(f"配置里重新勾上「{key}」{f'：{why}' if why else ''}")
        return True

    def deadline(self, key: str) -> dict | None:
        """What was last read off the game for one countdown (runs/deadlines_<pack>.json), or None."""
        return deadlines.load(self.pack_dir.name, ROOT).get(key)

    def wants(self, step_id: str) -> bool:
        """Is this step of the running segment ticked in the panel's 配置 column? (un-ticked steps are "off")."""
        return next((s["status"] for s in self._segment["steps"] if s["id"] == step_id), "") != "off"

    @contextmanager
    def step(self, step_id: str):
        seg = self._segment
        step = next(s for s in seg["steps"] if s["id"] == step_id)
        self._step = step
        with self.lock:
            step["status"], step["detail"] = "running", ""
            self.message = f"{seg['name']} · {step['name']}"
        self.log(f"▶ {step['name']}")
        self._save_frame(f"{seg['id']}_{step_id}_start")
        try:
            yield step
        except BaseException as e:
            with self.lock:
                step["status"] = "stopped" if isinstance(e, Stopped) else "failed"
                step["detail"] = str(e)
            raise
        with self.lock:
            if step["status"] == "running":
                step["status"] = "done"
        self._save_frame(f"{seg['id']}_{step_id}_end")

    def note(self, text: str, skipped: bool = False) -> None:
        """Attach a short result to the current step (shown in the UI next to it)."""
        with self.lock:
            self._step["detail"] = text
            if skipped:
                self._step["status"] = "skipped"
        self.log(text)

    # ---- running ----------------------------------------------------
    def start(self, segment_ids: list[str], *, managed_power: bool = False, label: str = "", slot: str = "",
              only_item: str = "") -> bool:
        with self.lock:
            return self._start_locked(segment_ids, managed_power, label, slot, only_item)

    def _start_locked(self, segment_ids, managed_power, label, slot, only_item):
        if (self._thread and self._thread.is_alive()) or self.probing:
            return False
        self._stop.clear()
        self._takeover = False
        self.handed_over = False
        self._thread = threading.Thread(target=self._run, args=(segment_ids, managed_power, label, slot, only_item), daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self, segment_ids: list[str], managed_power: bool = False, label: str = "", slot: str = "",
             only_item: str = "") -> None:
        run_dir = ROOT / "runs" / datetime.now().strftime("%Y%m%d_%H%M%S")
        (run_dir / "frames").mkdir(parents=True)
        self._shot_no = 0
        # 面板「配置」栏没勾的（2026-12-04）：整段都没勾的不跑，段里没勾的那几步跳过（tasks.py 用 e.wants() 守着）
        self.game_closed = False
        close_requested = False
        boot = getattr(self.tasks, "BOOT", "boot")
        prior = (self.pending() or {}).get("segments", []) if label.startswith("续接") or label == "交还" else []
        # 单项运行只执行指定行，断线续接时按段保留范围，不改玩家原本的勾选。
        self._only_items = {x["id"]: x["only_item"] for x in prior if x.get("only_item")}
        if only_item:
            self._only_items = {sid: only_item for sid in segment_ids if sid != boot}
        off = daily.load_items_off(self.pack_dir.name, ROOT, self.flow)
        dropped, skip = daily.switches(self.flow, off, self._only_items)
        left_out = [s for s in segment_ids if s in dropped and s != boot]
        segment_ids = [s for s in segment_ids if s not in left_out]
        # 续接和接管后的交还都继续原来的任务。下一场定时和新开的手动任务各自计次。
        self.attempted = {x["id"] for x in prior if x.get("attempted") and x["id"] in segment_ids}
        with self.lock:
            # Switch the report id with its log and step state, never one poll earlier.
            self.run_dir, self.run_label, self.run_slot = run_dir, label, slot
            self.status, self.fault, self.message = "running", None, "准备中"
            self.maintenance = ""
            self.started_at, self.finished_at = time.time(), None
            self.log_lines.clear()
            self.shots, self._shot_run = [], {}
            for seg in self.segments:
                seg["status"] = "pending" if seg["id"] in segment_ids else "off"
                seg["detail"] = ""
                for st in seg["steps"]:
                    st["status"] = "off" if st["id"] in skip.get(seg["id"], ()) else "pending"
                    st["detail"] = ""
        self._restarts = 0
        self.spend_blocked = ""
        self.tablet_asleep = False
        self.dev.locked_out = ""
        self.log(f"开始运行：{self.game_title}")
        if left_out:
            names = {s["id"]: s["name"] for s in self.segments}
            self.log("配置里没勾，不做：" + "、".join(names.get(s, s) for s in left_out))
        # 先按「都还没做」记一份没做完的：程序中途整个崩掉（2026-12-02 手机上解码器崩过一次）也不丢，跑完再按实际结果改写
        self._remember_pending(segment_ids, label)
        if not managed_power:
            boost_msg = power_mod.manager.boost_for_task(self.game_title)
            if boost_msg:
                self.log(boost_msg)
        panel = None
        self.dev.woke_for_input = False
        final = "done"
        try:
            if self.dev.virtual_display:
                # 每轮都新建虚拟屏：空着的虚拟屏过了系统的熄屏时间（10 分钟）会被系统关掉，
                # 之后开在上面的游戏不出画面（2026-12-01 22:30 樱境整轮黑屏就是这样）
                self.release_device()
            self.ensure_device()
            if not self.dev.is_installed(self.tasks.PACKAGE):
                # 没装游戏（2026-12-11）：不重启、不存故障包，直接说清楚；没做的照样记续接，装好后下一次定时会补
                why = f"手机上没装 {self.game_title}，先装好游戏、自己登录一次，再回来开始"
                with self.lock:
                    for seg in self.segments:
                        if seg["id"] in segment_ids:
                            seg["status"], seg["detail"] = "failed", why
                self.log(why, "error")
                raise GameNotInstalled(why)
            if self.dev.unlock_for_input and self.dev.display is not None:
                # 开跑前先亮屏解锁（2026-12-12，学 MaaFwApp）：解不开就不往下跑，免得对着进不去的后台屏幕白等几十分钟
                self.dev._unlock_checked = 0.0
                self.dev.keep_unlocked()
                if (managed_power and slot and self.dev.direct and self.dev.woke_for_input
                        and compat.black_enabled(ROOT, "eco" if compat.eco_enabled(self.dev) else "standard")):
                    from .blackout import Panel
                    candidate = Panel()
                    try:
                        candidate.start()
                    except DeviceError:
                        self.log("主屏无法关闭，本次按原方式运行", "warn")
                    else:
                        panel = candidate
                        def check_panel():
                            if compat.state(self.dev) != ("Awake", "false"):
                                raise DeviceError("手机已锁定，停止本轮黑屏操作")
                            panel.check()
                        self.dev.panel_guard = check_panel
                        check_panel()
                        self.log("定时黑屏运行已开始")
            shots, shot_started = self._shot_items(segment_ids), False
            order = [s["id"] for s in self.segments if s["id"] in segment_ids]
            for seg in self.segments:
                if seg["id"] not in segment_ids:
                    continue
                if shots and not shot_started and seg["id"] != boot:     # 进到主页后、做第一段之前
                    shot_started = True
                    self._shot_run = {it["id"]: {"item": it, "seen": 0, "clean": False} for it in shots}
                    upfront = [it for it in shots if not self._shot_before_on_the_spot(it, order)]
                    if upfront:
                        self._status_shots("before", upfront)
                for st in self._shot_run.values():      # 这一段会改动它：之前截的「完成后」作废
                    if seg["id"] in st["item"].get("segs", ()):
                        st["seen"] += 1
                        st["clean"] = False
                if not seg["implemented"]:
                    with self.lock:
                        seg["status"], seg["detail"] = "skipped", "这一段还没有实现，已跳过"
                    self.log(f"跳过「{seg['name']}」：还没有实现", "warn")
                    final = "incomplete"
                    continue
                ok = self._run_segment(seg)
                if not ok:
                    final = "incomplete"
                    if self.maintenance:
                        self.log("游戏在停服维护，后面的段落不再执行（没做的记下，维护结束后续接）", "warn")
                        break
                    if seg["id"] == getattr(self.tasks, "BOOT", "boot"):
                        self.log("游戏没能进到主页，后面的段落不再执行", "error")
                        break
            if shot_started:
                self._finish_shots()
            elif final == "done" and getattr(self.tasks, "finish_balances", None):
                self.tasks.finish_balances(self)
            if (final == "done" and any(sid != boot for sid in order)
                    and not self._stop.is_set() and not self._takeover
                    and (self.close_game_after_run or (self.dev.direct and daily.close_game_enabled(self.data_root)))):
                close_requested = True
                self.game_closed = self._close_finished_game()
        except Stopped:
            final = "stopped"
            self.log("已按要求停止", "warn")
        except GameNotInstalled:
            final = "incomplete"
        except SpendBlocked as e:
            # 防误触拦下了一次充值 / 花钻的点击：这一轮停下，不重启游戏；没做的照样记续接，并发一条通知
            final = "incomplete"
            try:
                self.dev.notify("spend", "AutoLabs：防误触拦下了一次点击", f"{datetime.now():%H:%M} {e}")
            except Exception as x:                    # 通知发不出去不影响收尾
                self.log(f"防误触的通知没发出去：{x}", "warn")
        except DeviceLocked as e:
            # 手机锁着解不开：不重启游戏、不存故障包；没做的照样记续接，并发一条通知（失败即停，这一轮不再试）
            final = "incomplete"
            why = f"手机锁着，这一轮没做：{e}"
            with self.lock:
                for seg in self.segments:
                    if seg["status"] in ("pending", "running"):
                        seg["status"], seg["detail"] = "failed", why
            self.log(why, "error")
            try:
                self.dev.notify("unlock", "AutoLabs：手机锁着，没能自动运行", f"{datetime.now():%H:%M} {e}")
            except Exception as x:                    # 通知发不出去不影响收尾
                self.log(f"解锁失败的通知没发出去：{x}", "warn")
        except (DeviceError, RuntimeError, OSError) as e:
            final = "incomplete"
            with self.lock:
                for seg in self.segments:
                    if seg["status"] in ("pending", "running"):
                        seg["status"], seg["detail"] = "failed", str(e)
            detail = f" · {e.diagnostic}" if isinstance(e, StreamStartError) else ""
            self.log(f"设备出错：{e}{detail}", "error")
        except Exception as e:                       # 兜底：后台线程崩了也要把状态收回来，不能一直显示「运行中」
            final = "incomplete"
            self.log(f"程序出错：{type(e).__name__}: {e}", "error")
        finally:
            if self._ocr is not None:
                self._ocr.clear()
            if not managed_power:
                end_msg = power_mod.manager.finish_task(self.game_title, allow_sleep=False)
                if end_msg:
                    self.log(end_msg)
            self.dev.panel_guard = None
            if panel is not None:
                panel.finish(show=self._takeover)
                if not self._takeover:
                    try:
                        wake, locked = compat.state(self.dev)
                        if wake in ("Asleep", "Dozing") and locked == "true":
                            self.dev.woke_for_input = False
                            self.log("黑屏运行结束，已重新锁屏")
                    except (RuntimeError, OSError):
                        pass
            if self.dev.woke_for_input and not self._takeover:   # 为了让点击进得了虚拟屏点亮过手机屏幕：跑完关回去（会重新锁屏）；接管时不关
                self.dev.woke_for_input = False
                try:
                    self.dev.sleep_screen()
                except (DeviceError, RuntimeError, OSError):
                    pass
        with self.lock:
            self.status, self.finished_at = final, time.time()
            self.message = {"done": "全部完成", "incomplete": "有未完成的部分", "stopped": "已停止"}[final]
            if final == "done" and close_requested and not self.game_closed:
                self.message = "任务完成，未能确认游戏已关闭"
            if self.maintenance and final == "incomplete":
                self.message = "游戏在停服维护，这一轮没做完"
            for seg in self.segments:
                if seg["status"] == "running":
                    seg["status"] = "stopped"
        self.log(f"运行结束：{self.message}", "info" if final == "done" else "warn")
        try:
            self._remember_pending(segment_ids, label)
            left = self.pending()
            if left:
                self.log("没做完的已记下（今天之内有效）：" + "、".join(s["name"] for s in left["segments"])
                         + "；忙完点面板上的「续接」", "warn")
        except OSError as e:
            self.log(f"记不下没做完的部分：{e}", "error")
        (self.run_dir / "result.json").write_text(
            json.dumps(self.snapshot(), ensure_ascii=False, indent=2), encoding="utf-8")
        if self._takeover:
            self._hand_over()
        else:
            self.sleep_tablet()

    # ---- 每轮前后截图（用户 2026-12-04）：选项 status_shots 勾上时，这一轮做之前 / 做完之后各截一次 ----
    # 每个游戏在 tasks.STATUS_SHOTS 里写要截哪几处：{id, name, rois, open, segs, here}
    #   rois：要截的框（2560x1600，几个框上下拼成一张）；open(e)：从任何地方把画面开到那一页
    #   items：每样道具的图标框 + 数字框（用户 2026-12-07：面板只显示小图标 +【×数量】，截图收在「原图」里）
    #   segs：会改动它的段（这一轮里有这些段才截；不写＝每轮都截，如主页顶栏）
    #   here：哪几段自己在那一页上时会顺手截（tasks.py 里 e.shot_here）。用户 2026-12-04：竞技场打完、扫荡完页面本来就停在那，
    #         当场截，不用跑完再专门开一遍页面。
    # 「完成前」：这一轮第一个会改动它的段是 here 里的 → 由那段进页面后、动手前当场截；否则做第一段之前专门开页面截。
    # 「完成后」：最后一个改动它的段当场截过就不再开页面；没截到（那段失败 / 跳过了那一步）才在最后一段之后开页面补截。
    # 截不到只记一句，不算这一轮失败。
    SHOT_PHASES = {"before": "完成前", "after": "完成后"}

    def _shot_items(self, segment_ids: list[str]) -> list[dict]:
        if not getattr(self.tasks, "STATUS_SHOTS", None) or not self.option("status_shots"):
            return []
        ids = set(segment_ids)
        return [it for it in getattr(self.tasks, "STATUS_SHOTS", []) if not it.get("segs") or ids & set(it["segs"])]

    @staticmethod
    def _shot_before_on_the_spot(it: dict, order: list[str]) -> bool:
        first = next((s for s in order if s in it.get("segs", ())), None)
        return first is not None and first in it.get("here", ())

    @staticmethod
    def stack_crops(frame: np.ndarray, rois) -> np.ndarray:
        """Cut each (x, y, w, h) out of the frame and put them under each other, left-aligned on a dark ground."""
        h0, w0 = frame.shape[:2]
        parts = []
        for x, y, w, h in rois:
            x, y = max(0, x), max(0, y)
            part = frame[y:min(h0, y + h), x:min(w0, x + w)]
            if part.size:
                parts.append(part)
        if not parts:
            raise StepFailed("截图框都在画面外")
        width, gap = max(p.shape[1] for p in parts), 12
        out = np.full((sum(p.shape[0] for p in parts) + gap * (len(parts) - 1), width, 3), 24, np.uint8)
        y = 0
        for part in parts:
            out[y:y + part.shape[0], :part.shape[1]] = part
            y += part.shape[0] + gap
        return out

    def _shot_rec(self, it: dict) -> dict:
        with self.lock:
            rec = next((r for r in self.shots if r["id"] == it["id"]), None)
            if rec is None:
                rec = {"id": it["id"], "name": it["name"]}
                self.shots.append(rec)
            return rec

    def _capture(self, phase: str, it: dict, where: str = "") -> None:
        """The page is already showing: wait for the numbers, cut the boxes out, remember the pictures."""
        self.sleep(1.2)                         # 数字常比页面晚出来一点
        frame = self.settled_frame()
        folder = self.run_dir / "status"
        folder.mkdir(exist_ok=True)
        base = f"{phase}_{it['id']}"
        cv2.imencode(".jpg", self.stack_crops(frame, it["rois"]), [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(str(folder / f"{base}.jpg"))
        small = cv2.resize(frame, (frame.shape[1] // 2, frame.shape[0] // 2), interpolation=cv2.INTER_AREA)
        cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(str(folder / f"{base}_full.jpg"))
        rec = self._shot_rec(it)
        counts = self._count_items(phase, it, frame, folder, rec)
        with self.lock:
            if counts is not None:
                rec["items"] = counts
            rec[phase] = f"/runs/{self.run_dir.name}/status/{base}.jpg"
            rec[f"{phase}_full"] = f"/runs/{self.run_dir.name}/status/{base}_full.jpg"
            rec[f"{phase}_at"] = datetime.now(self.GAME_TZ).strftime("%H:%M")
            rec.pop(f"{phase}_err", None)
        self.log(f"截图（{self.SHOT_PHASES[phase]}）：{it['name']}{where}")

    def _count_items(self, phase: str, it: dict, frame: np.ndarray, folder: Path, rec: dict) -> list[dict] | None:
        """每样道具：小图标（游戏包里现成的那张）+ 这一刻读到的数字。没写 items 的那处返回 None（面板照旧放截图）。"""
        items = it.get("items")
        if not items:
            return None
        try:
            got = self.read_counts(items, frame)
        except Exception as e:                  # 读不出数字不该让截图也没了
            self.log(f"读「{it['name']}」的数字没读成：{e}", "warn")
            got = {}
        old = {x["id"]: x for x in rec.get("items") or []}
        out = []
        for x in items:
            # label：这一行的名字跟着所选活动换（函数，返回空就用 name）
            label = x["label"](self) if callable(x.get("label")) else ""
            row = {**old.get(x["id"], {}), "id": x["id"], "name": label or x["name"], phase: got.get(x["id"], "")}
            # 小图标只是给人看的，剪过一次存在游戏包里（tools/cut_item_icons.py），每轮只读数字（用户 2026-12-07）
            # 默认 art/items/<处>_<样>.png；写了 art 的用它指的那张（会跟着所选活动换的代币：art 是函数，返回 art/ 下的路径或 None）
            art = x["art"](self) if callable(x.get("art")) else x.get("art") if "art" in x else f"items/{it['id']}_{x['id']}.png"
            if art and (self.pack_dir / "art" / art).is_file():
                row["icon"] = f"/api/art/{self.pack_dir.name}/{art}"
            else:
                row.pop("icon", None)
            out.append(row)
        self.log(f"{it['name']}（{self.SHOT_PHASES[phase]}）：" + "、".join(f"{r['name']} {r[phase] or '?'}" for r in out))
        return out

    def shot_here(self, shot_id: str, phase: str, ready=None) -> bool:
        """Called by a segment while it is on that page anyway (e.g. the arena list right after the fights).

        before: only from the first segment this run that changes it, and only once. after: every time
        (the latest wins). ready(): a quick check / small move onto the page; if it fails nothing is shot
        and the segment goes on (the round-end pass opens the page instead)."""
        st = self._shot_run.get(shot_id)
        if not st:
            return False
        rec = self._shot_rec(st["item"])
        if phase == "before" and (rec.get("before") or st["seen"] != 1):
            return False
        try:
            if ready:
                ready()
            self._capture(phase, st["item"], "（当场截）")
        except (StepFailed, NetworkStuck) as e:
            self.log(f"当场截图（{self.SHOT_PHASES[phase]}）没截到「{st['item']['name']}」：{e}", "warn")
            return False
        if phase == "after":
            st["clean"] = True
        return True

    def _status_shots(self, phase: str, items: list[dict]) -> None:
        """Open each page on purpose and shoot it (what could not be shot on the spot)."""
        word = self.SHOT_PHASES[phase]
        self.log(f"━━ 截图（{word}）：{'、'.join(it['name'] for it in items)} ━━")
        for it in items:
            self.check_stop()
            with self.lock:
                self.message = f"截图（{word}）· {it['name']}"
            rec = self._shot_rec(it)
            try:
                it["open"](self)
                self._capture(phase, it)
                if phase == "after" and it["id"] in self._shot_run:
                    self._shot_run[it["id"]]["clean"] = True
            except (StepFailed, NetworkStuck) as e:
                if getattr(e, "not_a_fault", False):       # 那一页现在本来就进不去（樱境荣耀之巅休赛）：不算没截到
                    self.log(f"截图（{word}）跳过「{it['name']}」：{e}")
                    continue
                with self.lock:
                    rec[f"{phase}_err"] = str(e)
                self.log(f"截图（{word}）没截到「{it['name']}」：{e}", "warn")
        try:
            self.tasks.go_home(self)
        except (StepFailed, NetworkStuck) as e:
            self.log(f"截完图没回到主页：{e}", "warn")

    def _finish_shots(self) -> None:
        """After the last segment: open only the pages whose 完成后 was not shot on the spot."""
        left = [st["item"] for st in self._shot_run.values() if not st["clean"]]
        if left:
            self._status_shots("after", left)
        else:
            self.log("截图（完成后）都在各段里当场截好了，不用再开页面")
        for st in self._shot_run.values():
            rec = self._shot_rec(st["item"])
            if not rec.get("before") and not rec.get("before_err"):
                with self.lock:
                    rec["before_err"] = "那一段没走到能截图的那一步"

    MAX_RESTARTS = 3                           # 一轮最多强制重启几次，防止游戏真坏了一直重启

    def _run_segment(self, seg: dict) -> bool:
        self._segment, self._step = seg, None
        popup_retry = True
        attempt = 0
        while attempt < 2:
            attempt += 1
            with self.lock:
                seg["status"], seg["detail"] = "running", ""
                for st in seg["steps"]:
                    if st["status"] != "off":
                        st["status"], st["detail"] = "pending", ""
            self.log(f"━━ {seg['name']} ━━")
            try:
                self.tasks.HANDLERS[seg["id"]](self)
                with self.lock:
                    seg["status"] = "done"
                return True
            except NetworkStuck as e:
                if popup_retry and self._stuck_on_popup(e):
                    popup_retry, attempt = False, attempt - 1
                    continue
                self.log(f"网络卡死（{e}）", "error")
                if attempt == 2:
                    reason = "重启游戏后网络仍然卡死"
                    break
                self.log("杀掉游戏进程，重新打开后再试一次这一段", "warn")
                try:
                    self.tasks.restart_game(self)
                except (StepFailed, NetworkStuck) as e2:
                    reason = f"重启游戏没有成功：{e2}"
                    break
            except GameMaintenance as e:
                reason = str(e)
                break
            except SpendBlocked as e:               # 防误触：这一段记失败、存故障包，然后整轮停下（_run 里收尾）
                with self.lock:
                    seg["status"], seg["detail"] = "failed", str(e)
                self._save_fault(seg, self._step, str(e))
                raise
            except StepFailed as e:
                if popup_retry and self._stuck_on_popup(e):
                    popup_retry, attempt = False, attempt - 1
                    continue
                reason = str(e)
                # 保底（2026-12-04 用户定）：回不到主页、或启动段没进到主页，就强制关掉游戏重开、从头回到主页，再做一次这一段
                lost = isinstance(e, HomeLost) or seg["id"] == getattr(self.tasks, "BOOT", "boot")
                if not lost or attempt == 2 or self._restarts >= self.MAX_RESTARTS:
                    if lost and attempt == 2:
                        reason = f"强制重启游戏后还是不行：{reason}"
                    break
                self._restarts += 1
                self.log(f"找不到主页（{reason}），保底：强制重启游戏（本轮第 {self._restarts} 次），回到主页后重做这一段", "warn")
                self._save_frame(f"{seg['id']}_restart")
                try:
                    self.tasks.restart_game(self)
                except GameMaintenance as e2:
                    reason = str(e2)
                    break
                except (StepFailed, NetworkStuck) as e2:
                    reason = f"找不到主页，强制重启游戏也没回到主页：{e2}"
                    break
        with self.lock:
            seg["status"], seg["detail"] = "failed", reason
        self.log(f"「{seg['name']}」没有完成：{reason}", "error")
        if self.maintenance:
            self._save_frame(f"{seg['id']}_maintenance")
        else:
            self._save_fault(seg, self._step, reason)
        return False

    def _stuck_on_popup(self, e: Exception) -> bool:
        """一段卡住了，先看是不是断线弹窗挡着（樱境 2026-12-11 用户定）：是就点确认，不重启游戏，重做这一段（只给一次）。"""
        try:
            if not self.clear_popup():
                return False
        except (StepFailed, NetworkStuck, DeviceError, OSError) as x:   # 只是顺手看一眼，看不成照旧按原来的错处理
            self.log(f"卡住后看断线弹窗没看成：{x}", "warn")
            return False
        self.log(f"卡住了（{e}），原来是断线弹窗挡着，已点确认，重做这一段", "warn")
        return True

    def game_maintenance(self, reason: str) -> GameMaintenance:
        """tasks.py 认出维护画面时调：记下来、发手机通知，返回要抛的异常（`raise e.game_maintenance("…")`）。"""
        if not self.maintenance:
            self.maintenance = reason
            self.log(f"游戏在停服维护：{reason}", "warn")
            try:
                self.dev.notify(f"maint_{self.pack_dir.name}", f"{self.game_title}：游戏在维护",
                                f"{datetime.now():%H:%M} 那一轮没做（{reason}）。没做的已记下，维护结束后点「续接」或等下一次定时。")
            except Exception as x:                    # 通知发不出去不影响收尾
                self.log(f"维护通知没发出去：{x}", "warn")
        return GameMaintenance(reason)
