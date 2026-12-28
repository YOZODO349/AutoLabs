"""Run everything on the tablet itself (inside Termux), with no PC involved.

Run with:  python -m gamepilot.mobile

One long-lived process that does what the PC does with three parts:
  - the panel (same page, open http://127.0.0.1:47820 in the tablet's browser),
  - the daily logins: instead of Windows Task Scheduler, a loop here looks at the clock
    and starts each game's login when its Beijing time comes,
  - the run itself: same engine and game packs; adb talks to the tablet's own adb service
    (config/device.yaml has `local: true`).
Everything it does goes to runs/schedule.log, same as tools/run_slot.py on the PC.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

import uvicorn
import yaml

from . import app as panel
from . import daily
from . import packs
from .engine import ROOT

LOG = ROOT / "runs" / "schedule.log"
FIRED = ROOT / "runs" / "mobile_fired.json"      # which logins were already started, so a restart does not repeat them
GRACE_S = 60 * 60          # 到点时程序没在跑（平板关机、Termux 被关）：一小时内起来就补跑，过了就算漏跑
TICK_S = 20
PHONE_APP = "com.gamepilot.app"      # 手机上我们自己的 App（外壳：面板窗口 + Shizuku 拉起本程序 + 唤醒锁）


def log(text: str) -> None:
    LOG.parent.mkdir(exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


def all_slots() -> list[dict]:
    """Every game's daily logins with the times the panel may have moved them to."""
    out = []
    for flow_file in packs.flow_files(ROOT):
        pack = flow_file.parent.name
        try:
            flow = daily.read_flow(flow_file)
        except (OSError, yaml.YAMLError):
            continue
        for slot in daily.load_schedule(pack, ROOT, flow.get("schedule") or []):
            out.append({**slot, "pack": pack})
    return out


def due(now: datetime, fired: dict) -> list[tuple[dict, str]]:
    """Logins whose time came within the last GRACE_S and that were not started yet. now is Beijing time."""
    hits = []
    for slot in all_slots():
        h, m = map(int, slot["time"].split(":"))
        for day in (now.date(), now.date() - timedelta(days=1)):     # yesterday: a 23:50 login seen at 00:05
            at = datetime(day.year, day.month, day.day, h, m, tzinfo=daily.BJ)
            stamp = f"{day.isoformat()} {slot['time']}"
            key = f"{slot['pack']}/{slot['id']}"
            if 0 <= (now - at).total_seconds() < GRACE_S and fired.get(key) != stamp:
                hits.append((at, slot, stamp))
    return [(slot, stamp) for _, slot, stamp in sorted(hits, key=lambda x: x[0])]


def load_fired() -> dict:
    try:
        return json.loads(FIRED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def wait_idle(limit_s: float) -> bool:
    end = time.monotonic() + limit_s
    while panel.engine.running() or panel.engine.probing:
        if time.monotonic() > end:
            return False
        time.sleep(5)
    return True


def _start_slot(slot: dict, tag: str):
    pack, slot_id = slot["pack"], slot["id"]
    r = panel.switch_game(panel.GameRequest(id=pack))
    if not (isinstance(r, dict) and r.get("ok")):
        log(f"[{tag}] 切换游戏失败")
        return
    engine = panel.engine
    slot = daily.planned(pack, ROOT, engine.flow, [slot])[0]
    if slot["off"]:
        log(f"[{tag}] 配置里没勾，这次不做：" + "、".join(slot["off"]))
    segments = list(slot["segments"])
    left = (engine.pending() or {}).get("segments", [])
    extra = [s for s in left if s["id"] not in segments]
    if extra:
        log(f"[{tag}] 顺带补今天之前没做完的：" + "、".join(s["name"] for s in extra))
        segments += [s["id"] for s in extra]
    if not [s for s in segments if s != "boot"]:
        log(f"[{tag}] 配置里这次什么都不做，不登录")
        return
    known = {s["id"] for s in engine.segments}
    if not engine.start([s for s in segments if s in known], managed_power=True,
                        label=f"{slot['time']} 定时", slot=slot_id):
        log(f"[{tag}] 启动失败：已经在运行中")
        return
    return engine


def run_slot(slot: dict) -> None:
    """One scheduled login, start to finish (the tablet-side twin of tools/run_slot.py)."""
    pack, slot_id = slot["pack"], slot["id"]
    tag = f"{pack}/{slot_id}"
    log(f"[{tag}] 开始：{slot['name']}")
    if not wait_idle(60 * 60):
        log(f"[{tag}] 上一轮跑了一小时还没完，这次不跑")
        return
    # The panel can change games as the previous run finishes. Keep selection and start together.
    with panel._game_lock:
        if daily.load_paused(ROOT):
            log(f"[{tag}] 等待期间定时已暂停，这次不跑")
            return
        engine = _start_slot(slot, tag)
    if engine is None:
        return
    panel.refresh_timer()
    time.sleep(5)
    wait_idle(3 * 60 * 60)
    st = engine.snapshot()
    lines = [f"{s['name']}={s['status']}" + (f"（{s['detail']}）" if s["status"] == "failed" else "")
             for s in st["segments"] if s["status"] != "off"]
    log(f"[{tag}] 结束：{st['message']}；" + "，".join(lines))
    if st.get("pending"):
        log(f"[{tag}] 没做完的已记下：" + "、".join(s["name"] for s in st["pending"]["segments"])
            + "；忙完在面板点「续接」，或等下一次定时顺带补上（过了换日就作废）")
    if st.get("fault"):
        log(f"[{tag}] 故障包在 {st['fault'].get('folder', '')}")


def _remember(fired, slot, stamp):
    fired[f"{slot['pack']}/{slot['id']}"] = stamp
    tmp = FIRED.with_suffix(".tmp")
    tmp.write_text(json.dumps(fired, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FIRED)


def skip_paused():
    """Called under the panel lock before resuming, including after a long sleep."""
    fired = load_fired()
    for slot, stamp in due(datetime.now(daily.BJ), fired):
        _remember(fired, slot, stamp)


def wake_plan(now=None):
    """No preview or last_seen changes. One wall-clock alarm for all scheduled games."""
    now = now or datetime.now(daily.BJ)
    active = panel.engine.running() or panel.engine.probing
    if daily.load_paused(ROOT):
        return {"active": active, "next_ms": 0, "due": False}
    targets = []
    for slot in all_slots():
        h, m = map(int, slot["time"].split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        targets.append(at if at > now else at + timedelta(days=1))
    ready = bool(targets and due(now, load_fired()))
    if ready:
        panel.timer_event.set()
    return {"active": active, "next_ms": int(min(targets).timestamp() * 1000) if targets else 0,
            "due": ready}


def scheduler() -> None:
    if not FIRED.exists():
        # 第一次启动：已经过了点的不补（多半电脑刚跑过），只管从现在起的
        FIRED.write_text("{}", encoding="utf-8")
        skip_paused()
    while True:
        panel.timer_event.clear()
        delay = TICK_S
        try:
            while True:
                with panel._game_lock:
                    fired = load_fired()
                    hits = due(datetime.now(daily.BJ), fired)
                    if not hits:
                        break
                    slot, stamp = hits[0]
                    _remember(fired, slot, stamp)
                    if daily.load_paused(ROOT):
                        log(f"[{slot['pack']}/{slot['id']}] {slot['time']} 到点，全部定时已暂停，这次不跑")
                        continue
                run_slot(slot)
                panel.refresh_timer()
            panel.prune_history()       # 超过设置天数的旧记录（一小时最多查一次）
            if panel.engine.dev.direct:
                at = wake_plan()["next_ms"]
                delay = max(.25, min(300, at / 1000 - time.time())) if at else 900
        except Exception as e:      # the clock loop must survive anything a single login throws
            log(f"[定时] 出错：{type(e).__name__}: {e}")
        panel.timer_event.wait(delay)


def keep_alive() -> None:
    """Android would otherwise freeze or kill a background terminal: hold a wake lock, and (through our own
    adb link) lift the limit on helper processes and battery restrictions for Termux. All harmless to repeat."""
    dev = panel.engine.dev
    if dev.direct:
        # 手机直连：本进程就是 shell 身份（手机 App 经 Shizuku 拉起），不用 adb；唤醒锁和后台保活由手机 App 管
        dev.connect()
        dev.shell(f"dumpsys deviceidle whitelist +{PHONE_APP} >/dev/null; "
                  f"cmd appops set {PHONE_APP} RUN_ANY_IN_BACKGROUND allow", check=False)
        log("[手机] 直连模式启动（shell 身份，不经 adb）")
        return
    if shutil.which("termux-wake-lock"):
        subprocess.run(["termux-wake-lock"], capture_output=True, timeout=20)
    try:
        dev = panel.engine.dev
        dev.connect(wait_s=20)
        dev.shell("device_config set_sync_disabled_for_tests persistent; "
                  "device_config put activity_manager max_phantom_processes 2147483647; "
                  "settings put global settings_enable_monitor_phantom_procs false; "
                  "dumpsys deviceidle whitelist +com.termux >/dev/null; "
                  "cmd appops set com.termux RUN_ANY_IN_BACKGROUND allow", check=False)
        log("[平板本机] adb 已连上自己，后台保活设置已写")
    except Exception as e:
        log(f"[平板本机] 连不上平板自己的 adb：{e}")


def wake_endpoint():
    # 在启动时记录版本。覆盖安装时磁盘上的版本会先改变，不能把旧进程当成新引擎。
    started_version = panel.app_version()

    def status():
        return {**wake_plan(), "engine_version": started_version}

    return status


def main() -> None:
    if panel.already_running():
        print("已经在运行（面板 http://127.0.0.1:47820）")
        return
    panel.MOBILE = True
    panel.app.get("/api/mobile/wake")(wake_endpoint())
    (ROOT / "runs").mkdir(exist_ok=True)
    log("[手机] 启动" if panel.engine.dev.direct else "[平板本机] 启动")
    keep_alive()
    threading.Thread(target=panel.keeper, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    uvicorn.run(panel.app, host=panel.HOST, port=panel.PORT, log_level="warning")


if __name__ == "__main__":
    sys.exit(main())
