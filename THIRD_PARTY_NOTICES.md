# 第三方组件

AutoLab 自己的代码按 AGPL-3.0 发布。下面是它用到、或随发布包一起分发的第三方组件。

## 随源码仓库分发

| 组件 | 版本 | 许可 | 位置 | 说明 |
|---|---|---|---|---|
| [scrcpy](https://github.com/Genymobile/scrcpy) server | 5.0.1 | Apache-2.0 | `vendor/scrcpy-server-5.0.1` | 官方发布的原样文件 |
| scrcpy server（改过） | 5.0.1 + 补丁 | Apache-2.0 | `vendor/scrcpy-server-5.0.1-gp` | **已修改**：虚拟屏加 `STEAL_TOP_FOCUS_DISABLED`，补丁和编译脚本在 `tools/scrcpy/` |
| Gradle Wrapper | 见 `android/gradle/wrapper` | Apache-2.0 | `android/gradlew*`、`android/gradle/wrapper/` | |

## 手机 App 编译时引入

| 组件 | 许可 | 说明 |
|---|---|---|
| [Shizuku API / Provider](https://github.com/RikkaApps/Shizuku-API)（`dev.rikka.shizuku:api`、`:provider`） | Apache-2.0 | 以 shell 身份启动引擎。Shizuku 本体要用户自己安装，不随本项目分发 |

## Python 依赖（`pyproject.toml`）

| 组件 | 许可 |
|---|---|
| [PyAV](https://github.com/PyAV-Org/PyAV) | BSD-3-Clause |
| [FFmpeg](https://ffmpeg.org)（PyAV 链接的库） | LGPL-2.1+ / GPL-2+，取决于怎么编译的 |
| [OpenCV](https://opencv.org)（opencv-python） | Apache-2.0 |
| [NumPy](https://numpy.org) | BSD-3-Clause |
| [RapidOCR](https://github.com/RapidAI/RapidOCR)（rapidocr-onnxruntime）及其自带的 PaddleOCR 模型 | Apache-2.0 |
| [ONNX Runtime](https://onnxruntime.ai) | MIT |
| [FastAPI](https://fastapi.tiangolo.com) / [Starlette](https://www.starlette.io) / [Pydantic](https://docs.pydantic.dev) | MIT / BSD-3-Clause / MIT |
| [Uvicorn](https://www.uvicorn.org) | BSD-3-Clause |
| [PyYAML](https://pyyaml.org) | MIT |

## 发布的 APK 里额外带的东西

APK 里的 `runtime.tar` 是从 Termux 打包出来的 Python 运行环境（`android/tools/pack_runtime.py`），除上面的 Python 包外还包含：

| 组件 | 许可 | 说明 |
|---|---|---|
| CPython | PSF-2.0 | |
| Termux 的基础库（libandroid-support、zlib、openssl、libffi 等） | 各自的许可，见 [termux-packages](https://github.com/termux/termux-packages) | |
| Termux 编译的 FFmpeg | **GPL-3.0-or-later**（Termux 的 ffmpeg 开了 `--enable-gpl --enable-version3`） | GPL-3.0 第 13 条允许它和 AGPL-3.0 的代码组合，发布的 APK 里 AutoLab 的部分按 AGPL-3.0、FFmpeg 按 GPL-3.0；对应源码：termux-packages 的 `packages/ffmpeg` |

**发布 APK 前要做的**：在打包运行环境的那台 Termux 里跑 `pkg list-installed` 和 `pip list`，把版本清单附在 Release 说明里，
并确认上表没有漏项（本表按 2026-12 的打包脚本整理，运行环境的实际内容以当次打包为准）。
