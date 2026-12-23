package org.paracue.beta;

import ai.onnxruntime.*;
import android.content.*;
import android.content.res.AssetFileDescriptor;
import android.os.Build;
import java.io.*;
import java.nio.*;
import java.nio.channels.*;
import java.nio.file.Files;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import org.json.*;

/** Only a matched device, build and measured model/backend pair is eligible. */
final class Acceleration implements Vision.Assets {
  static final String[] FILES = {
    "yunet.onnx",
    "sface.int8.onnx",
    "pyfeat-v28.onnx",
    "silero_vad.onnx",
    "pyannote.segmentation.onnx",
    "campplus.zh_en.onnx",
    "sensevoice.int8.onnx"
  };
  static final int[] THREADS = {2, 2, 4, 1, 1, 3, 4};
  static final String[] NAMES = {
    "YuNet", "SFace", "Py-Feat", "Silero", "pyannote", "CAM++", "SenseVoice"
  };
  static final String[] MODES = {"自动", "CPU", "GPU", "NPU"};
  static final int CPU = 1, GPU = 2, NPU = 3;

  static int index(String name) {
    return Arrays.asList(FILES).indexOf(name);
  }

  final Context ctx;
  final Map<String, String> log = new ConcurrentHashMap<>();
  final SharedPreferences prefs;

  static String fingerprint() {
    return Build.FINGERPRINT + "-105-ort129-qnn242";
  }

  Acceleration(Context c) {
    ctx = c.getApplicationContext();
    prefs = MainActivity.settings(ctx);
  }

  public ByteBuffer open(String name) throws IOException {
    if (FaceImport.NAME.equals(name)) {
      try (FileInputStream s = new FileInputStream(new File(ctx.getFilesDir(), name))) {
        return s.getChannel().map(FileChannel.MapMode.READ_ONLY, 0, s.getChannel().size());
      }
    }
    try (AssetFileDescriptor fd = ctx.getAssets().openFd(name);
        FileInputStream s = new FileInputStream(fd.getFileDescriptor())) {
      return s.getChannel().map(FileChannel.MapMode.READ_ONLY, fd.getStartOffset(), fd.getLength());
    }
  }

  static File record(Context ctx, int i) {
    return new File(ctx.getFilesDir(), "probe-" + i + ".json");
  }

  static JSONObject report(Context c, int i) {
    try {
      JSONObject r = new JSONObject(Files.readString(record(c, i).toPath()));
      if (fingerprint().equals(r.optString("build"))) return r;
    } catch (Exception ignored) {
    }
    return new JSONObject();
  }

  static int choose(int wanted, JSONObject r) {
    if (wanted == CPU) return CPU;
    double best = r.optDouble("CPU", Double.POSITIVE_INFINITY);
    int chosen = CPU;
    if (!Double.isFinite(best)) return CPU;
    for (int ep : new int[] {GPU, NPU}) {
      double t = r.optDouble(MODES[ep], Double.POSITIVE_INFINITY);
      if (!Double.isFinite(t) || t <= 0) continue;
      if (ep == wanted) return ep;
      if (wanted == 0 && t < best && t <= .95 * r.optDouble("CPU")) {
        best = t;
        chosen = ep;
      }
    }
    return chosen;
  }

  OrtSession openSession(String name, int threads, int ep, boolean profile) throws Exception {
    if (ep == CPU) return Net.cpu(open(name), threads);
    String path =
        ctx.getApplicationInfo().nativeLibraryDir + (ep == GPU ? "/libQnnGpu.so" : "/libQnnHtp.so");
    if (!new File(path).exists()) throw new IOException("找不到设备运行库");
    try (OrtSession.SessionOptions opts = Net.options(threads)) {
      Map<String, String> config = new HashMap<>();
      config.put("backend_path", path);
      if (ep == NPU) config.put("enable_htp_fp16_precision", "1");
      opts.addQnn(config);
      if (profile)
        opts.enableProfiling(
            new File(ctx.getCacheDir(), "pc-" + index(name) + "-" + System.nanoTime()).getPath());
      return OrtEnvironment.getEnvironment().createSession(open(name), opts);
    }
  }

  static String profile(OrtSession s) throws Exception {
    File file = new File(s.endProfiling());
    try {
      String raw = Files.readString(file.toPath());
      return providers(raw);
    } finally {
      file.delete();
    }
  }

  static String providers(String raw) throws IOException {
    java.util.regex.Matcher nodes =
        java.util.regex.Pattern.compile("\"provider\"\\s*:\\s*\"([^\"]+)\"").matcher(raw);
    boolean qnn = false, cpu = false;
    while (nodes.find()) {
      qnn |= nodes.group(1).equals("QNNExecutionProvider");
      cpu |= nodes.group(1).equals("CPUExecutionProvider");
    }
    if (!qnn) throw new IOException("未检测到 QNN 执行节点");
    return cpu ? " + CPU" : "";
  }

  String describe() {
    StringBuilder b = new StringBuilder();
    for (int i = 0; i < FILES.length; i++)
      if (log.containsKey(FILES[i]))
        b.append(NAMES[i]).append("  ").append(log.get(FILES[i])).append('\n');
    return b.toString().trim();
  }

  static String reason(Throwable t) {
    String message = t.getMessage();
    if (message == null) return t.getClass().getSimpleName();
    return message.replace('\n', ' ').substring(0, Math.min(message.length(), 110));
  }

  public Net session(String name, int threads) throws Exception {
    int idx = index(name), wanted = prefs.getInt("device" + idx, 0);
    JSONObject r = report(ctx, idx);
    int choice = choose(wanted, r);
    String suffix = "";
    if (choice != CPU) {
      try {
        OrtSession accelerator = openSession(name, threads, choice, true);
        log.put(name, MODES[choice] + " · 待核验");
        return new Net(accelerator) {
          boolean first = true, cpuOnly;

          @Override
          OrtSession.Result run(Map<String, OnnxTensor> x) throws OrtException {
            if (cpuOnly) return super.run(x);
            OrtSession.Result y = null;
            try {
              y = super.run(x);
              if (first) {
                log.put(name, MODES[choice] + profile(session));
                first = false;
              }
              return y;
            } catch (Exception | LinkageError e) {
              if (y != null) y.close();
              try {
                session.close();
              } catch (Exception ignored) {
              }
              cpuOnly = true;
              log.put(name, "CPU · 回退 " + reason(e));
              try {
                session = Net.cpu(open(name), threads);
              } catch (IOException ex) {
                throw new IllegalStateException(ex);
              }
              return super.run(x);
            }
          }
        };
      } catch (Exception | LinkageError e) {
        suffix = " · 回退 " + reason(e);
      }
    } else if (wanted > CPU) suffix = " · " + MODES[wanted] + " 未通过校验";
    else if (wanted == 0) suffix = r.has("CPU") ? " · 自动" : " · 未校准";
    log.put(name, "CPU" + suffix);
    return Vision.Assets.super.session(name, threads);
  }
}
