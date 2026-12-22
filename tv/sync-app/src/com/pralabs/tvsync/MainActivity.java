package com.pralabs.tvsync;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.TextView;

/**
 * Launcher screen: starts the sync service and shows the live log (last lines from TvLog).
 */
public class MainActivity extends Activity {
    private static final int REQ_PERMS = 1;
    private TextView log;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean refreshQueued;

    private final Runnable refresh = () -> {
        refreshQueued = false;
        log.setText("TV Light Sync · sync service " + (SyncService.isRunning() ? "running" : "NOT running")
                + "\n\n" + TvLog.recent());
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        log = findViewById(R.id.log);
        TvLog.setOnChange(this::scheduleRefresh);
        scheduleRefresh();

        // DEBUG ONLY: "--ez direct true" shows the log without starting SyncService (see DebugReceiver).
        if (getIntent().getBooleanExtra("direct", false)) return;

        // Start right away when permissions are already granted (ADB grants never show a dialog,
        // so the permission callback below may never fire).
        if (Build.VERSION.SDK_INT < 31 || (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                == PackageManager.PERMISSION_GRANTED
                && checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED)) {
            startSync();
        } else {
            requestPermissions(new String[]{
                    Manifest.permission.BLUETOOTH_SCAN,
                    Manifest.permission.BLUETOOTH_CONNECT,
                    Manifest.permission.POST_NOTIFICATIONS,
            }, REQ_PERMS);
        }
    }

    @Override
    protected void onDestroy() {
        TvLog.setOnChange(null);
        super.onDestroy();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_PERMS) startSync();
    }

    private void startSync() {
        if (!SyncService.isRunning()) {
            TvLog.i("MainActivity", "starting SyncService");
            startForegroundService(new Intent(this, SyncService.class));
        }
        scheduleRefresh();
    }

    /** Coalesces log updates to at most one redraw every 250 ms. */
    private void scheduleRefresh() {
        ui.post(() -> {
            if (!refreshQueued) {
                refreshQueued = true;
                ui.postDelayed(refresh, 250);
            }
        });
    }
}
