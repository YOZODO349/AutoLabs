#!/usr/bin/env bash
# 重新编出 vendor/scrcpy-server-5.0.1-gp（scrcpy 5.0.1 官方服务端 + no-steal-focus.patch）。
# 为什么改：官方建的虚拟屏没有 STEAL_TOP_FOCUS_DISABLED，往虚拟屏点一下系统焦点就跑到虚拟屏上，
# 手机/平板屏幕上正在打字、语音输入的会被打断（2026-12-02 手机实测 mTopFocusedDisplayId=虚拟屏）。
# 用法：下载并解压 https://github.com/Genymobile/scrcpy/archive/refs/tags/v5.0.1.tar.gz 到 /tmp，
#       cd /tmp/scrcpy-5.0.1 && patch -p1 < 本目录/no-steal-focus.patch，再 bash 本脚本，
#       产物 /tmp/scrcpy-5.0.1/server/build_manual/scrcpy-server 拷成 vendor/scrcpy-server-5.0.1-gp。
# 这是 scrcpy 自带 server/build_without_gradle.sh 的 Windows 版（aidl/d8 要 Windows 路径）。
set -e
cd /tmp/scrcpy-5.0.1/server
BT=$ANDROID_HOME/build-tools/36.0.0
PF=$ANDROID_HOME/platforms/android-35
export JAVA_HOME=$JAVA_HOME PATH=$JAVA_HOME/bin:$PATH
B=$(pwd)/build_manual
rm -rf "$B"; mkdir -p "$B/classes" "$B/gen/com/genymobile/scrcpy"
cat > "$B/gen/com/genymobile/scrcpy/BuildConfig.java" <<EOF
package com.genymobile.scrcpy;
public final class BuildConfig {
  public static final boolean DEBUG = false;
  public static final String VERSION_NAME = "5.0.1";
}
EOF
W() { cygpath -w "$1"; }
cd src/main/aidl
"$BT/aidl.exe" -o"$(W $B/gen)" -I"$(W $(pwd))" "$(W $(pwd)/android/content/IOnPrimaryClipChangedListener.aidl)"
"$BT/aidl.exe" -o"$(W $B/gen)" -I"$(W $(pwd))" -p "$(W $PF/framework.aidl)" "$(W $(pwd)/android/view/IDisplayWindowListener.aidl)"
cd ../java
SRC=$(ls android/content/*.java com/genymobile/scrcpy/*.java com/genymobile/scrcpy/{audio,control,device,display,model,opengl,util,video,wrappers}/*.java)
GENSRC=$(cd "$B/gen" && ls -d $(find . -name '*.java') | sed "s|^\.|$(W $B/gen | sed 's|\\|/|g')|")
javac -encoding UTF-8 -nowarn -bootclasspath "$(W $PF/android.jar)" -cp "$(W $BT/core-lambda-stubs.jar);$(W $B/gen)" \
  -d "$(W $B/classes)" -source 1.8 -target 1.8 $SRC $GENSRC 2>&1 | grep -v "^warning\|^Note" || true
cd "$B/classes"
CLS=$(find . -name '*.class' | sed 's|^\./||')
cmd //c "$(W $BT/d8.bat)" --classpath "$(W $PF/android.jar)" --output "$(W $B/classes.zip)" $CLS
mv "$B/classes.zip" "$B/scrcpy-server"
ls -la "$B/scrcpy-server"
