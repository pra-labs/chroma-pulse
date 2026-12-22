package com.pralabs.tvsync;

import android.content.ComponentName;
import android.content.Context;
import android.graphics.Bitmap;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSession;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.service.notification.NotificationListenerService;
import android.content.Intent;
import android.util.Log;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * Watches active media sessions (via notification-listener access) and pushes palette colours
 * derived from the playing track's album art to SyncService.
 */
public class TvNotificationListener extends NotificationListenerService {

    private static final String TAG = "TvSync";
    private static final int DEFAULT_COLOUR = 0xFF9030;
    private static final long DEBOUNCE_MS = 500L;
    private static final String IDLE_KEY = "idle";
    private static final long IDLE_DELAY_MS = 5000; // players pause briefly between tracks

    private static final class Attached {
        final MediaController controller;
        final MediaController.Callback callback;

        Attached(MediaController controller, MediaController.Callback callback) {
            this.controller = controller;
            this.callback = callback;
        }
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Map<MediaSession.Token, Attached> attached = new HashMap<>();
    private final MediaSessionManager.OnActiveSessionsChangedListener sessionsListener =
            new MediaSessionManager.OnActiveSessionsChangedListener() {
                @Override
                public void onActiveSessionsChanged(List<MediaController> controllers) {
                    attach(controllers);
                    refresh();
                }
            };

    private MediaSessionManager sessionManager;
    private List<MediaController> active = new ArrayList<>();
    private String lastKey;
    private long lastAppliedAt;
    private int generation;
    private final Runnable idleTask = () -> apply(IDLE_KEY, DEFAULT_COLOUR, DEFAULT_COLOUR);

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        try {
            sessionManager = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            ComponentName cn = new ComponentName(this, TvNotificationListener.class);
            attach(sessionManager.getActiveSessions(cn));
            sessionManager.addOnActiveSessionsChangedListener(sessionsListener, cn, main);
        } catch (SecurityException e) {
            TvLog.w(TAG, "media session access denied", e);
            return;
        }
        refresh();
    }

    @Override
    public void onListenerDisconnected() {
        if (sessionManager != null) {
            sessionManager.removeOnActiveSessionsChangedListener(sessionsListener);
        }
        main.removeCallbacks(idleTask);
        detachAll();
        super.onListenerDisconnected();
    }

    private void attach(List<MediaController> controllers) {
        active = new ArrayList<>();
        if (controllers != null) {
            active.addAll(controllers);
        }
        Map<MediaSession.Token, Attached> keep = new HashMap<>();
        for (MediaController c : active) {
            MediaSession.Token token = c.getSessionToken();
            Attached existing = attached.remove(token);
            if (existing == null) {
                MediaController.Callback cb = new MediaController.Callback() {
                    @Override
                    public void onMetadataChanged(MediaMetadata metadata) {
                        refresh();
                    }

                    @Override
                    public void onPlaybackStateChanged(PlaybackState state) {
                        refresh();
                    }
                };
                c.registerCallback(cb, main);
                existing = new Attached(c, cb);
            }
            keep.put(token, existing);
        }
        for (Attached stale : attached.values()) {
            stale.controller.unregisterCallback(stale.callback);
        }
        attached.clear();
        attached.putAll(keep);
    }

    private void detachAll() {
        for (Attached a : attached.values()) {
            a.controller.unregisterCallback(a.callback);
        }
        attached.clear();
        active = new ArrayList<>();
    }

    private void refresh() {
        MediaController chosen = null;
        for (MediaController c : active) {
            PlaybackState ps = c.getPlaybackState();
            if (ps != null && ps.getState() == PlaybackState.STATE_PLAYING) {
                chosen = c;
                break;
            }
        }

        String key;
        MediaMetadata meta = null;
        if (chosen == null) {
            key = IDLE_KEY;
        } else {
            meta = chosen.getMetadata();
            key = trackKey(chosen, meta);
        }

        long now = SystemClock.uptimeMillis();
        if (key.equals(lastKey) && now - lastAppliedAt < DEBOUNCE_MS) {
            return;
        }

        final int gen = ++generation;
        main.removeCallbacks(idleTask);
        if (chosen == null) {
            main.postDelayed(idleTask, IDLE_DELAY_MS);
            return;
        }

        final String k = key;
        final String title = str(meta, MediaMetadata.METADATA_KEY_TITLE);
        final String artist = str(meta, MediaMetadata.METADATA_KEY_ARTIST);
        if (title.isEmpty() && artist.isEmpty() && !hasArt(meta)) {
            return; // still loading: keep the current colour until real metadata arrives
        }
        ArtLoader.load(this, meta, new ArtLoader.Callback() {
            @Override
            public void onArt(Bitmap bitmap) {
                if (gen != generation) {
                    return; // superseded by a newer refresh
                }
                int[] pair = bitmap == null ? null : Palette.extractTwo(bitmap);
                if (pair == null) {
                    pair = Palette.fallbackFor(title, artist);
                }
                int main = brighten(pair[0]);
                apply(k, main, main); // both lights show the main album colour
            }
        });
    }

    private void apply(String key, int primary, int secondary) {
        lastKey = key;
        lastAppliedAt = SystemClock.uptimeMillis();
        TvLog.d(TAG, String.format("apply %s primary=%06X secondary=%06X", key, primary, secondary));
        if (DebugReceiver.isDirectActive()) return; // debug: ADB owns the lights
        if (!SyncService.isRunning()) {
            TvLog.w(TAG, "SyncService down; starting it from listener");
            try {
                startForegroundService(new Intent(this, SyncService.class));
            } catch (RuntimeException e) {
                TvLog.e(TAG, "could not start SyncService", e);
            }
        }
        SyncService.applyColours(primary, secondary);
    }

    private static boolean hasArt(MediaMetadata meta) {
        if (meta == null) return false;
        return meta.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) != null
                || meta.getBitmap(MediaMetadata.METADATA_KEY_ART) != null
                || !str(meta, MediaMetadata.METADATA_KEY_ALBUM_ART_URI).isEmpty()
                || !str(meta, MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI).isEmpty();
    }

    /** Scale so the strongest channel is full; dim album colours barely light the LEDs. */
    private static int brighten(int c) {
        int r = (c >> 16) & 0xFF, g = (c >> 8) & 0xFF, b = c & 0xFF;
        int max = Math.max(r, Math.max(g, b));
        if (max == 0) return DEFAULT_COLOUR;
        return (r * 255 / max) << 16 | (g * 255 / max) << 8 | (b * 255 / max);
    }

    private static String trackKey(MediaController c, MediaMetadata meta) {
        String id = meta == null ? null : meta.getString(MediaMetadata.METADATA_KEY_MEDIA_ID);
        if (id == null || id.isEmpty()) {
            id = str(meta, MediaMetadata.METADATA_KEY_TITLE) + "|" + str(meta, MediaMetadata.METADATA_KEY_ARTIST);
        }
        return c.getPackageName() + "|" + id;
    }

    private static String str(MediaMetadata meta, String key) {
        if (meta == null) {
            return "";
        }
        String s = meta.getString(key);
        return s == null ? "" : s;
    }
}
