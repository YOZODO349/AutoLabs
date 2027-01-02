package com.gamepilot.app;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.webkit.JavascriptInterface;

import org.json.JSONObject;

import java.io.File;
import java.io.InputStream;
import java.util.Locale;

/**
 * Route A APK updater: in-app download with progress/speed + SHA-256 verification + system installer,
 * plus external browser fallback. Exposed to the local panel WebView via {@link Bridge}.
 */
final class AppUpdater {
    private final Activity activity;
    private final Object lock = new Object();

    private String state = "idle";        // idle | downloading | verifying | ready | installing | error
    private String version = "";
    private long downloaded = 0;
    private long total = -1;
    private long speed = 0;
    private String error = "";
    // All Activity instances use the same cache and installer URI.
    private static final Object FILE_LOCK = new Object();
    private ApkDownload transfer;
    private boolean cancelled;
    private Thread worker = null;

    AppUpdater(Activity activity) {
        this.activity = activity;
    }

    static boolean allowedUrl(String raw) {
        return ApkDownload.allowedUrl(raw);
    }

    static long currentVersionCode(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.getLongVersionCode();
        } catch (Exception e) {
            return BuildConfig.VERSION_CODE;
        }
    }

    static String currentVersionName(Context ctx) {
        try {
            PackageInfo pi = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            return pi.versionName != null ? pi.versionName : BuildConfig.VERSION_NAME;
        } catch (Exception e) {
            return BuildConfig.VERSION_NAME;
        }
    }

    static String primaryAbi() {
        String[] abis = Build.SUPPORTED_ABIS;
        return (abis != null && abis.length > 0) ? abis[0] : "unknown";
    }

    // The runtime lives in assets, so Android's APK installer can't detect an ABI mismatch.
    static boolean matchesEngine(File apk) throws java.io.IOException {
        try (java.util.zip.ZipFile zip = new java.util.zip.ZipFile(apk)) {
            java.util.zip.ZipEntry abi = zip.getEntry("assets/engine-abi.txt");
            if (zip.getEntry("assets/runtime.tar") == null) return false;
            if (abi == null) return "arm64-v8a".equals(primaryAbi()); // Legacy ARM releases
            if (abi.getSize() < 1 || abi.getSize() > 32) return false;
            try (InputStream in = zip.getInputStream(abi)) {
                // DataInputStream also works on Android 11 and 12.
                byte[] name = new byte[(int) abi.getSize()];
                new java.io.DataInputStream(in).readFully(name);
                return in.read() == -1 && primaryAbi().equals(
                        new String(name, java.nio.charset.StandardCharsets.UTF_8).trim());
            }
        }
    }

    boolean canInstall() {
        return activity.getPackageManager().canRequestPackageInstalls();
    }

    /** Remove cached APK if it is older than or equal to the already-installed version. */
    void cleanupStaleApk() {
        new Thread(() -> {
            try {
                File apk = ApkProvider.apkFile(activity);
                if (!apk.isFile()) return;
                PackageManager pm = activity.getPackageManager();
                PackageInfo info = pm.getPackageArchiveInfo(apk.getAbsolutePath(), 0);
                if (info == null || info.getLongVersionCode() <= currentVersionCode(activity)) {
                    apk.delete();
                }
            } catch (Exception ignored) {
            }
        }, "apk-cleanup").start();
    }

    void refreshCanInstall() {
        synchronized (lock) {
            if ("ready".equals(state) && !ApkProvider.apkFile(activity).isFile()) {
                state = "idle";
                version = "";
                downloaded = 0;
                total = -1;
                speed = 0;
                error = "";
            }
        }
    }

    String versionJson() {
        try {
            JSONObject o = new JSONObject();
            o.put("versionCode", currentVersionCode(activity));
            o.put("versionName", currentVersionName(activity));
            o.put("abi", primaryAbi());
            o.put("canInstall", canInstall());
            return o.toString();
        } catch (Exception e) {
            return "{}";
        }
    }

    String stateJson() {
        synchronized (lock) {
            try {
                JSONObject o = new JSONObject();
                o.put("state", state);
                o.put("version", version);
                o.put("downloaded", downloaded);
                o.put("total", total);
                o.put("speed", speed);
                o.put("error", error);
                o.put("canInstall", canInstall());
                o.put("hasFile", ApkProvider.apkFile(activity).isFile());
                return o.toString();
            } catch (Exception e) {
                return "{\"state\":\"idle\"}";
            }
        }
    }

    void startDownload(String url, String expectedSha256, String targetVersion) {
        if (!allowedUrl(url)) {
            setError("下载地址不是有效的 HTTPS 链接");
            return;
        }
        String cleanSha = expectedSha256 == null ? "" : expectedSha256.trim().toLowerCase(Locale.ROOT);
        if (cleanSha.startsWith("sha256:")) cleanSha = cleanSha.substring(7);
        if (!cleanSha.matches("[0-9a-f]{64}")) {
            setError("更新源缺少有效的安装包校验值，请重试或到发布页核对");
            return;
        }
        synchronized (lock) {
            if (worker != null) return;
            state = "downloading";
            version = targetVersion != null ? targetVersion.trim() : "";
            downloaded = 0;
            total = -1;
            speed = 0;
            error = "";
            cancelled = false;
            final String sha = cleanSha;
            transfer = new ApkDownload("AutoLabs/" + currentVersionName(activity), new Progress(), 1000);
            worker = new Thread(() -> runDownload(url.trim(), sha), "apk-download");
            worker.start();
        }
    }

    private final class Progress implements ApkDownload.Listener {
        private long since, base;

        @Override public void progress(long bytes, long size) {
            long now = android.os.SystemClock.elapsedRealtime();
            synchronized (lock) {
                downloaded = bytes;
                total = size;
                error = "";
                if (since == 0 || bytes < base) {
                    since = now;
                    base = bytes;
                    speed = 0;
                } else if (now - since >= 500) {
                    speed = (bytes - base) * 1000L / (now - since);
                    if (now - since >= 2500) {
                        since = now;
                        base = bytes;
                    }
                }
            }
        }

        @Override public void retry(int attempt, long bytes, java.io.IOException cause) {
            android.util.Log.w("AppUpdater", "Retry " + attempt + " at " + bytes + " bytes: "
                    + cause.getClass().getSimpleName());
            synchronized (lock) {
                since = 0;
                downloaded = bytes;
                speed = 0;
                error = "下载中断，正在重试（" + attempt + "/" + ApkDownload.RETRIES + "）";
            }
        }

        @Override public void verifying() {
            synchronized (lock) {
                speed = 0;
                state = "verifying";
            }
        }
    }

    private void runDownload(String startUrl, String expectedSha) {
        File dest = ApkProvider.apkFile(activity);
        synchronized (FILE_LOCK) {
            try {
                File part = transfer.fetch(startUrl, expectedSha, dest.getParentFile());
                if (!matchesEngine(part)) {
                    part.delete();
                    setError("安装包架构不匹配，需要 " + primaryAbi() + " 版");
                    return;
                }
                synchronized (lock) {
                    if (cancelled) {
                        part.delete();
                        return;
                    }
                    if (!part.renameTo(dest)) {
                        setError("保存安装包失败，请检查手机存储空间");
                        return;
                    }
                    state = "ready";
                    error = "";
                }
                if (!activity.isFinishing() && !activity.isDestroyed() && !Engine.busy() && canInstall()) {
                    launchInstaller();
                }
            } catch (InterruptedException interrupted) {
                resetIdle();
            } catch (java.io.IOException e) {
                android.util.Log.w("AppUpdater", "Download stopped: " + e.getClass().getSimpleName());
                File part = new File(dest.getParentFile(), expectedSha + ".part");
                String hint = part.length() > 0 ? "，再次点击可继续下载" : "，请稍后重试";
                setError("下载失败" + hint);
            } catch (Exception e) {
                String msg = e.getMessage();
                setError(msg == null || msg.isEmpty() ? "下载失败，请重试" : msg);
            } finally {
                synchronized (lock) {
                    if (cancelled) resetIdle();
                    worker = null;
                    transfer = null;
                }
            }
        }
    }

    void cancelDownload() {
        synchronized (lock) {
            if (worker == null || !"downloading".equals(state)) return;
            cancelled = true;
            transfer.cancel();
            worker.interrupt();
        }
    }

    void installDownloaded() {
        new Thread(() -> {
            if (!ApkProvider.apkFile(activity).isFile()) {
                setError("安装包还没下载，请先下载");
                return;
            }
            if (Engine.busy()) {
                synchronized (lock) {
                    state = "ready";
                    error = "正在运行任务，等本轮结束后再点安装";
                }
                return;
            }
            if (!canInstall()) {
                activity.runOnUiThread(() -> {
                    Intent i = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + activity.getPackageName()));
                    activity.startActivity(i);
                });
                return;
            }
            launchInstaller();
        }, "apk-install").start();
    }

    static boolean supportsShizuku(PackageInfo pkg) {
        if (pkg == null || pkg.applicationInfo == null || pkg.applicationInfo.metaData == null
                || !pkg.applicationInfo.metaData.getBoolean("moe.shizuku.client.V3_SUPPORT")
                || pkg.requestedPermissions == null || pkg.providers == null) return false;
        if (!java.util.Arrays.asList(pkg.requestedPermissions)
                .contains("moe.shizuku.manager.permission.API_V23")) return false;
        for (android.content.pm.ProviderInfo provider : pkg.providers) {
            if ("rikka.shizuku.ShizukuProvider".equals(provider.name)
                    && provider.exported && provider.enabled
                    && (pkg.packageName + ".shizuku").equals(provider.authority)) return true;
        }
        return false;
    }

    private void launchInstaller() {
        try {
            File file = ApkProvider.apkFile(activity);
            if (!matchesEngine(file)) {
                setError("安装包架构不匹配，需要 " + primaryAbi() + " 版");
                return;
            }
            int flags = PackageManager.GET_META_DATA | PackageManager.GET_PERMISSIONS | PackageManager.GET_PROVIDERS;
            PackageInfo pkg = activity.getPackageManager().getPackageArchiveInfo(file.getAbsolutePath(), flags);
            if (!supportsShizuku(pkg) || !activity.getPackageName().equals(pkg.packageName)) {
                setError("安装包缺少 AutoLabs 所需的 Shizuku 声明，请等待修正版");
                return;
            }
        } catch (java.io.IOException invalid) {
            setError("安装包无法读取，请重新下载");
            return;
        }
        synchronized (lock) {
            state = "installing";
            error = "";
        }
        activity.runOnUiThread(() -> {
            try {
                Uri uri = ApkProvider.apkUri(activity);
                Intent intent = new Intent(Intent.ACTION_VIEW);
                intent.setDataAndType(uri, ApkProvider.MIME_APK);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                activity.startActivity(intent);
                synchronized (lock) { state = "ready"; }
            } catch (Exception e) {
                setError("无法打开系统安装界面：" + e.getMessage());
            }
        });
    }

    void openInBrowser(String url) {
        if (!allowedUrl(url)) return;
        activity.runOnUiThread(() -> {
            try {
                Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url.trim()));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                activity.startActivity(i);
            } catch (Exception ignored) {
            }
        });
    }

    private void resetIdle() {
        synchronized (lock) {
            state = "idle";
            downloaded = 0;
            total = -1;
            speed = 0;
            error = "";
        }
    }

    private void setError(String msg) {
        synchronized (lock) {
            state = "error";
            speed = 0;
            error = msg != null ? msg : "未知错误";
        }
    }

    Bridge bridge() {
        return new Bridge();
    }

    public final class Bridge {
        @JavascriptInterface
        public String getAppVersion() {
            return versionJson();
        }

        @JavascriptInterface
        public String getDownloadState() {
            return stateJson();
        }

        @JavascriptInterface
        public void startDownload(String url, String sha256, String version) {
            AppUpdater.this.startDownload(url, sha256, version);
        }

        @JavascriptInterface
        public void cancelDownload() {
            AppUpdater.this.cancelDownload();
        }

        @JavascriptInterface
        public void installDownloaded() {
            AppUpdater.this.installDownloaded();
        }

        @JavascriptInterface
        public void openInBrowser(String url) {
            AppUpdater.this.openInBrowser(url);
        }

        /** Fault zip → system share sheet (WeChat / QQ …). Blocks while it pulls the zip from the engine; "" = opened. */
        @JavascriptInterface
        public String shareFile(String path, String name) {
            return ShareProvider.shareFault(activity, path, name);
        }
    }
}
