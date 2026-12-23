package org.paracue.beta;

import java.nio.*;
import java.util.*;

/** CPU port of vision/temporal.py. Raw columns keep Py-Feat's native order. */
final class Temporal {
  static final String[] LABELS = {"中性", "高兴", "悲伤", "惊讶", "恐惧", "厌恶", "生气"};
  static final String[] KEYS = {"neutral", "happy", "sad", "surprise", "fear", "disgust", "angry"};
  private static final int[] ORDER = {6, 5, 4, 1, 0, 2, 3};
  final float[] center, scale, inW, inB, depthW, depthB, mixW, mixB, outW, outB;
  private final ArrayList<float[]> rows = new ArrayList<>();
  private final ArrayList<Long> times = new ArrayList<>();
  private boolean lost;

  long start() {
    return times.get(0);
  }

  private static float[] read(FloatBuffer b, int n) {
    float[] w = new float[n];
    b.get(w);
    return w;
  }

  Temporal(ByteBuffer weights) {
    FloatBuffer b = weights.order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer();
    center = read(b, 29);
    scale = read(b, 29);
    inW = read(b, 464);
    inB = read(b, 16);
    depthW = read(b, 80);
    depthB = read(b, 16);
    mixW = read(b, 256);
    mixB = read(b, 16);
    outW = read(b, 192);
    outB = read(b, 6);
    if (b.hasRemaining()) throw new IllegalArgumentException("Conv16");
  }

  void clear() {
    times.clear();
    rows.clear();
    lost = false;
  }

  void missing() {
    lost = true;
  }

  float[] update(long ms, float[] raw, float[] au, float[] va) {
    if (!times.isEmpty()) {
      long delta = ms - times.get(times.size() - 1);
      if (delta <= 0 || delta > (lost ? 500 : 260)) clear();
    }
    lost = false;
    float[] v = new float[29];
    for (int i = 0; i < 7; i++) v[i] = raw[ORDER[i]];
    System.arraycopy(au, 0, v, 7, 20);
    System.arraycopy(va, 0, v, 27, 2);
    times.add(ms);
    rows.add(v);
    while (ms - times.get(0) > 4000) {
      times.remove(0);
      rows.remove(0);
    }
    if (rows.size() < 8) return null;
    float[][] h = new float[24][16];
    int r = 1;
    for (int t = 0; t < 24; t++) {
      double pos = times.get(0) + (ms - times.get(0)) * t / 23.0;
      while (r + 1 < times.size() && times.get(r) < pos) r++;
      float ratio = (float) ((pos - times.get(r - 1)) / (times.get(r) - times.get(r - 1)));
      for (int j = 0; j < 29; j++) {
        float a = rows.get(r - 1)[j];
        float x = (a + (rows.get(r)[j] - a) * ratio - center[j]) / scale[j];
        for (int k = 0; k < 16; k++) h[t][k] += Math.max(-6, Math.min(6, x)) * inW[k * 29 + j];
      }
      for (int k = 0; k < 16; k++) h[t][k] = silu(h[t][k] + inB[k]);
    }
    float[] pool = new float[32];
    Arrays.fill(pool, 16, 32, Float.NEGATIVE_INFINITY);
    for (int t = 0; t < 24; t++) {
      float[] q = depthB.clone();
      for (int k = 0; k < 16; k++)
        for (int j = 0; j < 5; j++) {
          int p = t + j - 2;
          if (p >= 0 && p < 24) q[k] += h[p][k] * depthW[k * 5 + j];
        }
      for (int k = 0; k < 16; k++) {
        float x = mixB[k];
        for (int j = 0; j < 16; j++) x += q[j] * mixW[k * 16 + j];
        float y = silu(x);
        pool[k] += y / 24;
        pool[16 + k] = Math.max(pool[16 + k], y);
      }
    }
    float[] logits = outB.clone(), p = new float[7];
    float max = -Float.MAX_VALUE, sum = 0;
    for (int k = 0; k < 6; k++) {
      for (int j = 0; j < 32; j++) logits[k] += pool[j] * outW[k * 32 + j];
      max = Math.max(max, logits[k]);
    }
    for (int k = 0; k < 6; k++) sum += p[ORDER[k]] = (float) Math.exp(logits[k] - max);
    for (int k = 0; k < 7; k++) p[k] /= sum;
    return p;
  }

  static float silu(float x) {
    return (float) (x / (1 + Math.exp(-x)));
  }
}
