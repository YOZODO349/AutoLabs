<p align="center">
  <img alt="AutoLabs Logo" src="./docs/images/logo.png" width="220" height="220" />
</p>

<div align="center">

# AutoLabs

_Android 端本地手游日常自动化集成应用_

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Android](https://img.shields.io/badge/Android-11%2B%20arm64-3DDC84?logo=android&logoColor=white)](android/README.md)
[![OpenCV](https://img.shields.io/badge/OpenCV-Vision-5C3EE8?logo=opencv&logoColor=white)](https://opencv.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Panel-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License](https://img.shields.io/badge/License-AGPL--3.0-D96B27)](LICENSE)
[![Status](https://img.shields.io/badge/Status-Testing-C68B17)](#使用说明与免责)

Powered by [OpenCV](https://opencv.org/) · [RapidOCR](https://github.com/RapidAI/RapidOCR) · [scrcpy](https://github.com/Genymobile/scrcpy) · [Shizuku](https://shizuku.rikka.app/) · [FastAPI](https://fastapi.tiangolo.com/)

免 root · 无需连电脑 · 手机后台运行 · 模拟器前台运行 · 独立游戏包扩展

[目前已收录的游戏](#目前已收录的游戏) | [实现方式](#实现方式) | [手机端安装与配置](#手机端安装与配置) | [使用手册](docs/MANUAL.md) | [常见问题](docs/FAQ.md) | [游戏包开发指南](docs/PACKS.md) | [Android 构建](android/README.md)

**遇到问题？** 在 QQ 搜索群号 **1063614733** 加入 AutoLabs 反馈群，或[提交 GitHub Issue](https://github.com/YOZODO349/AutoLabs/issues/new/choose)。

反馈时请说明 AutoLabs 版本、游戏、手机型号或模拟器版本，以及卡在哪一步。分享截图或故障包前，请先遮住 UID、昵称等个人信息。

</div>

---

AutoLabs 安卓版在 ARM64 手机或平板的后台虚拟屏执行日常任务。电脑用户请使用 [Windows 电脑版](https://github.com/YOZODO349/AutoLabs/releases/tag/pc-v0.16) 连接雷电或 MuMu。模拟器内的 x86_64 APK 已于 0.1.15 停止更新。

### 任务完成后

- 安卓 0.1.27 起，在「设置 › 运行」打开「任务完成后关闭游戏」。默认关闭。任务成功完成后只关闭本轮游戏，AutoLabs 继续等待定时任务。屏幕四周太亮时，可在「设置 › 外观」关闭「运行时边缘光效」。
- Windows 0.16 测试版在「并发上限」下方选择「保持运行」「关闭游戏」或「关闭游戏并退出 AutoLabs」。最后一项需要关闭所有每日定时。全部实例成功后退出助手，保留模拟器。
- 仅启动、手动停止或任务失败时，不会自动关闭本轮游戏。

## 使用说明与免责

> [!WARNING]
> - **封号风险**：使用自动化工具通常违反游戏服务条款，请自行评估并承担后果。
> - **测试阶段**：目前处于测试阶段，测试设备与样本数量不够，不同机型、系统版本或游戏改版下可能存在未暴露的问题。新装后不会自动开启定时任务，建议先运行一次只读连接诊断，再手动试跑观察。

- 本仓库仅包含集成应用本体（通用引擎、Android 外壳与用于开发参考的示例包 `packs/example`），不包含具体游戏的截图、美术素材或游戏脚本；已收录游戏的独立游戏包单独维护，仓库地址见下方[目前已收录的游戏](#目前已收录的游戏)。
- 本项目与任何游戏厂商无关，不涉及修改内存、抓包或改动客户端，也不提供充值、付费抽卡、商城购买等自动化逻辑；所有可能消耗游戏内货币的选项默认关闭。
- 引擎在点击层内置了常开的防误触护栏（针对充值、购买与消耗货币入口），命中后立即停跑；但仍无法完全排除游戏改版或识别异常带来的极小误触风险，建议不要在游戏账号内留存充值余额。

## 目前已收录的游戏

AutoLabs 采用「应用本体 + 独立游戏包」结构，目前已收录以下两款游戏，后续计划按需继续收录更多游戏：

| 游戏 | 游戏包 | 已覆盖的日常自动化内容 |
|---|---|---|
| **《欲神幻想》**<br>Rise of Eros | [AutoLabs-pack-rise-of-eros](https://github.com/YOZODO349/AutoLabs-pack-rise-of-eros) | 养成素材（淘金之旅、荆棘之试炼、结缘石试炼 I–V）、复刻活动与主打活动扫荡（支持按过期顺序使用限时精力药水补体、可选积分关 / 代币关）、武斗会（一般 / 特殊竞技场与奖励）、眷族（祈愿与圣物祝福）、派遣收派、每日 / 每周任务领取 |
| **《樱境物语》**<br>Cherry Tale | [AutoLabs-pack-cherry-tale](https://github.com/YOZODO349/AutoLabs-pack-cherry-tale) | 特惠免费礼包 / 月卡赠礼 / 宴席 / 好友体力 / 邮件、每日免费召唤与讨伐单抽券、契约抽卡、公会（签到与连线奖励、金币捐献、团队与个人挖矿及收益 / 贡献宝箱）、冒险（辉煌航迹宝箱、初始试炼、角色素材与元素试炼塔扫荡）、降临活动多关队列扫荡、竞技场与荣耀之巅、每日 / 公会 / 每周任务宝箱 |

> [!TIP]
> 新增游戏只需编写独立游戏包即可接入，无需改动应用本体。开发规范见 [`docs/PACKS.md`](docs/PACKS.md) 与示例包 `packs/example`。

## 实现方式

```
Android App (WebView 面板 + 前台保活服务)
  └─ 通过 Shizuku 以 shell 权限启动 Python 引擎 (/data/local/tmp/gamepilot)
       ├─ ARM64 手机用 scrcpy-server 创建后台虚拟屏（静音、不占主屏）
       ├─ 拉取画面 -> OpenCV 模板匹配 + RapidOCR 文字识别 -> 判断当前状态
       └─ 经过防误触落点核对 -> 调用 input tap / swipe 按游戏包流程执行操作
```

- **状态驱动与容错**：任务按游戏内实际状态推进（剩余次数、红点、按钮状态），中断后续跑或重跑通常不会重复消耗资源；支持回主页失败时强制重启兜底、全局断线重连窗自动关闭以及停服维护识别。
- **防误触护栏**：每次点击前按游戏包的 `SPEND_GUARD` 规则核对落点——落在购买入口禁区、落点按钮区域识别到购买/充值类字样，或确认弹窗正文涉及消耗钻石/货币时，拒绝发送点击、保存标红落点图 `spend_blocked.png` 与诊断包、立即终止本轮并推送通知，未完成部分保留续接。该护栏始终开启且无关闭开关，仅对玩家在面板中明确开启的消费步骤临时放行。
- **自定义定时与配置码**：每个游戏在「定时」页独立控制「定时运行」开关（关闭即为手动模式），支持自定义每天 1–6 次运行时间与每轮执行的任务段，也可套用游戏包提供的次数预设；「设置」页支持导出 / 导入 `AL1-` 开头的配置码，快速同步整套排程、勾选与选项（标为私密的选项导出时自动剔除）。
- **更新公告**：应用或游戏包更新后第一次打开，面板弹出这次更新的内容，应用与各游戏包分开列出（各自的 `changelog.yaml`），可在「设置 › 更新」重看。
- **本地面板与隐私**：Web 面板仅监听本机 `127.0.0.1`，所有识图和逻辑都在设备本地完成，不上传数据，也不保存游戏账号密码。模拟器直接在主屏显示游戏。手机版可在设置里手动开启实时画面（仅运行中本地预览，不落盘）。运行报错时在面板点「报告日志」即可一键打包诊断压缩包到 `Download/AutoLabs/`（含当轮日志与报错现场），再点「去 GitHub 反馈」会打开预填好版本、游戏、出错步骤和日志的 Issue，把压缩包拖进「故障包」一栏提交即可（Issue 公开，介意的话可先删掉包里不想公开的截图）。初次进入面板有使用帮助，随时可跳过，之后点顶栏 `?` 或「设置 › 帮助」重看。

## 手机端安装与配置

安卓版适用于 Android 11 及以上的 64 位 ARM 手机或平板，需要 Shizuku。Windows 电脑版直接连接模拟器，模拟器内无需安装 AutoLabs 或 Shizuku。

1. 安装 Shizuku，任选其一：
   - 官网：<https://shizuku.rikka.app/zh-hans/download/>
   - GitHub Releases：<https://github.com/RikkaApps/Shizuku/releases>（下载 `shizuku-*.apk`）
   - Google Play 搜索 Shizuku
2. 启动 Shizuku：打开后选择通过无线调试启动，首次使用按[官方配对教程](https://shizuku.rikka.app/zh-hans/guide/setup/)完成配对。小米 / POCO 机型记得在开发者选项里开启 `USB 调试（安全设置）`。
3. 到本仓库 [Releases](https://github.com/YOZODO349/AutoLabs/releases) 页面下载 `AutoLabs-<版本>-arm64-v8a.apk` 并安装，建议核对发布页提供的 SHA-256 与签名证书指纹。APK 已内置 Rise of Eros 与 Cherry Tale 两个游戏包；也可按 [`android/README.md`](android/README.md) 自行构建。
4. 打开 AutoLabs，按引导页完成 Shizuku 授权（建议选始终允许），App 会自动解压引擎运行环境，约一分钟后进入面板。
5. 切到「定时」页运行环境检查，按提示一键补齐电池优化白名单、精确闹钟、通知权限等项目。
6. 确认设备已装好目标游戏并手动登录过账号。未安装目标游戏时，面板顶栏会提示「未装游戏」，启动任务也会直接中止。
7. 放入游戏包后，建议先到「设置 › 运行 › 连接诊断」跑一遍只读检测（依次核对设备连接、游戏安装、游戏画面采集与中文 OCR，全程不点击游戏）。
8. 诊断通过后，在「任务」页勾选项目、点行尾 `›` 调整参数（关闭自动保存），先手动点「开始」试跑一轮观察效果；确认无误后再到「定时」页开启「定时运行」并按需调整每日次数、时间与每轮任务段。

## 已知限制

- **锁屏唤醒**：仅支持无密码或纯数字 PIN。小米等部分机型锁屏状态下点击无法送入虚拟屏，引擎会在执行前亮屏并尝试解锁；设了纯数字 PIN 的可在定时页「唤醒解锁」里保存（仅存本地）并做一次自测。图案锁、混合密码不支持，指纹或人脸识别也有可能拦住解锁流程。解不开时会中止本轮、保留续接并发通知，PIN 连续被拒两次会自动停用。
- **锁屏时 USB 重置**：部分机型设置锁屏密码后，若系统仍保留「解锁后 USB 用 MTP」，上锁会触发 USB 配置重置并重启 `adbd`，导致 Shizuku 与引擎一起退出；可在定时页的环境检查里检测并一键关闭该项。
- **Shizuku 掉线**：手机重启或插拔 USB 数据线后 Shizuku 服务可能退出（小米机型插拔 USB 会重启 `adbd`），需要回 Shizuku 手动重新启动，之后 App 会在 30 秒内自动拉起引擎。
- **功耗与发热**：长期挂定时建议插电使用，连续跑图和 OCR 时机身会明显发热。
- **手机版虚拟屏与接管**：后台虚拟屏分辨率固定为 1920×1200。想自己接手操作时，可在任务页「快捷选项」点「接管」把游戏原样移回主屏，点「交还」再移回后台虚拟屏（接管后若系统提示重启应用以适配分辨率，忽略即可，点重启会导致重新登录）。

## 游戏包

每个游戏对应 `packs/<目录名>/` 下的独立目录：

| 文件 / 目录 | 说明 |
|---|---|
| `flow.yaml` | 任务分段、步骤定义、定时计划、次数预设与面板配置项 |
| `tasks.py` | 各段识图与点击逻辑、弹窗处理与防误触规则 |
| `templates/`、`templates.yaml` | 页面识别模板图片及匹配区域定义 |

仓库自带 `packs/example` 示例包，只打开系统设置并读取屏幕文字，不涉及任何游戏，可用来验证环境或作为开发模板。编写自定义游戏包的详细说明见 [`docs/PACKS.md`](docs/PACKS.md)。

手游版本更新经常会调整 UI 或更换活动入口，游戏包随之失效属于正常现象，需要由对应游戏包的维护者跟进适配。

## 本地开发与构建

```bash
uv sync
uv run pytest -q -m "not device"     # 运行离线单测，无需连接设备
uv run python -m gamepilot.app --pc  # PC 端启动引擎，通过 adb 控手机，面板默认 http://127.0.0.1:47820
```

PC 模式运行前，把 `config/device.example.yaml` 复制为 `config/device.yaml` 并填入设备信息。

Android 端构建步骤见 [`android/README.md`](android/README.md)。由于打包后的 Python 运行时体积较大且包含第三方编译产物，仓库里不放二进制运行时，需要按文档自行在 Termux 中打包。

## 目录结构

```
src/gamepilot/      核心引擎 (engine.py)、Web 面板 (app.py / panel.html)、
                    排程与配置码 (daily.py)、只读诊断 (probe.py)、唤醒解锁 (unlock.py)、
                    环境检查 (envcheck.py)、版本更新 (updater.py)、设备与视频流 (device/)
packs/example/      示例游戏包
android/            Android 外壳工程 (原生 Java，未引入 androidx)
vendor/             scrcpy-server 5.0.1 及不抢焦点补丁版 (补丁见 tools/scrcpy/)
tools/              调试、定时与发版辅助脚本
tests/              离线测试用例
```

## 开源协议

基于 [GNU AGPL-3.0](LICENSE) 发布。第三方组件及协议说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

**协作致谢**：感谢 Claude 和 Gemini 在 AutoLabs 开发过程中提供的帮助。
