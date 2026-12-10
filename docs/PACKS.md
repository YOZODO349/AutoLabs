# 写一个游戏包

游戏包 = `packs/<名字>/` 目录。引擎启动时扫 `packs/*/flow.yaml`，每个目录在面板的游戏切换器里是一项。
最小的例子是 [`packs/example`](../packs/example)，建议从它复制。

## 文件

```
packs/<名字>/
  flow.yaml        段、步、定时、面板选项（面板完全照它显示）
  tasks.py         每一段怎么做
  templates.yaml   模板清单
  templates/       模板小图（png）
  art/             可选：面板上显示的图标、活动图
```

## flow.yaml

| 键 | 说明 |
|---|---|
| `game` | 存进每轮 result.json 认游戏用的名字，定了就别改 |
| `title` | 面板上显示的名字 |
| `package` | 安卓包名 |
| `day_reset_hour` | 游戏每天几点换日（GMT+8）。「今天做过没有」、续接都按游戏日算 |
| `segments` | 段的列表，每段有 `id`、`name`、`steps`（步 id → 说明） |
| `schedule` | 每天的定时登录：`id`、`time`（北京时间）、`name`、`segments`。留空 = 不定时 |
| `oneshot` | 手动模式「一键做完今天」的段顺序 |
| `categories` | 面板「配置」栏：大类 → 小项，小项的 `do` 指向段或「段.步」，`opts` 指向选项 |
| `options` | 选项：`type` 可以是 `bool` / `int` / `choice` / `text` / `plan`；会花游戏内货币的写 `diamond: true`，**默认值必须是 0 / 关** |

## tasks.py

由引擎 `exec` 加载，是独立模块，不能相对 import：

```python
from gamepilot.engine import Engine, HomeLost, StepFailed
```

必须有 `PACKAGE`、`HANDLERS`、`go_home(e)`、`restart_game(e)`，见示例包开头的说明。

常用的引擎能力（`e` 是 `Engine`）：

| 调用 | 作用 |
|---|---|
| `with e.step("步id"):` | 标记正在做哪一步；里面抛 `StepFailed` = 这一步失败、存故障包 |
| `e.wants("步id")` | 面板里这一项勾没勾 |
| `e.option("id", 默认)` | 读面板选项 |
| `e.see("模板名")` / `e.wait([...], timeout)` | 模板匹配：现在有没有 / 等它出现（转圈时只等不点） |
| `e.ocr_text(roi)` / `e.ocr_boxes(roi)` / `e.ocr_ints(roi)` | 文字识别：整段文字 / 每块文字和中心坐标 / 数字 |
| `e.ocr_spots([roi, ...])` | 几小块拼起来认一次，比认大框快得多 |
| `e.tap(x, y, "说明")`、`e.dev.swipe(...)`、`e.dev.back()` | 点、滑、返回键 |
| `e.sleep(秒)` | 等待（能被「停止」打断） |
| `e.note("文字", skipped=False)` | 这一步的结果，显示在面板上 |
| `e.done_today(key)` / `e.mark_today(key)` | 游戏里没有「今天已做」标记的消耗性动作，用它防重复 |
| `e.add_count(key, n)` / `e.counts_today()` | 今天做了几次 |
| `e.log("文字")` | 写日志 |

## 写流程的规矩

1. **坐标按 2560×1600 写**，从原图上量，不要按缩略图估。引擎会换算到实际屏幕。
2. **识别 → 操作 → 再识别**：点之前认出自己在哪一页，点之后认出到了目标页才算。不要「点一下、睡 3 秒、假设到了」。
3. **靠游戏里的状态判断做没做**（剩余次数、红点、按钮灰不灰），这样重跑、续接、强制重启后重做整段都不会多花。
4. **别在循环里认整屏**：手机上认一次整屏要几秒，放在「回主页 / 关弹窗」这种每圈都跑的地方手机会发烫。
5. 弹窗按钮刚出现时常在滑动，等 0.7 秒再点；网络转圈时只等不点。
6. 充值、付费抽卡、商店购买一律不做。会花游戏内货币的步骤必须有选项，默认关。
7. 新画面先存一张截图到 `tests/fixtures/`，写离线测试，再接进 `tasks.py`。
   **公开仓库里不要提交游戏截图和美术资源**（版权），这类测试放在你自己的私有仓库里。

## 调试

- 每一轮的记录在 `runs/<开跑时刻>/`：`run.log`、每步首尾截图 `frames/`、故障包 `fault_*.png/.json`、`result.json`。
- 电脑上单步看画面：`uv run python tools/look.py [tap X Y] --wait 秒`。
- 改了 `tasks.py` 要重启引擎；`panel.html` 每次请求都现读，刷新页面就行。
