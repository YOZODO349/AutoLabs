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
import android.os.Handler;
import android.os.HandlerThread;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;

/** 闹钟负责从休眠中唤醒。空闲探活只用 uptime，设备睡眠期间不会因轮询被唤醒。 */
public class EngineService extends Service {
    static final String CHANNEL = "engine";
    static final int NOTE_ID = 1;
    static volatile String status = "启动中";

    private PowerManager.WakeLock wake;
    private static final String STOP = "com.gamepilot.app.STOP_ENGINE";
    private static final String NEXT = "next_alarm_ms";
    private HandlerThread loop;
    private Handler work;
    private final Runnable tick = this::watch;
    private String last = "";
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
        launch(c, false);
    }

    static void launch(Context c, boolean alarm) {
        if (wanted(c)) c.startForegroundService(new Intent(c, EngineService.class).putExtra("alarm", alarm));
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
        loop = new HandlerThread("engine-watch");
        loop.start();
        work = new Handler(loop.getLooper());
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (!wanted(this) || Engine.abiError() != null) {
            scheduleAlarm(this, 0);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (intent != null && STOP.equals(intent.getAction())) {
            work.post(this::stopIdle);
            return START_NOT_STICKY;
        }
        // Bridge alarm delivery to the scheduler. Never hold an unbounded lock.
        if (intent != null && intent.getBooleanExtra("alarm", false)) wake.acquire(90_000L);
        work.removeCallbacks(tick);
        work.post(tick);
        return START_STICKY;
    }

    private void stopIdle() {
        WakePlan plan = Engine.wakePlan();
        if (plan == null || plan.active || plan.due || !Shell.ready()) {
            watch();
            return;
        }
        setWanted(this, false);
        if (!Engine.stop().ok()) {
            setWanted(this, true);
            watch();
            return;
        }
        quit = true;
        status = "引擎已停止";
        work.removeCallbacksAndMessages(null);
        scheduleAlarm(this, 0);
        release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
    }

    private synchronized void release() {
        if (wake != null && wake.isHeld()) wake.release();
    }

    private void watch() {
        if (quit || !wanted(this)) return;
        WakePlan plan = Engine.wakePlan();
        String text = "引擎运行中";
        if (!Engine.current(this, plan)) {
            text = ensure(this);
            plan = Engine.wakePlan();
        }
        boolean current = Engine.current(this, plan);
        if (quit || !wanted(this)) return;
        boolean idle = plan != null && !plan.active && !plan.due;
        if (plan != null) {
            if (idle) release();
            else synchronized (this) {
                if (!quit) wake.acquire(120_000L);
            }
            scheduleAlarm(this, plan.next);
            if (plan.active) text = current ? "任务运行中" : "任务结束后自动更新引擎";
        } else {
            // A failed health check is not a command to erase the last scheduled alarm.
            recoverAlarm(this);
        }
        status = text;
        String key = text + idle;
        if (!quit && !key.equals(last)) {
            getSystemService(NotificationManager.class).notify(NOTE_ID, note(text, idle));
            last = key;
        }
        if (!quit && !work.hasCallbacks(tick)) {
            long delay = plan != null && (current || !idle) ? plan.checkDelay() : 60_000L;
            work.postDelayed(tick, delay);
        }
    }

    /** 一轮检查（必要时安装、启动引擎），返回给人看的状态。
     *  synchronized：服务检查与手动启动可能同时进来，两边一起装引擎会互删临时目录，
     *  装出来缺 packs/、config/（2026-12-13 平板全新安装实测）。 */
    static synchronized String ensure(Context c) {
        if (!wanted(c)) return "引擎已停止";
        String error = Engine.abiError();
        if (error != null) return error;
        if (Engine.alive()) {
            // App 更新过、手机上的引擎代码还是旧的：等引擎空闲（没在跑任务）时换上新代码再启动
            WakePlan plan = Engine.wakePlan();
            if (Engine.current(c, plan)) return "引擎运行中";
            if (Engine.busy()) return "任务结束后自动更新引擎";
            if (!Shell.running()) return "请先启动 Shizuku，才能更新引擎";
            if (!Shell.ready()) return "请打开 AutoLabs 授权 Shizuku，才能更新引擎";
            status = "正在更新引擎";
            Shell.Result r = Engine.install(c);
            if (!r.ok()) return "更新引擎失败：" + tail(r.out);
        }
        if (!Shell.running()) return "等待 Shizuku 启动";
        if (!Shell.ready()) return "Shizuku 还没授权给本 App（打开 App 点授权）";
        if (!wanted(c)) return "引擎已停止（在 App 里点「启动引擎」）";
        if (!Engine.installed(c)) {
            status = "正在安装引擎（约 1 分钟）";
            Shell.Result r = Engine.install(c);
            if (!r.ok()) return "安装引擎失败：" + tail(r.out);
        }
        Shell.Result r = Engine.start();
        for (int i = 0; i < 30 && !Engine.alive(); i++) SystemClock.sleep(1000);
        if (Engine.alive()) return Engine.current(c, Engine.wakePlan())
                ? "引擎运行中" : "引擎版本尚未更新，正在等待重试";
        String why = Shell.run("tail -n 20 /data/local/tmp/gamepilot/app/runs/mobile.log | grep -v '引擎退出' | tail -n 1", 5).out;   // 引擎自己的报错比启动命令的输出有用
        return "引擎没起来：" + tail(why.isEmpty() ? r.out : why) + "\n（可在 GitHub Issues 反馈这句话）";
    }

    static String tail(String s) {
        return s.length() > 120 ? s.substring(s.length() - 120) : s;
    }

    private Notification note(String text) {
        return note(text, false);
    }

    private Notification note(String text, boolean idle) {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder b = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_note)
                .setContentTitle("AutoLabs")
                .setContentText(text)
                .setContentIntent(open)
                .setOngoing(true);
        if (idle) {
            PendingIntent stop = PendingIntent.getService(this, 2,
                    new Intent(this, EngineService.class).setAction(STOP), PendingIntent.FLAG_IMMUTABLE);
            b.addAction(new Notification.Action.Builder(null, "停止引擎", stop).build());
        }
        return b.build();
    }

    static void recoverAlarm(Context c) {
        SharedPreferences p = prefs(c);
        int tries = p.getInt("alarm_retries", 0) + 1;
        long at = WakePlan.recovery(System.currentTimeMillis(), p.getLong(NEXT, 0), tries);
        scheduleAlarm(c, at);
        p.edit().putInt("alarm_retries", tries).apply();
    }

    static void scheduleAlarm(Context c, long at) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        PendingIntent pi = PendingIntent.getBroadcast(c, 1, new Intent(c, WakeReceiver.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        if (!wanted(c)) at = 0;
        prefs(c).edit().putLong(NEXT, at).remove("alarm_retries").apply();
        if (at <= 0) {
            am.cancel(pi);
            return;
        }
        try {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || am.canScheduleExactAlarms()) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
                return;
            }
        } catch (SecurityException revokedDuringCheck) { /* permission changed while scheduling */ }
        am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
    }

    @Override
    public void onDestroy() {
        quit = true;
        if (work != null) work.removeCallbacksAndMessages(null);
        if (loop != null) loop.quitSafely();
        release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
