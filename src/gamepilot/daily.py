"""Daily overview for the panel: how many logins a day, what each one does, how far each got.

Reads the finished runs (runs/<time>/result.json) and sorts them into the scheduled logins of
flow.yaml's `schedule:`. Two games share this code; nothing here knows any game's rules.

Which login a run belongs to:
  - a segment run by a scheduled run ("05:01 定时") that is in that login's list -> that login;
  - anything else (手动 / 续接 / leftovers a scheduled run picked up) -> every login at or before the
    run's start time that has this segment and has not got it done yet (one make-up run fills them all,
    as the engine merges their leftovers); if none is left undone, the latest such login (the earliest
    login having it if none is earlier).
Several runs touching the same segment of a login: the best result counts (done beats failed).
A login whose segments all ended done but one of them failed first is "fixed" (出过错、已补好), not "done".

Items (config/items_<pack>.json, ticked in the panel's 配置 column, 2026-12-04): flow.yaml `categories:` lists
what a player can switch on/off per category (公会 → 签到 / 捐献 / 挖矿 …); each item maps to segments or steps.
The program arranges them into the logins itself (a segment runs at the logins flow.yaml's schedule puts it in);
the scheduled run (tools/run_slot.py, mobile.py), the engine and this overview all use the schedule with the
un-ticked segments taken out (planned()), and the engine skips un-ticked steps inside a segment (switches()).

Times (config/times_<pack>.json, edited in 配置 → 每天几点跑): per login, a Beijing time replacing flow.yaml's.
Everything that reads the schedule (engine, run_slot.py, install_schedule.ps1, quiet standby) goes through
load_schedule(), so changing a time in the panel moves the Windows task and the overview together.
Every change is also logged (config/times_log_<pack>.json), so a past day shows the time its logins had back then.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path

BJ = timezone(timedelta(hours=8))
RANK = {"done": 6, "running": 5, "failed": 4, "stopped": 3, "skipped": 2, "pending": 1}
_DIR = re.compile(r"^\d{8}_\d{6}$")
_SLOT_LABEL = re.compile(r"^(\d{1,2}:\d{2})")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_LOG_START = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(\w+)/(\w+)\] 开始")


def items_file(pack: str, root: Path) -> Path:
    return root / "config" / f"items_{pack}.json"


def item_keys(flow: dict) -> list[str]:
    """Every ticked-or-not item of the panel's 配置 column: "<category>/<item>" (flow.yaml categories:)."""
    return [f"{c['id']}/{i['id']}" for c in flow.get("categories") or [] for i in c.get("items") or []]


def default_off(flow: dict) -> list[str]:
    """Only these rows need an explicit opt-in, including when upgrading an old configuration."""
    return [f"{c['id']}/{i['id']}" for c in flow.get("categories") or []
            for i in c.get("items") or [] if i.get("default_off")]


def resolve_items_off(flow: dict, off, opt_in) -> list[str]:
    """Old files and configuration codes only store unchecked rows. Absence is not consent."""
    disabled = [x for x in off if isinstance(x, str)] if isinstance(off, list) else []
    enabled = opt_in if isinstance(opt_in, list) else []
    return disabled + [k for k in default_off(flow) if k not in enabled and k not in disabled]


def load_items_off(pack: str, root: Path, flow: dict | None = None) -> list[str]:
    """Read saved checkboxes, applying the current pack's defaults even on a first run."""
    try:
        data = json.loads(items_file(pack, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return resolve_items_off(flow or {}, data.get("off"), data.get("opt_in"))


def save_items_off(pack: str, root: Path, flow: dict, off: list[str]) -> list[str]:
    known = item_keys(flow)
    disabled = set(off)
    keep = [k for k in known if k in disabled]
    saved = {"off": keep}
    if defaults := default_off(flow):
        saved["opt_in"] = [k for k in defaults if k not in disabled]
    f = items_file(pack, root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    return keep


def switches(flow: dict, off: list[str], only: dict[str, str] | None = None) -> tuple[set[str], dict[str, set[str]]]:
    """What the ticks mean for the engine: (segments not to run at all, {segment: its steps to skip}).

    An item's `do:` names whole segments ("mail") or single steps ("guild.donate"). A step is skipped when
    every item naming it is off (a whole-segment item names all of them); a segment is dropped when every
    item touching it is off. Steps no item names (open the page, go home) just follow their segment.
    """
    off = set(off)
    seg_on: dict[str, bool] = {}
    step_on: dict[tuple[str, str], bool] = {}
    whole_on: dict[str, bool] = {}
    for c in flow.get("categories") or []:
        for i in c.get("items") or []:
            key = f"{c['id']}/{i['id']}"
            for d in i.get("do") or []:
                seg, _, step = str(d).partition(".")
                on = key not in off and (not only or only.get(seg, key) == key)
                seg_on[seg] = seg_on.get(seg, False) or on
                if step:
                    step_on[(seg, step)] = step_on.get((seg, step), False) or on
                else:
                    whole_on[seg] = whole_on.get(seg, False) or on
    dropped = {s for s, on in seg_on.items() if not on}
    skip: dict[str, set[str]] = {}
    for (seg, step), on in step_on.items():
        if not on and not whole_on.get(seg) and seg not in dropped:
            skip.setdefault(seg, set()).add(step)
    return dropped, skip


def apply_items(schedule: list[dict], flow: dict, off: list[str]) -> list[dict]:
    """The schedule as it will actually run: each login without the segments whose items are all un-ticked."""
    dropped, _ = switches(flow, off)
    boot = "boot"
    return [{**s, "segments": [x for x in s["segments"] if x == boot or x not in dropped],
             "off": [x for x in s["segments"] if x != boot and x in dropped]} for s in schedule]


def planned(pack: str, root: Path, flow: dict, schedule: list[dict]) -> list[dict]:
    """This game's logins with the 配置 ticks applied (what the scheduled runs will do)."""
    return apply_items(schedule, flow, load_items_off(pack, root, flow))


def times_file(pack: str, root: Path) -> Path:
    return root / "config" / f"times_{pack}.json"


def norm_time(t: str) -> str | None:
    """"5:05" -> "05:05"; not a time of day -> None."""
    m = _HHMM.match(str(t).strip())
    return f"{int(m[1]):02d}:{m[2]}" if m else None


_flows: dict[str, tuple[tuple[int, int], dict]] = {}


def read_flow(flow_file: Path) -> dict:
    """A pack's flow.yaml, parsed once and again only when the file changes. Callers must not modify the result.
    Parsing takes ~0.1 s of pure Python on the phone; /api/state used to do it for every pack on every poll, and with
    a run going the requests piled up faster than they were answered until the panel stopped responding (2026-12-05)."""
    import yaml
    st = flow_file.stat()
    key = (st.st_mtime_ns, st.st_size)
    hit = _flows.get(str(flow_file))
    if not hit or hit[0] != key:
        hit = (key, yaml.safe_load(flow_file.read_text(encoding="utf-8")) or {})
        _flows[str(flow_file)] = hit
    return hit[1]


def load_times(pack: str, root: Path) -> dict[str, str]:
    """{slot id: "HH:MM"} the panel moved away from flow.yaml; missing or broken file = none."""
    try:
        data = json.loads(times_file(pack, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: t for k, v in data.items() if (t := norm_time(v))}


def apply_times(schedule: list[dict], times: dict[str, str]) -> list[dict]:
    """flow.yaml's logins with the panel's times; `default` keeps flow.yaml's time."""
    return [{**s, "time": times.get(s["id"], norm_time(s["time"]) or s["time"]),
             "default": norm_time(s["time"]) or s["time"]} for s in schedule]


def mode_file(pack: str, root: Path) -> Path:
    return root / "config" / f"mode_{pack}.json"


def load_mode(pack: str, root: Path) -> str:
    """"schedule"（每天按时自动登录，默认）或 "manual"（不定时，玩家点一次「一键做完今天」）。每个游戏各选各的。"""
    try:
        mode = json.loads(mode_file(pack, root).read_text(encoding="utf-8")).get("mode")
    except (OSError, ValueError, AttributeError):
        return "schedule"
    return "manual" if mode == "manual" else "schedule"


def save_mode(pack: str, root: Path, mode: str) -> str:
    if mode not in ("schedule", "manual"):
        raise ValueError("模式只能是 schedule 或 manual")
    f = mode_file(pack, root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"mode": mode}), encoding="utf-8", newline="\n")
    return mode


# ---- 暂停全部定时（用户 2026-12-11，学 MaaEnd 定时页的「⊘」）：所有游戏到点都不自动跑，重启后照旧暂停，再点一次恢复 ----
# 存 config/paused.json；各游戏的定时 / 手动、时间都不动。手机的定时器、电脑的计划任务（run_slot.py）、下一轮倒计时都认它。
def paused_file(root: Path) -> Path:
    return root / "config" / "paused.json"


def load_paused(root: Path) -> dict | None:
    """暂停着就返回 {"since": 时间戳}，没暂停返回 None。"""
    try:
        data = json.loads(paused_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("paused") else None


def save_paused(root: Path, paused: bool, now: float | None = None) -> dict | None:
    f = paused_file(root)
    if not paused:
        f.unlink(missing_ok=True)
        return None
    f.parent.mkdir(parents=True, exist_ok=True)
    data = {"paused": True, "since": now if now is not None else _time.time()}
    f.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    return data


def close_game_enabled(root: Path) -> bool:
    """手机两款游戏共用。定时运行没有打开面板时也读同一个开关。"""
    return (root / "config" / "close_game.flag").is_file()


def set_close_game(root: Path, enabled: bool) -> None:
    flag = root / "config" / "close_game.flag"
    if enabled:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
    else:
        flag.unlink(missing_ok=True)


# ---- 历史记录留多久（用户 2026-12-07：记录越积越多，要能选最多留几天，也能手动删）----
# 一轮的记录＝runs/<开跑时刻>/ 整个目录（run.log、每步首尾截图 frames/、故障包、前后对比 status/、result.json）。
# 两个游戏共用一个 runs/，所以天数是一个总的设置，存 config/keep.json；0＝一直留着。
# 没存过设置时默认留 14 天（2026-12-09 开源准备：一直留着两周约 700 MB，新装的手机会被塞满）；存过的（含 0）照存的来。
KEEP_CHOICES = (0, 3, 7, 14, 30, 60, 90)
DEFAULT_KEEP_DAYS = 14


def keep_file(root: Path) -> Path:
    return root / "config" / "keep.json"


def load_keep_days(root: Path) -> int:
    try:
        days = int(json.loads(keep_file(root).read_text(encoding="utf-8")).get("days"))
    except (OSError, ValueError, TypeError, AttributeError):
        return DEFAULT_KEEP_DAYS
    return days if days > 0 else 0


def save_keep_days(root: Path, days: int) -> int:
    if days not in KEEP_CHOICES:
        raise ValueError("保存天数只能是 " + " / ".join(str(d) for d in KEEP_CHOICES) + "（0＝一直保留）")
    f = keep_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"days": days}), encoding="utf-8", newline="\n")
    return days


def delete_runs(runs_dir: Path, names, skip=()) -> list[str]:
    """删掉这几轮的整个目录（只认 <年月日_时分秒> 这种名字，别的一概不碰）；skip＝正在跑的那轮。返回真删掉的。"""
    gone = []
    for name in names:
        if not _DIR.match(name) or name in skip:
            continue
        d = runs_dir / name
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
            if not d.exists():
                gone.append(name)
    return gone


def prune_runs(runs_dir: Path, days: int, now: datetime | None = None, skip=()) -> list[str]:
    """超过 days 天的运行目录删掉（按目录名里的开跑时刻算）；days <= 0 不删。"""
    if days <= 0:
        return []
    cutoff = ((now or datetime.now()) - timedelta(days=days)).strftime("%Y%m%d_%H%M%S")
    try:
        old = [e.name for e in os.scandir(runs_dir) if e.is_dir() and _DIR.match(e.name) and e.name < cutoff]
    except OSError:
        return []
    return delete_runs(runs_dir, old, skip)


def runs_usage(runs_dir: Path) -> dict:
    """现在留着多少轮、占多大、最早是哪天（面板「历史记录」卡上那行字；要数文件，别放进 /api/state）。"""
    names, size = [], 0
    try:
        dirs = [e for e in os.scandir(runs_dir) if e.is_dir() and _DIR.match(e.name)]
    except OSError:
        dirs = []
    for e in dirs:
        names.append(e.name)
        for base, _, files in os.walk(e.path):
            for f in files:
                try:
                    size += os.path.getsize(os.path.join(base, f))
                except OSError:
                    pass
    oldest = min(names, default="")
    return {"runs": len(names), "bytes": size, "oldest": f"{oldest[:4]}-{oldest[4:6]}-{oldest[6:8]}" if oldest else ""}


# ---- 玩家自己排的定时（用户 2026-12-12）：每天几次、各在几点、每次做哪几段，存 config/plan_<pack>.json；
#      没有这个文件＝用 flow.yaml 的 schedule（预设）。有了它，times_<pack>.json 就不再看（时间已经写在里面）。
MAX_SLOTS = 6
_SLOT_ID = re.compile(r"^[a-z][a-z0-9_]{0,15}$")


def plan_file(pack: str, root: Path) -> Path:
    return root / "config" / f"plan_{pack}.json"


def load_plan(pack: str, root: Path) -> list[dict] | None:
    try:
        slots = json.loads(plan_file(pack, root).read_text(encoding="utf-8")).get("slots")
    except (OSError, ValueError, AttributeError):
        return None
    out = []
    for s in slots if isinstance(slots, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get("segments"), list):
            continue
        t = norm_time(s.get("time", ""))
        if t and _SLOT_ID.match(str(s.get("id", ""))):
            out.append({"id": s["id"], "time": t, "default": t, "name": "",
                        "segments": [x for x in s["segments"] if isinstance(x, str)]})
    return out or None


def timed_schedule(pack: str, root: Path, flow_schedule: list[dict]) -> list[dict]:
    """The timed logins whatever the mode: the player's own plan, else flow.yaml's with the panel's times."""
    return load_plan(pack, root) or apply_times(list(flow_schedule or []), load_times(pack, root))


def seg_order(flow: dict) -> list[str]:
    """The order segments run in within one login (flow.yaml oneshot:, then anything it leaves out)."""
    one = list(flow.get("oneshot") or [])
    return one + [s["id"] for s in flow.get("segments") or [] if s["id"] not in one]


def _log_moves(pack: str, root: Path, old: list[dict], new: list[dict], now: float | None) -> None:
    was = {s["id"]: s["time"] for s in old}
    moves = [{"slot": s["id"], "from": was[s["id"]], "to": s["time"], "at": _time.time() if now is None else now}
             for s in new if s["id"] in was and was[s["id"]] != s["time"]]
    if moves:
        f = times_log_file(pack, root)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(load_times_log(pack, root) + moves, ensure_ascii=False, indent=2),
                     encoding="utf-8", newline="\n")


def save_plan(pack: str, root: Path, flow: dict, slots: list, now: float | None = None) -> list[dict]:
    """Store the player's plan: [{id?, time, segments}] -> validated, in the order of the game day."""
    if not isinstance(slots, list) or not 1 <= len(slots) <= MAX_SLOTS:
        raise ValueError(f"每天可以跑 1 到 {MAX_SLOTS} 次")
    flow_sched = list(flow.get("schedule") or [])
    order, reset = seg_order(flow), int(flow.get("day_reset_hour", 0))
    asked = {str(s.get("id")) for s in slots if isinstance(s, dict)}
    used: set[str] = set()
    times: set[str] = set()
    out = []
    for s in slots:
        t = norm_time(s.get("time", "")) if isinstance(s, dict) else None
        if t is None:
            raise ValueError("时间要写成 时:分，比如 05:05")
        if t in times:
            raise ValueError(f"{t} 已经有一次了，两次不能排在同一个时间")
        times.add(t)
        want = set(x for x in s.get("segments") or [] if isinstance(x, str))
        sid = str(s.get("id") or "")
        if not _SLOT_ID.match(sid) or sid in used:
            same = next((f["id"] for f in flow_sched if norm_time(f["time"]) == t and f["id"] not in used | asked), None)
            taken = used | asked | {f["id"] for f in flow_sched}
            sid = same or next(f"s{n}" for n in range(1, 99) if f"s{n}" not in taken)
        used.add(sid)
        out.append({"id": sid, "time": t,
                    "segments": [x for x in order if x == "boot" or (x in want and x != "boot")]})
    out.sort(key=lambda s: slot_pos(s["time"], reset))
    _log_moves(pack, root, timed_schedule(pack, root, flow_sched), out, now)
    f = plan_file(pack, root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"slots": out}, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    times_file(pack, root).unlink(missing_ok=True)
    return timed_schedule(pack, root, flow_sched)


def presets(flow: dict) -> dict[int, list[dict]]:
    """{次数: 预设安排}：flow.yaml 的 presets:，加上 schedule: 本身（它那个次数的预设）。"""
    out = {int(n): [{"time": s["time"], "segments": list(s["segments"])} for s in v]
           for n, v in (flow.get("presets") or {}).items()}
    sched = flow.get("schedule") or []
    if sched:
        out[len(sched)] = [{"id": s["id"], "time": s["time"], "segments": list(s["segments"])} for s in sched]
    return out


def use_preset(pack: str, root: Path, flow: dict, count: int, now: float | None = None) -> list[dict]:
    """Replace the plan with the preset for `count` logins a day."""
    preset = presets(flow).get(count)
    if not preset:
        raise ValueError(f"没有每天 {count} 次的预设")
    flow_sched = list(flow.get("schedule") or [])
    if count == len(flow_sched):            # flow.yaml 自己那一套：不存文件
        old = timed_schedule(pack, root, flow_sched)
        plan_file(pack, root).unlink(missing_ok=True)
        times_file(pack, root).unlink(missing_ok=True)
        _log_moves(pack, root, old, timed_schedule(pack, root, flow_sched), now)
        return timed_schedule(pack, root, flow_sched)
    return save_plan(pack, root, flow, preset, now)


# ---- 配置码（用户 2026-12-12）：把一个游戏的定时安排 + 勾选 + 选项压成一串字，别的玩家粘进来就一模一样 ----
SHARE_PREFIX = "AL1-"


def share_pack(data: dict) -> str:
    import base64
    import zlib
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return SHARE_PREFIX + base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode("ascii").rstrip("=")


def share_unpack(code: str) -> dict:
    import base64
    import zlib
    code = "".join(str(code).split())
    if not code.startswith(SHARE_PREFIX):
        raise ValueError("这不是配置码（应以 AL1- 开头）")
    try:
        body = code[len(SHARE_PREFIX):]
        data = json.loads(zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).decode("utf-8"))
    except Exception:
        raise ValueError("配置码不完整或被改过，重新复制一次") from None
    if not isinstance(data, dict) or not isinstance(data.get("pack"), str):
        raise ValueError("配置码里没有内容")
    return data


def share_game(data: dict, games: list[dict]) -> dict | None:
    """配置码是这台设备上的哪个游戏：目录名对得上就是它；对不上再按游戏的安装包名认
    （同一个游戏包在别的设备上目录可以叫别的名字，用户 2026-12-14）。旧码没有安装包名，只按目录名。"""
    package = data.get("package")
    return (next((g for g in games if g["id"] == data["pack"]), None)
            or next((g for g in games if package and g.get("package") == package), None))


# ---- 更新公告（用户 2026-12-14：学 MaaEnd，更新后第一次打开弹出，写这次更新做了什么）----
# 应用和每个游戏包各带一份 changelog.yaml（最新的一版写在最上面：version、date、added / improved / fixed 三栏），
# 各记各的「看到哪一版」（config/notes_seen.json）。只是面板上的一个窗口，不拦定时运行。
NOTE_KINDS = ("added", "improved", "fixed")
NOTES_MAX = 5


def read_changelog(path: Path) -> list[dict]:
    import yaml
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    out = []
    for e in data if isinstance(data, list) else []:
        version = str(e.get("version") or "").strip() if isinstance(e, dict) else ""
        notes = {k: [str(x) for x in (e.get(k) if version and isinstance(e.get(k), list) else []) if str(x).strip()] for k in NOTE_KINDS}
        if version and any(notes.values()):
            out.append({"version": version, "date": str(e.get("date") or ""), **notes})
    return out


def notes_since(log: list[dict], seen: str | None) -> list[dict]:
    """上次看到 seen 那一版之后的几版；没记过、或记的那一版已经不在清单里：只说最新这一版。"""
    if not log or log[0]["version"] == seen:
        return []
    versions = [e["version"] for e in log]
    return log[:min(versions.index(seen), NOTES_MAX)] if seen in versions else log[:1]


def notes_file(root: Path) -> Path:
    return root / "config" / "notes_seen.json"


def load_notes_seen(root: Path) -> dict[str, str]:
    try:
        data = json.loads(notes_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}


def save_notes_seen(root: Path, sources: list[dict]) -> dict[str, str]:
    seen = {**load_notes_seen(root), **{s["key"]: s["log"][0]["version"] for s in sources if s["log"]}}
    f = notes_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    return seen


def update_notes(sources: list[dict], seen: dict[str, str], everything: bool = False) -> list[dict]:
    """sources：[{key, kind: app / pack, name, log, …}]。返回有新内容的那几份（everything＝设置里重看：各自最新一版）。"""
    out = []
    for s in sources:
        entries = s["log"][:1] if everything else notes_since(s["log"], seen.get(s["key"]))
        if entries:
            out.append({**{k: v for k, v in s.items() if k not in ("key", "log")}, "version": s["log"][0]["version"], "entries": entries})
    return out


def load_schedule(pack: str, root: Path, flow_schedule: list[dict]) -> list[dict]:
    """到点自动登录的那几次（定时器、计划任务、静音值守都读这个）；手动模式下没有。"""
    if load_mode(pack, root) == "manual":
        return []
    return timed_schedule(pack, root, flow_schedule)


def manual_slot(flow: dict) -> dict:
    """手动模式下的「一次登录」：flow.yaml 的 oneshot（没写就把各次登录的段按先后合起来），时刻记成换日那一刻。"""
    segs = list(flow.get("oneshot") or [])
    if not segs:
        for s in flow.get("schedule") or []:
            segs += [x for x in s.get("segments", []) if x not in segs]
    t = f"{int(flow.get('day_reset_hour', 0)) % 24:02d}:00"
    return {"id": "oneshot", "time": t, "default": t, "name": "一键做完今天", "segments": segs, "manual": True}


def effective_schedule(pack: str, root: Path, flow: dict) -> list[dict]:
    """面板和历史用的「每天几次登录」：定时模式＝各次定时；手动模式＝只有一次「一键做完今天」。"""
    if load_mode(pack, root) == "manual":
        return [manual_slot(flow)]
    return load_schedule(pack, root, flow.get("schedule") or [])


def times_log_file(pack: str, root: Path) -> Path:
    return root / "config" / f"times_log_{pack}.json"


def load_times_log(pack: str, root: Path) -> list[dict]:
    """[{slot, from, to, at}] every time change, oldest first; missing or broken file = none."""
    try:
        data = json.loads(times_log_file(pack, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = [c for c in data if isinstance(c, dict) and isinstance(c.get("at"), (int, float))
           and norm_time(c.get("from", "")) and norm_time(c.get("to", ""))]
    return sorted(out, key=lambda c: c["at"])


def _time_at(slot: dict, changes: list[dict], ts: float) -> str:
    nxt = next((c for c in changes if c["at"] > ts), None)
    return norm_time(nxt["from"]) if nxt else slot["time"]


def time_on_day(slot: dict, log: list[dict], day: str, reset_hour: int) -> str:
    """The time login `slot` had on game day `day` (its current time unless the log says it was moved since)."""
    changes = [c for c in log if c.get("slot") == slot["id"]]
    if not changes:
        return slot["time"]
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=BJ).timestamp() + reset_hour * 3600
    t = _time_at(slot, changes, start)
    return _time_at(slot, changes, start + slot_pos(t, reset_hour) * 60)   # moved during the day, before it came up


def save_time(pack: str, root: Path, flow_schedule: list[dict], slot_id: str, time: str,
              now: float | None = None) -> dict[str, str]:
    """Move one login to `time` (Beijing). Back to flow.yaml's time = the override is dropped."""
    slot = next((s for s in flow_schedule if s["id"] == slot_id), None)
    if slot is None:
        raise ValueError("没有这次定时登录")
    t = norm_time(time)
    if t is None:
        raise ValueError("时间要写成 时:分，比如 05:05")
    times = load_times(pack, root)
    clash = next((s for s in apply_times(flow_schedule, times) if s["id"] != slot_id and s["time"] == t), None)
    if clash:
        raise ValueError(f"{t} 已经有一次定时登录了（{clash.get('name') or clash['id']}）")
    old = times.get(slot_id, norm_time(slot["time"]))
    if t == norm_time(slot["time"]):
        times.pop(slot_id, None)
    else:
        times[slot_id] = t
    f = times_file(pack, root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(times, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    if old != t:
        log = load_times_log(pack, root) + [{"slot": slot_id, "from": old, "to": t,
                                             "at": _time.time() if now is None else now}]
        times_log_file(pack, root).write_text(json.dumps(log, ensure_ascii=False, indent=2),
                                              encoding="utf-8", newline="\n")
    return times


def game_day(ts: float, reset_hour: int) -> str:
    return (datetime.fromtimestamp(ts, BJ) - timedelta(hours=reset_hour)).strftime("%Y-%m-%d")


def day_pos(ts: float, reset_hour: int) -> int:
    """Minutes since the game day began."""
    t = datetime.fromtimestamp(ts, BJ)
    return (t.hour * 60 + t.minute - reset_hour * 60) % 1440


def slot_pos(hhmm: str, reset_hour: int) -> int:
    h, m = map(int, hhmm.split(":"))
    return (h * 60 + m - reset_hour * 60) % 1440


def _bj_hm(ts: float) -> str:
    return datetime.fromtimestamp(ts, BJ).strftime("%H:%M")


# The public export rewrites private pack IDs. Match their original fingerprints
# without shipping private names or changing any archived result.json.
_OLD_PACKS = {
    "9d8a0c8bd85a5d4654bf57dc43f74265a57dd93217814e57cf0db1953ebe45ec": "rise_of_eros",
    "57370c761c9d58690e7bc47081b9646f876ec82e39bd00cb88ac1636825aec28": "cherry_tale",
}


def _matches_pack(saved: str, pack: str) -> bool:
    return saved == pack or (isinstance(saved, str) and _OLD_PACKS.get(hashlib.sha256(saved.encode()).hexdigest()) == pack)


def previous_options(pack: str, config: Path) -> Path | None:
    """Only a known rename qualifies. Never guess from matching option names."""
    if pack in _OLD_PACKS.values():
        for path in config.glob("options_*.json"):
            saved = path.stem.removeprefix("options_")
            if saved != pack and _matches_pack(saved, pack):
                return path
    return None


class RunStore:
    """Parsed result.json files, read once and kept (a run folder never changes after it finishes)."""

    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir
        self._cache: dict[str, tuple[float, dict | None]] = {}
        self._log_cache: tuple[float, list[tuple[float, str, str]]] = (0.0, [])
        self._shot_cache: dict[str, tuple[float, dict | None]] = {}

    def _slot_log(self) -> list[tuple[float, str, str]]:
        """(start time, pack, slot id) of every scheduled run in schedule.log (local-time lines)."""
        f = self.runs_dir / "schedule.log"
        try:
            mtime = f.stat().st_mtime
        except OSError:
            return []
        if mtime != self._log_cache[0]:
            out = []
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                m = _LOG_START.match(line)
                if m:
                    out.append((datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S").timestamp(), m[2], m[3]))
            self._log_cache = (mtime, out)
        return self._log_cache[1]

    def runs(self, pack: str, game_name: str, since_days: int = 9) -> list[dict]:
        """This game's runs from the last `since_days` days, oldest first."""
        cutoff = (datetime.now() - timedelta(days=since_days)).strftime("%Y%m%d_%H%M%S")
        out = []
        try:
            entries = [e for e in os.scandir(self.runs_dir) if e.is_dir() and _DIR.match(e.name) and e.name >= cutoff]
        except OSError:
            return []
        slot_log = None
        for e in sorted(entries, key=lambda e: e.name):
            f = Path(e.path) / "result.json"
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            hit = self._cache.get(e.name)
            if not hit or hit[0] != mtime:
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = None
                hit = (mtime, data)
                self._cache[e.name] = hit
            d = hit[1]
            if not d or not d.get("started_at") or d.get("game") != game_name or not _matches_pack(d.get("pack", pack), pack):
                continue
            label = d.get("label")
            if label is None:                      # runs before 11-30 did not store it: look it up in schedule.log
                slot_log = slot_log if slot_log is not None else self._slot_log()
                near = [s for t, p, s in slot_log if abs(t - d["started_at"]) < 120 and _matches_pack(p, pack)]
                label = f"slot:{near[0]}" if near else ""
            out.append({"dir": e.name, "label": label, "slot": d.get("slot") or "",
                        "legacy_pack": d.get("pack", pack) != pack, **{k: d.get(k) for k in
                        ("status", "message", "started_at", "finished_at", "segments", "shots")}})
        return out


    def shot_runs(self, pack: str, game_name: str, limit: int = 200) -> list[dict]:
        """Every kept run of this game that took 完成前 / 完成后 pictures, newest first (用户 2026-12-06：每场都能溯源).
        Run folders are never deleted, so this goes back as far as the pictures do. Only the few fields the panel
        lists are kept in memory (a result.json also carries the whole log)."""
        try:
            names = sorted((e.name for e in os.scandir(self.runs_dir) if e.is_dir() and _DIR.match(e.name)), reverse=True)
        except OSError:
            return []
        out = []
        for name in names:
            f = self.runs_dir / name / "result.json"
            if name not in self._shot_cache and not (self.runs_dir / name / "status").is_dir():
                continue                               # 没截过图的那些轮不用打开
            try:
                mtime = f.stat().st_mtime
            except OSError:
                continue
            hit = self._shot_cache.get(name)
            if not hit or hit[0] != mtime:
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                    keep = {k: d.get(k) for k in ("pack", "game", "label", "slot", "status", "started_at", "shots")} if d.get("shots") and d.get("started_at") else None
                except (OSError, ValueError):
                    keep = None
                hit = (mtime, keep)
                self._shot_cache[name] = hit
            d = hit[1]
            if d and d.get("game") == game_name and _matches_pack(d.get("pack") or pack, pack):
                out.append({"dir": name, **d})
                if len(out) >= limit:
                    break
        return out


SHOT_PICS = ("before", "after", "before_full", "after_full")


def public_shots(shots: list[dict] | None) -> list[dict]:
    """给面板的前后对比只留读出来的数字，不带截图地址（用户 2026-12-10：游戏截图只给程序看，用户看不到，降低版权问题）。
    截图照旧存在 runs/<时间>/status/，读数字、补读（backfill_counts）、agent 修故障时直接读文件。
    12-07 以前的旧轮里有的道具图标是从截图剪的（runs/<轮>/status/icon_*.png），也不给；现在的图标是游戏包里自己画的。"""
    out = []
    for s in shots or []:
        s = {k: v for k, v in s.items() if k not in SHOT_PICS}
        if s.get("id") == "arena" and s.get("name"):
            s["name"] = s["name"].replace(" + 剩余次数", "")
        if s.get("items"):
            s["items"] = [{**it, "name": ""} if it.get("name") == "我的排名" else it for it in s["items"]]
        if s.get("items"):
            s["items"] = [{k: v for k, v in it.items() if not (k == "icon" and str(v).startswith("/runs/"))} for it in s["items"]
                          if not (s.get("id") in ("arena", "glory") and str(it.get("id", "")).startswith("left"))]   # 竞技场每日挑战次数不再统计（用户 2026-12-12），旧轮里记过的也不给
        out.append(s)
    return out


def public_fault(fault: dict | None) -> dict | None:
    """给面板的故障只留文字（哪一段、哪一步、原因、时刻）和是哪一轮（导出故障包用）；截图地址、本机路径都不给（用户 2026-12-10：
    用户全程不看截图，出错了直接导出故障包）。runs/<轮>/fault_*.json 里照旧全都有。"""
    if not fault:
        return None
    out = {k: v for k, v in fault.items() if k not in ("image", "folder", "recent_log")}
    out["run"] = Path(fault.get("folder") or "").name
    return out


def build_shots(runs: list[dict], schedule: list[dict], reset_hour: int, now: float) -> list[dict]:
    """The list the panel's 前后对比 card picks from: when each run was (Beijing time), which login, its pictures."""
    today = game_day(now, reset_hour)
    out = []
    for r in runs:
        t = datetime.fromtimestamp(r["started_at"], BJ)
        day = game_day(r["started_at"], reset_hour)
        out.append({"dir": r["dir"], "day": day, "is_today": day == today, "date": t.strftime("%m-%d"), "at": t.strftime("%H:%M"),
                    "label": re.sub(r"^\d{1,2}:\d{2} ", "", _label_text(r, schedule)), "status": r.get("status"),
                    "shots": public_shots(r.get("shots"))})
    return out


def _segs_of(run: dict) -> dict[str, dict]:
    return {s["id"]: s for s in run.get("segments") or [] if s.get("status") not in (None, "off")}


def _run_slot(run: dict, schedule: list[dict]) -> str | None:
    """The scheduled login a run was started for (its `slot`, else its label); None for 手动 / 续接.

    Runs from before a login's time was changed carry the old time in their label ("05:01 定时" when the
    login is now 05:05): the login nearest to that time, if within an hour, is taken.
    """
    ids = {s["id"] for s in schedule}
    if run.get("slot") in ids:
        return run["slot"]
    label = run.get("label") or ""
    if label.startswith("slot:"):
        return label[5:] if label[5:] in ids else None
    m = _SLOT_LABEL.match(label)
    if m and ("定时" in label or "补跑" in label or "手动" in label) and schedule:
        h, mm = map(int, m[1].split(":"))
        def gap(s):
            sh, sm = map(int, s["time"].split(":"))
            d = abs(sh * 60 + sm - h * 60 - mm) % 1440
            return min(d, 1440 - d)
        best = min(schedule, key=gap)
        return best["id"] if gap(best) <= 60 else None
    return None


def _label_text(run: dict, schedule: list[dict]) -> str:
    label = run.get("label") or ""
    if label.startswith("slot:"):
        slot = next((s for s in schedule if s["id"] == label[5:]), None)
        return f"{slot['time']} 定时" if slot else "定时"
    return label or "手动"


def build_day(runs: list[dict], schedule: list[dict], segments: list[dict], reset_hour: int,
              day: str, now: float, time_log: list[dict] | None = None, since: float | None = None) -> dict:
    """Everything the overview shows for one game day, each login at the time it had that day."""
    day_runs = [r for r in runs if game_day(r["started_at"], reset_hour) == day]
    schedule = [{**s, "time": time_on_day(s, time_log or [], day, reset_hour)} for s in schedule]
    fired: dict[str, str] = {}                     # a scheduled run's own time beats the log
    old_segments = {}
    unfinished = set()
    for r in sorted(day_runs, key=lambda r: r["started_at"]):
        own = _run_slot(r, schedule)
        m = _SLOT_LABEL.match(r.get("label") or "")
        if own and m and "定时" in r["label"]:
            fired.setdefault(own, norm_time(m[1]))
            # Recover the old slot from the original attempt, not a retry.
            # Leave carried-over work for the make-up logic below.
            if r.get("legacy_pack") and day < game_day(now, reset_hour):
                current = next(s["segments"] for s in schedule if s["id"] == own)
                expected = [sid for sid in _segs_of(r) if sid in current or sid not in unfinished]
                if expected:
                    old_segments.setdefault(own, expected)
        for sid, seg in _segs_of(r).items():
            if seg["status"] == "done":
                unfinished.discard(sid)
            elif own:
                unfinished.add(sid)
    schedule = [{**s, "time": fired.get(s["id"], s["time"]),
                 "segments": old_segments.get(s["id"], s["segments"])} for s in schedule]
    names = {s["id"]: s["name"] for s in segments}
    impl = {s["id"]: s.get("implemented", True) for s in segments}
    slots = sorted(schedule, key=lambda s: slot_pos(s["time"], reset_hour))
    today = game_day(now, reset_hour)
    now_pos = day_pos(now, reset_hour)

    cells: dict[tuple[str, str], list[tuple[dict, dict]]] = {}   # (slot id, segment id) -> [(run, segment result)]
    slot_runs: dict[str, list[dict]] = {s["id"]: [] for s in slots}
    extra: dict[str, list[tuple[dict, dict]]] = {}
    def undone(slot_id: str, sid: str) -> bool:
        return all(x["status"] != "done" for _, x in cells.get((slot_id, sid), []))

    for r in sorted(day_runs, key=lambda r: r["started_at"]):
        own = _run_slot(r, slots)
        pos = day_pos(r["started_at"], reset_hour)
        touched = set()
        for sid, seg in _segs_of(r).items():
            if own and sid in next(s for s in slots if s["id"] == own)["segments"]:
                targets = [own]
            else:
                # 续接 / 手动 / leftovers: one run makes up the segment for every earlier login still missing it
                having = [s for s in slots if sid in s["segments"]]
                before = [s for s in having if slot_pos(s["time"], reset_hour) <= pos]
                targets = [s["id"] for s in before if undone(s["id"], sid)] or (
                    [(before[-1] if before else having[0])["id"]] if having else [])
            if not targets:
                extra.setdefault(sid, []).append((r, seg))
                continue
            for t in targets:
                cells.setdefault((t, sid), []).append((r, seg))
            touched.update(targets)
        if own:
            touched.add(own)
        for t in touched:
            slot_runs[t].append(r)

    def best(hits: list[tuple[dict, dict]], sid: str) -> dict:
        if not hits:
            return {"id": sid, "name": names.get(sid, sid), "status": "none" if impl.get(sid, True) else "unimpl",
                    "detail": "", "steps": [], "at": "", "via": "", "tries": 0, "fixed": False, "fails": 0}
        top = max(RANK.get(seg["status"], 0) for _, seg in hits)
        same = [(r, seg) for r, seg in hits if RANK.get(seg["status"], 0) == top]
        r, seg = same[0] if top == RANK["done"] else same[-1]   # done: the run that did it; else the latest try
        fails = sum(x["status"] == "failed" for _, x in hits)
        return {"id": sid, "name": names.get(sid, seg.get("name", sid)), "status": seg["status"],
                "fixed": top == RANK["done"] and fails > 0, "fails": fails, "run": r["dir"],
                "detail": seg.get("detail", ""), "at": _bj_hm(r["started_at"]),
                "via": _label_text(r, slots), "tries": len(hits),
                "steps": [{k: t.get(k, "") for k in ("name", "status", "detail")} for t in seg.get("steps", [])]}

    def home(r: dict) -> str:
        """Which login card a run's 道具前后对比 is listed under: its own; 续接 / 手动 go to the latest login already due."""
        if not slots:
            return ""
        due = [s for s in slots if slot_pos(s["time"], reset_hour) <= day_pos(r["started_at"], reset_hour)]
        return _run_slot(r, slots) or (due[-1] if due else slots[0])["id"]

    out_slots, done_all, total_all = [], 0, 0
    for s in slots:
        segs = [best(cells.get((s["id"], sid), []), sid) for sid in s["segments"]]
        done = sum(x["status"] == "done" for x in segs)
        runs_here = slot_runs[s["id"]]
        if any(r.get("status") == "running" for r in runs_here):
            state = "running"
        elif runs_here:
            state = "partial" if done < len(segs) else "fixed" if any(x["fixed"] for x in segs) else "done"
        elif not [x for x in s["segments"] if x != "boot"]:
            state = "off"                          # 配置里这次的项全关了: no login
        elif s.get("manual"):
            state = "idle"                         # 手动模式：今天还没点「一键做完」，不算漏跑
        elif day == today and slot_pos(s["time"], reset_hour) > now_pos:
            state = "upcoming"
        elif since is not None and (day, slot_pos(s["time"], reset_hour)) < (game_day(since, reset_hour),
                                                                           day_pos(since, reset_hour)):
            state = "before"                       # 那时还没装（用户 2026-12-13：新装首页 7 天全红，像失败）
        else:
            state = "missed"
        out_slots.append({
            "id": s["id"], "time": s["time"], "name": s.get("name", ""), "state": state, "manual": bool(s.get("manual")),
            "done": done, "total": len(segs), "segments": segs, "fixed": sum(x["fixed"] for x in segs),
            "off": [names.get(x, x) for x in s.get("off", [])],
            "runs": [{"dir": r["dir"], "at": _bj_hm(r["started_at"]), "label": _label_text(r, slots), "status": r.get("status"),
                      "message": r.get("message", "")} for r in runs_here],
        })
        done_all += done
        total_all += len(segs)
    return {
        "day": day, "is_today": day == today, "slots": out_slots, "done": done_all, "total": total_all,
        "extra": [best(h, sid) for sid, h in extra.items()],
        "runs": [{"at": _bj_hm(r["started_at"]), "label": _label_text(r, slots), "status": r.get("status"),
                  "message": r.get("message", ""), "dir": r["dir"], "slot": home(r),
                  "minutes": round(((r.get("finished_at") or now) - r["started_at"]) / 60, 1),
                  "shots": public_shots(r.get("shots")),
                  "segments": [{"name": x.get("name", ""), "status": x["status"]} for x in _segs_of(r).values()]}
                 for r in day_runs],
    }


def build_history(runs: list[dict], schedule: list[dict], segments: list[dict], reset_hour: int,
                  now: float, days: int = 7, time_log: list[dict] | None = None,
                  since: float | None = None) -> list[dict]:
    """The last `days` game days, newest first, each login reduced to done/total."""
    today = datetime.strptime(game_day(now, reset_hour), "%Y-%m-%d")
    out = []
    for i in range(days):
        d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        v = build_day(runs, schedule, segments, reset_hour, d, now, time_log, since)
        out.append({"day": d, "done": v["done"], "total": v["total"], "runs": len(v["runs"]),
                    "slots": [{k: s[k] for k in ("id", "time", "state", "done", "total")} for s in v["slots"]]})
    return out


def first_seen(root: Path, runs: list[dict], now: float) -> float:
    """头一回装上的时刻（存 runs/first_seen.json）。没存过：有运行记录就取最早那一轮（老用户以前的漏跑照样算红），否则就是现在。"""
    f = root / "runs" / "first_seen.json"
    try:
        return float(json.loads(f.read_text(encoding="utf-8"))["at"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    at = min([r["started_at"] for r in runs if r.get("started_at")] + [now])
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"at": at}), encoding="utf-8")
    except OSError:
        pass
    return at
