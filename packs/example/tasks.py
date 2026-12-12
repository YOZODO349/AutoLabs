"""示例游戏包：打开系统设置，识别上半屏文字后关闭应用。

tasks.py 需导出以下成员：
  PACKAGE          目标 Android 包名
  HANDLERS         {段 id: 处理函数(e)}；flow.yaml 里未注册处理函数的段会标记为未实现
  go_home(e)       返回主界面；无法返回时抛出 HomeLost，引擎会重启应用重试本段
  restart_game(e)  强停并重新拉起应用回到主界面

可选成员：
  SPEND_GUARD           防误触充值 / 消耗货币拦截规则字典
  INTERRUPTS            [(模板名, 说明)]，wait 期间命中即自动点击关闭
  clear_popup(e, frame) 全局弹窗处理钩子（点击前、读字前与等待期间调用）
  BUSY(frame)           游戏特有的加载动画判定函数
  check_maintenance     点击弹窗前识别停服维护画面的钩子
  STATUS_SHOTS          每轮前后资源及代币数值变化统计配置

所有坐标按 2560x1600 基准编写，引擎负责换算；所有点击请走 e.tap() 以经过防误触检查。本文件经 exec 加载，不能使用相对 import。
"""
from gamepilot.engine import Engine, HomeLost, StepFailed

PACKAGE = "com.android.settings"
TOP_HALF = (0, 0, 2560, 800)


def _texts(e: Engine) -> list[str]:
    return [t for t, _x, _y in e.ocr_boxes(TOP_HALF) if t.strip()]


def go_home(e: Engine) -> None:
    if not e.dev.is_running(PACKAGE):
        raise HomeLost("应用未在运行")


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
        for _ in range(10):
            if _texts(e):
                return
            e.sleep(1)
        raise StepFailed("应用已启动，但超时未识别到屏幕文字")


def look(e: Engine) -> None:
    if e.wants("read"):
        with e.step("read"):
            words = _texts(e)
            e.note(f"{e.option('greeting', '你好')}，上半屏识别到 {len(words)} 段文字：{'、'.join(words[:5])}")
    with e.step("close"):
        e.dev.stop_app(PACKAGE)


HANDLERS = {"boot": boot, "look": look}
INTERRUPTS: list[tuple[str, str]] = []
