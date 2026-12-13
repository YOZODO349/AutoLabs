# 运行环境许可清单（APK 内置 `runtime.tar`）

Release APK 里的 `assets/runtime.tar` 是引擎在手机上用的 Python 运行环境：在一台 arm64 设备的 Termux 里用
[`android/tools/pack_runtime.py`](../android/tools/pack_runtime.py) 打包，只收 Python 解释器、标准库、引擎用到的
Python 包，以及它们实际加载的 `.so`（按 `readelf` 的依赖闭包收集，系统自带的库不收）。

- 运行环境版本：`py3.14.10-termux-20261202`（`Engine.java` 的 `RUNTIME_VERSION`）
- Termux 软件包取自 [termux/termux-packages](https://github.com/termux/termux-packages)，每个包的构建脚本在该仓库的
  `packages/<包名>/build.sh`，脚本里写有上游源码地址与校验值；下表版本号＝打包时 Termux 里装的版本（`dpkg-query`）。
- 协议一栏是该组件上游的主要协议，**以上游源码里的 LICENSE / COPYING 为准**。
- 组合分发：AutoLabs 本体是 AGPL-3.0；运行环境里有 GPL-3.0-or-later / GPL-2.0-or-later 组件（FFmpeg 的 GPL 构建、
  x264、x265 等），依据 GPL-3.0 / AGPL-3.0 第 13 条可以一起分发，各组件仍适用各自的协议。
- **对应源码**：在 [termux/termux-packages](https://github.com/termux/termux-packages) 的 `packages/<包名>/build.sh`（按下表版本号找对应提交），脚本里写有上游源码包的下载地址与 SHA-256。

## Python 解释器与包

| 组件 | 版本 | 协议 |
|---|---|---|
| CPython（Termux `python`） | 3.14.10 | PSF-2.0 |
| NumPy | 2.5.5 | BSD-3-Clause（内含 OpenBLAS 等，见下） |
| OpenCV（Termux `opencv`，Python 绑定 `cv2`，含 contrib 模块） | 5.1.0 | Apache-2.0 |
| PyAV (`av`) | 19.0.2 | BSD-3-Clause |
| ONNX Runtime | 1.32.0 | MIT |
| RapidOCR (`rapidocr-onnxruntime`) 及内置 PaddleOCR 模型 | 1.4.4 | Apache-2.0 |
| Pillow | 13.0.0 | MIT-CMU（HPND） |
| Shapely | 2.1.2 | BSD-3-Clause |
| pyclipper | 1.4.0 | MIT |
| FastAPI | 0.162.5 | MIT |
| Starlette | 1.10.0 | BSD-3-Clause |
| Uvicorn | 0.54.0 | BSD-3-Clause |
| Pydantic / pydantic-core | 2.14.4 / 2.50.5 | MIT |
| AnyIO | 4.16.0 | MIT |
| h11 | 0.16.0 | MIT |
| Click | 8.5.1 | BSD-3-Clause |
| PyYAML | 6.0.3 | MIT |
| protobuf（Python） | 7.36.2 | BSD-3-Clause |
| flatbuffers | 25.12.19 | Apache-2.0 |
| opentelemetry-api | 1.45.3 | Apache-2.0 |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| idna | 3.20 | BSD-3-Clause |
| six | 1.17.0 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| typing-inspection / annotated-types / annotated-doc | 0.4.5 / 0.8.0 / 0.0.7 | MIT |
| vcs-versioning | 2.6.0 | MIT |

## 原生库（Termux 软件包）

### 音视频（FFmpeg 及其依赖）

| Termux 包 | 版本 | 协议 |
|---|---|---|
| ffmpeg（`--enable-gpl --enable-version3`） | 9.1 | GPL-3.0-or-later（该构建选项下） |
| libx264 | 0.164.3191 | GPL-2.0-or-later |
| libx265 | 4.3 | GPL-2.0-or-later |
| xvidcore | 1.3.7 | GPL-2.0-or-later |
| libvidstab | 1.1.2 | GPL-2.0-or-later |
| rubberband | 4.0.0 | GPL-2.0-or-later |
| fftw | 3.3.11 | GPL-2.0-or-later |
| libdvdnav / libdvdread | 7.0.0 / 7.1.1 | GPL-2.0-or-later |
| libopencore-amr / libvo-amrwbenc | 0.1.6 / 0.1.3 | Apache-2.0 |
| libbluray / libudfread | 1.5.2 / 1.2.0 | LGPL-2.1-or-later |
| libmp3lame | 4.0 | LGPL-2.0-or-later |
| libmpg123 | 1.33.7 | LGPL-2.1 |
| game-music-emu | 0.6.6 | LGPL-2.1-or-later |
| libsoxr | 0.1.3 | LGPL-2.1-or-later |
| libplacebo | 7.387.0 | LGPL-2.1-or-later |
| libaom / libdav1d / librav1e | 3.15.3 / 1.5.5 / 0.8.1 | BSD-2-Clause |
| svt-av1 | 4.3.0 | BSD-3-Clause-Clear（另附 AOM 专利许可） |
| libvpx / libwebp / libopus / libogg / libvorbis / libtheora | 1.17.0 / 1.6.0 / 1.6.1 / 1.3.6 / 1.3.7 / 1.2.0 | BSD-3-Clause |
| libopenmpt | 0.8.10 | BSD-3-Clause |
| libvmaf | 3.2.1 | BSD-2-Clause-Patent |
| libass | 0.17.5 | ISC |
| libbs2b | 3.1.0 | MIT |
| libmysofa | 1.3.5 | BSD-3-Clause |
| libsamplerate | 0.2.2 | BSD-2-Clause |
| libzimg | 3.0.6 | WTFPL |
| libsrt | 1.5.7 | MPL-2.0 |
| libzmq | 4.3.5 | MPL-2.0 |
| libssh | 0.12.2 | LGPL-2.1 |
| libssh2 | 1.11.1 | BSD-3-Clause |
| glslang | 16.6.0 | BSD-3-Clause 等（见上游 LICENSE.txt） |

### 图像、文字、界面

| Termux 包 | 版本 | 协议 |
|---|---|---|
| qt6-qtbase（OpenCV highgui 依赖的 Core/Gui/Widgets/DBus/Test） | 6.12.1 | LGPL-3.0-only |
| libimagequant | 4.4.1 | GPL-3.0-or-later |
| libjpeg-turbo | 3.2.1 | IJG AND BSD-3-Clause AND Zlib |
| libpng | 1.6.59 | libpng-2.0 |
| libtiff | 4.7.2 | libtiff |
| openjpeg | 2.5.4 | BSD-2-Clause |
| libjxl / highway | 0.13.0 / 1.4.0 | BSD-3-Clause / Apache-2.0 |
| libavif | 1.4.2 | BSD-2-Clause |
| littlecms | 2.20 | MIT |
| freetype | 2.15.0 | FTL 或 GPL-2.0-or-later（双许可，取 FTL） |
| fontconfig | 2.18.4 | HPND / MIT 类 |
| harfbuzz | 15.2.0 | MIT（Old MIT） |
| fribidi | 1.0.18 | LGPL-2.1-or-later |
| libgraphite | 1.3.15 | LGPL-2.1-or-later / MPL-2.0 / GPL-2.0-or-later（三选一） |
| libraqm | 0.11.0 | MIT |
| libgeos | 3.15.1 | LGPL-2.1-or-later |
| libx11 / libxau / libxdmcp / libxcb / libxkbcommon | 1.8.14 / 1.0.12 / 1.1.5 / 1.17.0 / 1.13.2 | MIT / X11 |
| libglvnd | 1.7.0 | MIT 类 |
| ocl-icd | 2.3.5 | BSD-2-Clause |

### 基础库

| Termux 包 | 版本 | 协议 |
|---|---|---|
| libc++（`libc++_shared.so`） | 30 | Apache-2.0 WITH LLVM-exception |
| libandroid-support / -glob / -execinfo / -posix-semaphore / -shmem | 29 / 0.6 / 0.1 / 0.1 / 0.7 | 见各自源码（BSD / Apache 类） |
| openssl | 3.6.5 | Apache-2.0 |
| zlib | 1.4 | Zlib |
| libbz2 | 1.0.8 | bzip2-1.0.6 |
| liblzma | 5.8.4 | 0BSD |
| zstd | 1.6.0 | BSD-3-Clause |
| brotli | 1.2.1 | MIT |
| libffi | 3.8.2 | MIT |
| libexpat | 2.11.0 | MIT |
| libxml2 | 2.15.4 | MIT |
| libsqlite | 3.54.1 | blessing（公有领域） |
| libcurl | 8.23.0 | curl |
| libnghttp2 / libnghttp3 / libngtcp2 | 1.71.0 / 1.19.0 / 1.26.0 | MIT |
| libicu | 79.1 | Unicode-3.0 |
| libiconv | 1.19.1 | LGPL-2.1-or-later |
| pcre2 | 10.49 | BSD-3-Clause WITH PCRE2-exception |
| glib | 2.90.2 | LGPL-2.1-or-later |
| dbus | 1.16.4 | AFL-2.1 或 GPL-2.0-or-later |
| ncurses / ncurses-ui-libs | 6.5.20250830 | MIT（X11 类） |
| readline | 8.3.6 | GPL-3.0-or-later |
| gdbm | 1.26 | GPL-3.0-or-later |
| libuuid（util-linux） | 2.42.4 | BSD-3-Clause |
| libsodium | 1.0.22 | ISC |
| libopenblas | 0.3.34 | BSD-3-Clause |
| abseil-cpp | 20260817.0 | Apache-2.0 |
| protobuf / libprotobuf（含 utf8_range） | 36.2 | BSD-3-Clause / MIT |
| libre2 | 2025-11-05 | BSD-3-Clause |
| double-conversion | 3.4.0 | BSD-3-Clause |

## 换运行环境时

重新打包运行环境后，在打包所用的 Termux 里导出 `dpkg-query -W` 与 `pip list`，对照本表增删版本；
`Engine.java` 的 `RUNTIME_VERSION` 一并改掉。
