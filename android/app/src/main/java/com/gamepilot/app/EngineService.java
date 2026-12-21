package com.gamepilot.app;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;

/**
 * 常驻服务：通知栏常驻一条「游戏日常助手」，持有唤醒锁让手机熄屏后 CPU 也不睡（不然到点定时跑不起来），
 * 每 30 秒看一眼引擎：Shizuku 在、引擎没在跑，就（必要时先安装再）启动它。
 * 另外每 10 分钟用系统闹钟叫醒一次自己，被系统杀掉也能回来。
 */
public class EngineService extends Service {
    static final String CHANNEL = "engine";
    static final int NOTE_ID = 1;
    static volatile String status = "启动中";

    private PowerManager.WakeLock wake;
    private Thread loop;
    private volatile boolean quit;

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("gp", MODE_PRIVATE);
    }

    /** 用户在 App 里点了「停止引擎」就不自动拉起，点「启动」再恢复。 */
    static boolean wanted(Context c) {
        return prefs(c).getBoolean("want_running", true);
    }

    static void setWanted(Context c, boolean on) {
        prefs(c).edit().putBoolean("want_running", on).apply();
    }

    static void launch(Context c) {
        c.startForegroundService(new Intent(c, EngineService.class));
    }

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "引擎运行状态", NotificationManager.IMPORTANCE_LOW));
        Notification n = note("启动中");
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTE_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTE_ID, n);
        }
        wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "gamepilot:engine");
        wake.setReferenceCounted(false);
        wake.acquire();
        loop = new Thread(this::watch, "engine-watch");
        loop.start();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        scheduleAlarm(this);
        return START_STICKY;
    }

    private void watch() {
        String last = "";
        while (!quit) {
            String s = check();
            status = s;
            if (!s.equals(last)) {
                getSystemService(NotificationManager.class).notify(NOTE_ID, note(s));
                last = s;
            }
            SystemClock.sleep(30_000);
        }
    }

    String check() {
        return ensure(this);
    }

    /** 一轮检查（必要时安装、启动引擎），返回给人看的状态。
     *  synchronized：后台每 30 秒一轮和 App 里点「启动引擎」会同时进来，两边一起装引擎会互删临时目录，
     *  装出来缺 packs/、config/（2026-12-13 平板全新安装实测）。 */
    static synchronized String ensure(Context c) {
        if (Engine.alive()) {
            // App 更新过、手机上的引擎代码还是旧的：等引擎空闲（没在跑任务）时换上新代码再启动
            if (!Shell.ready()) return "引擎运行中";
            if (Engine.installed(c)) {
                Engine.ensureApkMeta(c);
                return "引擎运行中";
            }
            if (Engine.busy()) return "引擎运行中";
            status = "正在更新引擎";
            Shell.Result r = Engine.install(c);
            if (!r.ok()) return "更新引擎失败：" + tail(r.out);
        }
        if (!Shell.running()) return "等待 Shizuku 启动";
        if (!Shell.ready()) return "Shizuku 还没授权给本 App（打开 App 点授权）";
        if (!wanted(c)) return "引擎已停止（在 App 里点「启动引擎」）";
        String abi = android.os.Build.SUPPORTED_ABIS.length > 0 ? android.os.Build.SUPPORTED_ABIS[0] : "";
        if (!"arm64-v8a".equals(abi)) return "这台设备不受支持：AutoLabs 的引擎只能在 64 位 ARM 手机上运行（这台是 " + abi + "，常见于电脑上的安卓模拟器）";
        if (!Engine.installed(c)) {
            status = "正在安装引擎（约 1 分钟）";
            Shell.Result r = Engine.install(c);
            if (!r.ok()) return "安装引擎失败：" + tail(r.out);
        }
        Shell.Result r = Engine.start();
        for (int i = 0; i < 30 && !Engine.alive(); i++) SystemClock.sleep(1000);
        if (Engine.alive()) return "引擎运行中";
        String why = Shell.run("tail -n 20 /data/local/tmp/gamepilot/app/runs/mobile.log | grep -v '引擎退出' | tail -n 1", 5).out;   // 引擎自己的报错比启动命令的输出有用
        return "引擎没起来：" + tail(why.isEmpty() ? r.out : why) + "\n（可在 GitHub Issues 反馈这句话）";
    }

    static String tail(String s) {
        return s.length() > 120 ? s.substring(s.length() - 120) : s;
    }

    private Notification note(String text) {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_note)
                .setContentTitle("AutoLabs")
                .setContentText(text)
                .setContentIntent(open)
                .setOngoing(true)
                .build();
    }

    static void scheduleAlarm(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        PendingIntent pi = PendingIntent.getBroadcast(c, 1, new Intent(c, WakeReceiver.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        long at = System.currentTimeMillis() + 10 * 60_000L;
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()) {
            am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        } else {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        }
    }

    @Override
    public void onDestroy() {
        quit = true;
        if (loop != null) loop.interrupt();
        if (wake != null && wake.isHeld()) wake.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
