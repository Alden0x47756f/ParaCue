package org.paracue.beta;

import ai.onnxruntime.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

final class SpeechModels implements AutoCloseable {
  final OrtEnvironment env = OrtEnvironment.getEnvironment();
  final float[] norm = new float[1120];
  final String[] tokens = new String[25055];
  Net vad, asr, cam, segment;
  final float[] data = new float[576], state = new float[256];
  final Vision.Assets assets;
  final List<String> warnings = new ArrayList<>();
  long vadNs, asrNs, speakerNs;
  int recognitions;

  SpeechModels(Vision.Assets assets) throws Exception {
    this.assets = assets;
    try {
      assets.open("speech.bin").order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(norm);
      for (String line :
          StandardCharsets.UTF_8.decode(assets.open("tokens.txt")).toString().split("\\r?\\n")) {
        int i = line.lastIndexOf(' ');
        tokens[Integer.parseInt(line.substring(i + 1))] = line.substring(0, i).replace('▁', ' ');
      }
      vad = assets.session("silero_vad.onnx", 1);
      asr = assets.session("sensevoice.int8.onnx", 4);
      try {
        cam = assets.session("campplus.zh_en.onnx", 3);
        segment = assets.session("pyannote.segmentation.onnx", 1);
      } catch (Exception e) {
        warnings.add(cam == null ? "campplus" : "pyannote");
      }
    } catch (Exception e) {
      close();
      throw e;
    }
  }

  public void close() {
    for (Net s : new Net[] {vad, asr, cam, segment})
      if (s != null)
        try {
          s.close();
        } catch (OrtException ignored) {
        }
  }

  void reset() {
    Arrays.fill(state, 0);
    Arrays.fill(data, 0);
  }

  private OnnxTensor tensor(float[] x, long... shape) throws OrtException {
    return OnnxTensor.createTensor(env, FloatBuffer.wrap(x), shape);
  }

  private OnnxTensor scalar(int x) throws OrtException {
    return OnnxTensor.createTensor(env, IntBuffer.wrap(new int[] {x}), new long[] {1});
  }

  private static FloatBuffer output(OrtSession.Result r, int i) {
    return ((OnnxTensor) r.get(i)).getFloatBuffer();
  }

  float vad(float[] pcm) throws OrtException {
    long t = System.nanoTime();
    System.arraycopy(pcm, 0, data, 64, 512);
    try (OnnxTensor x = tensor(data, 1, 576);
        OnnxTensor h = tensor(state, 2, 1, 128);
        OnnxTensor rate =
            OnnxTensor.createTensor(env, LongBuffer.wrap(new long[] {16000}), new long[0]);
        OrtSession.Result r = vad.run(Map.of("input", x, "state", h, "sr", rate))) {
      output(r, 1).get(state);
      System.arraycopy(data, 512, data, 0, 64);
      return output(r, 0).get();
    } finally {
      vadNs += System.nanoTime() - t;
    }
  }

  int[] segment(float[] pcm) throws OrtException {
    long t = System.nanoTime();
    try (OnnxTensor x = tensor(pcm, 1, 1, pcm.length);
        OrtSession.Result r = segment.run(Collections.singletonMap("x", x))) {
      FloatBuffer f = output(r, 0);
      int[] labels = new int[pcm.length / 512];
      for (int i = 0; i < labels.length; i++) {
        int at =
            Math.min(f.remaining() / 7 - 1, Math.max(0, (i * 512 + 256 - 495 + 135) / 270)) * 7;
        labels[i] = max(f, at, 7);
      }
      return labels;
    } finally {
      speakerNs += System.nanoTime() - t;
    }
  }

  float[] embed(float[] pcm) throws OrtException {
    long t = System.nanoTime();
    float[] f = Sound.fbank(pcm, false);
    try (OnnxTensor x = tensor(f, 1, f.length / 80, 80);
        OrtSession.Result r = cam.run(Collections.singletonMap("x", x))) {
      float[] y = new float[192];
      output(r, 0).get(y);
      return Speakers.unit(y);
    } finally {
      speakerNs += System.nanoTime() - t;
    }
  }

  static int max(FloatBuffer f, int start, int n) {
    int best = 0;
    float score = f.get(start);
    for (int j = 1; j < n; j++) {
      float s = f.get(start + j);
      if (s > score) {
        best = j;
        score = s;
      }
    }
    return best;
  }

  static class Prediction {
    String text = "", label = "unknown", raw = "", event = "", language = "und";
    final ArrayList<Long> ms = new ArrayList<>();
    final ArrayList<String> words = new ArrayList<>();
    long costMs;
    boolean speech, hasEvent;
  }

  Prediction decode(float[] pcm, long origin, long begin, long end) throws OrtException {
    long t = System.nanoTime();
    float[] f = Sound.lfr(pcm, norm);
    int n = f.length / 560;
    try (OnnxTensor x = tensor(f, 1, n, 560);
        OnnxTensor len = scalar(n);
        OnnxTensor lang = scalar(0);
        OnnxTensor itn = scalar(14);
        OrtSession.Result r =
            asr.run(Map.of("x", x, "x_length", len, "language", lang, "text_norm", itn))) {
      FloatBuffer logits = output(r, 0);
      Prediction p = new Prediction();
      StringBuilder text = new StringBuilder();
      int prev = -1, count = 0;
      for (int pos = 0; pos < logits.remaining() / tokens.length; pos++) {
        int id = max(logits, pos * tokens.length, tokens.length), last = prev;
        prev = id;
        if (id == 0 || id == last) continue;
        String token = tokens[id], s = token.replace("<|", "").replace("|>", "").trim();
        switch (count++) {
          case 0:
            p.language = s;
            break;
          case 1:
            p.raw = s;
            p.label = s.toLowerCase(Locale.ROOT);
            break;
          case 2:
            p.event = s;
            break;
          case 3:
            break;
          default:
            text.append(token);
            p.words.add(token);
            p.ms.add(Math.max(begin, Math.min(end - 1, origin + 60L * (pos - 4))));
        }
      }
      if (p.label.matches("emo_unk(nown)?|unk|")) p.label = "unknown";
      if (p.label.equals("anger")) p.label = "angry";
      p.speech = p.event.equalsIgnoreCase("speech");
      p.hasEvent =
          !p.event.toLowerCase(Locale.ROOT).matches("speech|event_unk(nown)?|nospeech|unknown|");
      p.text = text.toString().trim();
      p.costMs = (System.nanoTime() - t) / 1000000;
      recognitions++;
      return p;
    } finally {
      asrNs += System.nanoTime() - t;
    }
  }
}
