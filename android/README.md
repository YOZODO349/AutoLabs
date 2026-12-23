# Android 客户端构建说明

`android/` 是用原生 Java 写的轻量外壳，没有引入 androidx。主要负责全屏加载 WebView 展示本地面板 `http://127.0.0.1:47820`，并通过前台服务每 30 秒检查一次引擎存活状态，挂了就经 Shizuku 以 shell 权限重新拉起。覆盖安装升级引擎时先解压到 `.staging` 校验完整后再原子切换，避免解压中断导致坏包。

## Assets 组成

| 文件 | 生成方式 | 是否纳入版本控制 |
|---|---|---|
| `assets/app.tar.gz` | 运行 `bash android/tools/pack_app.sh` 打包引擎源码、`packs/`、`vendor/` 及手机端默认配置 | 否（构建时生成） |
| `assets/runtime.tar.gz` | 约 150 MB 的 Python 运行时，在 arm64 安卓设备的 Termux 里运行 `android/tools/pack_runtime.py` 生成 | 否（体积过大且含 GPL 版 FFmpeg，随 Release 分发） |
| `assets/gp.sh` | 引擎启停与守护脚本 | 是 |

`runtime.tar.gz` 内需要包含 Python 3、numpy、opencv、onnxruntime、rapidocr-onnxruntime、PyAV、fastapi、uvicorn、pyyaml。更新运行时包之后记得同步修改 `Engine.java` 里的 `RUNTIME_VERSION`，否则覆盖安装时手机端不会重新解压。

## 编译 APK

构建默认使用 `arm64-v8a`。主架构是 `x86_64` 的安卓设备可使用[独立的 x86_64 运行环境](tools/native_x86_64/README.md)。两种 APK 共用一套界面、游戏包和签名。安装包里只包含一种架构的引擎。请按系统首选架构选包，不能根据模拟器能否翻译 ARM 游戏来判断。

需要 JDK 17 与 Android SDK（`compileSdk 35`）：

```bash
bash android/tools/pack_app.sh
cp ~/gp-runtime.tar.gz android/app/src/main/assets/runtime.tar.gz
cd android && ./gradlew :app:assembleRelease
```

## 正式签名

对外分发的包要用固定的签名证书，不然发新版时无法直接覆盖安装。

1. 首次生成 keystore 并做好异地备份：

   ```bash
   keytool -genkeypair -v -keystore autolabs-release.jks -alias autolabs -keyalg RSA -keysize 4096 -validity 10000
   ```

2. 新建 `android/keystore.properties`（已在 `.gitignore` 中忽略）：

   ```properties
   storeFile=../../path/to/autolabs-release.jks
   storePassword=...
   keyAlias=autolabs
   keyPassword=...
   ```

3. 执行 `./gradlew :app:assembleRelease`。如果本地没有 `keystore.properties`，release 构建会自动回退到 debug 签名，仅适合自己测试。

4. 发版前算一下 APK 的 SHA-256 和证书指纹，附在 Release 说明里方便核验：

   ```bash
   sha256sum app-release.apk
   keytool -list -v -keystore autolabs-release.jks -alias autolabs | grep SHA256
   ```

## 应用内更新配置

客户端默认每 6 小时检查一次新版本，打开 App 时如检测到未忽略的新版会自动弹窗提示一次，也可以在面板里手动触发检查，是否升级完全由用户决定。发现新版后支持在 App 内直接下载（带进度、速率显示和 SHA-256 校验）并拉起系统安装器覆盖升级，同时也保留浏览器下载的备选方式。

1. 在 `config/update.yaml` 里填好更新源，两者都留空时完全不发网络请求：
   - `manifest_url`：指向托管在静态站点或对象存储上的 `version.json`（推荐作为主源）
   - `github_repo`：格式为 `owner/repo`，作为备源自动查询 `releases/latest` 中的 APK 附件
2. 发新版时递增 `android/app/build.gradle.kts` 里的 `versionCode` 与 `versionName`，用同一套签名打 Release 包。如果用了静态源，用脚本生成对应的 `version.json` 一并上传：

   ```bash
   uv run python tools/make_version_json.py app-release.apk \
     --code 2 --version 0.1.1 \
     --url https://your-host/AutoLabs-0.1.1-arm64.apk \
     --notes "更新说明" -o version.json
   ```

## 调试安装

```bash
adb push app-release.apk /data/local/tmp/autolabs.apk
adb shell pm install -r -i com.android.shell /data/local/tmp/autolabs.apk
```

安装命令执行时需要保持手机解锁，并在弹窗上手动点确认。通过无线调试连接多台设备时，若 `adb devices -l` 显示的序列号包含空格，`-s "<serial>"` 记得加引号。

日常只改 Python 代码或面板页面时不用反复重打 APK，直接把改动后的文件 `adb push` 到手机 `/data/local/tmp/gamepilot/app/` 对应位置，杀掉旧的引擎进程，外壳服务会在 30 秒内自动拉起新进程。如果只改了 `panel.html`，连引擎都不用重启，刷新页面就能看到效果。
