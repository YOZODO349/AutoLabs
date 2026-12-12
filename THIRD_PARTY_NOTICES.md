# Third-Party Notices

AutoLabs 本体源码采用 GNU AGPL-3.0 协议开源。以下列出项目直接包含、编译期引入以及随发行版 APK 一并分发的第三方组件及其许可协议。

## 仓库内包含的组件

| 组件 | 版本 | 协议 | 路径 | 备注 |
|---|---|---|---|---|
| [scrcpy](https://github.com/Genymobile/scrcpy) server | 5.0.1 | Apache-2.0 | `vendor/scrcpy-server-5.0.1` | 上游原版构建产物 |
| scrcpy server (patched) | 5.0.1 + patch | Apache-2.0 | `vendor/scrcpy-server-5.0.1-gp` | 在虚拟屏创建参数中增加了 `STEAL_TOP_FOCUS_DISABLED`，补丁与编译脚本见 `tools/scrcpy/` |
| Gradle Wrapper | 见 `android/gradle/wrapper` | Apache-2.0 | `android/gradlew*`、`android/gradle/wrapper/` | |

## Android 端编译依赖

| 组件 | 协议 | 备注 |
|---|---|---|
| [Shizuku API / Provider](https://github.com/RikkaApps/Shizuku-API) (`dev.rikka.shizuku:api`, `:provider`) | Apache-2.0 | 用于经 shell 权限拉起引擎；Shizuku 本体需用户自行安装，不随本项目分发 |

## Python 依赖 (`pyproject.toml`)

| 组件 | 协议 |
|---|---|
| [PyAV](https://github.com/PyAV-Org/PyAV) | BSD-3-Clause |
| [FFmpeg](https://ffmpeg.org) (PyAV 链接库) | LGPL-2.1+ / GPL-2+（视编译选项而定） |
| [OpenCV](https://opencv.org) (`opencv-python`) | Apache-2.0 |
| [NumPy](https://numpy.org) | BSD-3-Clause |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) (`rapidocr-onnxruntime`) 及内置 PaddleOCR 模型 | Apache-2.0 |
| [ONNX Runtime](https://onnxruntime.ai) | MIT |
| [FastAPI](https://fastapi.tiangolo.com) / [Starlette](https://www.starlette.io) / [Pydantic](https://docs.pydantic.dev) | MIT / BSD-3-Clause / MIT |
| [Uvicorn](https://www.uvicorn.org) | BSD-3-Clause |
| [PyYAML](https://pyyaml.org) | MIT |

## 发行版 APK 内置的运行时组件

Release APK 中的 `runtime.tar` 由 Termux 环境打包而来（见 `android/tools/pack_runtime.py`），除上述 Python 依赖外还包含：

| 组件 | 协议 | 备注 |
|---|---|---|
| CPython | PSF-2.0 | |
| Termux 基础运行库 (`libandroid-support`、`zlib`、`openssl`、`libffi` 等) | 各组件原有协议，见 [termux-packages](https://github.com/termux/termux-packages) | |
| Termux 编译版 FFmpeg | GPL-3.0-or-later（启用了 `--enable-gpl --enable-version3`） | 依据 GPL-3.0 第 13 条可与 AGPL-3.0 代码组合分发，APK 中 AutoLabs 部分适用 AGPL-3.0，FFmpeg 适用 GPL-3.0；对应源码位于 termux-packages 的 `packages/ffmpeg` |

打包新版本运行时发布 APK 前，请在构建所用的 Termux 环境中导出 `pkg list-installed` 与 `pip list` 附于 Release 说明，核对是否有新增依赖需要补入本清单。
