"""活动结束倒计时（用户 2026-12-06）：以游戏里官方显示的为准。

每个游戏的 tasks.py 路过活动页时把官方的时间读出来交给 Engine.note_deadline：
  樱境：降临活动页中间的绿色倒计时「13d 03:21:25」→ 结束时刻 = 读到的那一刻 + 剩余；
  欲神：活动主页底部的活动期间「2026/11/10 11:00～2026/12/08 10:59」→ 取后面那个时刻（GMT+8）。
存在 runs/deadlines_<pack>.json：{id: {name, end, raw, read_at, kind}}，面板每秒按 end 自己倒数。
游戏里还没读到的活动，先按 flow.yaml 目录里写的 until（普查 / 公告时记的）显示，并标明不是游戏里读的。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

GAME_TZ = timezone(timedelta(hours=8))
SAME_S = 600               # 两次读数算出的结束时刻差在这以内＝同一个（倒计时读数本身差几秒）
KEEP_ENDED_S = 2 * 86400   # 目录里已经没有的活动，结束后再留两天

_LEFT = re.compile(r"(?:(\d{1,3})\s*[dD天][\s.,·。、]*)?(\d{1,2})\s*[:：]\s*(\d{2})(?:\s*[:：]\s*(\d{2}))?")
_STAMP = re.compile(r"(20\d{2})\s*[/.-]\s*(\d{2})\s*[/.-]\s*(\d{2})\s*(\d{1,2})\s*[:：]\s*(\d{2})")
_UNTIL = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?")


def parse_left(text: str) -> int | None:
    """「13d 03:21:25」/「12d16:58:04」/「03:21:25」→ 剩余秒数；读不成这个样子返回 None。
    OCR 有时在 d 后面多读出一个点「19d.00:40:54」（樱境 2026-12-11），也算。
    OCR 有时把天数排到后面「09:24:42 18d」（樱境 2026-12-11 23:35，旧代码丢了 18 天，记成 12-12 结束），也算。"""
    m = _LEFT.search(text or "")
    if not m:
        return None
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    if not m.group(1):
        tail = re.search(r"(?<![\d:：])(\d{1,3})\s*[dD天]", text[m.end():])
        d = int(tail.group(1)) if tail else 0
    if h > 23 or mi > 59 or s > 59:
        return None
    return d * 86400 + h * 3600 + mi * 60 + s


def parse_period(text: str) -> float | None:
    """「2026/11/10 11:00～2026/12/08 10:59」→ 结束时刻（GMT+8 的时间戳）。要两个时刻都读出来、后一个更晚才算。"""
    stamps = []
    for y, mo, d, h, mi in _STAMP.findall(text or ""):
        try:
            stamps.append(datetime(int(y), int(mo), int(d), int(h), int(mi), tzinfo=GAME_TZ).timestamp())
        except ValueError:
            return None
    if len(stamps) != 2 or stamps[1] <= stamps[0]:
        return None
    return stamps[1] + 59          # 「10:59」＝到 10:59:59


def parse_until(text: str) -> tuple[float, bool] | None:
    """flow.yaml 里的 until：「2026-12-08 10:59」或只有日期「2026-12-16」→（时间戳, 有没有写到几点）。"""
    m = _UNTIL.fullmatch(str(text or "").strip())
    if not m:
        return None
    y, mo, d, h, mi = (int(x) if x else 0 for x in m.groups())
    try:
        return datetime(y, mo, d, h, mi, tzinfo=GAME_TZ).timestamp(), m[4] is not None
    except ValueError:
        return None


def file_of(pack: str, root: Path) -> Path:
    return root / "runs" / f"deadlines_{pack}.json"


_cache: dict[str, tuple[tuple[int, int], dict]] = {}


def load(pack: str, root: Path) -> dict:
    """What the game showed, per activity id. Read again only when the file changes (the panel asks every 0.7 s)."""
    return read_cached(file_of(pack, root))


def read_cached(f: Path) -> dict:
    try:
        st = f.stat()
    except OSError:
        return {}
    key = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(str(f))
    if not hit or hit[0] != key:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        hit = (key, data if isinstance(data, dict) else {})
        _cache[str(f)] = hit
    return hit[1]


def record(pack: str, root: Path, key: str, name: str, end: float, raw: str, kind: str, now: float | None = None,
           label: str = "", expect: float | None = None) -> str:
    """Remember one official reading. Returns "new" / "same" / "changed" / "doubt".

    A reading that moves an already known end by more than SAME_S is only believed the second time in a row
    ("doubt" first): one misread digit must not move the countdown by days. Unless it agrees with `expect`
    (the end flow.yaml's catalog says, from the announcement / survey): then it is believed at once
    (樱境 2026-12-11: the anniversary moved the ruins from 12-16 to 12-30 and the old end stayed up for days).
    """
    now = time.time() if now is None else now
    data = {k: dict(v) for k, v in load(pack, root).items()}
    old = data.get(key)
    rec = {"name": name, "end": round(end), "raw": raw, "read_at": round(now), "kind": kind}
    if label:                                          # 倒数的是什么（樱境荣耀之巅：「距开始」/「距结束」）；不写＝活动结束
        rec["label"] = label
    if not old or old["end"] < now:                    # 没读到过，或者上一期已经结束（换期了）
        data[key], out = rec, "new"
    elif abs(old["end"] - end) <= SAME_S:
        # 倒计时每次读都差几秒：结束时刻不动，只记下「刚又核对过」
        data[key], out = {**old, "name": name, "raw": raw, "read_at": round(now), "kind": kind, **({"label": label} if label else {})}, "same"
        data[key].pop("cand", None)
    elif (old.get("cand") and abs(old["cand"]["end"] - end) <= SAME_S) or (expect and abs(expect - end) <= SAME_S):
        data[key], out = rec, "changed"
    else:
        data[key], out = {**old, "cand": {"end": round(end), "raw": raw, "read_at": round(now)}}, "doubt"
    f = file_of(pack, root)
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    _cache.pop(str(f), None)  # 快速连续写入时，文件时间戳和长度可能都没变。
    return out


def forget(pack: str, root: Path, key: str) -> bool:
    """Drop one reading (樱境荣耀之巅：读到「赛季倒数」就把「开赛倒数」那条拿掉，反过来也是). True if there was one."""
    data = {k: dict(v) for k, v in load(pack, root).items()}
    if key not in data:
        return False
    del data[key]
    file_of(pack, root).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return True


def catalog(flow: dict) -> list[dict]:
    """The time-limited activities a pack's flow.yaml lists (options with a `catalog:`), with the end written there."""
    out = []
    for o in flow.get("options") or []:
        cat = o.get("catalog") or {}
        areas = {a["id"]: a for a in cat.get("areas") or []}
        main = cat.get("event") or {}
        if main.get("until"):
            out.append({"id": main.get("id", "event"), "name": main.get("name", ""), "art": cat.get("art", ""), "until": main["until"]})
        for i in cat.get("info") or []:
            if i.get("until"):
                out.append({"id": i.get("id") or i.get("name", ""), "name": i.get("name", ""), "art": i.get("art", ""), "until": i["until"]})
        for ev in cat.get("events") or []:
            if ev.get("until") and areas.get(ev.get("area"), {}).get("pick", True):
                out.append({"id": ev["id"], "name": ev.get("name", ""), "art": ev.get("art", ""), "until": ev["until"],
                            **({"group": ev["group"]} if ev.get("group") else {})})
    return out


def current_plan(spec: dict, plan):
    """Keep remaining player selections in order. Only reset a fully retired plan."""
    retired = (spec.get("catalog") or {}).get("retired")
    if not retired or not isinstance(plan, list) or not plan:
        return plan
    kept = [item for item in plan if not isinstance(item, dict) or item.get("ev") not in retired]
    return kept or [dict(item) for item in spec.get("default") or []]


def groups(flow: dict) -> dict[str, dict]:
    """Catalog `groups:` — activities shown as one countdown on the panel (樱境 2026-12-11: the 12 anniversary ruins
    all end together, one row 「周年遗迹全家桶」 instead of twelve)."""
    return {g["id"]: g for o in flow.get("options") or [] for g in (o.get("catalog") or {}).get("groups") or [] if g.get("id")}


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, GAME_TZ).strftime("%m-%d %H:%M")


def listing(flow: dict, pack: str, root: Path, now: float | None = None) -> list[dict]:
    """What the panel shows, soonest first: each activity's end, and where that end comes from.

    src "game" = read off the game's own countdown / period (exact); "plan" = only what flow.yaml says so far.
    """
    now = time.time() if now is None else now
    seen = load(pack, root)
    # Explicitly retired events must not reappear through the two-day history.
    known = {key for opt in flow.get("options", []) for key in (opt.get("catalog") or {}).get("retired", [])}
    out = []
    for c in catalog(flow):
        known.add(c["id"])
        got, plan = seen.get(c["id"]), parse_until(c["until"])
        item = {"id": c["id"], "name": c["name"], "art": c["art"]}
        if got and got["end"] < now and plan and plan[0] > now:
            got = None                                 # 读到的是上一期的，目录已经换成新一期
        if got:
            item |= {"src": "game", "end": got["end"], "exact": True, "raw": got.get("raw", ""),
                     "kind": got.get("kind", ""), "read_at": _stamp(got["read_at"]), "label": got.get("label", ""),
                     "read_ts": got["read_at"]}
        elif plan:
            item |= {"src": "plan", "end": plan[0], "exact": plan[1], "raw": str(c["until"]), "kind": "", "read_at": ""}
        else:
            continue
        if c.get("group"):
            item["group"] = c["group"]
        out.append(item)
    out = _merge_groups(out, groups(flow))
    for key, got in seen.items():                      # 目录已经换期、但游戏里读到过的：结束后再留两天
        if key not in known and got.get("end", 0) > now - KEEP_ENDED_S:
            out.append({"id": key, "name": got.get("name", key), "art": (flow.get("deadline_art") or {}).get(key, ""), "src": "game", "end": got["end"], "exact": True,
                        "raw": got.get("raw", ""), "kind": got.get("kind", ""), "read_at": _stamp(got["read_at"]),
                        "label": got.get("label", "")})
    return sorted(out, key=lambda x: x["end"])


def _merge_groups(items: list[dict], grp: dict[str, dict]) -> list[dict]:
    """One row per group: the member read off the game most recently (all members end together), named after the group."""
    out, members = [], {}
    for it in items:
        g = it.pop("group", None)
        if g in grp:
            members.setdefault(g, []).append(it)
        else:
            out.append(it)
    for g, its in members.items():
        game = [x for x in its if x["src"] == "game"]
        best = max(game, key=lambda x: x["read_ts"]) if game else min(its, key=lambda x: x["end"])
        out.append({**best, "id": g, "name": grp[g].get("name", g), "art": grp[g].get("art", best["art"]),
                    "members": [x["id"] for x in its]})
    return out
