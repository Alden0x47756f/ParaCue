package org.paracue.beta;

import static org.paracue.beta.Acceleration.*;
import static org.paracue.beta.Ui.*;

import ai.onnxruntime.*;
import android.app.Activity;
import android.graphics.Color;
import android.os.Bundle;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.*;
import java.util.*;
import org.json.*;

/** Isolated process so that an incompatible device driver cannot take down an active recording. */
public final class Calibration extends Activity {
  private TextView state, done;
  private volatile boolean cancel;
  private Acceleration engine;
  private StringBuilder history = new StringBuilder();

  private void display(String message) {
    String value = history.toString() + message;
    runOnUiThread(() -> state.setText(value));
  }

  @Override
  protected void onCreate(Bundle saved) {
    super.onCreate(saved);
    engine = new Acceleration(this);
    LinearLayout body = stack(this, false);
    pad(body, 22, 48);
    body.setBackgroundColor(Color.WHITE);
    add(body, text(this, "设备校准", 26, INK, true), 0);
    state = add(body, text(this, "正在准备…", 15, INK, false), 20);
    done = add(body, button(this, "停止并返回", false, this::finish), 24);
    ScrollView view = new ScrollView(this);
    view.addView(body);
    setContentView(view);
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    int only = getIntent().getIntExtra("model", -1);
    new Thread(
            () -> {
              for (int j = 0; j < FILES.length && !cancel; j++)
                if (only == -1 || only == j) {
                  try {
                    if (FILES[j].equals(FaceImport.NAME)
                        && !new File(getFilesDir(), FaceImport.NAME).isFile()) {
                      history.append("Py-Feat · 未导入\n");
                      continue;
                    }
                    probe(j);
                  } catch (Exception | LinkageError | OutOfMemoryError e) {
                    history.append(NAMES[j]).append(" · ").append(reason(e)).append("\n");
                  }
                }
              display("自动模式优先选用比 CPU 快至少 5% 的后端。");
              runOnUiThread(
                  () -> {
                    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    done.setText("返回");
                  });
            },
            "ParaCue calibration")
        .start();
  }

  @Override
  protected void onDestroy() {
    cancel = true;
    super.onDestroy();
  }

  static final class Input implements AutoCloseable {
    OrtEnvironment env = OrtEnvironment.getEnvironment();
    final Map<String, OnnxTensor> x = new LinkedHashMap<>();
    final Random rng = new Random(20261223);

    void put(String name, float scale, long... shape) throws OrtException {
      int n = 1;
      for (long d : shape) n *= d;
      float[] a = new float[n];
      for (int i = 0; i < n; i++) a[i] = rng.nextFloat() * scale;
      x.put(name, OnnxTensor.createTensor(env, FloatBuffer.wrap(a), shape));
    }

    void scalar(String name, int v) throws OrtException {
      x.put(name, OnnxTensor.createTensor(env, IntBuffer.wrap(new int[] {v}), new long[] {1}));
    }

    void init(int i) throws OrtException {
      switch (i) {
        case 0:
          put("input", 255, 1, 3, 320, 320);
          break;
        case 1:
          put("data", 255, 1, 3, 112, 112);
          break;
        case 2:
          byte[] data = new byte[256 * 256 * 3];
          rng.nextBytes(data);
          x.put(
              "rgb",
              OnnxTensor.createTensor(
                  env, ByteBuffer.wrap(data), new long[] {1, 256, 256, 3}, OnnxJavaType.UINT8));
          break;
        case 3:
          put("input", .2f, 1, 576);
          put("state", 0, 2, 1, 128);
          x.put(
              "sr", OnnxTensor.createTensor(env, LongBuffer.wrap(new long[] {16000}), new long[0]));
          break;
        case 4:
          put("x", .2f, 1, 1, 32000);
          break;
        case 5:
          put("x", 1, 1, 200, 80);
          break;
        case 6:
          put("x", 1, 1, 34, 560);
          scalar("x_length", 34);
          scalar("language", 0);
          scalar("text_norm", 14);
          break;
      }
    }

    public void close() {
      for (OnnxTensor t : x.values()) t.close();
    }
  }

  static class Output {
    final Map<String, float[]> data = new LinkedHashMap<>();

    Output(OrtSession s, Input in) throws Exception {
      try (OrtSession.Result r = s.run(in.x)) {
        for (Map.Entry<String, OnnxValue> entry : r) {
          FloatBuffer b = ((OnnxTensor) entry.getValue()).getFloatBuffer();
          float[] y = new float[b.remaining()];
          b.get(y);
          data.put(entry.getKey(), y);
        }
      }
    }

    double compare(Output other) throws Exception {
      if (!other.data.keySet().equals(data.keySet())) throw new IOException("输出名不一致");
      double worst = 0;
      for (String name : data.keySet()) {
        float[] ref = data.get(name), candidate = other.data.get(name);
        if (ref.length != candidate.length) throw new IOException("输出维度不同");
        for (int i = 0; i < ref.length; i++) {
          double d = Math.abs(ref[i] - candidate[i]);
          if (!Double.isFinite(d) || d > .001 + .005 * Math.abs(ref[i]))
            throw new IOException(name + " 数值偏差 " + Session.f(d * 1000) + "‰");
          worst = Math.max(worst, d);
        }
        if (name.equals("emotion") && Session.argmax(ref) != Session.argmax(candidate))
          throw new IOException("表情类别改变");
      }
      return worst;
    }
  }

  double time(OrtSession s, Input in) throws Exception {
    long[] timings = new long[7];
    for (int i = -2; i < timings.length; i++) {
      if (cancel) throw new InterruptedIOException();
      long start = System.nanoTime();
      try (OrtSession.Result r = s.run(in.x)) {
        if (r.size() == 0) throw new IOException("无输出");
      }
      if (i >= 0) timings[i] = System.nanoTime() - start;
    }
    Arrays.sort(timings);
    return timings[3] / 1e6;
  }

  void probe(int i) throws Exception {
    JSONObject record = new JSONObject().put("build", fingerprint());
    String file = FILES[i];
    int threads = THREADS[i];
    try (Input x = new Input()) {
      x.init(i);
      Output ref;
      display(NAMES[i] + " · CPU");
      try (OrtSession s = engine.openSession(file, threads, CPU, false)) {
        ref = new Output(s, x);
        record.put("CPU", time(s, x));
      }
      history
          .append(NAMES[i])
          .append("   CPU ")
          .append(Session.f(record.getDouble("CPU")))
          .append(" ms\n");
      for (int ep : new int[] {GPU, NPU}) {
        if (cancel) return;
        String key = MODES[ep];
        display(NAMES[i] + " · " + key);
        try (OrtSession s = engine.openSession(file, threads, ep, true)) {
          Output trial = new Output(s, x);
          String fallback = profile(s);
          double error = ref.compare(trial);
          double latency = time(s, x);
          record.put(key, latency).put(key + "_extra", fallback).put(key + "_error", error);
          history
              .append(key)
              .append(fallback)
              .append(" ")
              .append(Session.f(latency))
              .append(" ms  ");
        } catch (Exception | LinkageError | OutOfMemoryError e) {
          record.put(key + "_reason", reason(e));
          history.append(key).append(" 未通过  ");
        }
      }
      if (cancel) return;
      history.append("→ ").append(MODES[choose(0, record)]).append("\n\n");
      android.util.AtomicFile out = new android.util.AtomicFile(Acceleration.record(this, i));
      FileOutputStream stream = out.startWrite();
      try {
        stream.write(record.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));
        out.finishWrite(stream);
      } catch (Exception ex) {
        out.failWrite(stream);
        throw ex;
      }
    }
  }
}
