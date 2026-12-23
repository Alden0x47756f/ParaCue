package org.paracue.beta;

import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** Port of vision/dynamics.py; all appearance features expire after five seconds. */
final class Dynamics {
  static final int[] ORDER = {6, 5, 4, 1, 0, 2, 3},
      LIPS = {3, 16, 11, 12, 17, 20, 23, 24},
      LEFT = {73, 48, 63, 77};
  static final String BASE = "anchor.base.";
  final Map<String, float[]> w = new HashMap<>();
  final List<Long> t = new ArrayList<>();
  final List<float[]> x = new ArrayList<>();
  boolean lost;

  Dynamics(ByteBuffer b) {
    b.order(ByteOrder.LITTLE_ENDIAN);
    while (b.hasRemaining()) {
      int n = b.getInt(), size = b.getInt();
      byte[] name = new byte[n];
      b.get(name);
      float[] v = new float[size];
      b.asFloatBuffer().get(v);
      b.position(b.position() + size * 4);
      w.put(new String(name, StandardCharsets.UTF_8), v);
    }
  }

  void clear() {
    x.clear();
    t.clear();
    lost = false;
  }

  static float half(float v) {
    if (v == 0) return 0;
    double unit = Math.scalb(1., Math.max(-24, Math.getExponent(v) - 10));
    return (float) (Math.rint(v / unit) * unit);
  }

  static float[] row(Vision.Result r, float[] latent) {
    float[] z = new float[1108];
    for (int i = 0; i < 7; i++) z[i] = r.expression[ORDER[i]];
    System.arraycopy(r.au, 0, z, 7, 20);
    System.arraycopy(r.va, 0, z, 27, 2);
    System.arraycopy(r.shapes, 0, z, 29, 52);
    for (int i = 0; i < 3; i++) z[81 + i] = (float) Math.toDegrees(r.pose[i]);
    System.arraycopy(latent, 0, z, 84, 1024);
    for (int i = 29; i < z.length; i++) z[i] = half(z[i]);
    return z;
  }

  float[] update(long ms, float[] row) {
    if (!t.isEmpty()) {
      long d = ms - t.get(t.size() - 1);
      if (d <= 0 || d > (lost ? 500 : 260)) clear();
    }
    lost = false;
    t.add(ms);
    x.add(row);
    while (ms - t.get(0) >= 5000) {
      x.remove(0);
      t.remove(0);
    }
    int k = 0;
    while (ms - t.get(k) > 4000) k++;
    long span = ms - t.get(k);
    if (t.size() - k < 8 || span < 680) return null;
    float[][] z = new float[24][1108];
    for (int i = 0, j = k + 1; i < 24; i++) {
      double at = t.get(k) + span * i / 23.;
      while (j < t.size() - 1 && t.get(j) < at) j++;
      float a = (float) ((at - t.get(j - 1)) / (t.get(j) - t.get(j - 1)));
      float[] l = x.get(j - 1), r = x.get(j);
      for (int d = 0; d < 1108; d++) z[i][d] = l[d] + (r[d] - l[d]) * a;
    }
    return predict(z, span, articulation(ms));
  }

  float[] articulation(long ms) {
    float[][] g = new float[5][12];
    int[] count = new int[5];
    float[] prev = null;
    for (int i = 0; i < t.size(); i++) {
      long ago = ms - t.get(i);
      float[] a = x.get(i), v = new float[12];
      for (int j = 0; j < 8; j++) v[j] = a[LIPS[j]];
      for (int j = 0; j < 4; j++) v[8 + j] = (a[LEFT[j]] + a[LEFT[j] + 1]) * .5f;
      int b =
          ago < 220
              ? 0
              : ago >= 360 && ago < 740 ? 1 : ago >= 760 && ago < 1850 ? 2 : ago >= 1850 ? 3 : -1;
      if (b >= 0) {
        count[b]++;
        for (int j = 0; j < 12; j++) g[b][j] += v[j];
      }
      if (ago < 640) {
        count[4]++;
        if (prev != null) for (int j = 0; j < 12; j++) g[4][j] += Math.abs(v[j] - prev[j]);
      }
      prev = v;
    }
    float[] out = new float[60];
    for (int b = 0; b < 5; b++)
      for (int j = 0; j < 12; j++) {
        g[b][j] = count[b] > 0 ? g[b][j] / count[b] : g[b - 1][j];
        out[b * 12 + j] = b == 0 || b == 4 ? g[b][j] : g[0][j] - g[b][j];
      }
    return out;
  }

  static float clamp(float x, float limit) {
    return Math.max(-limit, Math.min(limit, x));
  }

  static float[] motion(float[][] z, long span) {
    float[][] means = new float[5][29];
    float[] ages = new float[5];
    int[] n = new int[5];
    for (int i = 0; i < 24; i++) {
      float lag = (i < 12 ? 1 - i * (1f / 23) : (23 - i) * (1f / 23)) * span;
      int b = lag < 240 ? 0 : lag < 560 ? 1 : lag < 1000 ? 2 : lag < 2000 ? 3 : 4;
      n[b]++;
      ages[b] += lag;
      for (int j = 0; j < 29; j++) means[b][j] += z[i][j];
    }
    float[] out = new float[269];
    for (int b = 0; b < 5; b++)
      if (n[b] > 0) {
        float dt = (ages[b] / n[b] - ages[0] / n[0]) / 1000;
        for (int j = 0; j < 29; j++) {
          float v = means[b][j] / n[b];
          int k = b * 29 + j;
          out[k] = b == 0 ? v : out[j] - v;
          if (b > 0) out[k + 116] = clamp(out[k] / Math.max(.15f, dt), 8);
        }
        if (b > 0) {
          out[260 + b] = 1;
          out[264 + b] = dt / 4;
        }
      }
    return out;
  }

  void scale(float[] v, String name, String suffix, float limit) {
    float[] a = w.get(name + "center"), b = w.get(name + suffix);
    for (int i = 0; i < v.length; i++) v[i] = clamp((v[i] - a[i]) / b[i], limit);
  }

  float[] linear(String name, float[] v) {
    float[] y = w.get(name + ".bias").clone(), a = w.get(name + ".weight");
    for (int i = 0, k = 0; i < y.length; i++) for (float x : v) y[i] += x * a[k++];
    return y;
  }

  void norm(String name, float[] v) {
    float avg = 0, var = 0;
    for (float a : v) avg += a / v.length;
    for (float a : v) var += (a - avg) * (a - avg) / v.length;
    float[] wt = w.get(name + ".weight"), b = w.get(name + ".bias");
    float std = (float) Math.sqrt(var + 1e-5);
    for (int i = 0; i < v.length; i++) v[i] = (v[i] - avg) / std * wt[i] + b[i];
  }

  static float sigmoid(float v) {
    return (float) (1 / (1 + Math.exp(-v)));
  }

  static float[] softmax(float[] v) {
    float max = -Float.MAX_VALUE, sum = 0;
    for (float a : v) max = Math.max(max, a);
    for (int j = 0; j < v.length; j++) sum += (v[j] = (float) Math.exp(v[j] - max));
    for (int j = 0; j < v.length; j++) v[j] /= sum;
    return v;
  }

  float[] predict(float[][] z, long span, float[] e) {
    float[] m = motion(z, span);
    float[][] h = new float[24][];
    float[] visual = w.get(BASE + "visual.weight");
    for (int t = 0; t < 24; t++) {
      scale(z[t], BASE, "scale", 6);
      h[t] = linear(BASE + "read", Arrays.copyOf(z[t], 84));
      for (int i = 0; i < 32; i++) {
        float val = 0;
        for (int k = 0; k < 1024; k++) val += visual[1024 * i + k] * z[t][84 + k];
        h[t][i] += val * .5f;
      }
    }
    for (int block = 0; block < 4; block++) {
      String key = BASE + "body." + block + ".";
      float[][] y = new float[24][];
      float[] a = w.get(key + "time.weight");
      for (int t = 0; t < 24; t++) {
        y[t] = h[t].clone();
        norm(key + "norm", y[t]);
      }
      for (int t = 0; t < 24; t++) {
        float[] u = w.get(key + "time.bias").clone();
        for (int tap = 0; tap < 3; tap++) {
          int j = t + ((tap - 1) << block);
          if (j < 0 || j >= 24) continue;
          for (int k = 0; k < 32; k++)
            for (int l = 0; l < 32; l++) u[l] += y[j][k] * a[(tap * 32 + k) * 32 + l];
        }
        for (int l = 0; l < 32; l++) u[l] *= sigmoid(u[l]);
        float[] mix = linear(key + "mix", u);
        for (int l = 0; l < 32; l++) h[t][l] += mix[l];
      }
    }
    float[] pooled = new float[96];
    Arrays.fill(pooled, 32, 64, -Float.MAX_VALUE);
    for (int i = 0; i < 24; i++) {
      norm(BASE + "norm", h[i]);
      for (int k = 0; k < 32; k++) {
        float a = h[i][k];
        pooled[k] += a / 24;
        pooled[32 + k] = Math.max(pooled[32 + k], a);
        if (i >= 18) pooled[64 + k] += a / 6;
      }
    }
    float[] out = Arrays.copyOf(softmax(linear(BASE + "head", pooled)), 11);
    scale(m, "anchor.", "spread", 6);
    float[] all = Arrays.copyOf(pooled, 365);
    System.arraycopy(m, 0, all, 96, 269);
    float[] ref = linear("anchor.readout", all);
    scale(e, "head.", "spread", 4);
    float[] u = linear("head.state.0", e);
    for (int i = 0; i < u.length; i++) u[i] *= sigmoid(u[i]);
    out[6] = sigmoid(ref[0]);
    System.arraycopy(softmax(Arrays.copyOfRange(ref, 1, 4)), 0, out, 7, 3);
    out[10] = sigmoid(ref[0] + .25f * linear("head.state.3", u)[0]);
    return out;
  }
}
