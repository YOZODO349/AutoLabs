"""Latest visible game counters for this installation or desktop instance. Never a run history."""
from __future__ import annotations

from pathlib import Path
import time

from . import compat, deadlines


def _path(pack: str, root: Path) -> Path:
    return root / "runs" / f"balances_{pack}.json"


def save(pack: str, root: Path, key: str, value: str, name: str, icon: str = "", *,
         until: float = 0, season: str = "") -> None:
    """A miss must not overwrite the last reading. The string '0' is a valid reading."""
    if not value or not value.isascii() or not value.isdecimal() or len(value) > 10:
        return
    now = int(time.time())
    path = _path(pack, root)
    data = {k: v for k, v in deadlines.read_cached(path).items()
            if isinstance(v, dict) and isinstance(v.get("until"), (int, float)) and (not v["until"] or v["until"] > now)}
    data[key] = dict(value=int(value), at=now, name=name, icon=icon, until=until, season=season)
    path.parent.mkdir(parents=True, exist_ok=True)
    compat.save(path, data)


def display(flow: dict, pack: str, root: Path, cards: list[dict]) -> dict | None:
    """Match readings to their own event and period, including grouped cards. Never borrow a rank next season."""
    if not flow.get("balances"):
        return None
    data = deadlines.read_cached(_path(pack, root))
    now = time.time()
    def get(key):
        row = data.get(key)
        if not isinstance(row, dict) or not isinstance(row.get("value"), int) or not isinstance(row.get("at"), int):
            return None
        if not isinstance(row.get("until"), (int, float)) or 0 < row["until"] <= now:
            return None
        return {k: row.get(k) for k in ("value", "name", "icon", "at", "season", "until")}

    for card in cards:
        if card["end"] <= now:
            continue
        matches = []
        for key in card.get("members") or [card["id"]]:
            row = get(key)
            if not row or not row["until"] or abs(row["until"] - card["end"]) > deadlines.SAME_S:
                continue
            if row["season"] and row["season"] != card["name"]:
                continue
            matches.append(row)
        if matches:
            card["balance"] = max(matches, key=lambda r: r["at"])
    return {key: get(key) for key in flow["balances"]}
