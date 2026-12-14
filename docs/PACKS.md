# 游戏包开发指南

引擎启动时会扫描 `packs/*/flow.yaml`，每个合法目录对应面板里的一个游戏项。最快的上手方式是直接复制 [`packs/example`](../packs/example) 改一份。

## 目录结构

```
packs/<pack_id>/
  flow.yaml        任务分段、步骤、定时计划、预设和面板配置项
  tasks.py         具体执行逻辑、弹窗处理和防误触规则
  templates.yaml   模板匹配配置
  templates/       模板小图 (PNG)
  changelog.yaml   可选，这个游戏包的更新公告
  art/             可选，面板展示用的图标、选项图和卡片背景
```

## flow.yaml 字段

| 字段 | 说明 |
|---|---|
| `game` | 写入 `result.json` 用来区分游戏的标识，确定后不要随意修改 |
| `title` | 面板、通知和日志中展示的游戏名称（一般用官方英文名） |
| `package` | 目标 Android 包名 |
| `day_reset_hour` | 游戏换日时间（GMT+8 小时数），每日去重和续接都按这个时间切日 |
| `segments` | 任务段列表，每项包含 `id`、`name` 和 `steps`（步骤 id 到显示名的映射） |
| `schedule` | 默认定时计划，含 `id`、`time`（北京时间）、`name`、`segments`；留空表示默认不定时 |
| `presets` | 可选，按每日运行次数提供的推荐定时预设（如 `1` / `2` / `4` 次），供玩家在定时页增减次数时套用 |
| `oneshot` | 任务页点「开始」时的执行顺序，也决定自定义定时单轮内各段的先后顺序 |
| `categories` | 任务页分组结构：大类下挂小项，`do` 指向段或 `段.步`，`opts` 关联选项，可用 `tip` 展示常显提醒 |
| `options` | 可配置参数，支持 `bool` / `int` / `choice`（支持文字、短字 `labels` 或自定义图标 `icons`，可用 `groups` 分排显示、`when` 按其他选项联动显隐）/ `text` / `plan`。支持 `help` / `placeholder` 提示；涉及私密信息的选项标 `private: true`（导出配置码时自动排除）；涉及消耗游戏内货币的选项须标 `diamond: true`，且默认值为 `0` 或 `false` |
| `deadline_art` | 可选，指定特定倒计时条目在首页使用的卡片背景图 |

## changelog.yaml（更新公告）

应用和每个游戏包各带一份 `changelog.yaml`。更新后第一次打开面板会弹出「更新公告」，应用的和各游戏包的分开列出；设置 › 更新 › 更新公告 可以重看。

```yaml
- version: "1.0.1"        # 最新的一版写在最上面；游戏包的版本号就是这一条的 version
  date: "2026-12-14"
  added: [新增了什么]      # added / improved / fixed 三栏，哪栏没有就不写
  improved: [优化了什么]
  fixed: [修复了什么]
- version: "1.0.0"
  added: [首个版本]
```

写给玩家看：只写改了什么。玩家上次看到的版本之后的几版都会列出来（最多 5 版）；全新安装不弹。

## tasks.py 约定

引擎通过 `exec` 动态加载 `tasks.py`，模块内不能使用相对导入：

```python
from gamepilot.engine import Engine, HomeLost, SpendBlocked, StepFailed
```

**必须导出**：`PACKAGE`、`HANDLERS`、`go_home(e)`、`restart_game(e)`，具体签名可参考示例包。

**可选导出**：

| 成员 | 说明 |
|---|---|
| `SPEND_GUARD` | 防误触规则字典：`zones`（固定禁区 `(x, y, w, h)` 或带弹窗标题条件的 `(x, y, w, h, title_roi, keyword)`）、`words` / `free`（落点按钮条 OCR 拦截正则及免费豁免正则）、`confirm` / `body_roi` / `body_words`（确认类按钮触发时复核弹窗正文） |
| `INTERRUPTS` | `[(模板名, 说明)]`，`wait` 期间命中即点击关闭的弹窗列表 |
| `clear_popup(e, frame)` | 全局弹窗钩子（如随时弹出的断线重连窗），在点击前、读字前和等待期间自动调用 |
| `BUSY(frame)` | 除内置加载转圈外，游戏特有的网络等待画面判定函数 |
| `check_maintenance(e, frame)` | 点击弹窗前识别停服维护画面，命中时 `raise e.game_maintenance("原因")` |
| `STATUS_SHOTS` | 每轮前后资源及代币数值变化统计配置 |

常用的 `Engine` 方法（参数 `e`）：

| 方法 | 说明 |
|---|---|
| `with e.step("step_id"):` | 标记当前步骤；块内抛出 `StepFailed` 会终止本段并保存故障现场 |
| `e.wants("step_id")` | 检查该步骤在面板任务页是否处于勾选状态 |
| `e.option("opt_id", default)` | 读取面板选项值 |
| `e.see("tpl")` / `e.wait([...], timeout)` | 模板匹配，检查画面或等待指定模板出现（遇到加载画面会自动等待不误点） |
| `e.ocr_text(roi)` / `e.ocr_boxes(roi)` / `e.ocr_ints(roi)` | 区域 OCR，分别返回纯文本、带中心坐标的文本框列表、提取出的整数 |
| `e.ocr_spots([roi, ...])` | 把多个小区域拼图后一次识别，比逐块或整屏 OCR 快很多 |
| `e.tap(x, y, "label")`、`e.dev.swipe(...)`、`e.dev.back()` | 点击（经过防误触检查）、滑动与返回键 |
| `with e.allow_spend("reason"):` | 在玩家面板明确开启的消费步骤中临时放行防误触，离开块后自动恢复拦截 |
| `e.sleep(sec)` | 可被面板停止操作打断的休眠 |
| `e.note("msg", skipped=False)` | 记录步骤结果摘要，展示在面板中 |
| `e.done_today(key)` / `e.mark_today(key)` | 本地按游戏日去重，给游戏内看不出是否已完成的消耗动作防重跑 |
| `e.add_count(key, n)` / `e.counts_today()` | 当日计数累加与读取 |
| `e.note_deadline(...)` / `e.forget_deadline(key)` | 记录或移除游戏内读到的官方活动 / 赛季倒计时 |
| `e.game_maintenance("reason")` | 构造停服维护异常：不触发强制重启与故障包，保留未完成续接并发送通知 |
| `e.log("msg")` | 写入运行日志 |

## 开发注意事项

1. 坐标统一按 2560×1600 基准填写，直接从原图量取即可，引擎运行时会自动按实际虚拟屏分辨率换算。
2. 尽量坚持「先确认当前界面 -> 执行操作 -> 校验结果界面」的写法，少用盲点加固定 `sleep`。
3. 优先依据游戏画面本身的状态（剩余次数、红点、置灰按钮）判断是否需要执行，这样报错续跑或强制重启重试时不会多花体力或次数。
4. 避免在高频循环里跑整屏 OCR。在手机端做一次全屏 OCR 往往要数秒，放进回主页、关弹窗这类高频路径里会让设备发烫且越跑越慢，尽量换小框 `ocr_spots` 或模板匹配。
5. 弹窗按钮刚出现时经常带入场动画，等 0.7 秒左右再点会稳很多；遇到网络加载画面只等不点。
6. 所有点击一律走 `e.tap()`，不要绕过引擎直接调 `e.dev.tap()`，否则不会经过防误触核对。`SpendBlocked` 刻意不是 `StepFailed` 的子类，切勿在 `tasks.py` 里捕获并吞掉它。
7. 不写充值、付费抽卡和商店购买逻辑；涉及消耗游戏内货币的步骤必须做成可选项、默认关闭，并用 `with e.allow_spend("..."):` 精确包裹对应点击（否则会被防误触护栏拦停）。
8. 新增页面适配建议先截一张图放到本地 `tests/fixtures/` 跑通离线单测再接进 `tasks.py`。不要把游戏原图或美术素材提交到公开仓库，避免版权问题。

## 调试

- 每轮运行的日志、步骤首尾截图、报错现场（含触发防误触时的 `spend_blocked.png`）和结果文件都在 `runs/<时间戳>/` 下。
- 首次接入或排查设备画面时，可以先在面板「设置 › 运行 › 连接诊断」跑一遍只读检测。
- PC 上调试单步操作和看图可以用 `uv run python tools/look.py [tap X Y] --wait 秒`。
- 改完 `tasks.py` 需要重启引擎生效；改 `panel.html` 直接刷新面板即可。

## 发布：让玩家在应用里安装和更新

应用自带的游戏包在 `packs/`，玩家在面板里下载的放在 `packs_dl/`；同一个游戏两处都有时用版本号大的那份（版本号＝`changelog.yaml` 最上面一条）。

面板的「＋ 安装游戏」（或 设置 › 更新 › 游戏包）按 `config/update.yaml` 的 `pack_repos` 逐个查仓库的最新 Release：

1. 在 `changelog.yaml` 最上面加一条新版本。
2. 打包：`uv run python tools/make_pack_release.py <游戏包目录> <包 id> <owner/repo> <输出目录> [--min-app N]`，得到 `AutoLabs-pack-<id>-<版本>.zip`、`pack.json` 和发布说明。游戏包用到了引擎的新接口时写 `--min-app <应用 versionCode>`，旧应用不会装它。
3. 在游戏包仓库发布：`gh release create v<版本> <zip> pack.json --title "<名字> <版本>" --notes-file <发布说明>`。tag 必须是 `v<版本>`，不要标 prerelease，zip 和 `pack.json` 都要上传（应用先读 `pack.json`，读不到才去问 GitHub 接口）。

发布说明里的 `pack_id` / `name` / `package` / `color` / `min_app` 和带文件名的 SHA-256 一行是应用要读的，别删。应用只从配置里写的仓库、经 HTTPS 下载，SHA-256 对不上、包里的安装包名或版本号和发布的不一致都不会安装；装上后引擎读不了会退回原来的那份。
