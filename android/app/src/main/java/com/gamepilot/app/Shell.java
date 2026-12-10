package com.gamepilot.app;

import android.content.pm.PackageManager;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.util.concurrent.TimeUnit;

import rikka.shizuku.Shizuku;

/** 以 shell 身份执行命令：经 Shizuku 拉起 sh（相当于电脑上的 adb shell，但不需要电脑）。 */
final class Shell {
    private Shell() {}

    /** Shizuku 在跑，并且已经授权给本 App。 */
    static boolean ready() {
        try {
            return Shizuku.pingBinder() && !Shizuku.isPreV11()
                    && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED;
        } catch (Throwable t) {
            return false;
        }
    }

    static boolean running() {
        try {
            return Shizuku.pingBinder();
        } catch (Throwable t) {
            return false;
        }
    }

    // Shizuku 13 把 newProcess 标成了内部方法，但它仍在、仍能用；用反射调
    private static Process spawn(String cmd) throws Exception {
        Method m = Shizuku.class.getDeclaredMethod("newProcess", String[].class, String[].class, String.class);
        m.setAccessible(true);
        return (Process) m.invoke(null, new String[]{"sh", "-c", cmd}, null, null);
    }

    /** 跑一条命令，返回输出（标准输出 + 错误输出）；超时就结束它。 */
    static Result run(String cmd, long timeoutSec) {
        try {
            Process p = spawn(cmd + " 2>&1");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            Thread reader = new Thread(() -> {
                try (InputStream in = p.getInputStream()) {
                    byte[] buf = new byte[8192];
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        synchronized (out) { out.write(buf, 0, n); }
                    }
                } catch (Exception ignored) {
                }
            });
            reader.start();
            // Shizuku 的进程对象不支持「限时等待」（waitFor(时长) 会抛「process hasn't exited」），
            // 所以在另一个线程里一直等，这边限时 join
            final int[] code = {-1};
            Thread waiter = new Thread(() -> {
                try { code[0] = p.waitFor(); } catch (InterruptedException ignored) {}
            });
            waiter.start();
            waiter.join(TimeUnit.SECONDS.toMillis(timeoutSec));
            boolean done = !waiter.isAlive();
            if (!done) p.destroy();
            reader.join(2000);
            String text;
            synchronized (out) { text = out.toString("UTF-8"); }
            return new Result(done ? code[0] : -1, text.trim());
        } catch (Throwable t) {
            return new Result(-2, t.toString());
        }
    }

    static final class Result {
        final int code;
        final String out;
        Result(int code, String out) { this.code = code; this.out = out; }
        boolean ok() { return code == 0; }
    }
}
