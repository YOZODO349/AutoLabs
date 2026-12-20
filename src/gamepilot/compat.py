"""手机后台屏幕自测。仅向新建屏上、带有预期标记的自测 Activity 发送输入。"""
import json
import re
import time

from .device.adb import DeviceError

PROFILES = {"standard": (1920, 1200, 300), "eco": (1280, 800, 200)}
POINTS = ((5, 5), (1, 1), (9, 1), (9, 9), (1, 9))
COMPONENT = "com.gamepilot.app/.DisplayTestActivity"


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, data):
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def profile(root):
    key = read_json(root / "config/display.json").get("profile")
    if key == "eco" and read_json(root / "runs/display-test.json").get("eco-light", {}).get("ok"):
        return "eco"
    return "standard"


def eco_enabled(dev):
    return bool(dev.direct and dev.virtual_display and dev.virtual_display["width"] == PROFILES["eco"][0])


def configure(dev, key):
    if dev.direct and dev.virtual_display:
        w, h, dpi = PROFILES[key]
        dev.virtual_display = dict(width=w, height=h, dpi=dpi)


def parse_display(text, display):
    # Ignore physical display entries and modes advertised in supportedModes.
    for line in sorted(text.splitlines(), key=lambda s: "mOverrideDisplayInfo=" not in s):
        if "DisplayInfo{" not in line or not re.search(rf"\bdisplayId[= ]+{display}\b", line):
            continue
        info = {}
        for name, pattern in (("group", r"displayGroupId[= ]+(\d+)"),
                              ("rotation", r"rotation[= ]+(\d+)"),
                              ("width", r"real (\d+) x"), ("height", r"real \d+ x (\d+)")):
            match = re.search(pattern, line)
            if match:
                info[name] = int(match[1])
        if info:
            return info
    return {}


def inspect(dev):
    return parse_display(dev.shell("dumpsys display | grep 'DisplayInfo{'", check=False), dev.display)


def check_size(vd, width, height):
    if (width, height) != (vd["width"], vd["height"]):
        raise DeviceError(f"后台实际画面 {width}×{height} 与请求的 {vd['width']}×{vd['height']} 不符，已停止操作")


def is_target(dev, display):
    if display is None or display <= 0 or dev.display != display:
        return False
    text = dev.shell("dumpsys activity activities | grep -E '^Display #|topResumedActivity'", check=False)
    block = re.search(rf"^Display #{display}\b.*?(?=^Display #|\Z)", text, re.M | re.S)
    return bool(block and re.search(
        r"topResumedActivity=.*? com\.gamepilot\.app/(?:com\.gamepilot\.app)?\.DisplayTestActivity\b",
        block[0]))


def marker(frame, count, point):
    h, w = frame.shape[:2]
    def matches(x, y, bgr):
        return all(abs(float(a) - b) < 14 for a, b in zip(
            frame[y-3:y+4, x-3:x+4].mean(axis=(0, 1)), bgr))
    if not matches(w // 4, h // 4, (200, 40 + count * 30, 230)):
        return False
    if point and not matches(w * point[0] // 10, h * point[1] // 10, (110, 235, 30)):
        raise DeviceError("测试页收到了点击，但落点偏移，请检查系统缩放和屏幕方向")
    return True


def wait_frame(stream, vd, count, point=None):
    deadline = time.monotonic() + (4 if count else 10)
    while time.monotonic() < deadline:
        if not stream.alive():
            raise DeviceError("后台画面流已断开")
        img, _ = stream.latest()
        if img is not None:
            check_size(vd, img.shape[1], img.shape[0])
            if marker(img, count, point):
                return
        time.sleep(.08)
    raise DeviceError("未收到点击回显，请检查输入权限、锁屏或画面流" if count else "测试页未出图，请检查应用版本和后台屏幕权限")


def state(dev):
    out = dev.shell("dumpsys power | grep -m1 mWakefulness=; dumpsys window | grep -m1 isKeyguardShowing=", check=False)
    awake = re.search(r"mWakefulness=(\w+)", out)
    locked = re.search(r"isKeyguardShowing=(true|false)", out)
    return (awake[1] if awake else None, locked[1] if locked else None)


def black_passed(root, key):
    result = read_json(root / "runs/display-test.json").get(key + "-black")
    return isinstance(result, dict) and result.get("ok") is True and result.get("hits") == 5


def black_enabled(root, key):
    return read_json(root / "config/blackout.json").get("profile") == key and black_passed(root, key)


def run(engine, root, dark=False, *, black=False):
    dev = engine.dev
    vd = dev.virtual_display
    requested = "eco" if eco_enabled(dev) else "standard"
    result = dict(at=time.time(), profile=requested, dark=dark, hits=0, ok=False,
                  requested=vd, display={}, before=None, after=None)
    slept = False
    panel = None
    try:
        if not dev.direct or not vd:
            raise DeviceError("仅支持手机后台模式")
        engine.release_device()
        engine.ensure_device()
        display, stream = dev.display, engine.stream
        if not display or display < 0:
            raise DeviceError("未取得独立后台屏幕，已取消测试")
        result["model"] = dev.shell("getprop ro.product.model").strip()[:60]
        result["sdk"] = dev.shell("getprop ro.build.version.sdk").strip()[:4]
        result["display"] = info = inspect(dev)
        if "width" in info and "height" in info:
            check_size(vd, info["width"], info["height"])
        if info.get("rotation", 0) != 0:
            raise DeviceError("后台屏幕发生旋转，已取消点击")
        if state(dev) != ("Awake", "false"):
            raise DeviceError("请先亮屏并解锁，再开始自测")
        dev.shell(f"am start --display {display} -n {COMPONENT} --ei target {display}", check=False)
        wait_frame(stream, vd, 0)
        if black:
            from .blackout import Panel
            if not is_target(dev, display):
                raise DeviceError("无法确认后台测试页")
            panel = Panel(test=True)
            panel.start()
            time.sleep(1.5)
        elif dark:
            if not is_target(dev, display):
                raise DeviceError("无法确认后台测试页")
            slept = True
            dev.sleep_screen()
            time.sleep(2)
        result["before"] = state(dev)
        for n, (x, y) in enumerate(POINTS):
            if panel:
                panel.check()
            power = state(dev)
            if power != result["before"] or (power[0] not in ("Asleep", "Dozing") if dark
                                              else power != ("Awake", "false")):
                raise DeviceError("亮屏或锁屏状态不符合测试条件，请重新测试")
            # Deliberately bypass automatic wake-up on this isolated test display only.
            px = dev._px(dev.width * x // 10, dev.height * y // 10)
            if not is_target(dev, display) or not stream.alive():
                raise DeviceError("后台测试页已离开或无法确认，已停止点击")
            dev.shell(f"input -d {display} tap {px}")
            wait_frame(stream, vd, n + 1, (x, y))
            result["hits"] += 1
        if panel:
            panel.check()
        result["frames"] = stream.frames
        result["after"] = state(dev)
        if result["after"] != result["before"]:
            raise DeviceError("测试期间屏幕状态改变，结果未确认")
        result.update(ok=True, message="五个位置均收到点击，画面回显正常")
    except (RuntimeError, OSError) as exc:
        msg = str(exc)
        result["message"] = (msg if isinstance(exc, DeviceError) and not msg.startswith("adb ")
                             else "后台屏幕连接失败，请检查 Shizuku 和显示权限")
    finally:
        try:
            if panel:
                panel.finish(show=True)
            if slept:
                dev.shell("input keyevent KEYCODE_WAKEUP", check=False)
        finally:
            engine.release_device(restore_audio=False)
    path = root / "runs/display-test.json"
    history = read_json(path)
    history[result["profile"] + ("-black" if black else "-dark" if dark else "-light")] = result
    if not dark and not result["ok"] and read_json(root / "config/blackout.json").get("profile") == requested:
        save(root / "config/blackout.json", {})
    # A failed retest must not silently re-enable eco later without the user applying it again.
    if not dark and not black and requested == "eco" and not result["ok"] and profile(root) == "eco":
        save(root / "config/display.json", {"profile": "standard"})
        result["message"] += "。已恢复标准档"
    save(path, history)
    return result


class FrameGuard:
    """A still page may be valid indefinitely. Confirm departure twice, without using old pixels meanwhile."""
    def __init__(self):
        self.checked_at = -1.0
        self.invalid = False

    def check(self, stream, age, dev, package):
        if not stream.alive() or self.invalid:
            raise DeviceError("后台画面已失效，停止操作")
        now = time.monotonic()
        if age < 2 or now - self.checked_at < 1:
            return
        count = stream.frames
        self.checked_at = now
        for attempt in range(2):
            owner = dev.foreground_package()
            if owner == package or (not owner and dev.is_running(package)):
                return
            if not attempt:
                time.sleep(.5)
            if stream.frames != count:
                return
        self.invalid = True
        raise DeviceError("画面停滞且游戏已离开后台屏幕，停止操作")
