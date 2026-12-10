"""Built-in quiet standby / low-power waiting mode for scheduled runs.

Goal: while waiting between scheduled game runs (e.g. overnight), keep the PC
at minimum power and whisper-quiet (either Modern Standby / S3 sleep with
RTC wake timers guaranteed enabled, or a dedicated ultra-low-power CPU-capped
quiet plan with display off). As soon as a scheduled task starts, restore full
power and block unattended re-sleep; once finished, drop back to quiet mode
(and go back to sleep if configured and no one is using the PC).

All user-owned power plans (Turbo / Silent / Balanced / etc.) are left untouched:
we duplicate a dedicated plan named "game-pilot 静音值守" and only adjust that one.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from . import daily

ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = ROOT / "config" / "power_state.json"

QUIET_SCHEME_NAME = "game-pilot 静音值守"
QUIET_SCHEME_DESC = "游戏日常助手专用低功耗等待方案：允许计划任务唤醒、禁用睿频、被动散热、低频静音"

# Windows power subgroup / setting GUIDs (language-independent)
SUB_SLEEP = "238c9fa8-0aad-41ed-83f4-97be242c8f20"
SET_STANDBYIDLE = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da"
SET_HIBERNATEIDLE = "9d7815a6-7ee4-497e-8888-515a05f02364"
SET_RTCWAKE = "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"

SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
SET_PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
SET_PROCTHROTTLEMAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"
SET_PERFBOOSTMODE = "be337238-0d82-4146-a960-4f3749d470c7"
SET_SYSCOOLPOL = "94d3a615-a899-4ac5-ae2b-e4d8f634367f"

SUB_PCIEXPRESS = "501a4d13-42af-4429-9fd1-a8218c268e20"
SET_ASPM = "ee12f906-d277-404b-b6da-e5fa1a576df5"

SUB_WIFI = "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1"
SET_WIFI_POWER = "12bbebe6-58d6-4636-95bb-3217ef867c1a"

SUB_VIDEO = "7516b95f-f776-4464-8c53-06167f40cc99"
SET_VIDEOIDLE = "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e"
SET_BRIGHTNESS = "aded5e82-b909-4619-9949-f5d71dac0bcb"
SET_DIMBRIGHTNESS = "f1fbfde2-a960-4165-9f88-50667911ce96"

# Windows 10/11 Power Mode Overlays
OVERLAY_BEST_EFFICIENCY = "961cc777-2547-4f9d-8174-7d86181b8a7a"
OVERLAY_BALANCED = "00000000-0000-0000-0000-000000000000"
OVERLAY_BEST_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"

MIN_SLEEP_MARGIN_S = 180   # don't sleep if the next scheduled run is under 3 minutes away
USER_ACTIVE_GUARD_S = 120  # after a scheduled run, don't auto-sleep if user touched mouse/kb recently

BJ_TZ = timezone(timedelta(hours=8))
_GUID_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})")
_SCHEME_LINE_RE = re.compile(
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s+\((.+?)\)\s*(\*?)\s*$"
)
_HEX_RE = re.compile(r"0x([0-9a-fA-F]+)")

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _decode(raw: bytes) -> str:
    for enc in ("mbcs", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)

    def to_str(self) -> str:
        return str(uuid.UUID(bytes_le=bytes(self)))


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_uint32),
        ("BatteryFullLifeTime", ctypes.c_uint32),
    ]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("dwTime", ctypes.c_uint32),
    ]


class WindowsPowerBackend:
    """Thin OS adapter for Windows powercfg / powrprof / user32 / kernel32."""

    def _run(self, args: list[str], timeout: float = 15) -> tuple[int, str]:
        try:
            r = subprocess.run(
                args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW
            )
            return r.returncode, _decode(r.stdout + r.stderr)
        except (OSError, subprocess.SubprocessError) as e:
            return -1, str(e)

    def list_schemes(self) -> list[dict]:
        rc, out = self._run(["powercfg", "/list"])
        if rc != 0:
            return []
        schemes = []
        for line in out.splitlines():
            m = _SCHEME_LINE_RE.search(line.strip())
            if m:
                schemes.append({
                    "guid": m.group(1).lower(),
                    "name": m.group(2).strip(),
                    "active": bool(m.group(3)),
                })
        return schemes

    def active_scheme(self) -> tuple[str, str]:
        rc, out = self._run(["powercfg", "/getactivescheme"])
        if rc == 0:
            m = _SCHEME_LINE_RE.search(out.strip())
            if m:
                return m.group(1).lower(), m.group(2).strip()
        for s in self.list_schemes():
            if s["active"]:
                return s["guid"], s["name"]
        return "", ""

    def set_active_scheme(self, guid: str) -> bool:
        rc, _ = self._run(["powercfg", "/setactive", guid])
        return rc == 0

    def duplicate_scheme(self, base_guid: str) -> str | None:
        rc, out = self._run(["powercfg", "/duplicatescheme", base_guid])
        if rc != 0:
            return None
        m = _GUID_RE.search(out)
        return m.group(1).lower() if m else None

    def rename_scheme(self, guid: str, name: str, desc: str) -> bool:
        rc, _ = self._run(["powercfg", "/changename", guid, name, desc])
        return rc == 0

    def set_setting(
        self, guid: str, subgroup: str, setting: str, value: int, *, ac: bool = True, dc: bool = True
    ) -> bool:
        ok = True
        if ac:
            rc, _ = self._run(["powercfg", "/setacvalueindex", guid, subgroup, setting, str(value)])
            ok = ok and (rc == 0)
        if dc:
            rc, _ = self._run(["powercfg", "/setdcvalueindex", guid, subgroup, setting, str(value)])
            ok = ok and (rc == 0)
        return ok

    def query_setting_ac_dc(self, guid: str, subgroup: str, setting: str) -> tuple[int | None, int | None]:
        rc, out = self._run(["powercfg", "/qh", guid, subgroup, setting])
        if rc != 0:
            return None, None
        vals = [int(m, 16) for m in _HEX_RE.findall(out)]
        if len(vals) >= 2:
            return vals[-2], vals[-1]
        return None, None

    def get_overlay_scheme(self) -> str | None:
        if os.name != "nt":
            return None
        try:
            powr = ctypes.windll.powrprof
            if not hasattr(powr, "PowerGetActualOverlayScheme"):
                return None
            g = _GUID()
            if powr.PowerGetActualOverlayScheme(ctypes.byref(g)) == 0:
                return g.to_str().lower()
        except OSError:
            pass
        return None

    def set_overlay_scheme(self, guid: str) -> bool:
        if os.name != "nt" or not guid:
            return False
        try:
            powr = ctypes.windll.powrprof
            if not hasattr(powr, "PowerSetActiveOverlayScheme"):
                return False
            g = _GUID.from_str(guid)
            return powr.PowerSetActiveOverlayScheme(ctypes.byref(g)) == 0
        except (OSError, ValueError):
            return False

    def prevent_sleep(self, on: bool) -> bool:
        if os.name != "nt":
            return False
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if on else ES_CONTINUOUS
        try:
            return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
        except OSError:
            return False

    def turn_off_display(self) -> bool:
        if os.name != "nt":
            return False
        from ctypes import wintypes
        u32 = ctypes.windll.user32
        try:
            u32.CreateWindowExW.restype = wintypes.HWND
            u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
            u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            u32.DefWindowProcW.restype = ctypes.c_ssize_t
            hwnd = u32.CreateWindowExW(0, "STATIC", "game-pilot", 0, 0, 0, 0, 0, None, None, None, None)
            u32.DefWindowProcW(hwnd, 0x0112, 0xF170, 2)      # WM_SYSCOMMAND / SC_MONITORPOWER / off
            u32.DestroyWindow(hwnd)
            return True
        except OSError:
            return False

    def set_brightness_now(self, pct: int) -> bool:
        ps = f"(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods) | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=0; Brightness={int(pct)}}} | Out-Null"
        rc, _ = self._run(["powershell", "-NoProfile", "-Command", ps], timeout=12)
        return rc == 0

    def suspend_system(self) -> bool:
        if os.name != "nt":
            return False
        try:
            # Hibernate=False -> Modern Standby (S0ix) on S0 systems, S3 on legacy systems.
            return bool(ctypes.windll.powrprof.SetSuspendState(False, False, False))
        except OSError:
            return False

    def power_status(self) -> dict:
        if os.name != "nt":
            return {"ac_online": None, "battery_pct": None}
        st = _SYSTEM_POWER_STATUS()
        try:
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
                ac = None if st.ACLineStatus == 255 else (st.ACLineStatus == 1)
                pct = None if st.BatteryLifePercent == 255 else int(st.BatteryLifePercent)
                return {"ac_online": ac, "battery_pct": pct}
        except OSError:
            pass
        return {"ac_online": None, "battery_pct": None}

    def user_idle_seconds(self) -> float:
        if os.name != "nt":
            return 9999.0
        try:
            info = _LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return 0.0
            tick = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
            diff_ms = (tick - info.dwTime) & 0xFFFFFFFF
            return diff_ms / 1000.0
        except OSError:
            return 0.0

    def sleep_capabilities(self) -> dict:
        rc, out = self._run(["powercfg", "/a"])
        if rc != 0:
            return {"s0": False, "s3": False, "hibernate": False, "summary": "无法检测"}
        # Split into available section (first block before empty line + unavailable block)
        parts = re.split(r"\r?\n\s*\r?\n", out.strip(), maxsplit=1)
        avail = parts[0] if parts else out
        s0 = "S0" in avail
        s3 = "S3" in avail
        hib = ("休眠" in avail) or ("Hibernate" in avail)
        labels = []
        if s0:
            labels.append("S0 低电量待机（现代待机）")
        if s3:
            labels.append("S3 睡眠")
        if hib:
            labels.append("休眠")
        return {"s0": s0, "s3": s3, "hibernate": hib, "summary": "、".join(labels) or "未知"}

    def scheduled_tasks(self) -> list[dict]:
        ps = (
            "Get-ScheduledTask | Where-Object { $_.TaskName -like 'game-pilot*' } | ForEach-Object { "
            "$i = Get-ScheduledTaskInfo -TaskName $_.TaskName; "
            "[PSCustomObject]@{ name=$_.TaskName; state=$_.State.ToString(); "
            "wake=[bool]$_.Settings.WakeToRun; "
            "next=$(if($i.NextRunTime){$i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss')}else{''}) } "
            "} | ConvertTo-Json -Compress"
        )
        rc, out = self._run(["powershell", "-NoProfile", "-Command", ps], timeout=12)
        if rc != 0 or not out.strip():
            return []
        try:
            data = json.loads(out)
            if isinstance(data, dict):
                return [data]
            return data if isinstance(data, list) else []
        except ValueError:
            return []


def all_schedules(root: Path = ROOT) -> list[dict]:
    """Read every game pack's daily schedule slots (in Beijing time, with the panel's time changes).
    Empty while 「暂停全部」 is on (daily.load_paused): nothing will start on its own, so there is no next slot either."""
    if daily.load_paused(root):
        return []
    slots = []
    for flow_file in sorted((root / "packs").glob("*/flow.yaml")):
        try:
            cfg = daily.read_flow(flow_file)
        except (OSError, yaml.YAMLError):
            continue
        pack_id = flow_file.parent.name
        game_name = cfg.get("title") or cfg.get("game", pack_id)
        for s in daily.load_schedule(pack_id, root, cfg.get("schedule", []) or []):
            t = str(s.get("time", "")).strip()
            if not re.match(r"^\d{1,2}:\d{2}$", t):
                continue
            slots.append({
                "pack": pack_id,
                "game": game_name,
                "id": s.get("id", ""),
                "time": t,
                "name": s.get("name", ""),
                "segments": list(s.get("segments", [])),
            })
    return slots


def next_global_schedule(now: datetime | None = None, root: Path = ROOT) -> dict | None:
    """Return the soonest scheduled slot across all games, with wait_seconds."""
    slots = all_schedules(root)
    if not slots:
        return None
    cur = (now or datetime.now(BJ_TZ)).astimezone(BJ_TZ)
    best: dict | None = None
    for s in slots:
        h, m = (int(x) for x in s["time"].split(":"))
        target = cur.replace(hour=h, minute=m, second=0, microsecond=0)
        if target <= cur:
            target += timedelta(days=1)
        wait_s = int((target - cur).total_seconds())
        if best is None or wait_s < best["wait_seconds"]:
            best = {**s, "wait_seconds": wait_s, "target_bj": target.strftime("%Y-%m-%d %H:%M")}
    return best


def _default_state() -> dict:
    return {
        "enabled": False,
        "mode": "sleep",            # "sleep" | "throttle"
        "max_cpu_pct": 30,          # 15..60
        "turn_off_display": True,
        "quiet_scheme_guid": "",
        "normal_scheme_guid": "",
        "normal_scheme_name": "",
        "normal_overlay_guid": "",
        "preferred_normal_guid": "",  # optional user override for task-run power plan
        "in_boost": False,
        "last_action": "",
        "last_action_at": 0.0,
    }


class PowerManager:
    """Coordinates quiet standby, task power boost, and post-task re-quiet/sleep."""

    def __init__(
        self,
        backend: WindowsPowerBackend | None = None,
        state_file: Path = STATE_FILE,
        root: Path = ROOT,
    ):
        self.backend = backend or WindowsPowerBackend()
        self.state_file = state_file
        self.root = root
        self._lock = threading.RLock()
        self._pending_sleep: threading.Timer | None = None
        self._pending_display: threading.Timer | None = None
        self._cache_at = 0.0
        self._cached_active: tuple[str, str] = ("", "")
        self._cached_tasks: list[dict] = []
        self._cached_tasks_at = 0.0
        self._ms_only: bool | None = None

    # ---- state persistence ------------------------------------------
    def load_state(self) -> dict:
        data = _default_state()
        if self.state_file.exists():
            try:
                saved = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    data.update(saved)
            except (OSError, ValueError):
                pass
        return data

    def _save_state(self, state: dict) -> dict:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)
        return state

    def _cancel_timers(self) -> None:
        for attr in ("_pending_sleep", "_pending_display"):
            t = getattr(self, attr)
            if t is not None:
                t.cancel()
                setattr(self, attr, None)

    def _invalidate_cache(self) -> None:
        self._cache_at = 0.0

    def modern_standby_only(self) -> bool:
        """S0 (modern standby) without S3: here a dark screen IS standby, programs freeze, and
        Task Scheduler wake timers did not wake the PC (2026-11-28, ASUS TUF A16). So on such
        machines quiet mode must keep the PC awake with the screen on but at minimum brightness."""
        if self._ms_only is None:
            caps = self.backend.sleep_capabilities()
            self._ms_only = bool(caps.get("s0") and not caps.get("s3"))
        return self._ms_only

    # ---- quiet scheme management ------------------------------------
    def ensure_quiet_scheme(self, max_cpu_pct: int = 30) -> str:
        """Create (or update) the dedicated quiet power scheme without touching user plans."""
        max_cpu_pct = max(15, min(80, int(max_cpu_pct)))
        state = self.load_state()
        schemes = self.backend.list_schemes()
        by_guid = {s["guid"]: s for s in schemes}

        guid = state.get("quiet_scheme_guid", "").lower()
        if guid not in by_guid:
            existing = next((s for s in schemes if s["name"] == QUIET_SCHEME_NAME), None)
            if existing:
                guid = existing["guid"]
            else:
                base = self._pick_quiet_base(schemes)
                if not base:
                    raise RuntimeError("找不到可用的系统电源方案作为模板")
                new_guid = self.backend.duplicate_scheme(base)
                if not new_guid:
                    raise RuntimeError("无法创建专用静音电源方案")
                self.backend.rename_scheme(new_guid, QUIET_SCHEME_NAME, QUIET_SCHEME_DESC)
                guid = new_guid

        # Apply ultra-quiet settings ONLY to our dedicated scheme:
        # 1) Wake timers ON for both AC and DC so Windows Task Scheduler can always wake the PC
        self.backend.set_setting(guid, SUB_SLEEP, SET_RTCWAKE, 1, ac=True, dc=True)
        # 2) Disable unattended idle sleep/hibernate timers inside this plan (we trigger sleep explicitly)
        self.backend.set_setting(guid, SUB_SLEEP, SET_STANDBYIDLE, 0, ac=True, dc=True)
        self.backend.set_setting(guid, SUB_SLEEP, SET_HIBERNATEIDLE, 0, ac=True, dc=True)
        # 3) Disable CPU turbo boost, passive cooling (slow CPU instead of spinning fans), cap max CPU
        self.backend.set_setting(guid, SUB_PROCESSOR, SET_PERFBOOSTMODE, 0, ac=True, dc=True)
        self.backend.set_setting(guid, SUB_PROCESSOR, SET_SYSCOOLPOL, 0, ac=True, dc=True)
        self.backend.set_setting(guid, SUB_PROCESSOR, SET_PROCTHROTTLEMIN, 5, ac=True, dc=True)
        self.backend.set_setting(guid, SUB_PROCESSOR, SET_PROCTHROTTLEMAX, max_cpu_pct, ac=True, dc=True)
        # 4) PCIe & Wi-Fi power saving (keeps Wi-Fi connected at minimum power)
        self.backend.set_setting(guid, SUB_PCIEXPRESS, SET_ASPM, 2, ac=True, dc=True)
        self.backend.set_setting(guid, SUB_WIFI, SET_WIFI_POWER, 3, ac=True, dc=True)
        # 5) Display: on modern-standby-only PCs a timed-out display means standby (everything freezes),
        #    so the display never times out and the backlight goes to 0 instead. Elsewhere: off after 60 s.
        if self.modern_standby_only():
            self.backend.set_setting(guid, SUB_VIDEO, SET_VIDEOIDLE, 0, ac=True, dc=True)
            self.backend.set_setting(guid, SUB_VIDEO, SET_BRIGHTNESS, 0, ac=True, dc=True)
            self.backend.set_setting(guid, SUB_VIDEO, SET_DIMBRIGHTNESS, 0, ac=True, dc=True)
        else:
            self.backend.set_setting(guid, SUB_VIDEO, SET_VIDEOIDLE, 60, ac=True, dc=True)

        state["quiet_scheme_guid"] = guid
        state["max_cpu_pct"] = max_cpu_pct
        self._save_state(state)
        return guid

    @staticmethod
    def _pick_quiet_base(schemes: list[dict]) -> str:
        # Prefer an existing low-power / power-saver plan, then Balanced, then active/first.
        for kw in ("最低功耗", "节能", "power saver", "silent", "平衡", "balanced"):
            for s in schemes:
                if kw in s["name"].lower():
                    return s["guid"]
        for s in schemes:
            if s["active"]:
                return s["guid"]
        return schemes[0]["guid"] if schemes else ""

    def _pick_normal_scheme(self, state: dict, schemes: list[dict]) -> tuple[str, str]:
        quiet_guid = state.get("quiet_scheme_guid", "").lower()
        by_guid = {s["guid"]: s for s in schemes}
        for key in ("preferred_normal_guid", "normal_scheme_guid"):
            g = (state.get(key) or "").lower()
            if g and g != quiet_guid and g in by_guid:
                return g, by_guid[g]["name"]
        for kw in ("turbo", "performance", "平衡", "balanced"):
            for s in schemes:
                if s["guid"] != quiet_guid and kw in s["name"].lower():
                    return s["guid"], s["name"]
        for s in schemes:
            if s["guid"] != quiet_guid:
                return s["guid"], s["name"]
        return "", ""

    # ---- core transitions -------------------------------------------
    def save_config(
        self,
        *,
        mode: str | None = None,
        max_cpu_pct: int | None = None,
        turn_off_display: bool | None = None,
        preferred_normal_guid: str | None = None,
    ) -> dict:
        with self._lock:
            state = self.load_state()
            if mode in ("sleep", "throttle"):
                state["mode"] = mode
            if max_cpu_pct is not None:
                state["max_cpu_pct"] = max(15, min(80, int(max_cpu_pct)))
            if turn_off_display is not None:
                state["turn_off_display"] = bool(turn_off_display)
            if preferred_normal_guid is not None:
                state["preferred_normal_guid"] = preferred_normal_guid.strip().lower()
            if self.modern_standby_only():
                state["mode"], state["turn_off_display"] = "throttle", False
            self._save_state(state)
            if state["enabled"] and not state["in_boost"] and state.get("quiet_scheme_guid"):
                self.ensure_quiet_scheme(state["max_cpu_pct"])
                self.backend.set_active_scheme(state["quiet_scheme_guid"])
            self._invalidate_cache()
            return state

    def enter_quiet(
        self,
        *,
        mode: str | None = None,
        max_cpu_pct: int | None = None,
        turn_off_display: bool | None = None,
        preferred_normal_guid: str | None = None,
        sleep_now: bool = True,
        sleep_delay_s: float = 3.0,
    ) -> dict:
        """Enable quiet standby mode and switch the PC into minimum power immediately."""
        with self._lock:
            self._cancel_timers()
            state = self.load_state()
            if mode in ("sleep", "throttle"):
                state["mode"] = mode
            if max_cpu_pct is not None:
                state["max_cpu_pct"] = max(15, min(80, int(max_cpu_pct)))
            if turn_off_display is not None:
                state["turn_off_display"] = bool(turn_off_display)
            if preferred_normal_guid is not None:
                state["preferred_normal_guid"] = preferred_normal_guid.strip().lower()
            if self.modern_standby_only():
                state["mode"], state["turn_off_display"] = "throttle", False

            # Snapshot the user's current plan before switching (never overwrite with our quiet plan)
            cur_guid, cur_name = self.backend.active_scheme()
            quiet_guid_prev = state.get("quiet_scheme_guid", "").lower()
            if cur_guid and cur_guid != quiet_guid_prev and cur_name != QUIET_SCHEME_NAME:
                state["normal_scheme_guid"] = cur_guid
                state["normal_scheme_name"] = cur_name
                ov = self.backend.get_overlay_scheme()
                if ov:
                    state["normal_overlay_guid"] = ov
            self._save_state(state)

            quiet_guid = self.ensure_quiet_scheme(state["max_cpu_pct"])
            state = self.load_state()
            if not self.backend.set_active_scheme(quiet_guid):
                raise RuntimeError("切换静音电源方案失败")
            self.backend.set_overlay_scheme(OVERLAY_BEST_EFFICIENCY)

            state["enabled"] = True
            state["in_boost"] = False
            mode_label = "深度睡眠" if state["mode"] == "sleep" else f"限功 {state['max_cpu_pct']}% 不睡眠"
            if self.modern_standby_only():
                mode_label += "，屏幕调到最暗但不熄灭（本机熄屏即待机，会冻结定时任务）"
                self.backend.set_brightness_now(0)
            action = f"已进入静音值守（{mode_label}）"

            will_sleep = False
            skip_reason = ""
            if state["mode"] == "sleep" and sleep_now:
                nxt = next_global_schedule(root=self.root)
                if nxt and nxt["wait_seconds"] < MIN_SLEEP_MARGIN_S:
                    skip_reason = f"距下次定时（{nxt['game']} {nxt['time']}）不足 3 分钟，保持最低功耗等待不入睡"
                    action += f"；{skip_reason}"
                else:
                    will_sleep = True
                    action += f"；{int(sleep_delay_s)} 秒后进入睡眠"

            state["last_action"] = action
            state["last_action_at"] = time.time()
            self._save_state(state)
            self._invalidate_cache()

            if will_sleep:
                self._schedule_sleep(sleep_delay_s)
            elif state["turn_off_display"] and sleep_now:
                self._schedule_display_off(2.0)

            return {
                "ok": True,
                "state": state,
                "will_sleep": will_sleep,
                "message": action,
            }

    def _schedule_sleep(self, delay_s: float) -> None:
        def _do():
            with self._lock:
                self._pending_sleep = None
                st = self.load_state()
                if not st["enabled"] or st["in_boost"] or st["mode"] != "sleep":
                    return
                nxt = next_global_schedule(root=self.root)
                if nxt and nxt["wait_seconds"] < MIN_SLEEP_MARGIN_S:
                    return
            self.backend.suspend_system()

        if delay_s <= 0:
            _do()
        else:
            t = threading.Timer(delay_s, _do)
            t.daemon = True
            self._pending_sleep = t
            t.start()

    def _schedule_display_off(self, delay_s: float) -> None:
        def _do():
            with self._lock:
                self._pending_display = None
                st = self.load_state()
                if not st["enabled"] or st["in_boost"] or not st["turn_off_display"]:
                    return
            self.backend.turn_off_display()

        if delay_s <= 0:
            _do()
        else:
            t = threading.Timer(delay_s, _do)
            t.daemon = True
            self._pending_display = t
            t.start()

    def boost_for_task(self, reason: str = "") -> str:
        """Called when a scheduled or manual task starts: block sleep & restore full power."""
        with self._lock:
            self._cancel_timers()
            self.backend.prevent_sleep(True)
            state = self.load_state()
            if not state["enabled"]:
                return ""
            schemes = self.backend.list_schemes()
            target_guid, target_name = self._pick_normal_scheme(state, schemes)
            if target_guid:
                self.backend.set_active_scheme(target_guid)
            ov = state.get("normal_overlay_guid") or OVERLAY_BALANCED
            self.backend.set_overlay_scheme(ov)
            state["in_boost"] = True
            msg = f"任务开始（{reason or '运行'}）：已恢复正常功率（{target_name or '原方案'}）"
            state["last_action"] = msg
            state["last_action_at"] = time.time()
            self._save_state(state)
            self._invalidate_cache()
            return msg

    def finish_task(
        self,
        reason: str = "",
        *,
        allow_sleep: bool = True,
        sync_sleep: bool = False,
        sleep_delay_s: float = 5.0,
        still_busy_fn=None,
        on_log=None,
    ) -> str:
        """Called when a task finishes: drop back to quiet power and optionally go back to sleep."""
        with self._lock:
            self._cancel_timers()
            self.backend.prevent_sleep(False)
            state = self.load_state()
            if not state["enabled"]:
                return ""

            quiet_guid = self.ensure_quiet_scheme(state["max_cpu_pct"])
            self.backend.set_active_scheme(quiet_guid)
            self.backend.set_overlay_scheme(OVERLAY_BEST_EFFICIENCY)
            state = self.load_state()
            state["in_boost"] = False
            msg = f"任务结束（{reason or '完成'}）：已切回静音低功耗"

            ms_only = self.modern_standby_only()
            want_sleep = allow_sleep and state["mode"] == "sleep" and not ms_only
            want_display_off = (not want_sleep) and state["turn_off_display"] and not ms_only
            if ms_only:
                self.backend.set_brightness_now(0)

            if want_sleep:
                idle_s = self.backend.user_idle_seconds()
                nxt = next_global_schedule(root=self.root)
                if idle_s < USER_ACTIVE_GUARD_S:
                    msg += f"（检测到 {int(idle_s)} 秒前操作过电脑，保持低功耗不自动睡眠）"
                    want_sleep = False
                elif nxt and nxt["wait_seconds"] < MIN_SLEEP_MARGIN_S:
                    msg += f"（距下次定时 {nxt['game']} {nxt['time']} 不足 3 分钟，暂不入睡）"
                    want_sleep = False
                else:
                    msg += "，即将回到睡眠等待下次定时"
            elif want_display_off and self.backend.user_idle_seconds() >= 60:
                msg += "，已熄灭屏幕"
            else:
                want_display_off = False

            state["last_action"] = msg
            state["last_action_at"] = time.time()
            self._save_state(state)
            self._invalidate_cache()

        if on_log:
            on_log(msg)

        if want_display_off:
            self.backend.turn_off_display()

        if want_sleep:
            if sync_sleep:
                # Poll briefly before sleeping so a user clicking "exit" or a queued next slot aborts sleep.
                deadline = time.monotonic() + max(0.0, sleep_delay_s)
                while time.monotonic() < deadline:
                    time.sleep(min(1.0, max(0.1, deadline - time.monotonic())))
                    st_now = self.load_state()
                    if not st_now["enabled"] or st_now["in_boost"] or st_now["mode"] != "sleep":
                        cancel_msg = "入睡前已取消自动睡眠"
                        if on_log:
                            on_log(cancel_msg)
                        return msg + f"（{cancel_msg}）"
                    if self.backend.user_idle_seconds() < USER_ACTIVE_GUARD_S:
                        cancel_msg = "检测到键鼠操作，取消自动睡眠"
                        if on_log:
                            on_log(cancel_msg)
                        return msg + f"（{cancel_msg}）"
                    if still_busy_fn and still_busy_fn():
                        cancel_msg = "检测到下一轮任务正在跑，取消自动睡眠"
                        if on_log:
                            on_log(cancel_msg)
                        return msg + f"（{cancel_msg}）"
                self.backend.suspend_system()
            else:
                self._schedule_sleep(sleep_delay_s)

        return msg

    def exit_quiet(self) -> dict:
        """Disable quiet standby mode and restore the user's normal power plan."""
        with self._lock:
            self._cancel_timers()
            self.backend.prevent_sleep(False)
            state = self.load_state()
            schemes = self.backend.list_schemes()
            target_guid, target_name = self._pick_normal_scheme(state, schemes)
            if target_guid:
                self.backend.set_active_scheme(target_guid)
            ov = state.get("normal_overlay_guid") or OVERLAY_BALANCED
            self.backend.set_overlay_scheme(ov)
            state["enabled"] = False
            state["in_boost"] = False
            msg = f"已退出静音值守，恢复电源方案：{target_name or '默认'}"
            state["last_action"] = msg
            state["last_action_at"] = time.time()
            self._save_state(state)
            self._invalidate_cache()
            return {"ok": True, "state": state, "message": msg}

    # ---- status & health check --------------------------------------
    def is_quiet_waiting(self) -> bool:
        st = self.load_state()
        return bool(st["enabled"] and not st["in_boost"])

    def light_status(self) -> dict:
        """Fast status for /api/state polling (caches active scheme query)."""
        st = self.load_state()
        now = time.monotonic()
        if now - self._cache_at > 15.0:
            self._cached_active = self.backend.active_scheme()
            self._cache_at = now
        active_guid, active_name = self._cached_active
        nxt = next_global_schedule(root=self.root)
        return {
            "enabled": bool(st["enabled"]),
            "mode": st["mode"],
            "max_cpu_pct": st["max_cpu_pct"],
            "turn_off_display": bool(st["turn_off_display"]),
            "in_boost": bool(st["in_boost"]),
            "quiet_waiting": bool(st["enabled"] and not st["in_boost"]),
            "active_scheme_guid": active_guid,
            "active_scheme_name": active_name,
            "normal_scheme_name": st.get("normal_scheme_name", ""),
            "preferred_normal_guid": st.get("preferred_normal_guid", ""),
            "last_action": st.get("last_action", ""),
            "next_slot": nxt,
            "modern_standby_only": self.modern_standby_only(),
        }

    def full_status(self) -> dict:
        """Detailed status + wake-readiness health check for the power dialog & CLI."""
        st = self.load_state()
        schemes = self.backend.list_schemes()
        active_guid, active_name = self.backend.active_scheme()
        self._cached_active = (active_guid, active_name)
        self._cache_at = time.monotonic()

        pstat = self.backend.power_status()
        caps = self.backend.sleep_capabilities()
        now_m = time.monotonic()
        if now_m - self._cached_tasks_at > 30.0:
            self._cached_tasks = self.backend.scheduled_tasks()
            self._cached_tasks_at = now_m
        tasks = self._cached_tasks
        all_slots = all_schedules(self.root)
        nxt = next_global_schedule(root=self.root)

        quiet_guid = st.get("quiet_scheme_guid", "").lower()
        quiet_exists = any(s["guid"] == quiet_guid for s in schemes)
        if not quiet_exists:
            found = next((s for s in schemes if s["name"] == QUIET_SCHEME_NAME), None)
            if found:
                quiet_guid = found["guid"]
                quiet_exists = True

        rtc_ac, rtc_dc = (None, None)
        if quiet_exists:
            rtc_ac, rtc_dc = self.backend.query_setting_ac_dc(quiet_guid, SUB_SLEEP, SET_RTCWAKE)
        elif active_guid:
            rtc_ac, rtc_dc = self.backend.query_setting_ac_dc(active_guid, SUB_SLEEP, SET_RTCWAKE)

        wake_tasks = [t for t in tasks if t.get("wake")]
        checks = [
            {
                "id": "ac",
                "label": "电源供电",
                "ok": pstat["ac_online"] is not False,
                "text": (
                    f"已插电（电量 {pstat['battery_pct']}%）"
                    if pstat["ac_online"]
                    else f"正在用电池（电量 {pstat['battery_pct']}%）· 建议插电睡觉更稳"
                    if pstat["ac_online"] is False
                    else "台式机或无法检测电池"
                ),
            },
            {
                "id": "sleep_cap",
                "label": "系统睡眠能力",
                "ok": bool(caps["s3"]),
                "text": caps["summary"] + (
                    "；本机只有现代待机：熄屏或睡眠后程序会被冻结、定时唤醒不生效，"
                    "所以静音值守只限功 + 屏幕调到最暗，不熄屏不睡眠" if self.modern_standby_only() else ""),
            },
            {
                "id": "rtcwake",
                "label": "定时唤醒权限",
                "ok": (rtc_ac == 1) if quiet_exists else True,
                "text": (
                    "专用静音方案已启用（插电/电池都允许计划任务唤醒）"
                    if (quiet_exists and rtc_ac == 1 and rtc_dc == 1)
                    else "专用静音方案已启用（插电允许唤醒）"
                    if (quiet_exists and rtc_ac == 1)
                    else "首次开启静音值守时会自动创建专用方案并打开唤醒定时器"
                    if not quiet_exists
                    else "唤醒定时器未开启（重新开启静音值守会自动修复）"
                ),
            },
            {
                "id": "tasks",
                "label": "Windows 计划任务",
                "ok": len(wake_tasks) >= len(all_slots) and len(all_slots) > 0,
                "text": (
                    f"已注册 {len(wake_tasks)}/{len(all_slots)} 个可唤醒定时任务"
                    if all_slots
                    else "还没有配置定时登录"
                ),
            },
        ]

        user_schemes = [s for s in schemes if s["guid"] != quiet_guid and s["name"] != QUIET_SCHEME_NAME]
        return {
            **self.light_status(),
            "schemes": user_schemes,
            "all_slots": all_slots,
            "tasks": tasks,
            "checks": checks,
            "power_status": pstat,
        }


class NoPowerManager:
    """Not on Windows (the program runs on the tablet itself): there is no PC power plan to manage."""
    _cached_tasks_at = 0.0

    def boost_for_task(self, *a, **k) -> str:
        return ""

    def finish_task(self, *a, **k) -> str:
        return ""

    def is_quiet_waiting(self) -> bool:
        return False

    def light_status(self) -> dict:
        return {"enabled": False, "unavailable": True, "in_boost": False, "quiet_waiting": False,
                "next_slot": next_global_schedule()}

    def full_status(self) -> dict:
        return {**self.light_status(), "checks": [], "schemes": []}

    def save_config(self, **k) -> dict:
        return {}

    def enter_quiet(self, **k) -> dict:
        return {"ok": False, "error": "静音值守只在电脑上有"}

    def exit_quiet(self) -> dict:
        return {"ok": True}


# Process-wide default manager
manager = PowerManager() if os.name == "nt" else NoPowerManager()


def _cli() -> int:
    ap = argparse.ArgumentParser(description="game-pilot 静音值守（低功耗等定时）控制")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="查看当前静音值守状态与唤醒体检")
    p_on = sub.add_parser("on", help="开启静音值守并进入低功耗")
    p_on.add_argument("--mode", choices=("sleep", "throttle"), default=None, help="sleep=深度睡眠 / throttle=限功不睡眠")
    p_on.add_argument("--max-cpu", type=int, default=None, help="静音时 CPU 上限百分比（默认 30）")
    p_on.add_argument("--no-sleep-now", action="store_true", help="只开启并切到低功耗，不立刻进入睡眠")
    sub.add_parser("off", help="退出静音值守并恢复正常功率")
    args = ap.parse_args()

    if args.cmd == "status":
        st = manager.full_status()
        print(f"状态：{'开启' if st['enabled'] else '未开启'}"
              f"{'（任务提速中）' if st['in_boost'] else ''}")
        print(f"方式：{'深度睡眠' if st['mode'] == 'sleep' else '低功耗不睡眠'} | CPU上限：{st['max_cpu_pct']}%")
        print(f"当前电源方案：{st['active_scheme_name']} ({st['active_scheme_guid']})")
        if st["next_slot"]:
            n = st["next_slot"]
            m = n["wait_seconds"] // 60
            print(f"下次全局定时：{n['game']} {n['time']}（北京，{m // 60} 时 {m % 60} 分后）")
        print("唤醒体检：")
        for c in st["checks"]:
            print(f"  [{'OK' if c['ok'] else '注意'}] {c['label']}：{c['text']}")
        return 0
    if args.cmd == "on":
        r = manager.enter_quiet(
            mode=args.mode,
            max_cpu_pct=args.max_cpu,
            sleep_now=not args.no_sleep_now,
            sleep_delay_s=0 if not args.no_sleep_now else 3.0,
        )
        print(r["message"])
        return 0
    if args.cmd == "off":
        r = manager.exit_quiet()
        print(r["message"])
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
