"""示例游戏包：打开系统「设置」，读一眼屏幕上的字，关掉。

一个游戏包的 tasks.py 要提供：
  PACKAGE      游戏的包名
  HANDLERS     {段 id: 函数(e)}；flow.yaml 里有、这里没有的段在面板上显示「未实现」
  go_home(e)   从任何页面回到主页（回不去就抛 HomeLost，引擎会强制重启游戏再重做这一段）
  restart_game(e)  杀掉游戏重新打开并回到主页
可选：
  INTERRUPTS   [(模板名, 说明)]：等待画面时随时出现就点掉的弹窗（模板写在 templates.yaml）
  STATUS_SHOTS 每轮前后要截图对比的地方

坐标一律按 2560x1600 写，引擎会换算到实际的屏幕。本文件由引擎 exec 加载，不能用相对 import。
"""
from gamepilot.engine import Engine, HomeLost, StepFailed

PACKAGE = "com.android.settings"
TOP_HALF = (0, 0, 2560, 800)


def _texts(e: Engine) -> list[str]:
    return [t for t, _x, _y in e.ocr_boxes(TOP_HALF) if t.strip()]


def go_home(e: Engine) -> None:
    if not e.dev.is_running(PACKAGE):
        raise HomeLost("应用没在运行")


def restart_game(e: Engine) -> None:
    e.dev.stop_app(PACKAGE)
    e.sleep(1)
    e.dev.start_app(PACKAGE)
    e.sleep(3)


def boot(e: Engine) -> None:
    with e.step("launch"):
        if not e.dev.is_running(PACKAGE):
            e.dev.start_app(PACKAGE)
        e.sleep(3)
    with e.step("ready"):
        for _ in range(10):                 # 每一步都先看到画面再往下走，不靠死等
            if _texts(e):
                return
            e.sleep(1)
        raise StepFailed("打开了应用，但屏幕上一直读不到字")


def look(e: Engine) -> None:
    if e.wants("read"):                     # 面板「配置」栏里关掉这一项，这一步就跳过
        with e.step("read"):
            words = _texts(e)
            e.note(f"{e.option('greeting', '你好')}，屏幕上半部分读到 {len(words)} 段文字：{'、'.join(words[:5])}")
    with e.step("close"):
        e.dev.stop_app(PACKAGE)


HANDLERS = {"boot": boot, "look": look}
INTERRUPTS: list[tuple[str, str]] = []
