# 手机 App

Java 写的薄外壳（无 androidx）：整屏 WebView 显示引擎自己的面板 `http://127.0.0.1:47820`，前台服务常驻，
每 30 秒探活，引擎没在跑就经 Shizuku 以 shell 身份启动它。

## APK 里有什么

| 资源 | 来源 | 进不进仓库 |
|---|---|---|
| `assets/app.tar.gz` | `bash android/tools/pack_app.sh`：引擎代码 + `packs/` + `vendor/` + 手机的设备配置 | 不进（构建产物） |
| `assets/runtime.tar.gz` | Python 运行环境，约 150 MB：在一台装了 Termux 的 arm64 安卓设备上跑 `android/tools/pack_runtime.py` | 不进（太大，且含 GPL 的 FFmpeg，随 Release 分发） |
| `assets/gp.sh` | 启动 / 停止 / 守护引擎的脚本 | 进 |

运行环境里要有：Python 3、numpy、opencv、onnxruntime、rapidocr-onnxruntime、PyAV、fastapi、uvicorn、pyyaml。
换了运行环境要改 `Engine.java` 的 `RUNTIME_VERSION`，手机上才会重新解包。

## 构建

```bash
bash android/tools/pack_app.sh                       # 生成 assets/app.tar.gz
cp ~/gp-runtime.tar.gz android/app/src/main/assets/runtime.tar.gz
cd android && ./gradlew :app:assembleRelease         # 需要 JDK 17 和 Android SDK（compileSdk 35）
```

## 签名

发布用的 APK 必须用**固定的正式签名**，否则每次更新玩家都要卸载重装。

1. 生成一次密钥（妥善备份，丢了就再也发不了更新）：

   ```bash
   keytool -genkeypair -v -keystore autolab-release.jks -alias autolab -keyalg RSA -keysize 4096 -validity 10000
   ```

2. 在 `android/keystore.properties`（已在 `.gitignore` 里）写：

   ```properties
   storeFile=../../path/to/autolab-release.jks
   storePassword=...
   keyAlias=autolab
   keyPassword=...
   ```

3. `./gradlew :app:assembleRelease`。没有 `keystore.properties` 时 release 会退回 debug 签名，只能自己装着试。

4. 发布页写上 APK 的 SHA-256 和证书指纹：

   ```bash
   sha256sum app-release.apk
   keytool -list -v -keystore autolab-release.jks -alias autolab | grep SHA256
   ```

## 版本检测与更新分发

面板默认自动检查新版本（每 6 小时一次，也可随时手动点顶栏下载图标检查），由用户决定是否更新；
手机 App 内优先支持应用内下载（显示进度、网速并校验 SHA-256）后调起系统安装器覆盖升级，同时保留「浏览器下载」入口。

1. 在 `config/update.yaml` 里配置更新源（两者都支持，留空则不联网）：
   - `manifest_url`（主源，推荐）：托管在 HTTPS 静态站点（如 Cloudflare R2 / 对象存储 / 自建服务器）的 `version.json`。
   - `github_repo`（备源）：`"owner/repo"`，自动查 `releases/latest` 里的 APK。
2. 每次发新版时：
   - 递增 `android/app/build.gradle.kts` 的 `versionCode` 和 `versionName`，用同一把正式签名构建 Release APK；
   - 若用静态源，跑一条命令生成 `version.json` 并和 APK 一起上传：

   ```bash
   uv run python tools/make_version_json.py app-release.apk \
     --code 2 --version 0.1.1 \
     --url https://your-host/AutoLab-0.1.1-arm64.apk \
     --notes "更新说明" -o version.json
   ```

## 安装到手机（开发时）

```bash
adb push app-release.apk /data/local/tmp/autolab.apk
adb shell pm install -r -i com.android.shell /data/local/tmp/autolab.apk     # 手机要解锁，弹框点确认
```

开发时不必每次重装：把改了的文件 `adb push` 到 `/data/local/tmp/gamepilot/app/…`，结束引擎进程，App 30 秒内会重新拉起。
