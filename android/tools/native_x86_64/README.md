# Android x86_64 本机引擎

AutoLabs 通过 Shizuku 在 Android 内启动引擎。Python、识图、OCR 和视频解码都在 Android 内运行。雷电 14 实例测试时使用 Android 14、2 核、2 GB 内存。系统的首选 ABI 是 x86_64，兼容列表中也有 arm64-v8a。

## 构建

1. 在 Windows 准备 Python 3.10、Cython 3.3.2、pyelftools 0.33 和 Android NDK r28c。将环境变量 `ANDROID_NDK_HOME` 指向 NDK 目录。使用 NTFS 工作目录以支持硬链接。
2. 在仓库根目录运行 `python android/tools/native_x86_64/build_runtime.py <新的工作目录>`。默认从 `android/app/src/main/assets/runtime.tar.gz` 读取 0.1.13 的 ARM64 基线，可用 `--base` 指定原始压缩文件。脚本会校验基线 SHA-256，只继承纯 Python 代码、模型及数据。基线和生成的运行环境都不在 Git 中。
3. 脚本用 dependencies.json 固定下载地址与哈希。Termux 主仓库和 X11 仓库提供 Android x86_64 的 Python 3.14.11、NumPy、OpenCV、ONNX Runtime、FFmpeg 及依赖。pydantic-core 来自 TUR 的 Android wheel。PyAV、Shapely 和 pyclipper 用 NDK 编译。保留校验过的 deb、wheel 和源码包以便离线重建，滚动仓库可能撤下旧文件。复用缓存时将这些归档按原路径复制到新工作目录。
4. 输出为 `android/runtime/gp-runtime-x86_64.tar.gz`。原生文件应全部是 ELF64 x86_64，所有非系统动态依赖均需齐全。更换运行环境时同步更改 Engine.java 中对应架构的 RUNTIME_VERSION。
5. 先按 Android 构建说明准备 app.tar.gz。构建 release 时将 Gradle 项目属性 `autoLabsAbi` 设为 `x86_64`，也可以为本次构建设置环境变量 `ORG_GRADLE_PROJECT_autoLabsAbi=x86_64`。默认值为 `arm64-v8a`。两个变体依次构建时，先将上一次产物另存，避免同名输出被覆盖。核对 APK 内的 `assets/engine-abi.txt`、`assets/runtime.tar` 和签名。

## 更新与实测

两份发布件使用相同的版本号和版本代码，文件名分别带 `-arm64-v8a.apk`、`-x86_64.apk`。将 ARM64 作为 tools/make_version_json.py 的主包，再传入 `--x86-apk` 与 `--x86-url`。清单的 apks 字段分别记录各自的下载地址、大小和哈希。旧版 ARM64 客户端仍可读顶层字段。仅有 ARM64 发布件时，x86_64 客户端不应提供该安装包。

在雷电中先启动 Shizuku 并授权 AutoLabs。重启模拟器后应重新确认 Shizuku 正在运行。依次测试启动面板、两个游戏包的任务列表、标准与节能档亮屏五点回读、OCR、检查更新、通知停止和再启动。验证账号内任务、长时间定时和其他厂商的模拟器需要独立测试。
