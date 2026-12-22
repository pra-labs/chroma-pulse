package com.pralabs.tvsync;

import android.graphics.Bitmap;
import android.graphics.Color;

/** Derives a two-colour accent pair from album art, or a deterministic fallback from track metadata. */
public final class Palette {

    private static final int SAMPLE = 32;
    private static final int BINS = 12;
    private static final float BIN_DEG = 360f / BINS;
    private static final float MIN_VALUE = 0.12f;
    private static final float MIN_SAT = 0.15f;
    private static final float NEAR_WHITE_VALUE = 0.97f;
    private static final float NEAR_WHITE_SAT = 0.1f;
    private static final float MIN_DISPLAY_SAT = 0.6f;
    private static final float MIN_HUE_SEPARATION = 60f;

    private Palette() {
    }

    /**
     * Returns {primaryRgb, secondaryRgb} as 0xRRGGBB, or null when the bitmap has no usable pixels.
     */
    public static int[] extractTwo(Bitmap src) {
        if (src == null) {
            return null;
        }
        Bitmap work = src;
        Bitmap small = null;
        try {
            if (work.getConfig() == Bitmap.Config.HARDWARE) {
                work = work.copy(Bitmap.Config.ARGB_8888, false);
                if (work == null) {
                    return null;
                }
            }
            small = Bitmap.createScaledBitmap(work, SAMPLE, SAMPLE, true);
            int[] px = new int[SAMPLE * SAMPLE];
            small.getPixels(px, 0, SAMPLE, 0, 0, SAMPLE, SAMPLE);
            return pick(px);
        } catch (RuntimeException e) {
            return null;
        } finally {
            if (small != null && small != work) {
                small.recycle();
            }
            if (work != src) {
                work.recycle();
            }
        }
    }

    private static int[] pick(int[] px) {
        float[] hsv = new float[3];
        float[] binWeight = new float[BINS];
        long[] sumR = new long[BINS];
        long[] sumG = new long[BINS];
        long[] sumB = new long[BINS];
        int[] count = new int[BINS];

        for (int p : px) {
            int r = (p >> 16) & 0xFF;
            int g = (p >> 8) & 0xFF;
            int b = p & 0xFF;
            Color.RGBToHSV(r, g, b, hsv);
            float h = hsv[0];
            float s = hsv[1];
            float v = hsv[2];
            if (v < MIN_VALUE || s < MIN_SAT) {
                continue;
            }
            if (v > NEAR_WHITE_VALUE && s < NEAR_WHITE_SAT) {
                continue;
            }
            int bin = ((int) (h / BIN_DEG)) % BINS;
            binWeight[bin] += s * v;
            sumR[bin] += r;
            sumG[bin] += g;
            sumB[bin] += b;
            count[bin]++;
        }

        int best = -1;
        for (int i = 0; i < BINS; i++) {
            if (count[i] > 0 && (best < 0 || binWeight[i] > binWeight[best])) {
                best = i;
            }
        }
        if (best < 0) {
            return null;
        }

        float bestHue = binCentre(best);
        int second = -1;
        for (int i = 0; i < BINS; i++) {
            if (count[i] == 0 || hueDistance(binCentre(i), bestHue) < MIN_HUE_SEPARATION) {
                continue;
            }
            if (second < 0 || binWeight[i] > binWeight[second]) {
                second = i;
            }
        }

        int primary = averageDisplay(sumR[best], sumG[best], sumB[best], count[best]);
        int secondary;
        if (second >= 0) {
            secondary = averageDisplay(sumR[second], sumG[second], sumB[second], count[second]);
        } else {
            // Only one hue family in the art: pair the primary with its 60-degree neighbour.
            secondary = shiftHue(primary, MIN_HUE_SEPARATION);
        }
        return new int[] {primary, secondary};
    }

    private static float binCentre(int bin) {
        return bin * BIN_DEG + BIN_DEG / 2f;
    }

    private static float hueDistance(float a, float b) {
        float d = Math.abs(a - b) % 360f;
        return Math.min(d, 360f - d);
    }

    private static int averageDisplay(long r, long g, long b, int n) {
        int rgb = (int) (r / n) << 16 | (int) (g / n) << 8 | (int) (b / n);
        float[] hsv = new float[3];
        Color.RGBToHSV((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF, hsv);
        if (hsv[1] < MIN_DISPLAY_SAT) {
            hsv[1] = MIN_DISPLAY_SAT;
        }
        return Color.HSVToColor(hsv) & 0xFFFFFF;
    }

    private static int shiftHue(int rgb, float degrees) {
        float[] hsv = new float[3];
        Color.RGBToHSV((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF, hsv);
        hsv[0] = (hsv[0] + degrees) % 360f;
        return Color.HSVToColor(hsv) & 0xFFFFFF;
    }

    /** Deterministic, saturated, bright-enough pair derived from title and artist. */
    public static int[] fallbackFor(String title, String artist) {
        String key = (title == null ? "" : title) + "\u001f" + (artist == null ? "" : artist);
        int h = key.hashCode();
        h ^= h >>> 16;
        h *= 0x45d9f3b;
        h ^= h >>> 16;

        int hue1 = Math.floorMod(h, 360);
        int offset = 60 + Math.floorMod(h >>> 16, 120);
        int hue2 = (hue1 + offset) % 360;
        float sat1 = 0.70f + (((h >>> 4) & 0x3) * 0.05f);
        float sat2 = 0.70f + (((h >>> 8) & 0x3) * 0.05f);
        return new int[] {
            Color.HSVToColor(new float[] {hue1, sat1, 0.90f}) & 0xFFFFFF,
            Color.HSVToColor(new float[] {hue2, sat2, 0.90f}) & 0xFFFFFF
        };
    }
}
