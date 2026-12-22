package com.pralabs.tvsync;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.util.Log;

/**
 * Foreground service owning the two Melk lights. It never holds both links: each colour change
 * connects to "41", sends, disconnects, then does the same for "01".
 */
public class SyncService extends Service {
    private static final String TAG = "TvSync";
    private static final String CHANNEL_ID = "tvsync";
    private static final int NOTIF_ID = 1;
    private static final long BETWEEN_LIGHTS_MS = 300;
    static final String ADDR_41 = "BE:69:C8:08:D2:00";
    static final String ADDR_01 = "BE:69:58:07:F8:03";

    private static volatile SyncService instance;
    private static volatile int latestPrimary;
    private static volatile int latestSecondary;
    private static volatile boolean hasColours;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private MelkLight light41;
    private MelkLight light01;
    private boolean busy;
    private boolean dirty;
    private boolean delivered;
    private int sentPrimary;
    private int sentSecondary;

    /** Colours are packed 0xRRGGBB (alpha byte ignored). Safe to call from any thread. */
    public static void applyColours(int primary, int secondary) {
        latestPrimary = primary;
        latestSecondary = secondary;
        hasColours = true;
        final SyncService s = instance;
        if (s == null) {
            TvLog.w(TAG, "applyColours: service not running");
            return;
        }
        s.handler.post(() -> s.apply(primary, secondary));
    }

    /** Debug: send a raw frame to "41", "01" or "both". */
    public static void debugFrame(final String which, final byte[] frame) {
        final SyncService s = instance;
        if (s == null) {
            TvLog.w(TAG, "debugFrame: service not running");
            return;
        }
        s.handler.post(() -> {
            if (!"01".equals(which) && s.light41 != null) s.light41.sendRaw(frame);
            if (!"41".equals(which) && s.light01 != null) s.light01.sendRaw(frame);
        });
    }

    public static boolean isRunning() {
        return instance != null;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        DebugReceiver.releaseDirect(); // debug: never two owners for one light
        createChannel();
        Notification n = buildNotification();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        } else {
            startForeground(NOTIF_ID, n);
        }
        light41 = new MelkLight(this, ADDR_41, "41");
        light01 = new MelkLight(this, ADDR_01, "01");
        if (hasColours) apply(latestPrimary, latestSecondary); // arrived before the service did
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        instance = null;
        handler.removeCallbacksAndMessages(null);
        if (light41 != null) light41.disconnect();
        if (light01 != null) light01.disconnect();
        super.onDestroy();
    }

    private void apply(int primary, int secondary) {
        if (busy) {
            dirty = true; // newest colours are picked up when this round ends
            return;
        }
        if (delivered && primary == sentPrimary && secondary == sentSecondary) return;
        busy = true;
        TvLog.i(TAG, String.format("apply 41=%06X 01=%06X", primary, secondary));
        light41.sendOnce(primary, ok41 -> handler.postDelayed(() ->
                light01.sendOnce(secondary, ok01 -> {
                    busy = false;
                    delivered = ok41 && ok01;
                    sentPrimary = primary;
                    sentSecondary = secondary;
                    if (dirty) {
                        dirty = false;
                        apply(latestPrimary, latestSecondary);
                    }
                }), BETWEEN_LIGHTS_MS));
    }

    private void createChannel() {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) {
            nm.createNotificationChannel(
                    new NotificationChannel(CHANNEL_ID, "TV Sync", NotificationManager.IMPORTANCE_LOW));
        }
    }

    private Notification buildNotification() {
        return new Notification.Builder(this, CHANNEL_ID)
                .setContentTitle("TV Sync")
                .setContentText("Syncing Melk lights")
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setOngoing(true)
                .build();
    }
}
