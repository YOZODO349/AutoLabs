package com.gamepilot.app;

/** Epoch milliseconds for the alarm, uptime delays for in-process checks (which cannot wake the phone). */
final class WakePlan {
    final boolean active, due;
    final long next;
    final String engineVersion;

    WakePlan(boolean active, boolean due, long next, String engineVersion) {
        this.active = active;
        this.due = due;
        this.next = next;
        this.engineVersion = engineVersion;
    }

    boolean matches(String expected) {
        return !expected.isEmpty() && expected.equals(engineVersion);
    }

    long checkDelay() {
        return active || due ? 15_000L : next > 0 ? 300_000L : 900_000L;
    }

    static long recovery(long now, long previous, int failures) {
        // Keep an imminent scheduled alarm. Retry a missed wake within the one-hour grace period.
        if (previous > now) return previous;
        if (previous == 0 || failures > 4) return 0;
        return now + 12 * 60_000L;
    }
}
