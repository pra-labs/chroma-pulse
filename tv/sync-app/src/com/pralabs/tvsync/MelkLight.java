package com.pralabs.tvsync;

import android.annotation.SuppressLint;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.BluetoothStatusCodes;
import android.content.Context;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.util.ArrayDeque;
import java.util.UUID;

/**
 * One Melk / ELK-BLEDOM style LED controller. All state is confined to the main looper:
 * public methods post onto the handler and GATT callbacks are re-posted before touching state.
 */
@SuppressLint("MissingPermission")
public class MelkLight {
    private static final String TAG = "TvSync";
    private static final UUID SERVICE_UUID = UUID.fromString("0000fff0-0000-1000-8000-00805f9b34fb");
    private static final UUID CHAR_UUID = UUID.fromString("0000fff3-0000-1000-8000-00805f9b34fb");
    private static final long RGB_MIN_INTERVAL_MS = 67; // <= 15 colour writes per second
    private static final long BACKOFF_START_MS = 1000;
    private static final long BACKOFF_MAX_MS = 30000;
    private static final long CONNECT_TIMEOUT_MS = 15000;
    private static final long WRITE_WATCHDOG_MS = 1000;
    private static final long INIT_SETTLE_MS = 500; // quiet time after connect, before colour
    private static final long ONCE_TIMEOUT_MS = 10000;
    private static final long LINGER_MS = 300; // after the last ack, before dropping the link

    private final Context ctx;
    private final String address;
    private final String name;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ArrayDeque<byte[]> controlQueue = new ArrayDeque<>();

    private BluetoothGatt gatt;
    private BluetoothGattCharacteristic writeChar;
    private int writeType;
    private volatile boolean ready;
    private boolean wantConnected;
    private boolean writeInFlight;
    private long backoffMs = BACKOFF_START_MS;
    private byte[] pendingRgb;
    private byte[] lastRgb;
    private long lastRgbSentAt;
    private Done done; // set while a sendOnce() is running

    interface Done {
        void done(boolean ok);
    }
    volatile boolean skipInit; // debug: send nothing on connect

    private final Runnable pumpTask = this::pump;
    private final Runnable reconnectTask = this::doConnect;
    private final Runnable connectTimeoutTask = () -> {
        TvLog.w(TAG, "connect timeout");
        fail();
    };

    private final BluetoothGattCallback callback = new BluetoothGattCallback() {
        @Override
        public void onConnectionStateChange(final BluetoothGatt g, final int status, final int newState) {
            TvLog.i(TAG, name + ": cb connectionState status=" + status + " newState=" + newState);
            handler.post(() -> onConnState(g, status, newState));
        }

        @Override
        public void onServicesDiscovered(final BluetoothGatt g, final int status) {
            TvLog.i(TAG, name + ": cb servicesDiscovered status=" + status);
            handler.post(() -> onServices(g, status));
        }

        @Override
        public void onCharacteristicWrite(final BluetoothGatt g, final BluetoothGattCharacteristic c, final int status) {
            TvLog.d(TAG, name + ": cb write status=" + status);
            handler.post(() -> onWriteDone(g, status));
        }
    };

    public MelkLight(Context ctx, String bleAddress, String displayName) {
        this.ctx = ctx.getApplicationContext();
        this.address = bleAddress;
        this.name = displayName;
    }

    /**
     * Connect, power on, send one colour, disconnect. The TV does not reliably deliver frames
     * while it holds both lights, so callers must run these one light at a time.
     */
    void sendOnce(final int rgb, final Done callback) {
        handler.post(() -> {
            handler.removeCallbacks(reconnectTask);
            handler.removeCallbacks(onceOk);
            handler.removeCallbacks(onceTimeout);
            teardown();
            lastRgb = rgbFrame((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF);
            done = callback;
            wantConnected = true;
            backoffMs = BACKOFF_START_MS;
            handler.postDelayed(onceTimeout, ONCE_TIMEOUT_MS);
            doConnect();
        });
    }

    private final Runnable onceOk = () -> finishOnce(true);
    private final Runnable onceTimeout = () -> finishOnce(false);

    private void finishOnce(boolean ok) {
        if (done == null) return;
        Done d = done;
        done = null;
        wantConnected = false;
        handler.removeCallbacks(onceOk);
        handler.removeCallbacks(onceTimeout);
        handler.removeCallbacks(reconnectTask);
        teardown();
        lastRgb = null;
        pendingRgb = null;
        TvLog.i(TAG, name + (ok ? ": colour delivered, link closed" : ": gave up, link closed"));
        d.done(ok);
    }

    public boolean isReady() {
        return ready;
    }

    public void connect() {
        handler.post(() -> {
            if (wantConnected) return;
            wantConnected = true;
            backoffMs = BACKOFF_START_MS;
            doConnect();
        });
    }

    public void disconnect() {
        handler.post(() -> {
            wantConnected = false;
            done = null;
            handler.removeCallbacks(onceOk);
            handler.removeCallbacks(onceTimeout);
            handler.removeCallbacks(reconnectTask);
            teardown();
            pendingRgb = null;
            lastRgb = null;
            TvLog.i(TAG, name + ": disconnected by request");
        });
    }

    public void setPower(boolean on) {
        final byte[] frame = powerFrame(on);
        handler.post(() -> enqueueControl(frame));
    }

    public void setBrightness(int percent) {
        final byte[] frame = brightnessFrame(percent);
        handler.post(() -> enqueueControl(frame));
    }

    /** Debug: queue an arbitrary 9-byte frame as a control write. */
    public void sendRaw(final byte[] frame) {
        handler.post(() -> {
            controlQueue.add(frame);
            pump();
        });
    }

    /** Debug: override the write type for following writes. */
    public void setWriteWithResponse(final boolean withResponse) {
        handler.post(() -> writeType = withResponse
                ? BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                : BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE);
    }

    public void setRgb(int r, int g, int b) {
        final byte[] frame = rgbFrame(clamp(r, 0, 255), clamp(g, 0, 255), clamp(b, 0, 255));
        handler.post(() -> {
            lastRgb = frame;
            pendingRgb = frame; // latest wins; intermediate frames are dropped
            pump();
        });
    }

    // ---- frame builders (from ble-bridge/melk.swift) ----

    static byte[] powerFrame(boolean on) {
        if (on) {
            return new byte[]{0x7E, 0x00, 0x04, (byte) 0xF0, 0x00, 0x01, (byte) 0xFF, 0x00, (byte) 0xEF};
        }
        return new byte[]{0x7E, 0x00, 0x04, 0x00, 0x00, 0x00, (byte) 0xFF, 0x00, (byte) 0xEF};
    }

    static byte[] brightnessFrame(int percent) {
        return new byte[]{0x7E, 0x00, 0x01, (byte) clamp(percent, 0, 100), 0x00, 0x00, 0x00, 0x00, (byte) 0xEF};
    }

    static byte[] rgbFrame(int r, int g, int b) {
        return new byte[]{0x7E, 0x00, 0x05, 0x03, (byte) r, (byte) g, (byte) b, 0x00, (byte) 0xEF};
    }

    private static int clamp(int v, int lo, int hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    // ---- internals (main looper only) ----

    private void enqueueControl(byte[] frame) {
        controlQueue.add(frame);
        pump();
    }

    private BluetoothAdapter adapter() {
        BluetoothManager bm = (BluetoothManager) ctx.getSystemService(Context.BLUETOOTH_SERVICE);
        return bm == null ? null : bm.getAdapter();
    }

    private void doConnect() {
        if (!wantConnected) return;
        BluetoothAdapter adapter = adapter();
        if (adapter == null || !adapter.isEnabled()) {
            TvLog.w(TAG, name + ": bluetooth unavailable");
            scheduleReconnect();
            return;
        }
        try {
            BluetoothDevice dev = adapter.getRemoteDevice(address);
            gatt = dev.connectGatt(ctx, false, callback, BluetoothDevice.TRANSPORT_LE);
        } catch (RuntimeException e) {
            TvLog.e(TAG, name + ": connectGatt failed", e);
            gatt = null;
        }
        if (gatt == null) {
            scheduleReconnect();
            return;
        }
        TvLog.i(TAG, name + ": connecting to " + address);
        handler.postDelayed(connectTimeoutTask, CONNECT_TIMEOUT_MS);
    }

    private void onConnState(BluetoothGatt g, int status, int newState) {
        if (g != gatt) return; // stale callback from a closed gatt
        if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
            TvLog.i(TAG, name + ": connected, discovering services");
            if (!g.discoverServices()) fail();
            return;
        }
        TvLog.w(TAG, name + ": link down status=" + status + " state=" + newState);
        fail();
    }

    private void onServices(BluetoothGatt g, int status) {
        if (g != gatt) return;
        if (status != BluetoothGatt.GATT_SUCCESS) {
            TvLog.w(TAG, name + ": service discovery status=" + status);
            fail();
            return;
        }
        BluetoothGattService svc = g.getService(SERVICE_UUID);
        BluetoothGattCharacteristic ch = svc == null ? null : svc.getCharacteristic(CHAR_UUID);
        if (ch == null) {
            TvLog.w(TAG, name + ": FFF0/FFF3 not found");
            fail();
            return;
        }
        writeChar = ch;
        // Acknowledged writes: one at a time, confirmed by the light.
        writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT;
        ready = true;
        backoffMs = BACKOFF_START_MS;
        handler.removeCallbacks(connectTimeoutTask);
        TvLog.i(TAG, name + ": ready (writeType=" + writeType + ")");
        // Order matters: power on, brightness, pause, then colour. Colour frames are ignored while off.
        controlQueue.clear();
        if (!skipInit) {
            controlQueue.add(powerFrame(true));
        }
        if (lastRgb != null) pendingRgb = lastRgb; // re-apply last colour after (re)connect
        lastRgbSentAt = SystemClock.uptimeMillis() + INIT_SETTLE_MS;
        handler.postDelayed(pumpTask, INIT_SETTLE_MS);
    }

    private void onWriteDone(BluetoothGatt g, int status) {
        if (g != gatt) return;
        handler.removeCallbacks(writeWatchdog);
        writeInFlight = false;
        if (status != BluetoothGatt.GATT_SUCCESS) {
            TvLog.w(TAG, name + ": write status=" + status);
            fail();
            return;
        }
        pump();
        if (done != null && !writeInFlight && controlQueue.isEmpty() && pendingRgb == null) {
            handler.postDelayed(onceOk, LINGER_MS);
        }
    }

    /** Sends at most one GATT write at a time: control frames first, then throttled latest colour. */
    private void pump() {
        if (!ready || writeInFlight || writeChar == null) return;
        byte[] next = controlQueue.poll();
        boolean fromControl = next != null;
        if (next == null && pendingRgb != null) {
            long now = SystemClock.uptimeMillis();
            long wait = lastRgbSentAt + RGB_MIN_INTERVAL_MS - now;
            if (wait > 0) {
                handler.removeCallbacks(pumpTask);
                handler.postDelayed(pumpTask, wait);
                return;
            }
            next = pendingRgb;
            pendingRgb = null;
            lastRgbSentAt = now;
        }
        if (next == null) return;
        if (!send(next)) {
            // Stack busy: keep the frame and retry shortly. Not a link failure.
            if (fromControl) controlQueue.addFirst(next);
            else if (pendingRgb == null) pendingRgb = next;
            handler.removeCallbacks(pumpTask);
            handler.postDelayed(pumpTask, 50);
        }
    }

    @SuppressWarnings("deprecation")
    private boolean send(byte[] frame) {
        boolean ok;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ok = gatt.writeCharacteristic(writeChar, frame, writeType) == BluetoothStatusCodes.SUCCESS;
        } else {
            writeChar.setWriteType(writeType);
            writeChar.setValue(frame);
            ok = gatt.writeCharacteristic(writeChar);
        }
        if (!ok) {
            TvLog.d(TAG, name + ": write refused by stack, will retry");
            return false;
        }
        TvLog.d(TAG, name + ": tx " + TvLog.hex(frame));
        writeInFlight = true;
        // Watchdog: some stacks skip the write callback for write-without-response.
        handler.removeCallbacks(writeWatchdog);
        handler.postDelayed(writeWatchdog, WRITE_WATCHDOG_MS);
        return true;
    }

    private final Runnable writeWatchdog = () -> {
        writeInFlight = false;
        pump();
    };

    private void fail() {
        teardown();
        scheduleReconnect();
    }

    private void teardown() {
        handler.removeCallbacks(writeWatchdog);
        ready = false;
        writeInFlight = false;
        writeChar = null;
        controlQueue.clear();
        handler.removeCallbacks(pumpTask);
        handler.removeCallbacks(connectTimeoutTask);
        if (gatt != null) {
            try {
                gatt.disconnect();
                gatt.close();
            } catch (RuntimeException e) {
                TvLog.w(TAG, name + ": gatt close error", e);
            }
            gatt = null;
        }
    }

    private void scheduleReconnect() {
        if (!wantConnected) return;
        long delay = backoffMs;
        backoffMs = Math.min(backoffMs * 2, BACKOFF_MAX_MS);
        TvLog.i(TAG, name + ": reconnect in " + delay + " ms");
        handler.removeCallbacks(reconnectTask);
        handler.postDelayed(reconnectTask, delay);
    }
}
