# AutoLabs

一个跑在 Android 手机本地的手游日常自动化引擎和壳应用，免 root，也不需要连电脑。通过 Shizuku 在后台拉起虚拟屏运行游戏，用图像匹配和 OCR 识别界面并模拟点击。

## 使用说明与免责

- 使用自动化工具通常违反游戏服务条款，存在封号风险，请自行评估并承担后果。
- 本仓库只包含通用引擎、Android 外壳和一个用来测试的示例包，不附带任何游戏脚本、截图或美术素材。
- 目前仍处于早期测试阶段，只在少量设备上验证过。新装后不会自动开启定时任务，需要自己配置游戏包并手动试跑。
- 本项目与任何游戏厂商无关，不涉及修改内存、抓包或修改客户端，也不提供充值、抽卡、商城购买等自动化功能；所有可能消耗游戏内货币的选项默认关闭。

## 实现方式

```
Android App (WebView 面板 + 前台保活服务)
  └─ 通过 Shizuku 以 shell 权限启动 Python 引擎 (/data/local/tmp/gamepilot)
       ├─ scrcpy-server 创建后台虚拟屏，将游戏启动在虚拟屏上（静音、不占主屏）
       ├─ 拉取画面 -> OpenCV 模板匹配 + RapidOCR 文字识别 -> 判断当前状态
       └─ 调用 input tap / swipe 按游戏包流程执行操作
```

任务按游戏内的实际状态推进（比如剩余次数、红点、按钮状态），中断后续跑或重跑一般不会重复消耗资源。

Web 控制面板仅监听本机 `127.0.0.1`，所有识图和逻辑都在手机本地完成，不上传数据，也不保存游戏账号密码。面板默认不显示游戏画面，只展示进度、统计数字和日志；需要看实时画面可以在设置里手动打开（仅本地预览，不落盘）。遇到报错可以在面板里一键导出诊断压缩包，保存到手机 `Download/AutoLabs/` 目录，包含当轮日志和报错现场，提 Issue 或反馈给游戏包作者时直接附上即可。初次进入面板会有简短的使用帮助，随时可跳过，之后点右上角 `?` 可以重新查看。

## 已测试设备

| 设备 | 系统 | 情况 |
|---|---|---|
| Redmi K60 至尊版 (23078RKD5C) | HyperOS 2 / Android 15 | 长期日常使用 |
| REDMI K90 (2510DRK44C) | HyperOS 3 / Android 16 | 可正常安装、面板可用，暂未跑完整流程 |

其余设备均未实测，最低要求 Android 11 及以上、arm64 架构。

## 手机端安装与配置

后台建屏和注入点击依赖开源工具 Shizuku，没装过的话需要先配置一下。

1. 安装 Shizuku，任选其一：
   - 官网：<https://shizuku.rikka.app/zh-hans/download/>
   - GitHub Releases：<https://github.com/RikkaApps/Shizuku/releases>（下载 `shizuku-*.apk`）
   - Google Play 搜索 Shizuku
2. 启动 Shizuku：打开后选择通过无线调试启动，首次使用需按[官方配对教程](https://shizuku.rikka.app/zh-hans/guide/setup/)完成配对。小米 / POCO 机型记得在开发者选项里一并开启 `USB 调试（安全设置）`。
3. 到本仓库 Releases 页面下载 AutoLabs 的 APK 并安装，建议核对发布页提供的 SHA-256。
4. 打开 AutoLabs，按引导页提示完成 Shizuku 授权（建议选始终允许），随后 App 会自动解压引擎环境，大概需要一分钟，完成后进入面板。
5. 切到定时页跑一遍环境检查，按提示把电池优化白名单、精确闹钟、通知权限补齐。
6. 确认手机上已经装好目标游戏并且手动登录过账号。如果没装对应游戏，面板顶部会提示未装游戏，启动任务时也会直接中止。
7. 放入游戏包后，在任务页勾选需要执行的项目，先手动点一次开始观察效果。

## 已知限制

- 锁屏唤醒仅支持无密码或纯数字 PIN。小米等部分机型锁屏状态下点击事件无法送入虚拟屏，引擎会在执行前亮屏并尝试解锁。设了纯数字 PIN 的可以在定时页的唤醒解锁里填入（仅保存在本地）并点一次自测；图案锁、混合密码不支持，开了指纹或人脸识别也有可能拦住解锁流程。解不开时会跳过本轮并发通知，PIN 连续被拒两次会自动停用，避免反复试错。
- 手机重启或插拔 USB 数据线后 Shizuku 服务会退出（小米机型插拔 USB 会重启 adbd），需要回 Shizuku 手动重新启动，否则引擎拉不起来。
- 长期挂定时建议插电使用，连续跑图和 OCR 时机身会明显发热。
- 虚拟屏分辨率固定为 1920×1200。想自己接手操作时，面板里点接管可以把游戏进程直接移回主屏，点交还再移回后台虚拟屏。

## 游戏包

每个游戏对应 `packs/<目录名>/` 下的独立目录：

| 文件 / 目录 | 说明 |
|---|---|
| `flow.yaml` | 任务分段、步骤定义、定时计划与面板配置项 |
| `tasks.py` | 各段的具体识图与点击逻辑 |
| `templates/`、`templates.yaml` | 页面识别模板图片及坐标区域定义 |

仓库自带一个 `packs/example` 示例包，只打开系统设置并读一下屏幕文字，不涉及任何游戏，用来验证环境或作模板参考。编写自定义游戏包的详细说明见 [`docs/PACKS.md`](docs/PACKS.md)。

手游版本更新经常会改 UI 或换活动入口，游戏包随之失效属于正常现象，需要由对应游戏包的维护者跟进适配。

## 本地开发与构建

```bash
uv sync
uv run pytest -q                     # 跑离线单测，无需连接设备
uv run python -m gamepilot.app --pc  # PC 端启动引擎，通过 adb 控手机，面板默认 http://127.0.0.1:47820
```

PC 模式运行前，把 `config/device.example.yaml` 复制为 `config/device.yaml` 并填入设备信息。

Android 端构建步骤见 [`android/README.md`](android/README.md)。由于打包后的 Python 运行时体积较大且包含第三方编译产物，仓库里不放二进制运行时，需要按文档自行在 Termux 中打包。

## 目录结构

```
src/gamepilot/      核心引擎、Web 面板 (app.py / panel.html)、设备与视频流封装
packs/example/      示例游戏包
android/            Android 壳工程 (原生 Java，未引入 androidx)
vendor/             scrcpy-server 5.0.1 及不抢焦点补丁版 (补丁见 tools/scrcpy/)
tools/              调试与辅助脚本
tests/              离线测试用例
```

## 开源协议

基于 [GNU AGPL-3.0](LICENSE) 发布。第三方组件及协议说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
