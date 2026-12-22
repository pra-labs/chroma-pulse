package com.pralabs.tvsync;

import android.util.Log;

import java.util.ArrayDeque;
import java.util.Locale;

/**
 * Logcat wrapper that also keeps the last lines in memory so the TV screen can show them.
 * Logcat tag is the caller's tag, "TvSync" everywhere (filter with: logcat -s TvSync).
 */
final class TvLog {
    private static final int MAX_LINES = 60;
    private static final ArrayDeque<String> RECENT = new ArrayDeque<>();
    private static volatile Runnable onChange;

    private TvLog() {}

    static void setOnChange(Runnable r) {
        onChange = r;
    }

    static synchronized String recent() {
        StringBuilder sb = new StringBuilder();
        for (String line : RECENT) sb.append(line).append('\n');
        return sb.toString();
    }

    static void d(String tag, String msg) { record('D', tag, msg); Log.d(tag, msg); }
    static void i(String tag, String msg) { record('I', tag, msg); Log.i(tag, msg); }
    static void w(String tag, String msg) { record('W', tag, msg); Log.w(tag, msg); }
    static void w(String tag, String msg, Throwable t) {
        record('W', tag, msg + " " + t);
        Log.w(tag, msg, t);
    }
    static void e(String tag, String msg) { record('E', tag, msg); Log.e(tag, msg); }
    static void e(String tag, String msg, Throwable t) {
        record('E', tag, msg + " " + t);
        Log.e(tag, msg, t);
    }

    static String hex(byte[] b) {
        StringBuilder sb = new StringBuilder();
        for (byte x : b) sb.append(String.format(Locale.US, "%02X ", x & 0xFF));
        return sb.toString().trim();
    }

    private static synchronized void record(char level, String tag, String msg) {
        String t = String.format(Locale.US, "%tT", System.currentTimeMillis());
        RECENT.addLast(t + " " + level + " " + tag + ": " + msg);
        while (RECENT.size() > MAX_LINES) RECENT.removeFirst();
        Runnable r = onChange;
        if (r != null) r.run();
    }
}
