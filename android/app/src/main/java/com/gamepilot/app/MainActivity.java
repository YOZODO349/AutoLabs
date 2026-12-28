package com.gamepilot.app;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsetsController;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import rikka.shizuku.Shizuku;

/**
 * 主界面：引擎在跑就整屏显示面板（引擎自己的网页，和电脑、平板上是同一个页面）；
 * 没在跑就显示准备页：Shizuku 状态、授权、启动 / 停止引擎。
 */
public class MainActivity extends Activity {
    private static final int SETUP_COLOR = Color.rgb(0xf6, 0xf5, 0xf2);
    private final Handler ui = new Handler(Looper.getMainLooper());
    private WebView web;
    private LinearLayout setup;
    private TextView state;
    private Button grant, toggle, reinstall, battery, getShizuku, getShizukuGh, openShizuku, howto;
    private Button retryPanel;
    static final String SHIZUKU_PKG = "moe.shizuku.privileged.api";
    // Shizuku 官方下载页 / GitHub 发布页 / 官方启动教程（2026-12-11 核对过）
    static final String SHIZUKU_SITE = "https://shizuku.rikka.app/zh-hans/download/";
    static final String SHIZUKU_GITHUB = "https://github.com/RikkaApps/Shizuku/releases";
    static final String SHIZUKU_GUIDE = "https://shizuku.rikka.app/zh-hans/guide/setup/";
    private boolean panelShown;
    private FrameLayout root;
    private Integer frameColor;
    private volatile boolean busy;
    private AppUpdater updater;

    private final Shizuku.OnRequestPermissionResultListener onGrant = (code, result) -> {
        if (result == PackageManager.PERMISSION_GRANTED) EngineService.launch(this);
        refresh();
    };

    // 准备页不依赖系统 WebView。只在引擎就绪、需要显示面板时创建。
    private void createPanel() {
        web = new WebView(this);
        WebSettings ws = web.getSettings();
        ws.setCacheMode(WebSettings.LOAD_NO_CACHE);
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(updater.bridge(), "AutoLabAndroid");
        web.addJavascriptInterface(updater.bridge(), "YOAutoAndroid");   // 旧名：还没更新的面板认这个
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, android.webkit.WebResourceRequest req) {
                Uri u = req.getUrl();
                String s = u != null ? u.toString() : "";
                if (s.startsWith(Engine.PANEL)) return false;
                updater.openInBrowser(s);
                return true;
            }

            @Override
            public void onReceivedError(WebView v, android.webkit.WebResourceRequest req,
                                        android.webkit.WebResourceError err) {
                if (v == web && req.isForMainFrame()) showSetup();
            }

            @Override
            public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail detail) {
                if (v == web) panelFailed("系统 WebView 已停止，面板无法显示。");
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient());
        web.setVisibility(View.GONE);
        root.addView(web, 0, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        updater = new AppUpdater(this);
        updater.cleanupStaleApk();
        root = new FrameLayout(this);
        setup = new LinearLayout(this);
        setup.setOrientation(LinearLayout.VERTICAL);
        setup.setGravity(Gravity.CENTER);
        int pad = dp(28);
        setup.setPadding(pad, pad, pad, pad);
        TextView title = new TextView(this);
        title.setText("AutoLabs");
        title.setTextSize(24);
        title.setTextColor(Color.rgb(0x22, 0x22, 0x28));
        title.setGravity(Gravity.CENTER);
        setup.addView(title);
        state = new TextView(this);
        state.setText("正在检查引擎…");
        state.setTextSize(15);
        state.setTextColor(Color.rgb(0x55, 0x55, 0x60));
        state.setGravity(Gravity.CENTER);
        state.setPadding(0, dp(16), 0, dp(20));
        setup.addView(state);
        grant = button("授权 Shizuku", v -> Shizuku.requestPermission(7));
        toggle = button("启动引擎", v -> toggleEngine());
        reinstall = button("重新安装引擎", v -> background(() -> {
            setState("正在安装引擎（约 1 分钟）…");
            Shell.Result r = Engine.install(this);
            if (r.ok()) {
                EngineService.setWanted(this, true);
                EngineService.launch(this);
            }
            setState(r.ok() ? "安装好了，正在启动…" : "安装失败：" + EngineService.tail(r.out));
        }));
        battery = button("电池设置（选「无限制」）", v -> openBatterySettings());
        getShizuku = button("下载 Shizuku（官网）", v -> updater.openInBrowser(SHIZUKU_SITE));
        getShizukuGh = button("从 GitHub 下载 Shizuku", v -> updater.openInBrowser(SHIZUKU_GITHUB));
        openShizuku = button("打开 Shizuku", v -> {
            Intent i = getPackageManager().getLaunchIntentForPackage(SHIZUKU_PKG);
            if (i != null) startActivity(i);
        });
        howto = button("怎么启动 Shizuku（官方图文教程）", v -> updater.openInBrowser(SHIZUKU_GUIDE));
        setup.addView(getShizuku);
        setup.addView(getShizukuGh);
        setup.addView(openShizuku);
        setup.addView(howto);
        setup.addView(grant);
        setup.addView(toggle);
        setup.addView(reinstall);
        setup.addView(battery);
        retryPanel = button("重试", v -> {
            show(retryPanel, false);
            state.setText("正在连接面板…");
            showPanel();
        });
        setup.addView(retryPanel);
        hideSetupButtons();
        setup.setBackgroundColor(SETUP_COLOR);
        root.addView(setup, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        // 内容让开状态栏、刘海（前置摄像头）和底部手势条：Android 15 起 App 默认铺满整个屏幕，面板顶栏会被挡住
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets in = insets.getInsets(
                    android.view.WindowInsets.Type.systemBars() | android.view.WindowInsets.Type.displayCutout());
            v.setPadding(in.left, in.top, in.right, in.bottom);
            return android.view.WindowInsets.CONSUMED;
        });
        setContentView(root);
        // 等视图挂载后再访问系统栏。部分设备此时才会创建窗口的 DecorView。
        root.post(() -> {
            if (!isDestroyed() && !panelShown) applyFrameColor(SETUP_COLOR);
        });

        Shizuku.addRequestPermissionResultListener(onGrant);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(260), ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        b.setLayoutParams(lp);
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void background(Runnable r) {
        if (busy) return;
        busy = true;
        new Thread(() -> {
            try { r.run(); } finally { busy = false; ui.post(this::refresh); }
        }).start();
    }

    private void setState(String s) {
        ui.post(() -> {
            if (canRefresh()) state.setText(s);
        });
    }

    private void toggleEngine() {
        if (busy) return;
        background(() -> {
            EngineService.setWanted(this, true);
            EngineService.launch(this);
            setState("正在启动引擎…");
        });
    }

    private void openBatterySettings() {
        PowerManager pm = getSystemService(PowerManager.class);
        Intent i = pm.isIgnoringBatteryOptimizations(getPackageName())
                ? new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + getPackageName()))
                : new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName()));
        startActivity(i);
    }

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            refresh();
            syncFrameColor();
            ui.postDelayed(this, 1000);
        }
    };

    // 等待用户重试时，轮询和之前已发出的异步请求都不能覆盖故障提示。
    private boolean canRefresh() {
        return !isDestroyed() && retryPanel.getVisibility() != View.VISIBLE;
    }

    private void refresh() {
        if (!canRefresh()) return;
        String abiError = Engine.abiError();
        if (abiError != null) {
            state.setText(abiError);
            hideSetupButtons();
            return;
        }
        new Thread(() -> {
            WakePlan plan = Engine.wakePlan();
            // 已经在运行的旧任务仍可查看、停止；空闲时只打开本次安装启动的面板。
            boolean usable = Engine.current(this, plan) || (plan != null && plan.active);
            boolean running = Shell.running();
            boolean ready = Shell.ready();
            ui.post(() -> {
                if (!canRefresh()) return;
                if (usable) {
                    if (!panelShown) showPanel();
                    return;
                }
                if (panelShown) showSetup();
                boolean installed = shizukuInstalled();
                // 新手机（2026-12-11）：一步一步来，每一步只露出这一步要点的按钮
                show(getShizuku, !installed);
                show(getShizukuGh, !installed);
                show(openShizuku, installed && !running);
                show(howto, installed && !running);
                show(grant, running && !ready);
                boolean updating = EngineService.status.startsWith("正在更新引擎")
                        || EngineService.status.startsWith("正在安装引擎");
                show(toggle, ready && !updating);
                show(reinstall, ready && !updating);
                show(battery, ready);
                toggle.setText("启动引擎");
                toggle.setEnabled(!busy);
                reinstall.setEnabled(!busy);
                if (!busy) {
                    state.setText(!installed ? "第 1 步：安装 Shizuku\n\nAutoLabs 靠 Shizuku（免费、开源）在后台开游戏、点屏幕，不用 root，也不用电脑。\n用下面任一个按钮下载安装，装好后回到这里。"
                            : !running ? "第 2 步：启动 Shizuku\n\n打开 Shizuku，选「通过无线调试启动」，第一次要先配对（按官方教程做一遍，约 3 分钟）。\n手机重启后要再启动一次。"
                            : !ready ? "第 3 步：授权\n\n点下面「授权 Shizuku」，弹窗里选「始终允许」。"
                            : EngineService.status);
                }
            });
        }).start();
    }

    private void hideSetupButtons() {
        for (Button b : new Button[]{grant, toggle, reinstall, battery, getShizuku,
                                    getShizukuGh, openShizuku, howto, retryPanel}) show(b, false);
    }

    private static void show(View v, boolean on) {
        v.setVisibility(on ? View.VISIBLE : View.GONE);
    }

    private boolean shizukuInstalled() {
        try {
            getPackageManager().getPackageInfo(SHIZUKU_PKG, 0);
            return true;
        } catch (PackageManager.NameNotFoundException e) {
            return false;
        }
    }

    /** 四周（状态栏、刘海、手势条后面）的底色：跟面板顶栏一个颜色，面板切亮 / 暗时跟着变。 */
    private void applyFrameColor(int color) {
        if (frameColor != null && color == frameColor) return;
        WindowInsetsController controller = root.getWindowInsetsController();
        if (controller == null) return;  // 尚未挂载，下次同步再试，不能提前缓存颜色
        root.setBackgroundColor(color);
        boolean light = Color.luminance(color) > 0.5f;
        int flags = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        controller.setSystemBarsAppearance(light ? flags : 0, flags);
        frameColor = color;
    }

    private void syncFrameColor() {
        if (!panelShown) { applyFrameColor(SETUP_COLOR); return; }
        WebView current = web;
        current.evaluateJavascript("getComputedStyle(document.querySelector('header')).backgroundColor", v -> {
            if (!panelShown || current != web) return;
            java.util.regex.Matcher m = java.util.regex.Pattern.compile("([0-9]+)[^0-9]+([0-9]+)[^0-9]+([0-9]+)").matcher(v == null ? "" : v);
            if (m.find()) applyFrameColor(Color.rgb(Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(3))));
        });
    }

    private void showPanel() {
        if (!canRefresh()) return;
        try {
            if (web == null) createPanel();
            panelShown = true;
            web.setVisibility(View.VISIBLE);
            setup.setVisibility(View.GONE);
            web.loadUrl(Engine.PANEL);
        } catch (RuntimeException | LinkageError e) {
            Log.e("AutoLabs", "Cannot initialize panel WebView", e);
            panelFailed("面板加载失败，请检查或更新系统 WebView 后重试。");
        }
    }

    private void panelFailed(String message) {
        releasePanel();
        setup.setVisibility(View.VISIBLE);
        hideSetupButtons();
        state.setText(message);
        // 用户手动重试，避免轮询不停重建损坏的 WebView。
        show(retryPanel, true);
    }

    private void releasePanel() {
        panelShown = false;
        WebView old = web;
        web = null;
        if (old == null) return;
        root.removeView(old);
        try {
            old.destroy();
        } catch (RuntimeException | LinkageError e) {
            Log.w("AutoLabs", "Cannot release panel WebView", e);
        }
    }

    private void showSetup() {
        panelShown = false;
        web.setVisibility(View.GONE);
        setup.setVisibility(View.VISIBLE);
    }

    @Override
    protected void onResume() {
        super.onResume();
        EngineService.launch(this);
        if (updater != null) updater.refreshCanInstall();
        ui.post(poll);
    }

    @Override
    protected void onPause() {
        super.onPause();
        ui.removeCallbacks(poll);
    }

    @Override
    public void onBackPressed() {
        if (panelShown && web.canGoBack()) {
            web.goBack();
        } else {
            moveTaskToBack(true);       // 返回键只把 App 收到后台，不关；引擎本来就在后台跑
        }
    }

    @Override
    protected void onDestroy() {
        ui.removeCallbacks(poll);
        releasePanel();
        Shizuku.removeRequestPermissionResultListener(onGrant);
        super.onDestroy();
    }
}
