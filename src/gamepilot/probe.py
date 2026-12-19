"""连接诊断（用户 2026-12-13，学 cherrytale-auto 的 probe）：第一次用之前先看一眼「连得上、看得见、认得出字」，全程只读。

做四件事，一下都不点：
  1. 连设备、开视频流（手机上是新建后台屏幕）；
  2. 看游戏装没装；
  3. 拿一帧游戏画面：后台屏幕上本来就有画面就直接用；没有就把游戏开起来等画面出来（启动游戏用的是系统命令，不是点击；
     手机锁着时和到点开跑一样先亮屏解锁，诊断完再熄屏）；
  4. 对这一帧认一次整屏的字，数认出了几段中文。
是这里开的游戏，诊断完会关掉（手机上连后台屏幕一起收掉）。结果存 runs/probe_<游戏>.json，缩小的截图存 runs/probe_<游戏>.jpg（只留在本机给排查用，面板不显示游戏画面）。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import cv2
import numpy as np

from .device.adb import DeviceError, DeviceLocked

PICTURE_WAIT_S = 60        # 开游戏后等画面出来
TEXT_WAIT_S = 60           # 有画面后等能认出够多的中文（开场画面上常常没有字）
ENOUGH_TEXTS = 4           # 刚开的游戏：认出这么多段中文才算看清了（真机 2026-12-13：开场商标只认出「工」「实室」两段）
_CJK = re.compile(r"[\u4e00-\u9fff]")


def has_picture(frame: np.ndarray | None) -> bool:
    """不是黑屏。空的后台屏幕给的是全黑；游戏的加载页可以是一整片深色（真机 2026-12-13），也算有画面。"""
    return frame is not None and float(frame.mean()) > 6


def chinese_texts(boxes) -> list[str]:
    return [t for t, _x, _y in boxes if _CJK.search(t)]


def result_file(root: Path, pack: str) -> Path:
    return root / "runs" / f"probe_{pack}.json"


def last(root: Path, pack: str) -> dict | None:
    try:
        return json.loads(result_file(root, pack).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def run(engine, root: Path, sleep=time.sleep) -> dict:
    """做一次诊断，返回 {at, ok, items: [{name, ok, detail}], shot}。有任务在跑时别调（调的地方先挡）。"""
    pack, pkg = engine.pack_dir.name, engine.tasks.PACKAGE
    items: list[dict] = []
    started = False

    def add(name: str, ok: bool, detail: str) -> bool:
        items.append({"name": name, "ok": ok, "detail": detail})
        engine.log(f"连接诊断：{name} {'正常' if ok else '有问题'}（{detail}）", "info" if ok else "warn")
        return ok

    frame = None
    try:
        try:
            engine.ensure_device()
            vd = engine.dev.virtual_display
            screen = (f"后台屏幕 {vd['width']}×{vd['height']}" if vd
                      else f"屏幕 {engine.dev.width}×{engine.dev.height}")
            add("连接设备", True, f"{engine.dev_word}已连上，{screen}")
        except (DeviceError, RuntimeError, OSError) as e:
            add("连接设备", False, f"连不上：{e}")
            return _finish(engine, root, pack, items, None)
        installed = engine.dev.is_installed(pkg)
        if not add("游戏已安装", installed, engine.game_title if installed else f"{engine.dev_word}上没装 {engine.game_title}"):
            return _finish(engine, root, pack, items, None)

        frame = engine.frame()
        if not has_picture(frame):
            if engine.dev.virtual_display and engine.dev.is_running(pkg) and engine.dev.foreground_package() != pkg:
                add("抓取游戏画面", False, f"游戏正开在{engine.dev_word}自己的屏幕上，先把它关掉再诊断（诊断不会替你关）")
                return _finish(engine, root, pack, items, None)
            if engine.dev.unlock_for_input and engine.dev.display is not None:
                # 和到点开跑时一样先亮屏解锁（真机 2026-12-13：手机锁着时游戏停在开场商标那一页不往下走）
                try:
                    engine.dev.locked_out, engine.dev._unlock_checked = "", 0.0
                    engine.dev.keep_unlocked()
                except DeviceLocked as e:
                    add("亮屏解锁", False, str(e))
                    return _finish(engine, root, pack, items, None)
            engine.dev.start_app(pkg)
            started = True
            t0 = time.monotonic()
            while not has_picture(frame) and time.monotonic() - t0 < PICTURE_WAIT_S:
                sleep(1)
                frame = engine.frame()
        if not add("抓取游戏画面", has_picture(frame),
                   f"识别用画面 {frame.shape[1]}×{frame.shape[0]}" + ("（刚替你把游戏开起来）" if started else "")
                   if has_picture(frame) else f"等了 {PICTURE_WAIT_S} 秒，后台屏幕上一直是黑的"):
            return _finish(engine, root, pack, items, None)

        t0 = time.monotonic()
        while True:
            t1 = time.monotonic()
            found = chinese_texts(engine.ocr_boxes((0, 0, frame.shape[1], frame.shape[0]), frame))
            cost = time.monotonic() - t1
            if len(found) >= ENOUGH_TEXTS or not started or time.monotonic() - t0 > TEXT_WAIT_S:
                break
            sleep(3)                                   # 刚开游戏：开场画面上只有商标那一两个字，等到字多的那一页（公告 / 标题页）
            frame = engine.frame()
        sample = "、".join(t[:8] for t in found[:4])
        add("识别中文", bool(found), f"认出 {len(found)} 段，如「{sample}」，用时 {cost:.1f} 秒" if found
            else "画面上一段中文都没认出来（画面太糊，或正停在没有字的页面，换个页面再试）")
        return _finish(engine, root, pack, items, frame)
    except (DeviceError, RuntimeError, OSError) as e:
        add("诊断中断", False, f"{type(e).__name__}: {e}")
        return _finish(engine, root, pack, items, frame)
    finally:
        if started:
            try:
                engine.dev.stop_app(pkg)
                if engine.dev.virtual_display:
                    engine.release_device()
                if engine.dev.woke_for_input:           # 为了诊断点亮过手机屏幕：关回去（会重新锁屏）
                    engine.dev.woke_for_input = False
                    engine.dev.sleep_screen()
            except (DeviceError, RuntimeError, OSError) as e:
                engine.log(f"连接诊断：收尾没成功：{e}", "warn")


def _finish(engine, root: Path, pack: str, items: list[dict], frame: np.ndarray | None) -> dict:
    shot = False
    out = result_file(root, pack)
    out.parent.mkdir(exist_ok=True)
    if has_picture(frame):
        small = cv2.resize(frame, (854, round(frame.shape[0] * 854 / frame.shape[1])), interpolation=cv2.INTER_AREA)
        cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tofile(str(out.with_suffix(".jpg")))
        shot = True
    res = {"at": time.time(), "ok": all(i["ok"] for i in items), "items": items, "shot": shot}
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res
