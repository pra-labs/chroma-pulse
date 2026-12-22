package com.pralabs.blescan;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.widget.TextView;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Scans for BLE peripherals for 15 seconds and lists anything that looks like a MELK/ELK light.
 * Test-only: no connection is made, so it does not interfere with the lights' other centrals.
 */
public class MainActivity extends Activity {
    private static final long SCAN_MS = 15_000;
    private static final int REQ_PERMS = 1;

    private TextView log;
    private BluetoothLeScanner scanner;
    private final Map<String, String> found = new LinkedHashMap<>();
    private final Handler main = new Handler(Looper.getMainLooper());

    private final ScanCallback callback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            String name = result.getDevice().getName();
            if (name == null) name = result.getScanRecord() != null ? result.getScanRecord().getDeviceName() : null;
            if (name == null) name = "(no name)";
            String key = result.getDevice().getAddress();
            String line = name + "  " + key + "  RSSI " + result.getRssi();
            synchronized (found) {
                found.put(key, line);
            }
            render("Scanning… (" + found.size() + " devices seen)");
        }

        @Override
        public void onScanFailed(int errorCode) {
            render("Scan failed, error code " + errorCode);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        log = findViewById(R.id.log);

        if (Build.VERSION.SDK_INT >= 31) {
            requestPermissions(new String[]{
                    Manifest.permission.BLUETOOTH_SCAN,
                    Manifest.permission.BLUETOOTH_CONNECT,
            }, REQ_PERMS);
        } else {
            requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION}, REQ_PERMS);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_PERMS) startScan();
    }

    private void startScan() {
        BluetoothManager bm = (BluetoothManager) getSystemService(BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = bm == null ? null : bm.getAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            render("Bluetooth is off or unavailable on this device.");
            return;
        }
        scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) {
            render("No BLE scanner available (adapter reports no LE support).");
            return;
        }
        found.clear();
        render("Scanning for " + (SCAN_MS / 1000) + "s…");
        scanner.startScan(callback);
        main.postDelayed(this::finishScan, SCAN_MS);
    }

    private void finishScan() {
        try {
            if (scanner != null) scanner.stopScan(callback);
        } catch (SecurityException ignored) {
        }
        StringBuilder sb = new StringBuilder("Scan finished.\n\nAll devices (" + found.size() + "):\n");
        synchronized (found) {
            for (String line : found.values()) sb.append(line).append('\n');
        }
        sb.append("\nLights (name starts with MELK or ELK):\n");
        boolean any = false;
        synchronized (found) {
            for (String line : found.values()) {
                if (line.startsWith("MELK") || line.startsWith("ELK")) {
                    sb.append(line).append('\n');
                    any = true;
                }
            }
        }
        if (!any) sb.append("(none)\n");
        render(sb.toString());
    }

    private void render(String text) {
        main.post(() -> log.setText(text));
    }
}
