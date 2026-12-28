package com.gamepilot.app;

import android.content.Context;
import android.content.pm.PackageInfo;

import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

import org.json.JSONObject;

/**
 * 引擎（Python 程序）的安装、启动、探活。
 *
 * 引擎以 shell 身份跑在 /data/local/tmp/gamepilot（shell 能执行那里的程序，App 自己的目录不行）：
 *   usr/   Python 运行环境（APK 里的 assets/runtime.tar.gz）
 *   app/   引擎代码 + 游戏包（assets/app.tar.gz）；runs/ 和 config/*.json 是状态，更新时保留
 *   gp.sh  开关脚本（start / stop / status），引擎意外退出会自己重启
 * 面板就是引擎自己的网页 http://127.0.0.1:47820 ，App 用 WebView 显示它。
 */
final class Engine {
    static final String DIR = "/data/local/tmp/gamepilot";
    static final String PANEL = "http://127.0.0.1:47820/";
    // 运行环境换了（重打 runtime.tar.gz）就改这个，手机上才会重新解压那 150 MB
    static final String RUNTIME_VERSION = "x86_64".equals(BuildConfig.ENGINE_ABI)
            ? "py3.14.11-termux-x86_64-20261222" : "py3.14.10-termux-20261202";

    static String abiError() {
        String abi = AppUpdater.primaryAbi();
        if (BuildConfig.ENGINE_ABI.equals(abi)) return null;
        if ("arm64-v8a".equals(abi) || "x86_64".equals(abi)) {
            return "当前安装包是 " + BuildConfig.ENGINE_ABI + " 版，请安装 AutoLabs 的 " + abi + " 版。";
        }
        return "这台设备的架构为 " + abi + "，AutoLabs 只支持 arm64-v8a 和 x86_64。";
    }

    private Engine() {}

    /** No panel access or preview side effects while idle. A missing reply is not an empty schedule. */
    static WakePlan wakePlan() {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(PANEL + "api/mobile/wake").openConnection();
            c.setConnectTimeout(1500);
            c.setReadTimeout(4000);
            try (java.io.BufferedReader input = new java.io.BufferedReader(
                    new java.io.InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                JSONObject json = new JSONObject(input.readLine());
                return new WakePlan(json.getBoolean("active"), json.getBoolean("due"), json.getLong("next_ms"),
                        json.optString("engine_version", ""));
            }
        } catch (Exception unavailable) {
            return null;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    static boolean alive() {
        try {
            HttpURLConnection c = (HttpURLConnection) new URL(PANEL + "api/state").openConnection();
            c.setConnectTimeout(1500);
            c.setReadTimeout(3000);
            int code = c.getResponseCode();
            c.disconnect();
            return code == 200;
        } catch (Exception e) {
            return false;
        }
    }

    /** 引擎正在跑任务（或问不到）：这时候不能停它换代码。 */
    static boolean busy() {
        WakePlan plan = wakePlan();
        if (plan != null) return plan.active || plan.due;
        // Older engines have no wake endpoint. Keep their update path usable on API 30–32.
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(PANEL + "api/state").openConnection();
            c.setConnectTimeout(1500);
            c.setReadTimeout(5000);
            try (java.io.BufferedReader in = new java.io.BufferedReader(
                    new java.io.InputStreamReader(c.getInputStream(), StandardCharsets.UTF_8))) {
                String body = in.readLine();
                if (body == null) return true;
                new JSONObject(body);
                return body.contains("\"status\":\"running\"") || body.contains("\"probing\":true");
            }
        } catch (Exception unavailable) {
            return true;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    /** 这个 APK 的代码版本：每次重装（哪怕版本号没改）都不一样，手机上的引擎代码就跟着更新。 */
    static String appVersion(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.getLongVersionCode() + "-" + pi.lastUpdateTime;
        } catch (Exception e) {
            return "unknown";
        }
    }

    static boolean current(Context ctx, WakePlan plan) {
        if (plan == null) return false;
        String stamp = appVersion(ctx);
        return !"unknown".equals(stamp)
                && plan.matches(BuildConfig.VERSION_NAME + "+" + BuildConfig.VERSION_CODE + "@" + stamp);
    }

    static boolean installed(Context ctx) {
        Shell.Result r = Shell.run("cat " + DIR + "/usr/.version " + DIR + "/app/.version 2>/dev/null", 10);
        return r.out.equals(RUNTIME_VERSION + "\n" + appVersion(ctx));
    }

    static String apkMetaJson(Context ctx) {
        long code = AppUpdater.currentVersionCode(ctx);
        String name = AppUpdater.currentVersionName(ctx).replace("\\", "\\\\").replace("\"", "\\\"");
        String abi = AppUpdater.primaryAbi().replace("\\", "\\\\").replace("\"", "\\\"");
        return "{\"version_code\":" + code + ",\"version_name\":\"" + name + "\",\"abi\":\"" + abi + "\"}";
    }

    /** 从 APK 里把运行环境和代码解到 /data/local/tmp/gamepilot；先解到临时目录验完再切换，防止中断变砖。 */
    static synchronized Shell.Result install(Context ctx) {
        String error = abiError();
        if (error != null) return new Shell.Result(-1, error);
        if (alive() && busy()) return new Shell.Result(-1, "任务或自测进行中，请在空闲时重试");
        String apk = ctx.getApplicationInfo().sourceDir;
        String meta = apkMetaJson(ctx);
        return Shell.run(installScript(apk, meta, appVersion(ctx)), 600);
    }

    static String installScript(String apk, String meta, String version) {
        return "set -e; G=" + DIR + "; APK='" + apk + "'\n"
                + "mkdir -p $G/app $G/app/config $G/tmp\n"
                + "rm -rf $G/app/.staging\n"
                + "mkdir -p $G/app/.staging\n"
                + "unzip -p \"$APK\" assets/app.tar | tar -xf - -C $G/app/.staging\n"
                // 旧版 gp.sh 停机时会把点匹配成斜杠。将目录和文件名分开，避免旧脚本误杀 sh -c 本身。
                + "module=$G/app/.staging/src/gamepilot\n"
                + "[ -s \"$module/mobile.py\" ] && [ -s $G/app/.staging/config/device.yaml ] || exit 1\n"
                + "[ -d $G/app/.staging/packs ] && [ -d $G/app/.staging/vendor ] || exit 1\n"
                + "unzip -o -d $G/app/.staging \"$APK\" assets/gp.sh >/dev/null\n"
                + "[ -s $G/app/.staging/assets/gp.sh ] || exit 1\n"
                + "[ -f $G/gp.sh ] && sh $G/gp.sh stop >/dev/null 2>&1 || true\n"
                + "if [ \"$(cat $G/usr/.version 2>/dev/null)\" != '" + RUNTIME_VERSION + "' ]; then\n"
                + "  rm -rf $G/usr.new; mkdir -p $G/usr.new\n"
                + "  unzip -p \"$APK\" assets/runtime.tar | tar -xf - -C $G/usr.new\n"
                + "  [ -x $G/usr.new/usr/bin/python3 ] && [ -d $G/usr.new/usr/lib ] || exit 1\n"
                + "  rm -rf $G/usr.prev; [ -d $G/usr ] && mv $G/usr $G/usr.prev || true\n"
                + "  mv $G/usr.new/usr $G/usr && rm -rf $G/usr.new $G/usr.prev\n"
                + "  echo '" + RUNTIME_VERSION + "' > $G/usr/.version\n"
                + "fi\n"
                + "rm -rf $G/app/.prev; mkdir -p $G/app/.prev\n"
                + "for d in src packs vendor; do\n"
                + "  [ -e $G/app/$d ] && mv $G/app/$d $G/app/.prev/$d || true\n"
                + "  [ -e $G/app/.staging/$d ] && mv $G/app/.staging/$d $G/app/$d || true\n"
                + "done\n"
                + "if [ -d $G/app/.staging/config ]; then cp -f $G/app/.staging/config/* $G/app/config/ 2>/dev/null || true; fi\n"
                + "mv $G/app/.staging/assets/gp.sh $G/gp.sh\n"
                + "printf '%s' '" + meta + "' > $G/app/.apk_meta.json.tmp && mv $G/app/.apk_meta.json.tmp $G/app/.apk_meta.json\n"
                + "echo '" + version + "' > $G/app/.version\n"
                + "rm -rf $G/app/.prev $G/app/.staging\n"
                + "echo installed";
    }

    static Shell.Result start() {
        return Shell.run("sh " + DIR + "/gp.sh start", 20);
    }

    static Shell.Result stop() {
        return Shell.run("sh " + DIR + "/gp.sh stop", 20);
    }
}
