"""到点自己亮屏、解开锁屏（用户 2026-12-12，学 MaaFwApp 的「唤醒解锁」，先做数字 PIN 一档）。

手机熄屏 / 锁屏时点击送不进后台屏幕（小米，2026-12-03），所以开跑前要亮屏 + 没有锁屏。引擎是 shell 身份，全用 shell 命令：
  1. 亮屏：KEYCODE_WAKEUP，等到 Awake（不按电源键：状态读不出时电源键反而会把亮着的屏关掉）。
  2. `wm dismiss-keyguard`：没设密码的锁屏到这就开了；设了密码的会弹出输密码那一页。
  3. 还锁着、面板里存了数字 PIN：等输入页稳定，一条 `input keyevent` 把数字按进去；还锁着再补一个回车（有的系统输完自动提交，
     回车就不能先按，免得落到前台应用上）。按之前、回车之前都先看锁屏还在不在（人脸可能已经把它解开了）。
  4. 屏幕亮了又被关掉（2026-12-14 实测：手机扣着放，距离传感器读数 0，HyperOS 防误触模式「proximity sensor too close」
     立刻熄屏，数字按到熄着的屏幕上）：报「被扣着或挡住了」，不算 PIN 被拒。
  5. 失败即停：PIN 被拒后这一轮不再试；连着 MAX_REJECTS 次被拒就停用这个 PIN（系统连错 5 次会锁定），玩家重新保存 PIN
     或自测通过才恢复。

PIN 存 `config/unlock.json`（只有 shell 能读；不进仓库、不进日志、接口不回传；按键那条命令也不写日志）。
只支持纯数字 PIN；图案、带字母的密码、指纹 / 人脸不支持。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
Shell = Callable[[str], str]

MAX_REJECTS = 2             # 连着被拒几次就停用这个 PIN
WAKE_TIMEOUT_S = 5.0
SWIPE_TIMEOUT_S = 2.0       # dismiss-keyguard 之后等没密码的锁屏消失
PIN_SETTLE_S = 1.0          # 输密码那一页弹出来到能收按键
PIN_TIMEOUT_S = 1.5         # 按完数字等自动提交
ENTER_TIMEOUT_S = 5.0       # 补回车之后等锁屏消失
LOCK_TIMEOUT_S = 8.0        # 自测：熄屏后等锁屏出现（系统可能设了「熄屏几秒后才上锁」）
COVER_CHECK_S = 0.6         # 亮屏后再看一眼还亮不亮：距离传感器挡着时，小米防误触约 0.25 秒就把屏幕关回去

_STATE = "dumpsys power | grep -m1 mWakefulness=; dumpsys window | grep -m1 isKeyguardShowing="

MESSAGES = {
    "ok": "唤醒并解锁成功",
    "no_keyguard": "没有锁屏，不用解锁",
    "wake_failed": "屏幕点不亮",
    "covered": "手机被扣着或挡住了：屏幕刚亮就被系统的防误触模式关掉。把手机屏幕朝上放，或在系统设置里关掉防误触模式",
    "pin_needed": "手机设了锁屏密码，程序划不开：在「定时」页的「唤醒解锁」里填上数字 PIN",
    "rejected": "解锁失败，已停止重试以免手机被锁定。检查 PIN 对不对；开了指纹解锁时，按键可能被系统拦下",
    "blocked": f"PIN 连着 {MAX_REJECTS} 次没解开，已停用。在「定时」页重新保存 PIN 或自测通过后恢复",
    "busy": "任务运行中，先停止任务再自测",
    "lock_failed": "手机没能进入锁屏",
}


@dataclass
class Result:
    code: str
    woke: bool = False          # 这次是程序把屏幕点亮的（调用方跑完要关回去）

    @property
    def unlocked(self) -> bool:
        return self.code in ("ok", "no_keyguard")

    @property
    def message(self) -> str:
        return MESSAGES[self.code]


def _file(root: Path) -> Path:
    return root / "config" / "unlock.json"


def load(root: Path = ROOT) -> dict:
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(root: Path, data: dict) -> None:
    f = _file(root)
    if not data:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass


def save_pin(root: Path, pin: str) -> None:
    """存 PIN（空串＝清除）。只收 4–16 位数字；重新保存会把「连着被拒」清零。"""
    if not pin:
        _save(root, {})
        return
    if not (pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 16):
        raise ValueError("只支持 4–16 位纯数字 PIN（图案、带字母的密码不支持）")
    _save(root, {"pin": pin})


def status(root: Path = ROOT) -> dict:
    """给面板看的：存没存 PIN、是不是停用了。PIN 本身不出这个模块。"""
    d = load(root)
    return {"has_pin": bool(d.get("pin")), "blocked": int(d.get("rejected", 0)) >= MAX_REJECTS}


def _state(shell: Shell) -> tuple[bool, bool]:
    """(亮着, 锁屏在)。读不出按「没亮 / 没锁」算：多按一次 WAKEUP 没坏处，按键却不能落到解开的屏幕上。"""
    out = shell(_STATE)
    return "mWakefulness=Awake" in out, "isKeyguardShowing=true" in out


def _wait(cond: Callable[[], bool], timeout_s: float, sleep: Callable[[float], None], step_s: float = 0.3) -> bool:
    waited = 0.0
    while True:
        if cond():
            return True
        if waited >= timeout_s:
            return False
        sleep(step_s)
        waited += step_s


def unlock(shell: Shell, root: Path = ROOT, sleep: Callable[[float], None] = time.sleep) -> Result:
    """亮屏并解开锁屏。只试一遍，不重试。"""
    awake, locked = _state(shell)
    woke = not awake
    if not awake:
        shell("input keyevent KEYCODE_WAKEUP")
        if not _wait(lambda: _state(shell)[0], WAKE_TIMEOUT_S, sleep):
            return Result("wake_failed", woke)
        sleep(COVER_CHECK_S)
        awake, locked = _state(shell)
        if not awake:
            return Result("covered", woke)
    if not locked:
        return Result("no_keyguard", woke)
    gone = lambda: not _state(shell)[1]
    shell("wm dismiss-keyguard")
    if _wait(gone, SWIPE_TIMEOUT_S, sleep):
        return Result("ok", woke)
    data = load(root)
    pin = data.get("pin", "")
    if not pin:
        return Result("pin_needed", woke)
    if int(data.get("rejected", 0)) >= MAX_REJECTS:
        return Result("blocked", woke)
    sleep(PIN_SETTLE_S)
    if not _state(shell)[0]:
        return Result("covered", woke)
    ok = gone()                                     # 人脸 / 信任设备可能在等的时候先解开了：再按数字就落进前台应用
    if not ok:
        shell("input keyevent " + " ".join(str(7 + int(c)) for c in pin))      # KEYCODE_0 = 7
        ok = _wait(gone, PIN_TIMEOUT_S, sleep)
    if not ok and not _state(shell)[0]:                # 按的时候屏幕被关了：数字没进锁屏，不算被拒
        return Result("covered", woke)
    if not ok:
        shell("input keyevent KEYCODE_ENTER")
        ok = _wait(gone, ENTER_TIMEOUT_S, sleep)
    if not ok and not _state(shell)[0]:
        return Result("covered", woke)
    if ok:
        if data.get("rejected"):
            _save(root, {"pin": pin})
        return Result("ok", woke)
    _save(root, {"pin": pin, "rejected": int(data.get("rejected", 0)) + 1})
    return Result("rejected", woke)


def self_test(shell: Shell, root: Path = ROOT, sleep: Callable[[float], None] = time.sleep) -> Result:
    """面板「自测」：先熄屏上锁，再照到点时那样解一次。玩家当面点的，所以先把「停用」解除再试（只试一遍）。"""
    data = load(root)
    if data.get("rejected"):
        _save(root, {"pin": data.get("pin", "")} if data.get("pin") else {})
    shell("input keyevent KEYCODE_SLEEP")
    if not _wait(lambda: not _state(shell)[0], 3.0, sleep):
        return Result("lock_failed")
    if not _wait(lambda: _state(shell)[1], LOCK_TIMEOUT_S, sleep):      # 锁屏方式是「无」：熄屏后也不会上锁
        shell("input keyevent KEYCODE_WAKEUP")
        return Result("no_keyguard")
    sleep(0.5)
    res = unlock(shell, root, sleep)
    return Result(res.code)         # 自测本来就是从亮屏开始的：不用调用方再熄屏
