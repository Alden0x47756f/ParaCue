package org.paracue.beta;

import ai.onnxruntime.OrtException;
import java.util.*;

/** One owner per session. Timestamps come from source samples, never from decoder completion. */
final class Speech {
  static final class Block {
    final long ms, end;
    final float[] pcm;
    boolean voice;
    double db, hz = Double.NaN, ratio = Double.NaN, p;
    long pause;

    Block(long ms, long end, float[] pcm) {
      this.ms = ms;
      this.end = end;
      this.pcm = pcm;
    }
  }

  static final class Utterance {
    long start, end;
    String speaker, label, text;
    boolean mixed, voice;
    List<long[]> solo;
    SpeechModels.Prediction pred;
    double[] acoustic;
  }

  interface Sink {
    void block(Block b) throws Exception;

    void utterance(Utterance u) throws Exception;

    void warning(String reason) throws Exception;
  }

  final Sink sink;
  final SpeechModels models;
  final Speakers speakers = new Speakers();
  final boolean follow;
  final List<Block> pre = new ArrayList<>(), speech = new ArrayList<>(), noise = new ArrayList<>();
  long first = -1, last, pause;
  int history, quiet;
  boolean active;
  float[] prev;

  Speech(SpeechModels m, boolean follow, Sink sink) {
    this.models = m;
    this.follow = follow;
    this.sink = sink;
  }

  void accept(float[] pcm, long ms, long end) throws Exception {
    Block b = new Block(ms, end, pcm);
    b.p = Sound.round(models.vad(pcm), 1000000);
    b.db = Sound.db(pcm);
    history = ((history << 1) | (b.p > .5 ? 1 : 0)) & 7;
    active = active ? b.p > .32 : Integer.bitCount(history) >= 2;
    if (active) {
      double[] a = Sound.voiced(prev, pcm);
      b.hz = a[0];
      b.ratio = a[1];
    }
    b.voice = active;
    prev = pcm;
    pause = active ? 0 : pause + end - ms;
    b.pause = pause;
    sink.block(b);
    if (active) {
      if (first < 0) {
        first = pre.isEmpty() ? ms : Math.max(ms - 32, pre.get(0).ms);
        speech.addAll(pre);
        pre.clear();
        noise.clear();
      }
      last = end;
    }
    if (first >= 0) {
      speech.add(b);
      long gap = end - last, span = end - first;
      if (follow
          ? (gap >= 448 || span >= 6400 || (span >= 4000 && gap >= 192))
          : (gap >= 352 || span >= 14000)) finishVoice();
    } else {
      pre.add(b);
      if (pre.size() > 6) pre.remove(0);
      if (b.db > -48) {
        quiet = 0;
        noise.add(b);
      } else if (!noise.isEmpty()) {
        quiet++;
        noise.add(b);
      }
      if (noise.size() >= 96 || quiet >= 9) finishNoise();
    }
  }

  static float[] join(List<Block> rows, int a, int b) {
    float[] y = new float[(b - a) * 512];
    for (int i = a; i < b; i++) System.arraycopy(rows.get(i).pcm, 0, y, (i - a) * 512, 512);
    return y;
  }

  private void finishNoise() throws Exception {
    if (noise.size() >= 8)
      interpret(noise, noise.get(0).ms, noise.get(noise.size() - 1).end, null, false);
    noise.clear();
    quiet = 0;
  }

  private void finishVoice() throws Exception {
    if (speech.isEmpty()) return;
    if (last - first >= 125) {
      int a = 0, b = speech.size();
      while (a < b && speech.get(a).ms < first) a++;
      while (b > a && speech.get(b - 1).ms >= last) b--;
      List<Speakers.Turn> turns;
      try {
        turns = speakers.turns(models, join(speech, a, b));
      } catch (RuntimeException | OrtException e) {
        speakers.failed = true;
        sink.warning("speaker_failed");
        turns = Collections.singletonList(new Speakers.Turn(0, b - a, null));
      }
      for (Speakers.Turn t : turns) {
        int start = t.left == 0 ? 0 : a + t.left,
            stop = a + t.right == b ? speech.size() : a + t.right;
        interpret(
            speech.subList(start, stop),
            start == 0 ? first : speech.get(start).ms,
            stop == speech.size() ? last : speech.get(stop).ms,
            t,
            true);
      }
    }
    first = -1;
    last = 0;
    active = false;
    history = 0;
    speech.clear();
  }

  private void interpret(List<Block> rows, long from, long to, Speakers.Turn turn, boolean voice)
      throws Exception {
    if (rows.size() < 4 || to <= from) return;
    SpeechModels.Prediction p;
    try {
      p = models.decode(join(rows, 0, rows.size()), rows.get(0).ms, from, to);
    } catch (OrtException | RuntimeException e) {
      sink.warning("asr_failed");
      return;
    }
    if (!voice && !p.hasEvent) return;
    Utterance u = new Utterance();
    u.start = from;
    u.end = to;
    u.pred = p;
    u.voice = voice;
    u.label = voice ? p.label : "unknown";
    u.text = voice ? p.text : "";
    if (turn != null) {
      u.speaker = p.hasEvent && !p.speech ? null : turn.id;
      u.mixed = turn.mixed;
      if (turn.solo != null) {
        u.solo = new ArrayList<>();
        for (int[] pair : turn.solo) {
          long a = from + (pair[0] - turn.left) * 32L,
              b = Math.min(to, from + (pair[1] - turn.left) * 32L);
          if (b > a) u.solo.add(new long[] {a, b});
        }
      }
    }
    List<Block> w = new ArrayList<>();
    for (Block b : rows) if (b.ms >= from && b.ms < to) w.add(b);
    u.acoustic = Valence.audio(w, u.label, p.event, to - from);
    sink.utterance(u);
    for (String warning : models.warnings) sink.warning(warning);
    models.warnings.clear();
  }

  void end() throws Exception {
    finishVoice();
    finishNoise();
    reset();
  }

  void reset() {
    pre.clear();
    speech.clear();
    noise.clear();
    history = quiet = 0;
    first = -1;
    pause = last = 0;
    active = false;
    prev = null;
    models.reset();
  }
}
