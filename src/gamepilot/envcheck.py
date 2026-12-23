"""手机上「到点能不能自己跑起来」的环境检查（用户 2026-12-11，学 MaaEnd 定时页的「调度环境检查」）。

引擎在手机上是 shell 身份，查和修都直接用 shell 命令，不用改 App：
  - Shizuku 服务在不在：掉了 App 就拉不起引擎（小米插拔线、重启都会掉）。修＝shell 身份直接跑 Shizuku 自带的启动器。
  - 电池白名单：不在里面，系统会把 App 的前台服务和闹钟推迟甚至停掉。修＝dumpsys deviceidle whitelist +包名。
  - 精确闹钟：没有就到点被系统往后拖。修＝appops 放行 SCHEDULE_EXACT_ALARM。
  - 通知：关了就看不到常驻通知、停服维护和失败提醒。修＝pm grant + appops；整个 App 的通知被关时只能去系统设置。
  - 锁屏密码：小米熄屏 / 锁屏时点击送不进后台屏幕，程序会自己亮屏划开，设了密码就要在「唤醒解锁」里填数字 PIN（unlock.py）；
    没填、或 PIN 连着被拒停用了才算有问题。修＝跳到「唤醒解锁」那张卡。
  - 锁屏时 USB 重置（2026-12-12 真机实测）：设了锁屏密码后，系统里若记着「解锁后 USB 用 MTP」（dumpsys usb 的
    screen_unlocked_functions），每次上锁 / 解锁都会改 USB 配置，adbd 跟着重启，Shizuku 和引擎一起被结束。
    修＝`svc usb setScreenUnlockedFunctions`（不带参数＝关掉这个功能）。没设密码时系统不做这件事，不报。
每项 {id, name, ok, why, fix}；fix 是按钮上的字，空＝没有一键修。电脑上（不是 shell 身份）不查。
"""
from __future__ import annotations

from typing import Callable

APP = "com.gamepilot.app"
SHIZUKU = "moe.shizuku.privileged.api"
Shell = Callable[[str], str]

# 一次 shell 把要看的都打出来，各段用 ##名字## 隔开（手机上一次 shell 约 50 毫秒，分五次就慢了）
_PROBE = (f"echo '##shizuku##'; ps -A -o NAME | grep -x shizuku_server; "
          f"echo '##idle##'; dumpsys deviceidle whitelist | grep ',{APP},'; "
          f"echo '##pkg##'; dumpsys package {APP} | grep -E 'POST_NOTIFICATIONS|USE_EXACT_ALARM|SCHEDULE_EXACT_ALARM'; "
          f"echo '##alarm##'; cmd appops get {APP} SCHEDULE_EXACT_ALARM; "
          f"echo '##notif##'; dumpsys notification | grep 'AppSettings: {APP} '; "
          f"echo '##lock##'; locksettings verify 2>&1 | head -1; "
          f"echo '##usb##'; dumpsys usb | grep -m1 screen_unlocked_functions=")


def _sections(out: str) -> dict[str, str]:
    parts, cur = {}, ""
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("##") and s.endswith("##") and len(s) > 4:
            cur = s.strip("#")
            parts[cur] = ""
        elif cur:
            parts[cur] += line + "\n"
    return parts


def checks(shell: Shell, pin: dict | None = None) -> list[dict]:
    """pin：unlock.status() 的 {has_pin, blocked}。"""
    pin = pin or {}
    p = _sections(shell(_PROBE))
    no_lock = "verified successfully" in p.get("lock", "")
    usb_resets = p.get("usb", "").split("=")[-1].strip().upper() not in ("", "NONE")
    pkg, alarm, notif = p.get("pkg", ""), p.get("alarm", ""), p.get("notif", "")
    exact = "USE_EXACT_ALARM: granted=true" in pkg or "SCHEDULE_EXACT_ALARM: granted=true" in pkg or ": allow" in alarm
    notif_perm = "POST_NOTIFICATIONS: granted=true" in pkg
    notif_off = "importance=NONE" in notif
    return [
        {"id": "shizuku", "name": "Shizuku 未运行", "ok": "shizuku_server" in p.get("shizuku", ""),
         "why": "引擎停了以后 App 拉不起来；插拔数据线、手机重启后都要重新启动它", "fix": "启动"},
        {"id": "battery", "name": "未加入电池白名单", "ok": f",{APP}," in p.get("idle", ""),
         "why": "系统可能推迟或停掉后台服务，到点不跑", "fix": "去修复"},
        {"id": "alarm", "name": "不允许精确闹钟", "ok": exact,
         "why": "到点时间可能被系统往后拖", "fix": "去修复"},
        {"id": "notify", "name": "通知已关闭", "ok": notif_perm and not notif_off,
         "why": "看不到常驻通知，也收不到停服维护、失败提醒", "fix": "去设置" if notif_off else "去修复"},
        {"id": "lock", "name": "PIN 已停用" if pin.get("blocked") else "设置了锁屏密码",
         "ok": no_lock or (bool(pin.get("has_pin")) and not pin.get("blocked")),
         "why": "PIN 连着几次没解开，为免手机被锁定已停用；重新保存 PIN 或自测通过后恢复" if pin.get("blocked")
         else "熄屏或锁屏时程序划不开锁屏，到点会点不进游戏；在下面「唤醒解锁」里填上数字 PIN", "fix": "去填写"},
        {"id": "usb", "name": "锁屏时 USB 会重置", "ok": no_lock or not usb_resets,
         "why": "设了锁屏密码后，每次上锁 / 解锁系统都会切换 USB 模式，Shizuku 和引擎会被一起结束", "fix": "去修复"},
    ]


def fix(shell: Shell, item: str) -> str:
    """修一项，返回给玩家看的一句话。打开系统设置的那几项是在手机屏幕上弹出设置页。"""
    if item == "shizuku":
        shell('case "$(getprop ro.product.cpu.abi)" in x86_64) arch=x86_64;; arm64-v8a) arch=arm64;; *) exit 1;; esac; '
              f'"$(dirname $(pm path {SHIZUKU} | head -1 | cut -d: -f2))/lib/$arch/libshizuku.so" >/dev/null 2>&1')
        return "已发出启动命令，几秒后再看"
    if item == "battery":
        shell(f"dumpsys deviceidle whitelist +{APP} >/dev/null; cmd appops set {APP} RUN_ANY_IN_BACKGROUND allow")
        return "已加入电池白名单"
    if item == "alarm":
        shell(f"cmd appops set {APP} SCHEDULE_EXACT_ALARM allow")
        return "已允许精确闹钟"
    if item == "notify":
        shell(f"pm grant {APP} android.permission.POST_NOTIFICATIONS; cmd appops set {APP} POST_NOTIFICATION allow")
        if "importance=NONE" not in shell(f"dumpsys notification | grep 'AppSettings: {APP} '"):
            return "已打开通知"
        shell(f"am start -a android.settings.APP_NOTIFICATION_SETTINGS --es android.provider.extra.APP_PACKAGE {APP} >/dev/null")
        return "已打开通知设置，请把「允许通知」打开"
    if item == "usb":
        shell("svc usb setScreenUnlockedFunctions")
        return "已关掉「解锁后切换 USB 模式」"
    if item == "lock":
        return "在下面「唤醒解锁」里填上数字 PIN"
    raise ValueError("没有这一项")
