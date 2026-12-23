package org.paracue.beta;

import java.util.Arrays;

/** 16 kHz mono. Kaldi-style log filterbanks and PC prosody, with bounded work buffers. */
final class Sound {
  static double power(float[] x) {
    double p = 0;
    for (float a : x) p += a * a;
    return p / x.length;
  }

  static double round(double x, int n) {
    return Math.rint(x * n) / n;
  }

  static double db(float[] x) {
    double p = power(x);
    return p > 1e-12 ? round(10 * Math.log10(p), 100) : Double.NaN;
  }

  static void fft(double[] a, double[] b, boolean inverse) {
    int n = a.length;
    for (int i = 1, j = 0; i < n; i++) {
      int bit = n >> 1;
      while ((j & bit) != 0) {
        j ^= bit;
        bit >>= 1;
      }
      j ^= bit;
      if (i < j) {
        double x = a[i], y = b[i];
        a[i] = a[j];
        b[i] = b[j];
        a[j] = x;
        b[j] = y;
      }
    }
    for (int size = 2; size <= n; size *= 2) {
      int half = size / 2;
      double theta = (inverse ? 2 : -2) * Math.PI / size, u = Math.cos(theta), v = Math.sin(theta);
      for (int off = 0; off < n; off += size) {
        double c = 1, s = 0;
        for (int k = off; k < off + half; k++) {
          int j = k + half;
          double x = c * a[j] - s * b[j], y = c * b[j] + s * a[j];
          a[j] = a[k] - x;
          b[j] = b[k] - y;
          a[k] += x;
          b[k] += y;
          double z = c * u - s * v;
          s = c * v + s * u;
          c = z;
        }
      }
    }
    if (inverse)
      for (int i = 0; i < n; i++) {
        a[i] /= n;
        b[i] /= n;
      }
  }

  static double[] voiced(float[] prev, float[] block) {
    int n = prev == null ? 512 : 1024, size = n * 2;
    double[] x = new double[size],
        y = new double[size],
        energy = new double[n + 1],
        none = {Double.NaN, Double.NaN};
    double mean = 0;
    for (int i = 0; i < n; i++) mean += (x[i] = i < n - 512 ? prev[i] : block[i + 512 - n]);
    mean /= n;
    for (int i = 0; i < n; i++) {
      x[i] -= mean;
      energy[i + 1] = energy[i] + x[i] * x[i];
    }
    if (energy[n] / n < 1e-7) return none;
    fft(x, y, false);
    double lo = 0, hi = 0;
    for (int i = 0; i < size; i++) {
      x[i] = x[i] * x[i] + y[i] * y[i];
      y[i] = 0;
      if (i >= (size + 159) / 160 && i < size / 8) lo += x[i];
      if (i >= size / 8 && i < size / 4) hi += x[i];
    }
    fft(x, y, true);
    double max = 0;
    int end = Math.min(274, n / 2);
    for (int i = 30; i < end; i++)
      x[i] /= Math.sqrt(Math.max(1e-12, energy[n - i] * (energy[n] - energy[i])));
    for (int i = 31; i < end - 1; i++)
      if (x[i] > x[i - 1] && x[i] >= x[i + 1]) max = Math.max(max, x[i]);
    for (int i = 31; i < end - 1; i++)
      if (x[i] > x[i - 1] && x[i] >= x[i + 1] && x[i] >= Math.max(.48, max * .89)) {
        double d = .5 * (x[i - 1] - x[i + 1]) / (x[i - 1] - 2 * x[i] + x[i + 1]);
        return new double[] {
          round(16000 / (i + d), 10),
          lo > 0 && hi > 0 ? round(10 * Math.log10(hi / lo), 100) : Double.NaN
        };
      }
    return none;
  }

  private static final class Bank {
    final double[] win = new double[400], fraction = new double[256];
    final int[] bin = new int[256];

    Bank(boolean asr) {
      for (int j = 0; j < 400; j++) {
        double c = Math.cos(2 * Math.PI * j / 399);
        win[j] = asr ? .54 - .46 * c : Math.pow(.5 - .5 * c, .85);
      }
      double lo = Math.log1p(20. / 700), hi = Math.log1p((asr ? 8000. : 7600.) / 700);
      for (int i = 0; i < 256; i++) {
        double pos = (Math.log1p(i * 31.25 / 700) - lo) * 81 / (hi - lo) - 1;
        bin[i] = (int) Math.floor(pos);
        fraction[i] = pos - bin[i];
      }
    }
  }

  static final Bank ASR = new Bank(true), CAM = new Bank(false);

  static float[] fbank(float[] pcm, boolean asr) {
    Bank m = asr ? ASR : CAM;
    int frames = asr ? (pcm.length - 400) / 160 + 1 : (pcm.length + 80) / 160;
    float[] f = new float[frames * 80];
    double[] re = new double[512], im = new double[512], bins = new double[80];
    for (int k = 0; k < frames; k++) {
      Arrays.fill(im, 0);
      Arrays.fill(re, 400, 512, 0);
      Arrays.fill(bins, 0);
      double sum = 0;
      for (int j = 0; j < 400; j++) {
        int i = k * 160 + j - (asr ? 0 : 120);
        if (i < 0) i = -i - 1;
        if (i >= pcm.length) i = 2 * pcm.length - 1 - i;
        sum += (re[j] = pcm[i] * (asr ? 32768 : 1));
      }
      double mean = sum / 400;
      for (int j = 399; j >= 0; j--)
        re[j] = (re[j] - mean - .97 * (re[Math.max(0, j - 1)] - mean)) * m.win[j];
      fft(re, im, false);
      for (int i = 0; i < 256; i++) {
        int j = m.bin[i];
        double power = re[i] * re[i] + im[i] * im[i];
        if (j >= 0 && j < 80) bins[j] += power * (1 - m.fraction[i]);
        if (j >= -1 && j < 79) bins[j + 1] += power * m.fraction[i];
      }
      for (int i = 0; i < 80; i++)
        f[k * 80 + i] = (float) Math.log(Math.max(Math.ulp(1f), bins[i]));
    }
    if (!asr)
      for (int i = 0; i < 80; i++) {
        float mean = 0;
        for (int j = i; j < f.length; j += 80) mean += f[j];
        mean /= frames;
        for (int j = i; j < f.length; j += 80) f[j] -= mean;
      }
    return f;
  }

  static float[] lfr(float[] pcm, float[] norm) {
    float[] x = fbank(pcm, true);
    int n = x.length / 80, frames = (n + 5) / 6;
    float[] features = new float[frames * 560];
    for (int i = 0; i < frames; i++)
      for (int j = 0; j < 7; j++) {
        int pos = Math.max(0, Math.min(n - 1, i * 6 + j - 3)) * 80;
        for (int d = 0; d < 80; d++) {
          int k = j * 80 + d;
          features[i * 560 + k] = (x[pos + d] + norm[k]) * norm[k + 560];
        }
      }
    return features;
  }
}
