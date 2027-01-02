"""The control panel: a small local web server plus a browser window.

Run with:  python -m gamepilot.app          (the desktop shortcut)
    Default: watch the tablet. The tablet runs the whole program by itself (gamepilot.mobile); this only
    opens a window onto ITS panel - progress and log (the panel shows no game pictures, 2026-12-10).
    Nothing is started on this PC and the tablet's own screen is left alone.
Fallback: python -m gamepilot.app --pc      (also offered when the tablet's program cannot be reached)
    The old way: this PC runs the engine and drives the tablet's main screen.
--no-window (tools/run_slot.py, debugging) always means the PC engine.
The page only talks to this PC (127.0.0.1); nothing is exposed to the network.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from functools import wraps
from pathlib import Path

import cv2
import uvicorn
import yaml
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import daily
from . import balances, deadlines
from . import compat, envcheck
from . import packs as packs_mod
from . import probe as probe_mod
from . import unlock as unlock_mod
from . import power as power_mod
from . import updater as updater_mod
from .android_env import system_env
from .engine import ROOT, Engine

HOST, PORT = "127.0.0.1", 47820
WATCH_PORT = 47821         # this PC's door to the tablet's own panel (adb forward -> tablet 127.0.0.1:47820)
IDLE_RELEASE_S = 45        # nobody looking at the page: stop the video stream
IDLE_EXIT_S = 600          # nobody looking for this long and nothing running: quit
MOBILE = False             # True when started by gamepilot.mobile (the program runs on the tablet itself)
timer_event = threading.Event()
panel_seen = threading.Event()


def refresh_timer():
    """Notify the scheduler and Android immediately, even if the panel is about to close."""
    if not MOBILE or not engine.dev.direct:
        return
    timer_event.set()
    try:
        engine.dev.shell("am broadcast --user current --async -n com.gamepilot.app/.WakeReceiver "
                         "-a com.gamepilot.app.REFRESH_TIMER", timeout=4, check=False)
    except Exception as exc:
        engine.log(f"通知应用刷新定时失败：{exc}", "warn")


def _games() -> list[dict]:
    """Every pack folder is a game the panel can run."""
    out = []
    for flow in packs_mod.flow_files(ROOT):
        try:
            cfg = yaml.safe_load(flow.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        out.append({"id": flow.parent.name, "name": cfg.get("title") or cfg.get("game", flow.parent.name),
                    "package": cfg.get("package", ""), "day_reset_hour": cfg.get("day_reset_hour"),
                    "logins": len(cfg.get("schedule") or []), "cart": cfg.get("cart") or {}})
    return out


app = FastAPI()
GAMES = _games()
LAST_GAME = ROOT / "config" / "last_game.json"        # which game the panel showed last, so a restart comes back to it


def _first_game() -> str:
    try:
        last = json.loads(LAST_GAME.read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError, AttributeError):
        last = None
    ids = [g["id"] for g in GAMES]
    if not ids:
        raise SystemExit("packs/ 里没有游戏包：至少放一个（见 docs/PACKS.md，packs/example 是模板）")
    return last if last in ids else ids[0]


game_id = _first_game()
engine = Engine(game_id)
_config_view: Engine | None = None
_game_lock = threading.RLock()


def _serialized(fn):
    """Keep a config read/write and a scheduler handoff from crossing each other."""
    @wraps(fn)
    def guarded(*args, **kwargs):
        with _game_lock:
            return fn(*args, **kwargs)
    return guarded


def _for_game(game: str) -> Engine:
    """An editor never receives the runner's device, stream, or worker thread."""
    global _config_view
    if not game or game == game_id:
        return engine
    if game not in {g["id"] for g in GAMES}:
        raise HTTPException(404, "没有这个游戏")
    if _config_view is None or _config_view.pack_dir.name != game:
        _config_view = Engine(game)
    return _config_view


device = {"connected": False, "error": "", "game_running": None, "game_installed": None, "screen": None, "asleep": False}
last_seen = time.monotonic()
(ROOT / "runs").mkdir(exist_ok=True)
run_store = daily.RunStore(ROOT / "runs")
update_mgr = updater_mod.UpdateManager(ROOT)
pack_mgr = packs_mod.PackManager(ROOT)
class _RunFiles(StaticFiles):
    """runs/ 下只给导出的故障包 zip（电脑上点链接下载）。截图、整轮记录都不给：用户全程不看游戏截图（用户 2026-12-10），
    读数字、补读、agent 修故障都直接读文件。"""
    async def get_response(self, path, scope):
        if not re.fullmatch(r"\d{8}_\d{6}[\\/](?:AutoLabs?|YOAuto|EroAuto)-fault-\d{8}_\d{6}\.zip", path):
            raise HTTPException(404)
        return await super().get_response(path, scope)


app.mount("/runs", _RunFiles(directory=ROOT / "runs"), name="runs")


class StartRequest(BaseModel):
    segments: list[str]
    only_item: str = ""
    managed_power: bool = False
    label: str = ""
    slot: str = ""


class ItemsRequest(BaseModel):
    off: list[str]


class TimeRequest(BaseModel):
    slot: str
    time: str


class GameRequest(BaseModel):
    id: str
    configure: bool = False


class KeepRequest(BaseModel):
    days: int


class HistoryDeleteRequest(BaseModel):
    day: str = ""          # 这个游戏日（YYYY-MM-DD）的记录；空＝当前游戏的全部


class OptionsRequest(BaseModel):
    values: dict
    restore: str = ""


class PowerConfigRequest(BaseModel):
    mode: str | None = None
    max_cpu_pct: int | None = None
    turn_off_display: bool | None = None
    preferred_normal_guid: str | None = None


class PowerEnterRequest(PowerConfigRequest):
    sleep_now: bool = True


def timed_plan(target: Engine) -> list[dict]:
    """定时页编辑用：定时的那几次（手动模式下也给，方便先排好再切回定时）。"""
    return daily.timed_schedule(target.pack_dir.name, ROOT, target.flow_schedule)


def planned(target: Engine) -> list[dict]:
    """This game's daily logins with the 配置 ticks applied (what the scheduled runs will do)."""
    return daily.planned(target.pack_dir.name, ROOT, target.flow, target.schedule)


def keeper() -> None:
    """Background loop: keep the tablet link and preview alive while someone is watching."""
    while True:
        idle = time.monotonic() - last_seen
        if engine.probing:          # 连接诊断正用着后台屏幕：这里别按「没在跑」把它收掉（真机 2026-12-13：游戏被开到了手机自己的屏幕上）
            time.sleep(1)
            continue
        # The task owns its stream and performs its own checks. These three shell
        # queries only populate the panel, so skip them when the mobile UI is away.
        if MOBILE and idle > IDLE_RELEASE_S and engine.running():
            time.sleep(4)
            continue
        if not engine.running() and power_mod.manager.is_quiet_waiting():
            engine.release_device()
            device.update(connected=False, error="静音值守中，已暂停平板预览以省电", game_running=None, screen=None)
            time.sleep(15)
            continue
        if not engine.running() and idle > IDLE_EXIT_S and not MOBILE:
            engine.release_device()
            os._exit(0)
        if not engine.running() and engine.tablet_asleep:
            device.update(connected=False, asleep=True, error="跑完已让平板息屏省电（点「开始运行」会自动亮屏）",
                          game_running=None, screen=False)
            time.sleep(4)
            continue
        if not engine.running() and idle > IDLE_RELEASE_S:
            engine.release_device()
            device.update(connected=False, error="页面未打开，已暂停连接")
            if MOBILE:
                panel_seen.wait(300)
                panel_seen.clear()
                continue
        else:
            try:
                with engine.dev_lock:
                    if engine.dev.virtual_display and not engine.running():
                        # 虚拟屏只在运行时才建：没在跑时屏上是空的，没东西可看；空屏放着 10 分钟
                        # 会被系统熄掉，下一轮接着用它就是黑屏（2026-12-01）
                        engine.release_device()
                        engine.dev.connect(wait_s=12)
                    else:
                        engine.ensure_device()
                with engine.dev_lock:
                    device.update(connected=True, asleep=False, error="", game_running=engine.dev.is_running(engine.tasks.PACKAGE),
                                  game_installed=engine.dev.is_installed(engine.tasks.PACKAGE),
                                  screen=engine.dev.screen_on())
            except Exception as e:  # the tablet being away is a normal state, not a crash
                device.update(connected=False, error=str(e))
        time.sleep(4)


def _panel_rev() -> int:
    """panel.html 改过没有：手机 App 的网页一开就是好几天，不会自己刷新（2026-12-11 发现手机上还是 12-10 删掉代理前的旧页面）；
    面板看到这个数变了就自己重新加载。"""
    try:
        return Path(__file__).with_name("panel.html").stat().st_mtime_ns
    except OSError:
        return 0


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("panel.html"), headers={"Cache-Control": "no-store"})


@app.get("/icon.png")
def app_icon():
    """应用图标（用户 2026-12-11：outputs/chibi-valkyrie/icon-1024.png 缩到 128），面板左上角和浏览器标签页用。"""
    return FileResponse(Path(__file__).with_name("icon.png"), headers={"Cache-Control": "max-age=86400"})


@app.get("/api/art/{pack}/{path:path}")
def art(pack: str, path: str):
    """游戏包里的原图（packs/<包>/art/），面板选活动等处显示。"""
    base = (packs_mod.pack_dir(pack, ROOT) / "art").resolve()
    f = (base / path).resolve()
    if base not in f.parents or not f.is_file():
        return Response(status_code=404)
    return FileResponse(f, headers={"Cache-Control": "max-age=3600"})


def game_deadlines(target: Engine) -> list[dict]:
    """活动结束倒计时：只列当前选中游戏的限时活动（用户 2026-12-06：樱境的只在樱境界面显示），快结束的在前（/api/state 每 0.7 秒问一次：flow 和读数文件都是变了才重读）。
    只列游戏里读到过官方时间的（用户 2026-12-07：没确认的不显示，也不用标「官方 / 普查」）。"""
    try:
        flow = daily.read_flow(target.pack_dir / "flow.yaml")
    except (OSError, yaml.YAMLError):
        return []
    return sorted((d for d in deadlines.listing(flow, target.pack_dir.name, ROOT) if d["src"] == "game"), key=lambda d: d["end"])


@app.get("/api/shots")
def shots_history():
    """每一轮的完成前 / 完成后截图，新的在前；正在跑的这一轮排第一个。"""
    now = time.time()
    runs = run_store.shot_runs(game_id, engine.game_name)
    snap = engine.snapshot()
    if snap["status"] == "running" and snap["started_at"] and snap["shots"]:
        runs.insert(0, {"dir": engine.run_dir.name if engine.run_dir else "", **{k: snap[k] for k in ("label", "slot", "status", "started_at", "shots")}})
    return {"game_id": game_id, "runs": daily.build_shots(runs, planned(engine), engine.day_reset_hour, now)}


_ver_cache: tuple[tuple[int, int, int], str] | None = None


def app_version() -> str:
    global _ver_cache
    files = (ROOT / ".version", ROOT / ".apk_meta.json", ROOT / "pyproject.toml")
    sig = tuple(p.stat().st_mtime_ns if p.is_file() else 0 for p in files)
    if sig[0]:                     # 同一时刻改写的两次，修改时间可能一样（测试里时过时不过），把内容也算进去
        sig += (files[0].read_bytes()[:64],)
    if _ver_cache and _ver_cache[0] == sig:
        return _ver_cache[1]
    cur = updater_mod.current_version(ROOT)
    val = f"{cur['version_name']}+{cur['version_code']}"
    if sig[0]:
        try:
            raw = files[0].read_text(encoding="utf-8").strip()
            if raw:
                val = f"{val}@{raw}"
        except OSError:
            pass
    _ver_cache = (sig, val)
    return val


@app.get("/api/state")
@_serialized
def state(game: str = ""):
    global last_seen
    last_seen = time.monotonic()
    panel_seen.set()
    target = _for_game(game)
    pack = target.pack_dir.name
    background = None
    info = device
    if target is not engine:
        background = {"id": game_id, "name": engine.game_title, "busy": engine.running() or engine.probing}
        info = {**device, "game_running": None, "game_installed": None}
    snap = target.snapshot()
    cards = game_deadlines(target)
    wallet = balances.display(target.flow, pack, ROOT, cards)
    return {**snap, "shots": daily.public_shots(snap["shots"]), "fault": daily.public_fault(snap["fault"]), "game": target.game_title, "device": info, "now": time.time(),
            "games": GAMES, "game_id": pack,
            "background": background, "recoverable": list(target.legacy_text),
            "options_spec": target.options_spec, "options": target.options, "schedule": planned(target),
            "plan": target.schedule, "icons": target.flow.get("icons") or {},
            "categories": target.flow.get("categories") or [], "items_off": daily.load_items_off(pack, ROOT, target.flow),
            "day_reset_hour": target.day_reset_hour, "game_day": target._game_day(),
            "power": power_mod.manager.light_status(), "mobile": MOBILE, "mode": daily.load_mode(pack, ROOT),
            "timed": timed_plan(target), "oneshot": daily.planned(pack, ROOT, target.flow, [daily.manual_slot(target.flow)])[0]["segments"], "preset_counts": sorted(daily.presets(target.flow)), "max_slots": daily.MAX_SLOTS,
            "virtual_display": bool(target.dev.virtual_display),
            "display_test": bool(target.dev.direct and target.dev.virtual_display),
            "shot_spec": [{"id": it["id"], "name": it["name"]} for it in getattr(target.tasks, "STATUS_SHOTS", [])],
            "deadlines": cards, "balances": wallet,
            "device_word": "手机" if target.dev.direct else "平板",
            "paused": daily.load_paused(ROOT),
            "close_game": MOBILE and daily.close_game_enabled(ROOT),
            "pack_updates": pack_mgr.updates(),
            "panel_rev": _panel_rev(),
            "app_version": app_version()}


@app.get("/api/day")
@_serialized
def day_overview(day: str = "", game: str = ""):
    """Today's (or `day`'s) logins: what each does and how far it got, plus the last 7 days in brief."""
    now = time.time()
    prune_history()
    target = _for_game(game)
    pack = target.pack_dir.name
    runs = run_store.runs(pack, target.game_name)
    if target.flow.get("balances"):
        # Switching to latest balances does not delete saved logs or reprocess their old screenshots.
        runs = [dict(run, shots=[]) if run.get("shots") else run for run in runs]
    snap = target.snapshot()
    if snap["status"] == "running" and snap["started_at"]:     # the run in progress has no result.json yet
        runs.append({"dir": snap["run"], "label": snap["label"], "slot": snap["slot"], **{k: snap[k] for k in
                     ("status", "message", "started_at", "finished_at", "segments", "shots")}})
    args = (runs, planned(target), target.segments, target.day_reset_hour)
    log = daily.load_times_log(pack, ROOT)
    since = daily.first_seen(ROOT, runs, now)
    out = daily.build_day(*args, day or target._game_day(), now, log, since)
    for r in out["runs"]:
        r["fault"] = bool(r["dir"]) and next((ROOT / "runs" / r["dir"]).glob("fault_*.json"), None) is not None
    return {**out, "history": daily.build_history(*args, now, time_log=log, since=since), "game": target.game_title, "game_id": pack}


@app.get("/api/power")
def power_detail():
    return power_mod.manager.full_status()


@app.post("/api/power/config")
def power_config(req: PowerConfigRequest):
    st = power_mod.manager.save_config(
        mode=req.mode,
        max_cpu_pct=req.max_cpu_pct,
        turn_off_display=req.turn_off_display,
        preferred_normal_guid=req.preferred_normal_guid,
    )
    return {"ok": True, "state": st, "power": power_mod.manager.full_status()}


@app.post("/api/power/enter")
def power_enter(req: PowerEnterRequest):
    if engine.running():
        return JSONResponse({"ok": False, "error": "正在运行任务，等这一轮跑完再进入静音值守"}, status_code=409)
    engine.release_device()
    device.update(connected=False, error="静音值守中，已暂停平板预览以省电", game_running=None, screen=None)
    try:
        res = power_mod.manager.enter_quiet(
            mode=req.mode,
            max_cpu_pct=req.max_cpu_pct,
            turn_off_display=req.turn_off_display,
            preferred_normal_guid=req.preferred_normal_guid,
            sleep_now=req.sleep_now,
        )
    except RuntimeError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)
    return {**res, "power": power_mod.manager.full_status()}


@app.post("/api/power/exit")
def power_exit():
    res = power_mod.manager.exit_quiet()
    return {**res, "power": power_mod.manager.full_status()}


@app.post("/api/release")
def release_device():
    if not engine.running() and not engine.probing:
        engine.release_device()
        device.update(connected=False, error="已释放平板连接", game_running=None, screen=None)
    return {"ok": True}


@app.post("/api/game")
@_serialized
def switch_game(req: GameRequest):
    """Only an idle runner can change games. The panel may separately browse another pack."""
    global engine, game_id
    if req.id not in {g["id"] for g in GAMES}:
        return JSONResponse({"ok": False, "error": "没有这个游戏"}, status_code=400)
    if engine.running() or engine.probing:
        if req.configure and not engine.probing:
            _for_game(req.id)
            return {"ok": True, "game_id": req.id, "view_only": req.id != game_id}
        return JSONResponse({"ok": False, "error": "正在运行或诊断，稍后再换游戏"}, status_code=409)
    if req.id != game_id:
        # 换游戏不断开平板：同一台平板、同一路画面直接交给新游戏用。以前先 release_device() 再重连，
        # 要等后台线程手里的平板锁（连平板、开画面流要好几秒），这段时间面板一直停在旧游戏上。
        _use_engine(Engine(req.id))
        try:
            LAST_GAME.parent.mkdir(parents=True, exist_ok=True)
            LAST_GAME.write_text(json.dumps({"id": req.id}), encoding="utf-8")
        except OSError:
            pass
    return {"ok": True, "game_id": game_id}


def _use_engine(new: Engine) -> None:
    """面板换成用这个引擎（换游戏、当前游戏的游戏包更新了）：平板和画面流原样交过去。"""
    global engine, game_id, _config_view
    _config_view = None
    old = engine
    new.dev, new.dev_lock, new.tablet_asleep = old.dev, old.dev_lock, old.tablet_asleep
    new.stream, old.stream = old.stream, None
    engine, game_id = new, new.pack_dir.name
    threading.Thread(target=_hand_over_stream, args=(old, new), daemon=True).start()


def _hand_over_stream(old: Engine, new: Engine) -> None:
    """后台线程换游戏前正好在给旧游戏开画面流：等它开完，把流也交过来（新的已经自己开了就关掉旧的）。"""
    with old.dev_lock:
        if old.stream is None:
            return
        if new.stream is None:
            new.stream, old.stream = old.stream, None
        else:
            old.release_device()


# ---- 历史记录留多久 / 手动删（用户 2026-12-07）----
_pruned_at = 0.0


def _running_dir() -> tuple[str, ...]:
    return (engine.run_dir.name,) if engine.running() and engine.run_dir else ()


def prune_history(force: bool = False) -> list[str]:
    """按设置的天数删旧记录；一小时最多查一次（/api/day 和手机的定时循环都会来叫）。"""
    global _pruned_at
    if not force and time.monotonic() - _pruned_at < 3600 and _pruned_at:
        return []
    _pruned_at = time.monotonic()
    gone = daily.prune_runs(ROOT / "runs", daily.load_keep_days(ROOT), skip=_running_dir())
    if gone:
        engine.log(f"历史记录：超过 {daily.load_keep_days(ROOT)} 天的 {len(gone)} 轮已删除")
    return gone


@app.get("/api/history")
def history_info():
    return {"days": daily.load_keep_days(ROOT), "choices": list(daily.KEEP_CHOICES), **daily.runs_usage(ROOT / "runs")}


@app.post("/api/history/keep")
def history_keep(req: KeepRequest):
    try:
        days = daily.save_keep_days(ROOT, req.days)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    gone = prune_history(force=True)
    return {"ok": True, "deleted": len(gone), "days": days, "choices": list(daily.KEEP_CHOICES), **daily.runs_usage(ROOT / "runs")}


@app.post("/api/history/delete")
@_serialized
def history_delete(req: HistoryDeleteRequest, game: str = ""):
    """手动删：当前选中游戏某个游戏日的记录，或它的全部记录。正在跑的那轮不删。"""
    target = _for_game(game)
    pack = target.pack_dir.name
    runs = run_store.runs(pack, target.game_name, since_days=36500)
    names = [r["dir"] for r in runs if not req.day or daily.game_day(r["started_at"], target.day_reset_hour) == req.day]
    gone = daily.delete_runs(ROOT / "runs", names, skip=_running_dir())
    if gone:
        target.log(f"历史记录：手动删除 {target.game_title} {req.day or '全部'} 的 {len(gone)} 轮")
    return {"ok": True, "deleted": len(gone), "days": daily.load_keep_days(ROOT), "choices": list(daily.KEEP_CHOICES), **daily.runs_usage(ROOT / "runs")}


@app.post("/api/options")
@_serialized
def save_options(req: OptionsRequest, game: str = ""):
    target = _for_game(game)
    values = req.values
    if req.restore:
        if values or target.options.get(req.restore) or req.restore not in target.legacy_text:
            return JSONResponse({"ok": False, "error": "当前选项无法恢复"}, status_code=409)
        values = {req.restore: target.legacy_text[req.restore]}
    return {"ok": True, "options": target.save_options(values)}


@app.post("/api/items")
@_serialized
def save_items(req: ItemsRequest, game: str = ""):
    """配置栏：un-ticked items (category/item); the program re-arranges the logins from them."""
    target = _for_game(game)
    off = daily.save_items_off(target.pack_dir.name, ROOT, target.flow, req.off)
    return {"ok": True, "items_off": off, "schedule": planned(target)}


def register_tasks(pack: str) -> tuple[bool, str]:
    """Re-register this game's Windows scheduled tasks with the current times (tools/install_schedule.ps1)."""
    if os.name != "nt":
        refresh_timer()
        return True, "平板本机定时，无需注册"
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "tools" / "install_schedule.ps1"), "-Pack", pack],
                           cwd=ROOT, capture_output=True, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    raw = r.stdout + r.stderr
    try:
        out = raw.decode("utf-8").strip()
    except UnicodeDecodeError:                 # Windows PowerShell 5 writes the console code page (GBK here)
        out = raw.decode("gbk", errors="replace").strip()
    return r.returncode == 0 and not r.stderr.strip(), out


@app.post("/api/slot_time")
@_serialized
def save_slot_time(req: TimeRequest, game: str = ""):
    """配置 → 每天几点跑: move one scheduled login to another Beijing time, and move its Windows task with it."""
    target = _for_game(game)
    pack = target.pack_dir.name
    try:
        daily.save_time(pack, ROOT, target.flow_schedule, req.slot, req.time)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    target.schedule = daily.effective_schedule(pack, ROOT, target.flow)
    power_mod.manager._cached_tasks_at = 0.0          # quiet standby re-reads the task list
    ok, out = register_tasks(pack)
    if not ok:
        return JSONResponse({"ok": False, "error": "时间已保存，但 Windows 计划任务没改成功：" + out[-300:],
                             "schedule": planned(target), "plan": target.schedule}, status_code=500)
    return {"ok": True, "schedule": planned(target), "plan": target.schedule, "registered": out}


class PlanRequest(BaseModel):
    slots: list[dict] | None = None
    preset: int | None = None


def _plan_changed(target: Engine) -> dict:
    pack = target.pack_dir.name
    target.schedule = daily.effective_schedule(pack, ROOT, target.flow)
    power_mod.manager._cached_tasks_at = 0.0
    register_tasks(pack)
    return {"ok": True, "schedule": planned(target), "plan": target.schedule, "timed": timed_plan(target),
            "mode": daily.load_mode(pack, ROOT)}


@app.post("/api/plan")
@_serialized
def save_plan(req: PlanRequest, game: str = ""):
    """定时页：每天几次、各在几点、每次做哪几段（slots），或换成某个次数的预设（preset）。"""
    target = _for_game(game)
    pack = target.pack_dir.name
    try:
        if req.preset is not None:
            daily.use_preset(pack, ROOT, target.flow, req.preset)
        else:
            daily.save_plan(pack, ROOT, target.flow, req.slots or [])
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    return _plan_changed(target)


class ShareRequest(BaseModel):
    code: str


def _shared_options(target: Engine) -> list[str]:
    return [o["id"] for o in target.options_spec if not o.get("private")]


@app.get("/api/share")
@_serialized
def share_export(game: str = ""):
    """配置码：这个游戏的定时安排、任务勾选、选项（flow.yaml 里标 private 的不带，如竞技场目标的玩家名字）。"""
    target = _for_game(game)
    pack = target.pack_dir.name
    slots = [{"id": s["id"], "time": s["time"], "segments": s["segments"]} for s in timed_plan(target)]
    off = daily.load_items_off(pack, ROOT, target.flow)
    return {"code": daily.share_pack({
        "v": 1, "pack": pack, "package": target.flow.get("package", ""),
        "mode": daily.load_mode(pack, ROOT), "slots": slots,
        "items_off": off, "opt_in": [k for k in daily.default_off(target.flow) if k not in off],
        "options": {k: target.options.get(k) for k in _shared_options(target)}})}


@app.post("/api/share")
@_serialized
def share_import(req: ShareRequest, game: str = ""):
    target = _for_game(game)
    pack = target.pack_dir.name
    try:
        data = daily.share_unpack(req.code)
        game = daily.share_game(data, GAMES)
        if game is None:
            raise ValueError("这台设备上没有这串配置码对应的游戏")
        if game["id"] != pack:
            raise ValueError(f"这是 {game['name']} 的配置码，先切到那个游戏再导入")
        daily.save_plan(pack, ROOT, target.flow, data.get("slots") or [])
        daily.save_mode(pack, ROOT, data.get("mode") or "schedule")
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    off = daily.resolve_items_off(target.flow, data.get("items_off"), data.get("opt_in"))
    daily.save_items_off(pack, ROOT, target.flow, off)
    opts = data.get("options") if isinstance(data.get("options"), dict) else {}
    target.save_options({k: v for k, v in opts.items() if k in _shared_options(target) and v is not None})
    return {**_plan_changed(target), "items_off": daily.load_items_off(pack, ROOT, target.flow), "options": dict(target.options)}


APP_CHANGELOG = Path(__file__).with_name("changelog.yaml")


def _note_sources() -> list[dict]:
    return [{"key": "app", "kind": "app", "name": "AutoLabs", "log": daily.read_changelog(APP_CHANGELOG)}] + [
        {"key": f"pack:{g['id']}", "kind": "pack", "id": g["id"], "name": g["name"], "cart": g.get("cart") or {},
         "log": daily.read_changelog(packs_mod.pack_dir(g["id"], ROOT) / "changelog.yaml")} for g in GAMES]


@app.get("/api/notes")
def notes(all: int = 0):
    """更新公告：应用和各游戏包上次看过之后更新了什么（all=1：各自最新一版，设置里重看用）。"""
    return {"notes": daily.update_notes(_note_sources(), daily.load_notes_seen(ROOT), everything=bool(all))}


@app.post("/api/notes/seen")
def notes_seen():
    daily.save_notes_seen(ROOT, _note_sources())
    return {"ok": True}


class ModeRequest(BaseModel):
    mode: str


@app.post("/api/mode")
@_serialized
def save_mode(req: ModeRequest, game: str = ""):
    """定时 / 手动二选一（每个游戏各选各的）：手动＝不再到点自动登录，只剩「一键做完今天」。"""
    target = _for_game(game)
    pack = target.pack_dir.name
    try:
        daily.save_mode(pack, ROOT, req.mode)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    target.schedule = daily.effective_schedule(pack, ROOT, target.flow)
    power_mod.manager._cached_tasks_at = 0.0
    register_tasks(pack)
    return {"ok": True, "mode": req.mode, "schedule": planned(target), "plan": target.schedule, "timed": timed_plan(target)}


@app.get("/api/frame.jpg")
def frame_preview(w: int = 854, x_preview_frame: str = Header(default="")):
    """面板「实时画面」小窗（用户 2026-12-11：学 MaaEnd，设置里开关，默认关）。只在玩家自己的设备上显示他自己正在跑的
    游戏，不存盘、不外传。引擎本来就在解码这路画面，这里只缩小 + 压 JPEG（每张几毫秒）；面板按设置每秒问 1–5 次，
    页面不在前台、不在首页、没在运行都不问。204 携带原标记表示同一帧，空标记表示没有画面。"""
    stream = engine.stream
    w = 1280 if w >= 1280 else 854 if w >= 854 else 640
    tag, img = stream.preview(w, x_preview_frame) if stream else ("", None)
    headers = {"Cache-Control": "no-store", "X-Preview-Frame": tag}
    if img is None:
        return Response(status_code=204, headers=headers)
    h = round(img.shape[0] * w / img.shape[1])
    small = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
    if not ok or stream is not engine.stream or stream.disconnected:
        return Response(status_code=204, headers={"Cache-Control": "no-store"})
    return Response(jpg.tobytes(), media_type="image/jpeg", headers=headers)


def _env_shell(cmd: str) -> str:
    return engine.dev.shell(cmd, timeout=30, check=False)


@app.get("/api/env")
def env_status():
    """定时页的「环境检查」：只在手机上查（引擎是 shell 身份）；电脑上 supported=false，面板不显示这张卡。"""
    if not engine.dev.direct:
        return {"supported": False, "checks": []}
    try:
        return {"supported": True, "checks": envcheck.checks(_env_shell, unlock_mod.status(ROOT)),
                "unlock": {**unlock_mod.status(ROOT), "test": _unlock_test}}
    except Exception as e:      # 查不了不该把面板弄坏
        return {"supported": True, "checks": [], "error": f"{type(e).__name__}: {e}"}


class EnvFixRequest(BaseModel):
    id: str


@app.post("/api/env/fix")
def env_fix(req: EnvFixRequest):
    if not engine.dev.direct:
        return JSONResponse({"ok": False, "error": "只有手机上能修"}, status_code=400)
    try:
        msg = envcheck.fix(_env_shell, req.id)
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    engine.log(f"环境检查：{req.id} → {msg}")
    return {"ok": True, "message": msg, "checks": envcheck.checks(_env_shell, unlock_mod.status(ROOT))}


# ---- 唤醒解锁（2026-12-12，学 MaaFwApp）：数字 PIN 存手机本地，接口只收不回 ----
_unlock_test: dict | None = None        # 最近一次自测 {at, ok, message}：自测时手机会熄屏，页面那次请求可能断，回来再从 /api/env 取


class UnlockPinRequest(BaseModel):
    pin: str


@app.post("/api/unlock/pin")
def unlock_pin(req: UnlockPinRequest):
    if not engine.dev.direct:
        return JSONResponse({"ok": False, "error": "只有手机上能设"}, status_code=400)
    try:
        unlock_mod.save_pin(ROOT, req.pin.strip())
    except ValueError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    engine.log("唤醒解锁：PIN 已保存" if req.pin.strip() else "唤醒解锁：PIN 已清除")
    return {"ok": True, "unlock": {**unlock_mod.status(ROOT), "test": _unlock_test},
            "checks": envcheck.checks(_env_shell, unlock_mod.status(ROOT))}


@app.post("/api/unlock/test")
def unlock_test():
    """自测：先熄屏上锁，再照到点时那样解一次（只试一遍）。有任务在跑时不做：熄屏会让点击进不了后台屏幕。"""
    global _unlock_test
    if not engine.dev.direct:
        return JSONResponse({"ok": False, "error": "只有手机上能测"}, status_code=400)
    if engine.running() or engine.probing:
        return JSONResponse({"ok": False, "error": unlock_mod.MESSAGES["busy"]}, status_code=409)
    res = unlock_mod.self_test(_env_shell)
    _unlock_test = {"at": time.time(), "ok": res.unlocked, "message": res.message}
    engine.log(f"唤醒解锁自测：{res.message}", "info" if res.unlocked else "warn")
    return {"ok": True, "unlock": {**unlock_mod.status(ROOT), "test": _unlock_test},
            "checks": envcheck.checks(_env_shell, unlock_mod.status(ROOT))}


# ---- 连接诊断（2026-12-13，学 cherrytale-auto 的 probe）：只读，不点击；第一次用之前建议做一次 ----
_probe_lock = threading.Lock()


@app.get("/api/probe")
def probe_last():
    return {"result": probe_mod.last(ROOT, game_id), "busy": engine.probing}


@app.post("/api/probe")
def probe_run():
    """做一次连接诊断：连设备、看游戏装没装、抓一帧游戏画面、认一次字。全程不点击；要一两分钟。"""
    eng = engine
    if eng.running():
        return JSONResponse({"ok": False, "error": "正在运行，等这一轮结束再诊断"}, status_code=409)
    if eng.handed_over:
        return JSONResponse({"ok": False, "error": f"游戏正接管在{eng.dev_word}屏幕上，先点「交还」再诊断"}, status_code=409)
    if not _probe_lock.acquire(blocking=False):
        return JSONResponse({"ok": False, "error": "正在诊断，稍等"}, status_code=409)
    with eng.lock:
        if eng.running() or eng is not engine:
            _probe_lock.release()
            return JSONResponse({"ok": False, "error": "设备正在使用"}, status_code=409)
        eng.probing = True
    try:
        res = probe_mod.run(eng, ROOT)
    finally:
        eng.probing = False
        _probe_lock.release()
    return {"ok": True, "result": res}


@app.get("/api/display")
def display_status():
    current = compat.profile(ROOT)
    return {"profile": current, "blackout": compat.black_enabled(ROOT, current),
            "tests": compat.read_json(ROOT / "runs/display-test.json")}


class DisplayRequest(BaseModel):
    profile: str
    action: str


@app.post("/api/display")
def display_action(req: DisplayRequest):
    eng = engine
    if req.profile not in compat.PROFILES or req.action not in ("light", "dark", "black", "enable", "disable", "apply"):
        raise HTTPException(400, "不支持的测试或档位")
    if not eng.dev.direct or not eng.dev.virtual_display:
        raise HTTPException(400, "仅支持手机后台模式")
    if not _probe_lock.acquire(blocking=False):
        raise HTTPException(409, "正在诊断，稍后再试")
    try:
        with eng.lock:
            if eng is not engine or eng.running() or eng.handed_over or eng.probing:
                raise HTTPException(409, "请等运行、接管或诊断结束再试")
            eng.probing = True
        try:
            with eng.dev_lock:
                if req.action in ("enable", "disable"):
                    if req.action == "enable" and (req.profile != compat.profile(ROOT) or not compat.black_passed(ROOT, req.profile)):
                        raise HTTPException(409, "请先通过当前档位的黑屏自测")
                    compat.save(ROOT / "config/blackout.json", {"profile": req.profile} if req.action == "enable" else {})
                elif req.action == "apply":
                    if req.profile == "eco" and not display_status()["tests"].get("eco-light", {}).get("ok"):
                        raise HTTPException(409, "请先通过节能档的亮屏自测")
                    eng.release_device()
                    if req.profile != compat.profile(ROOT):
                        compat.save(ROOT / "config/blackout.json", {})
                    compat.save(ROOT / "config/display.json", {"profile": req.profile})
                else:
                    compat.configure(eng.dev, req.profile)
                    if req.action == "black":
                        compat.run(eng, ROOT, black=True)
                    else:
                        compat.run(eng, ROOT, req.action == "dark")
                return display_status()
        finally:
            effective = compat.profile(ROOT)
            compat.configure(eng.dev, effective)
            if eng._ocr_eco != (effective == "eco"):
                eng._ocr = None
            eng.probing = False
    finally:
        _probe_lock.release()


class CloseGameRequest(BaseModel):
    enabled: bool


@app.post("/api/close-game")
@_serialized
def set_close_game(req: CloseGameRequest):
    if not MOBILE:
        raise HTTPException(400, "请在手机端更改此设置")
    try:
        daily.set_close_game(ROOT, req.enabled)
    except OSError:
        return JSONResponse({"ok": False, "error": "无法保存关闭游戏的设置"}, status_code=500)
    return {"ok": True, "enabled": daily.close_game_enabled(ROOT)}


class PauseRequest(BaseModel):
    paused: bool


@app.post("/api/pause")
@_serialized
def pause_all(req: PauseRequest):
    """「暂停全部」：所有游戏到点都不自动跑（重启后照旧），再点一次恢复。正在跑的这一轮不受影响。"""
    if MOBILE and not req.paused and daily.load_paused(ROOT):
        # 熄屏休眠可能跨过定时点。先标记已错过的场次，恢复后才不会补跑暂停期间的任务。
        from .mobile import skip_paused
        skip_paused()
    p = daily.save_paused(ROOT, req.paused)
    refresh_timer()
    engine.log("全部定时已暂停" if p else "全部定时已恢复")
    power_mod.manager._cached_tasks_at = 0.0
    return {"ok": True, "paused": p}


@app.get("/api/frame.png")
def frame_full():
    """Full-resolution frame, for the developer tools that cut templates (tools/look.py). The panel never asks for it:
    it shows no game pictures (用户 2026-12-10)."""
    stream = engine.stream
    img = stream.latest()[0] if stream else None
    if img is None:
        return Response(status_code=204)
    return Response(cv2.imencode(".png", img)[1].tobytes(), media_type="image/png")


def fault_pack(folder: Path, out_dirs: list[Path], info: dict | None = None) -> tuple[Path, bool]:
    """Zip what someone needs to fix a failed step: fault_*.png/.json, run.log, result.json and the frames around it:
    each failed step's own frames (frames/NNN_<段>_<步>_start.jpg) with the 6 before them, plus the last 6 of the run
    (2026-12-10: the player never sees the pictures, so the zip is all the fixer gets; a step that failed early in a long
    run used to be missing from "the last 12 frames").
    Written to the first of out_dirs that takes it (the phone's Download folder), else into the run folder itself.
    Returns (zip path, True when it landed in one of out_dirs)."""
    import zipfile
    frames = sorted((folder / "frames").glob("*.jpg"))
    keys = [f.stem[len("fault_"):] + "_" for f in folder.glob("fault_*.json")]
    hits = [i for i, f in enumerate(frames) if f.stem.split("_", 1)[-1].startswith(tuple(keys))] if keys else []
    pick = {j for i in hits for j in range(max(0, i - 6), i + 2)} | set(range(max(0, len(frames) - 6), len(frames)))
    files = [*sorted(folder.glob("fault_*")), folder / "run.log", folder / "result.json", *(frames[i] for i in sorted(pick) if i < len(frames))]
    name = f"AutoLabs-fault-{folder.name}.zip"
    for d, outside in [*((d, True) for d in out_dirs), (folder, False)]:
        try:
            d.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(d / name, "w", zipfile.ZIP_DEFLATED) as z:
                for f in files:
                    if f.is_file():
                        z.write(f, f.relative_to(folder).as_posix())
                if info:
                    z.writestr("report.json", json.dumps(info, ensure_ascii=False, indent=2))
            return d / name, outside
        except OSError:
            continue
    raise OSError("没有地方能写故障包")


FAULT_OUT = Path("/sdcard/Download/AutoLabs")  # 手机上故障包存这里（玩家在「下载/AutoLabs/」能看到）
FEEDBACK_REPO = "YOZODO349/AutoLabs"   # 故障报告提交到这个仓库的 Issues（用户 2026-12-13：GitHub Issue 附故障包）
ISSUE_LOG_LINES = 15                   # 预填进 Issue 的日志行数（地址太长 GitHub 会拒，压缩包里有全部）


def _getprop(key: str) -> str:
    if not MOBILE:
        return ""
    try:
        return subprocess.run(["getprop", key], env=system_env(), capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _pack_hash(pack: str) -> str:
    """游戏包的指纹：flow.yaml + tasks.py 的 sha256 前 10 位，修的人用它对出玩家装的是哪一版游戏包。"""
    import hashlib
    h = hashlib.sha256()
    for n in ("flow.yaml", "tasks.py"):
        try:
            h.update((packs_mod.pack_dir(pack, ROOT) / n).read_bytes())
        except OSError:
            return ""
    return h.hexdigest()[:10]


def fault_report(folder: Path) -> dict:
    """故障包里的 report.json，也是预填 Issue 的内容：版本、游戏、设备、出错的段和原因、最后几行日志。"""
    def load(f: Path) -> dict:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}
    res = load(folder / "result.json")
    if not res and engine.run_dir == folder:
        live = engine.snapshot()
        if live["run"] == folder.name:
            res = live
    faults = [load(f) for f in sorted(folder.glob("fault_*.json"))]
    # Device errors may stop the run before it has a screenshot. Use this run's saved result.
    if not faults:
        errors = [entry.get("text") for entry in res.get("log") or [] if entry.get("level") == "error"]
        for seg in res.get("segments") or []:
            if seg.get("status") not in ("failed", "stopped"):
                continue
            step = next((s for s in seg.get("steps") or [] if s.get("status") == "failed"), {})
            faults.append({"segment": seg.get("name", ""), "step": step.get("name", ""),
                           "reason": step.get("detail") or seg.get("detail") or (errors[-1] if errors else res.get("message", ""))})
        if not faults and errors:
            faults.append({"reason": errors[-1]})
    pack = str(res.get("pack") or "")
    game = next((g["name"] for g in GAMES if g["id"] == pack), pack)
    cur = updater_mod.current_version(ROOT)
    model = " ".join(x for x in (_getprop("ro.product.manufacturer"), _getprop("ro.product.model")) if x)
    android = _getprop("ro.build.version.release")
    return {
        "run": folder.name, "app_version": f"{cur['version_name']} ({cur['version_code']})",
        "game": game, "pack": pack, "pack_hash": _pack_hash(pack) if pack else "",
        "device": model, "android": android, "label": res.get("label", ""), "status": res.get("status", ""),
        "faults": [{k: f.get(k, "") for k in ("segment", "step", "reason", "time")} for f in faults],
        "recent_log": (faults[-1].get("recent_log") if faults else None) or [
            line.get("text", "") for line in (res.get("log") or [])[-ISSUE_LOG_LINES:]],
    }


def issue_url(report: dict) -> str:
    """打开预填好的 GitHub Issue（表单 .github/ISSUE_TEMPLATE/fault.yml，字段 id 和这里的参数名一一对应）。"""
    from urllib.parse import urlencode
    f = (report.get("faults") or [{}])[-1]
    where = " · ".join(x for x in (f.get("segment"), f.get("step")) if x)
    env = " / ".join(x for x in (report.get("device"), report.get("android") and f"Android {report['android']}") if x)
    q = {
        "template": "fault.yml",
        "title": f"[故障] {report.get('game', '')} {where}：{f.get('reason', '')}"[:120],
        "version": f"{report.get('app_version', '')} · 游戏包 {report.get('pack_hash') or '-'}",
        "game": report.get("game", ""), "device": env, "where": where, "reason": f.get("reason", ""),
        "run": report.get("run", ""),
        "log": "\n".join(str(x)[:160] for x in report.get("recent_log", [])[-ISSUE_LOG_LINES:]),
    }
    return f"https://github.com/{FEEDBACK_REPO}/issues/new?" + urlencode({k: v for k, v in q.items() if v})


class FaultExportRequest(BaseModel):
    run: str = ""          # 哪一轮（runs/ 下的目录名）；空＝现在面板上的这个故障


class UpdateCheckRequest(BaseModel):
    force: bool = True
    version_code: int = 0
    version_name: str = ""
    abi: str = ""


class UpdateIgnoreRequest(BaseModel):
    version: str = ""
    version_code: int = 0
    version_name: str = ""
    abi: str = ""


def _cur_override(vc: int = 0, vn: str = "", abi: str = "") -> dict | None:
    if vc > 0 or vn or abi:
        return {"version_code": vc, "version_name": vn, "abi": abi}
    return None


@app.get("/api/update")
def update_status(vc: int = 0, vn: str = "", abi: str = "", auto: int = 1):
    """当前版本与更新状态；超过检查间隔时在后台静默检查一次，不阻塞面板。"""
    ov = _cur_override(vc, vn, abi)
    if auto:
        update_mgr.check_async_if_stale(ov)
        pack_mgr.check_async_if_stale()
    return update_mgr.snapshot(ov)


@app.post("/api/update/check")
def update_check(req: UpdateCheckRequest | None = None):
    req = req or UpdateCheckRequest()
    return update_mgr.check(force=req.force, cur_override=_cur_override(req.version_code, req.version_name, req.abi))


@app.post("/api/update/ignore")
def update_ignore(req: UpdateIgnoreRequest):
    return update_mgr.set_ignored(req.version, cur_override=_cur_override(req.version_code, req.version_name, req.abi))


# ---- 游戏包应用内下载 / 更新（packs.py）----
class PackInstallRequest(BaseModel):
    id: str


def _app_code() -> int:
    return updater_mod.current_version(ROOT)["version_code"]


@app.get("/api/packs")
def packs_list(check: int = 0):
    """已装的和官方有的游戏包。check=1：超过 5 分钟没查过就先查一次（打开窗口时）；2：现在就查（点「检查更新」）。"""
    if check:
        pack_mgr.check(force=check > 1 or time.time() - pack_mgr.listing()["checked_at"] > 300)
    return pack_mgr.listing(_app_code())


@app.post("/api/packs/install")
@_serialized
def packs_install(req: PackInstallRequest):
    global _config_view
    if engine.running() or engine.probing:
        return JSONResponse({"ok": False, "error": "正在运行，等这一轮结束再安装"}, status_code=409)
    made: dict[str, Engine] = {}
    try:
        got = pack_mgr.install(req.id, _app_code(), verify=lambda pid: made.update(e=Engine(pid)))
    except packs_mod.PackError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=400)
    _config_view = None
    GAMES[:] = _games()
    if got["fresh"]:        # 新装的没有「更新」可说：记成看过，不然会把最新一条当成更新弹出来
        daily.save_notes_seen(ROOT, [{"key": f"pack:{got['id']}", "log": [{"version": got["version"]}]}])
    elif got["id"] == game_id:
        _use_engine(made["e"])
    refresh_timer()
    return {"ok": True, **got, **pack_mgr.listing(_app_code())}


@app.post("/api/fault/export")
def fault_export(req: FaultExportRequest | None = None):
    """One tap for players (2026-12-09): pack a fault so it can be sent to whoever maintains the game pack.
    2026-12-10: the player never sees the screenshots, the zip is the only way out; any run in 逐轮记录 can be packed."""
    run = req.run if req else ""
    if run:
        folder = ROOT / "runs" / run
        if not re.fullmatch(r"\d{8}_\d{6}", run) or not folder.is_dir():
            return JSONResponse({"ok": False, "error": "没有这一轮的记录"}, status_code=400)
    else:
        folder = Path((engine.fault or {}).get("folder") or "")
        if not engine.fault or not folder.is_dir():
            return JSONResponse({"ok": False, "error": "现在没有故障包"}, status_code=400)
    report = fault_report(folder)
    try:
        path, outside = fault_pack(folder, [FAULT_OUT] if MOBILE else [], report)
    except OSError as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)
    issue, file = issue_url(report), f"/api/fault/file/{folder.name}"
    if outside:
        return {"ok": True, "name": path.name, "saved": f"已存到手机「下载/AutoLabs/{path.name}」", "issue": issue, "file": file}
    return {"ok": True, "name": path.name, "url": f"/runs/{folder.name}/{path.name}", "issue": issue, "file": file}


@app.get("/api/fault/file/{run}")
def fault_file(run: str):
    """The packed zip of one run, wherever fault_pack put it (user 2026-12-14: players can't find 下载/AutoLabs/ on the
    phone, they just want one button that opens WeChat / QQ). The App pulls it from here into its own cache and hands it
    to the system share sheet: the zip in Download was written by the shell-uid engine, the App can't read it there."""
    if not re.fullmatch(r"\d{8}_\d{6}", run):
        raise HTTPException(404)
    name = f"AutoLabs-fault-{run}.zip"
    for d in ([FAULT_OUT] if MOBILE else []) + [ROOT / "runs" / run]:
        if (d / name).is_file():
            return FileResponse(d / name, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"})
    raise HTTPException(404)


def _require_runner(game: str) -> None:
    if game and game != game_id:
        raise HTTPException(409, "当前正在查看其他游戏的配置")


@app.post("/api/start")
@_serialized
def start(req: StartRequest, game: str = ""):
    _require_runner(game)
    known = {s["id"] for s in engine.segments}
    ids = [i for i in req.segments if i in known]
    if not ids:
        return JSONResponse({"ok": False, "error": "没有选中任何段落"}, status_code=400)
    if not engine.start(ids, managed_power=req.managed_power, label=req.label or "手动", slot=req.slot,
                        only_item=req.only_item):
        return JSONResponse({"ok": False, "error": "已经在运行中"}, status_code=409)
    refresh_timer()
    return {"ok": True}


@app.post("/api/resume")
@_serialized
def resume(game: str = ""):
    """Pick up what earlier runs this game day left undone (stopped / failed / never reached)."""
    _require_runner(game)
    ids = engine.pending_ids()
    if not ids:
        return JSONResponse({"ok": False, "error": "今天没有没做完的"}, status_code=400)
    # 标上是补哪几次定时的（「续接 23:10」），面板「正在跑」那行才看得出是几点那轮（用户 2026-12-02）
    times = sorted({m[0] for x in (engine.pending() or {}).get("labels", []) if (m := re.match(r"\d{1,2}:\d{2}", x))})
    if not engine.start(ids, label=" ".join(["续接", *times])):
        return JSONResponse({"ok": False, "error": "已经在运行中"}, status_code=409)
    refresh_timer()
    return {"ok": True, "segments": ids}


@app.post("/api/pending/clear")
@_serialized
def pending_clear(game: str = ""):
    _require_runner(game)
    engine.clear_pending()
    return {"ok": True}


@app.post("/api/stop")
@_serialized
def stop(game: str = ""):
    _require_runner(game)
    engine.stop()
    return {"ok": True}


@app.post("/api/takeover")
@_serialized
def takeover(game: str = ""):
    """虚拟屏模式：把正在后台跑的游戏搬到平板屏幕上交给玩家，并停掉这一轮。"""
    _require_runner(game)
    moved, text = engine.takeover()
    return {"ok": True, "moved": moved, "message": text}


@app.post("/api/giveback")
@_serialized
def giveback(game: str = ""):
    """接管过后：把手机屏幕上的游戏原样搬回后台屏幕，接着做今天没做完的。"""
    _require_runner(game)
    ok, text = engine.give_back()
    if not ok:
        return JSONResponse({"ok": False, "error": text}, status_code=409)
    return {"ok": True, "message": text}


def already_running(port: int = PORT) -> bool:
    """True if our own panel (not some other program) already answers on the port."""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/state", timeout=2) as r:
            return "segments" in json.load(r)
    except (OSError, ValueError):
        return False


WINDOW_DIP = (1000, 618)   # 初始窗口尺寸（逻辑像素），和 MaaEnd（MXU 默认窗口）差不多大（用户 2026-12-01）；屏幕更小时按工作区缩


def _panel_windows() -> set[int]:
    """Visible top-level windows that show this panel (title from panel.html, or the bare URL while loading)."""
    import ctypes
    from ctypes import wintypes
    u, found = ctypes.windll.user32, set()

    def cb(h, _):
        n = u.GetWindowTextLengthW(h)
        if n and u.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, buf, n + 1)
            if any(n in buf.value for n in ("AutoLab", "YOAuto", "EroAuto")) or f"{HOST}:{PORT}" in buf.value or f"{HOST}:{WATCH_PORT}" in buf.value:
                found.add(h)
        return True
    u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    return found


def _fit_new_window(before: set[int]) -> None:
    """Edge remembers the last --app window size and ignores --window-size, so the panel could open
    at whatever size it was last dragged to. Put the new window at WINDOW_DIP, centred in the work area."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))      # per-monitor v2: real pixels
    for _ in range(40):
        time.sleep(0.25)
        new = _panel_windows() - before
        if new:
            break
    else:
        return
    h = new.pop()

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    u.GetMonitorInfoW(u.MonitorFromWindow(h, 2), ctypes.byref(mi))   # 2 = nearest monitor
    wa, scale = mi.rcWork, (u.GetDpiForWindow(h) or 96) / 96
    ww, wh = wa.right - wa.left, wa.bottom - wa.top
    margin = round(8 * scale)
    w = min(ww - 2 * margin, round(WINDOW_DIP[0] * scale))
    hh = min(wh - 2 * margin, round(WINDOW_DIP[1] * scale))
    u.ShowWindow(h, 9)                                        # SW_RESTORE (not minimized / maximized)
    u.SetWindowPos(h, 0, wa.left + (ww - w) // 2, wa.top + (wh - hh) // 2, w, hh, 0x0004 | 0x0040)  # NOZORDER|SHOWWINDOW
    u.SetForegroundWindow(h)


def open_window(port: int = PORT) -> None:
    url = f"http://{HOST}:{port}/"
    edge = shutil.which("msedge") or next((p for p in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if Path(p).exists()), None)
    if edge:
        before = _panel_windows() if sys.platform == "win32" else set()
        subprocess.Popen([edge, f"--app={url}", "--window-size=1000,618"])
        if sys.platform == "win32":
            threading.Thread(target=_fit_new_window, args=(before,), daemon=True).start()
    else:
        import webbrowser
        webbrowser.open(url)


def _link_tablet() -> bool:
    """Point this PC's WATCH_PORT at the panel the tablet runs for itself. Only a port forward: no screen
    is created, nothing is tapped."""
    from .device.adb import DeviceError, _adb
    try:
        cfg = yaml.safe_load((ROOT / "config" / "device.yaml").read_text(encoding="utf-8")) or {}
        for addr in cfg.get("fixed") or []:
            if f"{addr}\tdevice" not in _adb("devices", check=False):
                _adb("connect", addr, check=False, timeout=8)
            try:
                _adb("forward", f"tcp:{WATCH_PORT}", f"tcp:{PORT}", serial=addr)
                return True
            except DeviceError:
                continue
    except (DeviceError, OSError, yaml.YAMLError):
        pass
    return False


def watch_tablet() -> bool:
    """Default job of the desktop shortcut. False = the tablet's program could not be reached."""
    if not (_link_tablet() and already_running(WATCH_PORT)):
        return False
    open_window(WATCH_PORT)
    time.sleep(12)
    while _panel_windows():        # Wi-Fi drops lose the forward: keep it up while a window is open
        _link_tablet()
        time.sleep(15)
    return True


def _ask_pc_mode() -> bool:
    import ctypes
    return ctypes.windll.user32.MessageBoxW(
        0, "连不上平板上的 AutoLabs。\n"
           "检查：平板和电脑在同一个 Wi-Fi；平板 Termux 里 gp status 显示在运行。\n\n"
           "要改用备选方式「电脑直接操控平板」吗？\n"
           "（会占用平板自己的屏幕；平板上的程序恢复后别两边同时跑）",
        "AutoLabs", 0x34 | 0x100) == 6          # warning icon, Yes/No, default No; 6 = Yes


def main() -> None:
    if sys.platform == "win32" and "--pc" not in sys.argv and "--no-window" not in sys.argv:
        if watch_tablet() or not _ask_pc_mode():
            return
    if already_running():      # already running: just bring up another window
        open_window()
        return
    threading.Thread(target=keeper, daemon=True).start()
    if "--no-window" not in sys.argv:
        threading.Timer(1.0, open_window).start()
    log = open(ROOT / "runs" / "app.log", "a", encoding="utf-8")
    if sys.stdout is None:     # started without a console (pythonw)
        sys.stdout = sys.stderr = log
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
