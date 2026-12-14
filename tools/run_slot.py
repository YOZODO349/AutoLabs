"""Run one of a game's daily logins (the `schedule:` list in its flow.yaml). Used by Windows Task Scheduler.

usage: run_slot.py <pack> <slot id>        e.g.  run_slot.py cherry_tale night
       run_slot.py <pack> --list           show the slots

Talks to the panel's local server (starts it hidden if it is not running), so a run started this way
shows up in the panel like any other. Waits for a run that is already going to finish first.
Everything it does goes to runs/schedule.log; each run keeps its own runs/<time>/ folder as usual.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from gamepilot import daily
from gamepilot import packs
from gamepilot import power as power_mod

URL = "http://127.0.0.1:47820"
LOG = ROOT / "runs" / "schedule.log"


def log(text: str) -> None:
    LOG.parent.mkdir(exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        print(line, flush=True)
    except (OSError, UnicodeEncodeError):       # pythonw has no console
        pass


def api(path: str, body: dict | None = None, timeout: float = 10) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(URL + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def ensure_panel() -> None:
    try:
        api("/api/state", timeout=3)
        return
    except OSError:
        pass
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    subprocess.Popen([str(exe), "-m", "gamepilot.app", "--no-window"], cwd=ROOT,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    for _ in range(60):
        time.sleep(2)
        try:
            api("/api/state", timeout=3)
            return
        except OSError:
            continue
    raise SystemExit("面板后台起不来")


def wait_idle(limit_s: float) -> dict:
    end = time.monotonic() + limit_s
    while True:
        st = api("/api/state")
        if st["status"] != "running" or time.monotonic() > end:
            return st
        time.sleep(10)


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    pack, slot_id = sys.argv[1], sys.argv[2]
    flow = yaml.safe_load((packs.pack_dir(pack, ROOT) / "flow.yaml").read_text(encoding="utf-8"))
    slots = {s["id"]: s for s in daily.load_schedule(pack, ROOT, flow.get("schedule", []))}
    if slot_id == "--list":
        for s in slots.values():
            print(f'{s["id"]:8} {s["time"]}（北京）{s["name"]}: {", ".join(s["segments"])}')
        return 0
    tag = f"{pack}/{slot_id}"
    if daily.load_paused(ROOT):
        log(f"[{tag}] 全部定时已暂停（面板「定时」页恢复），这次不跑")
        return 0
    slot = slots[slot_id]
    log(f"[{tag}] 开始：{slot['name']}")
    boost_msg = power_mod.manager.boost_for_task(tag)
    if boost_msg:
        log(f"[{tag}] {boost_msg}")

    def _panel_busy() -> bool:
        try:
            return api("/api/state", timeout=3).get("status") == "running"
        except OSError:
            return False

    try:
        ensure_panel()
        st = wait_idle(60 * 60)
        if st["status"] == "running":
            log(f"[{tag}] 上一轮跑了一小时还没完，这次不跑")
            return 1
        r = api("/api/game", {"id": pack})
        if not r.get("ok"):
            log(f"[{tag}] 切换游戏失败：{r}")
            return 1
        slot = daily.planned(pack, ROOT, flow, [slot])[0]
        if slot["off"]:
            log(f"[{tag}] 配置里没勾，这次不做：" + "、".join(slot["off"]))
        segments = list(slot["segments"])
        left = (api("/api/state").get("pending") or {}).get("segments", [])
        extra = [s for s in left if s["id"] not in segments]
        if extra:
            log(f"[{tag}] 顺带补今天之前没做完的：" + "、".join(s["name"] for s in extra))
            segments += [s["id"] for s in extra]
        if not [s for s in segments if s != "boot"]:
            log(f"[{tag}] 配置里这次什么都不做，不登录")
            return 0
        r = api("/api/start", {"segments": segments, "managed_power": True, "label": f"{slot['time']} 定时",
                                 "slot": slot_id})
        if not r.get("ok"):
            log(f"[{tag}] 启动失败：{r}")
            return 1
        time.sleep(5)
        st = wait_idle(3 * 60 * 60)
        lines = [f"{s['name']}={s['status']}" + (f"（{s['detail']}）" if s["status"] == "failed" else "")
                 for s in st["segments"] if s["status"] != "off"]
        log(f"[{tag}] 结束：{st['message']}；" + "，".join(lines))
        if st.get("pending"):
            log(f"[{tag}] 没做完的已记下：" + "、".join(s["name"] for s in st["pending"]["segments"])
                + "；忙完在面板点「续接」，或等下一次定时顺带补上（过了换日就作废）")
        if st.get("fault"):
            log(f"[{tag}] 故障包已保存到 {st['fault'].get('folder', '')}（排查请查看 fault_*.json 与 run.log）")
        return 0 if st["status"] == "done" else 1
    finally:
        if not _panel_busy():
            try:
                api("/api/release", {}, timeout=3)
            except OSError:
                pass
        power_mod.manager.finish_task(
            tag,
            allow_sleep=True,
            sync_sleep=True,
            sleep_delay_s=5.0,
            still_busy_fn=_panel_busy,
            on_log=lambda m: log(f"[{tag}] {m}"),
        )


if __name__ == "__main__":
    sys.exit(main())
