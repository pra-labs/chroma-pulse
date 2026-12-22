package com.pralabs.tvsync;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.media.MediaMetadata;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/** Resolves album art for a MediaMetadata off the main thread and delivers it on the main looper. */
public final class ArtLoader {

    public interface Callback {
        /** Called on the main thread with the art, or null when none could be loaded. */
        void onArt(Bitmap bitmap);
    }

    private static final String TAG = "TvSync";
    private static final int MAX_SIDE = 256;
    private static final int TIMEOUT_MS = 5000;
    private static final int MAX_BYTES = 8 * 1024 * 1024;

    private ArtLoader() {
    }

    public static void load(final Context ctx, final MediaMetadata meta, final Callback cb) {
        if (cb == null) {
            return;
        }
        try {
            if (meta == null) {
                deliver(cb, null);
                return;
            }
            Bitmap embedded = meta.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART);
            if (embedded == null) {
                embedded = meta.getBitmap(MediaMetadata.METADATA_KEY_ART);
            }
            if (embedded != null) {
                TvLog.d(TAG, "art source: bitmap (" + embedded.getWidth() + "x" + embedded.getHeight() + ")");
                deliver(cb, embedded);
                return;
            }
            final String uri = firstNonEmpty(
                    meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ART_URI),
                    meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI));
            if (uri == null) {
                TvLog.d(TAG, "art source: none (no bitmap, no URI)");
                deliver(cb, null);
                return;
            }
            TvLog.d(TAG, "art source: uri " + uri);
            new Thread(new Runnable() {
                @Override
                public void run() {
                    deliver(cb, fetch(ctx, uri));
                }
            }, "tvsync-art").start();
        } catch (Exception e) {
            TvLog.w(TAG, "art load failed", e);
            deliver(cb, null);
        }
    }

    private static Bitmap fetch(Context ctx, String uri) {
        try {
            Uri parsed = Uri.parse(uri);
            String scheme = parsed.getScheme();
            if (scheme == null) {
                return null;
            }
            byte[] data;
            if ("content".equalsIgnoreCase(scheme)) {
                data = readContent(ctx, parsed);
            } else if ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme)) {
                data = readHttp(uri);
            } else {
                return null;
            }
            return data == null ? null : decodeScaled(data);
        } catch (Exception | OutOfMemoryError e) {
            TvLog.w(TAG, "art fetch failed for " + uri, e);
            return null;
        }
    }

    private static byte[] readContent(Context ctx, Uri uri) throws Exception {
        InputStream in = ctx.getContentResolver().openInputStream(uri);
        if (in == null) {
            return null;
        }
        return readAll(in);
    }

    private static byte[] readHttp(String uri) throws Exception {
        HttpURLConnection conn = (HttpURLConnection) new URL(uri).openConnection();
        try {
            conn.setConnectTimeout(TIMEOUT_MS);
            conn.setReadTimeout(TIMEOUT_MS);
            conn.setInstanceFollowRedirects(true);
            if (conn.getResponseCode() != HttpURLConnection.HTTP_OK) {
                return null;
            }
            return readAll(conn.getInputStream());
        } finally {
            conn.disconnect();
        }
    }

    private static byte[] readAll(InputStream in) throws Exception {
        try {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
                if (out.size() > MAX_BYTES) {
                    return null;
                }
            }
            return out.toByteArray();
        } finally {
            in.close();
        }
    }

    /** Decodes with a power-of-two sample size so the longest side is at most MAX_SIDE. */
    private static Bitmap decodeScaled(byte[] data) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            return null;
        }
        int longest = Math.max(bounds.outWidth, bounds.outHeight);
        int sample = 1;
        while (longest / sample > MAX_SIDE) {
            sample *= 2;
        }
        BitmapFactory.Options opts = new BitmapFactory.Options();
        opts.inSampleSize = sample;
        return BitmapFactory.decodeByteArray(data, 0, data.length, opts);
    }

    private static void deliver(final Callback cb, final Bitmap bitmap) {
        new Handler(Looper.getMainLooper()).post(new Runnable() {
            @Override
            public void run() {
                cb.onArt(bitmap);
            }
        });
    }

    private static String firstNonEmpty(String a, String b) {
        if (a != null && !a.isEmpty()) {
            return a;
        }
        if (b != null && !b.isEmpty()) {
            return b;
        }
        return null;
    }
}
