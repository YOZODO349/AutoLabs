# 游戏包开发指南

引擎启动时会扫描 `packs/*/flow.yaml`，每个合法目录对应面板里的一个游戏项。最快的上手方式是直接复制 [`packs/example`](../packs/example) 改一份。

## 目录结构

```
packs/<pack_id>/
  flow.yaml        任务分段、步骤、定时计划和面板配置项
  tasks.py         具体执行逻辑
  templates.yaml   模板匹配配置
  templates/       模板小图 (PNG)
  art/             可选，面板展示用的图标和卡片背景
```

## flow.yaml 字段

| 字段 | 说明 |
|---|---|
| `game` | 写入 `result.json` 用来区分游戏的标识，确定后不要随意修改 |
| `title` | 面板上展示的名称 |
| `package` | 目标 Android 包名 |
| `day_reset_hour` | 游戏换日时间（GMT+8 小时数），每日去重和续接都按这个时间切日 |
| `segments` | 任务段列表，每项包含 `id`、`name` 和 `steps`（步骤 id 到显示名的映射） |
| `schedule` | 默认定时计划，含 `id`、`time`（北京时间）、`name`、`segments`；留空表示默认不定时 |
| `oneshot` | 手动模式下按顺序执行的段列表 |
| `categories` | 任务页分组结构：大类下挂小项，`do` 指向段或 `段.步`，`opts` 关联下方选项 |
| `options` | 可配置参数，支持 `bool` / `int` / `choice` / `text` / `plan`。涉及消耗游戏内货币的选项需要标记 `diamond: true`，且默认值必须为 `0` 或 `false` |

## tasks.py 约定

引擎通过 `exec` 动态加载 `tasks.py`，模块内不能使用相对导入：

```python
from gamepilot.engine import Engine, HomeLost, StepFailed
```

文件里至少要定义 `PACKAGE`、`HANDLERS`、`go_home(e)` 和 `restart_game(e)`，具体签名可以参考示例包。

常用的 `Engine` 方法（参数 `e`）：

| 方法 | 说明 |
|---|---|
| `with e.step("step_id"):` | 标记当前步骤；块内抛出 `StepFailed` 会终止本段并保存故障现场 |
| `e.wants("step_id")` | 检查该步骤在面板任务页是否处于勾选状态 |
| `e.option("opt_id", default)` | 读取面板选项值 |
| `e.see("tpl")` / `e.wait([...], timeout)` | 模板匹配，检查画面或等待指定模板出现（遇到加载转圈会自动等待不误点） |
| `e.ocr_text(roi)` / `e.ocr_boxes(roi)` / `e.ocr_ints(roi)` | 区域 OCR，分别返回纯文本、带中心坐标的文本框列表、提取出的整数 |
| `e.ocr_spots([roi, ...])` | 把多个小区域拼图后一次识别，比逐块或整屏 OCR 快很多 |
| `e.tap(x, y, "label")`、`e.dev.swipe(...)`、`e.dev.back()` | 点击、滑动与返回键 |
| `e.sleep(sec)` | 可被面板停止操作打断的休眠 |
| `e.note("msg", skipped=False)` | 记录步骤结果摘要，展示在面板中 |
| `e.done_today(key)` / `e.mark_today(key)` | 本地按游戏日去重，给游戏内看不出是否已完成的消耗动作防重跑 |
| `e.add_count(key, n)` / `e.counts_today()` | 当日计数累加与读取 |
| `e.log("msg")` | 写入运行日志 |

## 开发注意事项

1. 坐标统一按 2560×1600 基准填写，直接从原图量取即可，引擎运行时会自动按实际虚拟屏分辨率换算。
2. 尽量坚持 先确认当前界面 -> 执行操作 -> 校验结果界面 的写法，少用盲点加固定 `sleep`。
3. 优先依据游戏画面本身的状态（剩余次数、红点、置灰按钮）判断是否需要执行，这样报错续跑或强制重启重试时不会多花体力或次数。
4. 避免在高频循环里跑整屏 OCR。在手机端做一次全屏 OCR 往往要几秒钟，放进回主页、关弹窗这类路径里会让设备发烫并且越跑越慢，尽量换小框 `ocr_spots` 或模板匹配。
5. 弹窗按钮刚出现时经常带入场动画，稍微等 0.7 秒左右再点会稳很多；遇到网络转圈只等不点。
6. 不写充值、付费抽卡和商店购买逻辑；涉及花费游戏内货币的步骤必须做成可选项且默认关闭。
7. 新增页面适配建议先截一张图放到本地 `tests/fixtures/` 跑通离线单测再接进 `tasks.py`。注意不要把游戏原图或美术素材提交到公开仓库，避免版权问题。

## 调试

- 每轮运行的日志、步骤首尾截图、报错现场和结果文件都在 `runs/<时间戳>/` 下。
- PC 上调试单步操作和看图可以用 `uv run python tools/look.py [tap X Y] --wait 秒`。
- 改完 `tasks.py` 需要重启引擎生效；改 `panel.html` 直接刷新面板即可。
