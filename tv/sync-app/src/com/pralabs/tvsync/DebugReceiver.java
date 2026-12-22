package com.pralabs.tvsync;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * DEBUG ONLY: direct ADB control of the lights. MUST be removed (with its manifest entry, the
 * "direct" extra in MainActivity and the isDirectActive/releaseDirect hooks) before release.
 *
 *   am broadcast -n com.pralabs.tvsync/.DebugReceiver --es cmd connect|disconnect --es light 41|01|both
 *   am broadcast -n com.pralabs.tvsync/.DebugReceiver --es light 41 --es hex 7E000503FF000000EF [--es mode rsp]
 *
 * "cmd" defaults to "send". mode=rsp uses write-with-response, so the light itself acknowledges.
 * connect stops SyncService first: only one owner per light. Without a direct connection, send
 * falls back to SyncService. Keep the app in the foreground (am start ... --ez direct true),
 * otherwise Android may freeze the process.
 */
public class DebugReceiver extends BroadcastReceiver {
    private static final String TAG = "TvSync";
    /** Direct connections, main thread only. */
    private static final Map<String, MelkLight> DIRECT = new LinkedHashMap<>();

    static boolean isDirectActive() {
        return !DIRECT.isEmpty();
    }

    static void releaseDirect() {
        for (MelkLight l : DIRECT.values()) l.disconnect();
        DIRECT.clear();
    }

    @Override
    public void onReceive(Context ctx, Intent intent) {
        String cmd = intent.getStringExtra("cmd");
        if (cmd == null) cmd = "send";
        String light = intent.getStringExtra("light");
        if (light == null) light = "both";
        if (!light.equals("41") && !light.equals("01") && !light.equals("both")) {
            TvLog.w(TAG, "debug: bad light: " + light);
            return;
        }
        String[] targets = light.equals("both") ? new String[]{"41", "01"} : new String[]{light};

        switch (cmd) {
            case "connect":
                ctx.stopService(new Intent(ctx, SyncService.class));
                for (String t : targets) {
                    MelkLight l = DIRECT.get(t);
                    if (l == null) {
                        l = new MelkLight(ctx, t.equals("41") ? SyncService.ADDR_41 : SyncService.ADDR_01, t);
                        DIRECT.put(t, l);
                    }
                    TvLog.i(TAG, "debug: connect " + t + (l.isReady() ? " (already ready)" : ""));
                    l.skipInit = intent.getBooleanExtra("noinit", false);
                    l.connect();
                }
                break;
            case "disconnect":
                for (String t : targets) {
                    MelkLight l = DIRECT.remove(t);
                    TvLog.i(TAG, "debug: disconnect " + t + (l == null ? " (no direct link)" : ""));
                    if (l != null) l.disconnect();
                }
                break;
            case "send":
                send(intent, light, targets);
                break;
            default:
                TvLog.w(TAG, "debug: unknown cmd: " + cmd);
        }
    }

    private void send(Intent intent, String light, String[] targets) {
        String hex = intent.getStringExtra("hex");
        byte[] frame = hex == null ? null : parseHex(hex);
        if (frame == null) {
            TvLog.w(TAG, "debug: missing or bad hex: " + hex);
            return;
        }
        boolean rsp = "rsp".equals(intent.getStringExtra("mode"));
        TvLog.i(TAG, "debug: raw -> " + light + (rsp ? " (with response): " : ": ") + TvLog.hex(frame));
        if (DIRECT.isEmpty()) {
            SyncService.debugFrame(light, frame);
            return;
        }
        for (String t : targets) {
            MelkLight l = DIRECT.get(t);
            if (l == null || !l.isReady()) {
                TvLog.w(TAG, "debug: " + t + " not ready, frame NOT sent");
                continue;
            }
            l.setWriteWithResponse(rsp);
            l.sendRaw(frame);
        }
    }

    static byte[] parseHex(String s) {
        String clean = s.replace(" ", "").replace(":", "");
        if (clean.isEmpty() || clean.length() % 2 != 0) return null;
        byte[] out = new byte[clean.length() / 2];
        try {
            for (int i = 0; i < out.length; i++) {
                out[i] = (byte) Integer.parseInt(clean.substring(2 * i, 2 * i + 2), 16);
            }
        } catch (NumberFormatException e) {
            return null;
        }
        return out;
    }
}
