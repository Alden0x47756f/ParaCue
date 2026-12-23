package org.paracue.beta;

import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** The immutable V0, V1, A, T and AT classifiers from analysis/segment_v1.json. */
final class Valence {
  static final String[] LABELS = {"负向", "中性", "正向"};
  final String[][] cues = new String[4][];
  final Map<String, Integer> vocab = new HashMap<>();
  final double[] idf;
  final Branch v0, v1, a, t, at;

  static String[] words(ByteBuffer b) {
    String[] out = new String[b.getInt()];
    for (int i = 0; i < out.length; i++) {
      byte[] v = new byte[b.getInt()];
      b.get(v);
      out[i] = new String(v, StandardCharsets.UTF_8);
    }
    return out;
  }

  static double[] read(ByteBuffer b, int n) {
    double[] v = new double[n];
    b.asDoubleBuffer().get(v);
    b.position(b.position() + n * 8);
    return v;
  }

  Valence(ByteBuffer b) {
    b.order(ByteOrder.LITTLE_ENDIAN);
    for (int i = 0; i < 4; i++) cues[i] = words(b);
    String[] names = words(b);
    for (int i = 0; i < names.length; i++) vocab.put(names[i], i);
    idf = read(b, names.length);
    v0 = new Branch(b, 64, 0);
    v1 = new Branch(b, 108, 0);
    a = new Branch(b, 28, 0);
    t = new Branch(b, 8, idf.length);
    at = new Branch(b, 36, idf.length);
    if (b.hasRemaining()) throw new IllegalArgumentException("segment_v1");
  }

  static class Branch {
    double[] mu, scale, w, bias;

    Branch(ByteBuffer b, int n, int terms) {
      mu = read(b, n);
      scale = read(b, n);
      w = read(b, 3 * (n + terms));
      bias = read(b, 3);
    }

    double[] apply(double[] x) {
      double[] y = bias.clone();
      for (int j = 0; j < x.length; j++) {
        double a = j < mu.length ? Math.max(-5, Math.min(5, (x[j] - mu[j]) / scale[j])) : x[j];
        for (int i = 0; i < 3; i++) y[i] += w[i * x.length + j] * a;
      }
      double max = y[top(y)], sum = 0;
      for (int i = 0; i < 3; i++) sum += (y[i] = Math.exp(y[i] - max));
      for (int i = 0; i < 3; i++) y[i] /= sum;
      return y;
    }
  }

  static int top(double[] s) {
    int k = 0;
    for (int j = 1; j < s.length; j++) if (s[j] > s[k]) k = j;
    return k;
  }

  static double[] concat(double[] a, double[] b) {
    double[] v = Arrays.copyOf(a, a.length + b.length);
    System.arraycopy(b, 0, v, a.length, b.length);
    return v;
  }

  double[] text(String text) {
    String s = text.toLowerCase(Locale.ROOT).replaceAll("[^\u3400-\u9fffA-Za-z0-9]", "");
    if (s.isEmpty()) return null;
    int[] c = new int[4];
    for (int i = 0; i < 4; i++)
      for (String word : cues[i])
        for (int j = 0; (j = s.indexOf(word, j)) != -1; j += word.length()) c[i]++;
    double[] x = {
      Math.min(2, c[0]),
      Math.min(2, c[1]),
      Math.min(3, c[2]),
      Math.min(2, c[3]),
      Math.max(-2, Math.min(2, c[0] - c[1])),
      s.matches(".*(.)\\1.*") ? 1 : 0,
      s.matches(".*[吗呢啊呀吧]") ? 1 : 0,
      Math.log1p(s.length())
    };
    double[] f = new double[idf.length];
    double norm = 0;
    for (int k = 1; k <= 3; k++)
      for (int j = 0; j + k <= s.length(); j++) {
        Integer index = vocab.get(s.substring(j, j + k));
        if (index != null) f[index]++;
      }
    for (int j = 0; j < f.length; j++)
      if (f[j] > 0) {
        f[j] = (1 + Math.log(f[j])) * idf[j];
        norm += f[j] * f[j];
      }
    for (int j = 0; j < f.length; j++) f[j] *= 5 / Math.max(1e-12, Math.sqrt(norm));
    return concat(x, f);
  }

  static double[] stats(List<float[]> frames) {
    int n = frames.size(), third = Math.max(1, n / 3), d = frames.get(0).length;
    double[] v = new double[d * 4];
    Arrays.fill(v, 2 * d, 3 * d, Double.NEGATIVE_INFINITY);
    for (int i = 0; i < n; i++)
      for (int j = 0; j < d; j++) {
        double a = frames.get(i)[j];
        v[j] += a / n;
        v[2 * d + j] = Math.max(v[2 * d + j], a);
        if (i < third) v[3 * d + j] -= a / third;
        if (i >= n - third) v[3 * d + j] += a / third;
      }
    for (float[] f : frames) for (int i = 0; i < d; i++) v[i + d] += Math.pow(f[i] - v[i], 2) / n;
    for (int i = 0; i < d; i++) v[i + d] = Math.sqrt(v[i + d]);
    return v;
  }

  static double quantile(List<Double> a, double q) {
    double x = (a.size() - 1) * q;
    int k = (int) x;
    return a.get(k) + (x - k) * (a.get((int) Math.ceil(x)) - a.get(k));
  }

  static double[] acoustic(List<Double> a) {
    int n = a.size(), third = Math.max(1, n / 3);
    double[] out = new double[7];
    if (n == 0) return out;
    double mean = 0;
    for (double v : a) mean += v / n;
    for (int i = 0; i < n; i++) {
      double v = a.get(i);
      out[4] += Math.pow(v - mean, 2) / n;
      if (i > 0) out[5] += Math.abs(v - a.get(i - 1)) / n;
      if (i < third) out[6] -= v / third;
      if (i >= n - third) out[6] += v / third;
    }
    out[4] = Math.sqrt(out[4]);
    Collections.sort(a);
    out[0] = quantile(a, .1);
    out[1] = quantile(a, .5);
    out[2] = quantile(a, .9);
    out[3] = out[2] - out[0];
    return out;
  }

  static double[] audio(List<Speech.Block> blocks, String label, String event, long duration) {
    int n = blocks.size();
    if (n < 2 || 32 * n < .6 * duration) return null;
    double[] out = new double[28];
    double share = duration / (32. * n);
    int k = Arrays.asList("happy", "angry", "fear", "sad", "neutral", "unknown").indexOf(label);
    if (label.equals("disgust")) k = 2;
    if (k >= 0) out[k] = share;
    if (event.equalsIgnoreCase("laughter")) out[6] = share;
    if (event.equalsIgnoreCase("bgm") || event.equalsIgnoreCase("music")) out[7] = share;
    List<Double> rms = new ArrayList<>(), pitch = new ArrayList<>();
    for (int i = 0; i < n; i++) {
      Speech.Block b = blocks.get(i);
      if (b.voice) rms.add(Double.isFinite(b.db) ? Math.min(0, Math.max(-90, b.db)) : -90.);
      if (b.hz > 0) pitch.add(12 * Math.log(b.hz / 150) / Math.log(2));
      out[24] += b.p / n;
      if (i > 0 && b.voice != blocks.get(i - 1).voice) out[26] += 1. / (n - 1);
    }
    if (rms.isEmpty()) return null;
    for (Speech.Block b : blocks) out[25] += Math.pow(b.p - out[24], 2) / n;
    out[25] = Math.sqrt(out[25]);
    out[22] = rms.size() / (double) n;
    out[23] = pitch.size() / (double) n;
    out[27] = Math.log1p(n);
    System.arraycopy(acoustic(rms), 0, out, 8, 7);
    System.arraycopy(acoustic(pitch), 0, out, 15, 7);
    return out;
  }

  static class Score {
    double[] visual, sound, text, at, base, adjusted;
    boolean conflict;
    double share;
    String model;
  }

  Score score(double[] visual, double[] audio, String words, boolean combine, boolean negative) {
    Score s = new Score();
    double[] lex = text(words);
    if (visual != null) {
      s.model = visual.length == 64 ? "V0" : "V1";
      s.visual = (visual.length == 64 ? v0 : v1).apply(visual);
    }
    if (audio != null) s.sound = a.apply(audio);
    if (lex != null) {
      s.text = t.apply(lex);
      if (audio != null) s.at = at.apply(concat(audio, lex));
    }
    double[] right = s.at != null ? s.at : s.sound != null ? s.sound : s.text;
    if (combine && s.visual != null && right != null) {
      s.conflict = top(right) != top(s.visual);
      s.share = (s.at != null && negative && s.conflict && top(right) == 0) ? .72 : .5;
      s.base = new double[3];
      s.adjusted = new double[3];
      for (int i = 0; i < 3; i++) {
        s.base[i] = (s.visual[i] + right[i]) * .5;
        s.adjusted[i] = s.visual[i] * (1 - s.share) + right[i] * s.share;
      }
    }
    return s;
  }
}
