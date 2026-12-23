package org.paracue.beta;

import ai.onnxruntime.OrtException;
import java.util.*;

final class Speakers {
  static final class Turn {
    int left, right;
    String id;
    boolean mixed;
    List<int[]> solo;

    Turn(int l, int r, String id) {
      left = l;
      right = r;
      this.id = id;
    }
  }

  static float[] unit(float[] v) {
    float n = (float) Math.sqrt(Vision.dot(v, v));
    if (!(n > 1e-6) || !Float.isFinite(n)) return null;
    for (int i = 0; i < v.length; i++) v[i] /= n;
    return v;
  }

  static final class Center {
    float[] v;
    int n;

    Center(float[] v, int n) {
      this.v = v;
      this.n = n;
    }

    void add(float[] b, int size) {
      for (int i = 0; i < v.length; i++) v[i] = v[i] * n + b[i] * size;
      v = unit(v);
      n = Math.min(1024, n + size);
    }
  }

  final ArrayList<Center> centers = new ArrayList<>(), uncertain = new ArrayList<>();

  String identify(float[] v, int frames, boolean mixed) {
    if (v == null || frames < 14) return null;
    boolean canAdd = !mixed && frames >= 32 && centers.size() < 32;
    if (!centers.isEmpty()) {
      int index = 0;
      float best = -2, next = -2;
      for (int j = 0; j < centers.size(); j++) {
        float s = Vision.dot(v, centers.get(j).v);
        if (s > best) {
          index = j;
          next = best;
          best = s;
        } else next = Math.max(next, s);
      }
      float margin = centers.size() == 1 ? 1 : best - next;
      Center c = centers.get(index);
      boolean reliable = Math.min(frames, c.n) >= 64;
      if (mixed)
        return (best >= .60 && margin >= .10)
                || (centers.size() > 1 && best >= .45 && margin >= .30)
            ? "s" + (index + 1)
            : null;
      if (canAdd && best < .50 && !uncertain.isEmpty()) {
        Center prior =
            Collections.max(uncertain, Comparator.comparingDouble(a -> Vision.dot(a.v, v)));
        if (Vision.dot(prior.v, v) >= Math.max(.56, best + .10)) {
          uncertain.remove(prior);
          prior.add(v, frames);
          centers.add(prior);
          return "s" + centers.size();
        }
      }
      double threshold = frames < 32 && c.n >= 128 && margin > .20 ? .40 : reliable ? .50 : .42;
      if (best >= threshold) {
        if (margin < (reliable ? .05 : .10)) return null;
        if (frames >= 32 && best >= .56) c.add(v, frames);
        return "s" + (index + 1);
      }
      if (best > (reliable ? .38 : .28)) {
        if (canAdd) {
          if (uncertain.size() == 8) uncertain.remove(0);
          uncertain.add(new Center(v, frames));
        }
        return null;
      }
    }
    if (!canAdd) return null;
    centers.add(new Center(v, frames));
    return "s" + centers.size();
  }

  static List<Integer> changes(int[] labels) {
    List<Integer> cuts = new ArrayList<>();
    int last = -1, prev = -1, n = 0, first = -1, prior = 0;
    for (int i = 0; i <= labels.length; i++) {
      if (i < labels.length && (labels[i] < 1 || labels[i] > 3)) continue;
      if (last >= 0 && (i == labels.length || labels[last] != labels[i] || i - last > 8)) {
        if (n >= 12) {
          if (prev >= 0
              && (labels[prev] != labels[first]
                  || first - prev > 20
                  || (first - prev > 8 && Math.min(prior, n) >= 16)))
            cuts.add((prev + first + 1) / 2);
          prev = last;
          prior = n;
        }
        n = 0;
      }
      last = i;
      if (n++ == 0) first = i;
    }
    return cuts;
  }

  private List<Integer> fallback(SpeechModels m, float[] pcm, int n) throws OrtException {
    List<Integer> cuts = new ArrayList<>(), points = new ArrayList<>();
    Map<Integer, Float> scores = new HashMap<>();
    for (int i = 45; i <= n - 45; i = Math.min(i + 15, n - 45)) {
      float d =
          Vision.dot(
              m.embed(Arrays.copyOfRange(pcm, (i - 45) * 512, i * 512)),
              m.embed(Arrays.copyOfRange(pcm, i * 512, (i + 45) * 512)));
      if (d < .40) {
        points.add(i);
        scores.put(i, d);
      }
      if (i == n - 45) break;
    }
    points.sort(Comparator.comparingDouble(scores::get));
    for (int point : points) {
      if (cuts.stream().anyMatch(c -> Math.abs(c - point) < 45)) continue;
      double[] e = new double[25];
      double avg = 0;
      for (int j = 0; j < 25; j++) {
        int offset = (point + j - 13) * 512;
        e[j] = Sound.power(Arrays.copyOfRange(pcm, offset, offset + 1024));
        avg += e[j] / 25;
      }
      int best = 0;
      for (int j = 0; j < 25; j++) {
        e[j] += Math.pow((j - 12) / 12., 2) * avg * .1;
        if (e[j] < e[best]) best = j;
      }
      cuts.add(point - 12 + best);
    }
    Collections.sort(cuts);
    return cuts;
  }

  boolean failed, segFailed;

  List<Turn> turns(SpeechModels m, float[] pcm) throws OrtException {
    int n = pcm.length / 512;
    if (m.cam == null || failed || n < 14) return Collections.singletonList(new Turn(0, n, null));
    int[] labels = null;
    if (!segFailed && m.segment != null)
      try {
        labels = m.segment(pcm);
      } catch (OrtException | RuntimeException ex) {
        segFailed = true;
        m.warnings.add("pyannote");
      }
    List<Integer> cuts = labels == null ? fallback(m, pcm, n) : changes(labels);
    cuts.add(n);
    List<Turn> turns = new ArrayList<>();
    int left = 0, prev = -1;
    for (int right : cuts) {
      int[] counts = new int[7];
      int label = 0;
      int size = right - left;
      if (labels != null) {
        for (int i = left; i < right; i++) counts[labels[i]]++;
        label = 1;
        for (int i = 2; i <= 3; i++) if (counts[i] > counts[label]) label = i;
        size = counts[label];
      }
      int overlap = counts[4] + counts[5] + counts[6];
      boolean mixed = overlap >= 4 && (size < 45 || 4 * overlap >= right - left);
      float[] clean = new float[512 * size];
      int offset = 0;
      List<int[]> spans = new ArrayList<>();
      for (int j = left; j < right; j++)
        if (labels == null || labels[j] == label) {
          System.arraycopy(pcm, j * 512, clean, offset, 512);
          offset += 512;
          if (spans.isEmpty() || spans.get(spans.size() - 1)[1] != j)
            spans.add(new int[] {j, j + 1});
          else spans.get(spans.size() - 1)[1]++;
        }
      float[] v =
          size >= 14 && 2 * size >= right - left && Sound.power(clean) > 1e-8
              ? m.embed(clean)
              : null;
      String speaker = identify(v, size, mixed);
      Turn t = turns.isEmpty() ? null : turns.get(turns.size() - 1);
      if (t == null
          || !Objects.equals(t.id, speaker)
          || (speaker == null && (label == 0 || label != prev))) {
        t = new Turn(left, right, speaker);
        turns.add(t);
        if (labels != null) t.solo = new ArrayList<>();
      }
      if (t.solo != null) t.solo.addAll(spans);
      t.right = right;
      t.mixed |= mixed;
      prev = label;
      left = right;
    }
    return turns;
  }
}
