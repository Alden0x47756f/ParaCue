package org.paracue.beta;

import android.content.*;
import android.graphics.Bitmap;
import android.os.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.text.SimpleDateFormat;
import java.util.*;
import java.util.zip.*;
import org.json.*;

final class Session implements AutoCloseable {
  final File dir;
  final long started = SystemClock.elapsedRealtime();
  final Context context;
  final String source;
  final PrintWriter events, stats;
  final long cap;
  long otherBytes;
  volatile int segment;
  int frames, detected, skips, clip;
  long seq;
  long detectTime, matchTime, expressionTime;
  volatile String warning = "";
  volatile boolean spaceFull;
  volatile long mediaClock = -1;
  volatile String numbers = "等待采样";
  Movie movie;
  private long prevMs, prevCpu = android.os.Process.getElapsedCpuTime(), nextSpace;
  private int prevFrames, prevDetections;
  private final List<Long> latencies = new ArrayList<>();
  private final TreeMap<Long, Integer> pipeline = new TreeMap<>();
  private double peakTemp = Double.NEGATIVE_INFINITY, firstTemp = Double.NaN, lastTemp = Double.NaN;
  private double powerSum, peakPss, cpuMs;
  private long dischargeMs;

  static File root(Context c) {
    return new File(c.getFilesDir(), "sessions");
  }

  static File[] list(File dir) {
    File[] files = dir.listFiles();
    return files == null ? new File[0] : files;
  }

  static long size(File root) {
    return size(root, new HashSet<>());
  }

  static long size(File root, Set<String> seen) {
    long total = 0;
    for (File f : list(root)) {
      if (f.isDirectory()) {
        total += size(f, seen);
        continue;
      }
      if (f.getName().equals("source.media")
          || f.getName().endsWith(".wav")
          || f.getName().endsWith(".mp4")) {
        try {
          android.system.StructStat st = android.system.Os.stat(f.getPath());
          if (st != null && st.st_nlink > 1 && !seen.add(st.st_dev + ":" + st.st_ino)) continue;
        } catch (android.system.ErrnoException ignored) {
        }
      }
      total += f.length();
    }
    return total;
  }

  static String date(File dir) {
    return new SimpleDateFormat("MM-dd  HH:mm", Locale.CHINA)
        .format(new Date(Long.parseLong(dir.getName())));
  }

  static String read(File folder, String name) {
    try {
      return new String(
          Files.readAllBytes(new File(folder, name).toPath()), StandardCharsets.UTF_8);
    } catch (IOException e) {
      return "";
    }
  }

  static void remove(Context ctx, File folder) throws IOException {
    if (!folder.getParentFile().equals(root(ctx)) || !folder.getName().matches("[0-9]{13}"))
      throw new IOException("会话路径无效");
    for (File f : list(folder)) if (f.isFile()) Files.delete(f.toPath());
    Files.delete(folder.toPath());
  }

  static void export(File dir, OutputStream dest) throws IOException {
    Journal.export(dir, dest, false);
  }

  Session(Context c, String source) throws IOException {
    this.source = source;
    context = c.getApplicationContext();
    otherBytes = size(root(c));
    cap = MainActivity.settings(c).getInt("limit", 4) * 1073741824L;
    dir = new File(root(c), Long.toString(System.currentTimeMillis()));
    if (!dir.mkdirs()) throw new IOException("会话创建失败");
    events = new PrintWriter(new File(dir, "events.jsonl"), "UTF-8");
    stats = new PrintWriter(new File(dir, "resources.csv"), "UTF-8");
    stats.println(
        "ms,cpu_pct_one_core,pss_mb,battery_pct,temp_c,thermal,plugged,ua,mv,device_w,charge_uah,energy_nwh,hz,face_hz,frames,missed,detect_ms,match_ms,pyfeat_ms,p95_pipeline_ms");
    Files.write(new File(dir, "source.txt").toPath(), source.getBytes(StandardCharsets.UTF_8));
    note("start", "ParaCue · YuNet / SFace / Py-Feat / Conv16 / Deep32");
  }

  long now() {
    return SystemClock.elapsedRealtime() - started;
  }

  synchronized JSONObject event(String topic, long ms) throws JSONException {
    return new JSONObject()
        .put("session_id", dir.getName())
        .put("segment_id", segment)
        .put("v", 1)
        .put("status", "ok")
        .put("track_id", JSONObject.NULL)
        .put("quality", JSONObject.NULL)
        .put("reason", JSONObject.NULL)
        .put("data", new JSONObject())
        .put("source", "paracue-android")
        .put("start_ms", ms)
        .put("end_ms", ms)
        .put("topic", topic)
        .put("seq", ++seq)
        .put("event_id", dir.getName() + "-" + seq)
        .put("rev", 1);
  }

  synchronized void note(String kind, String detail) {
    try {
      JSONObject entry = event(kind, now()).put("detail", detail);
      if (kind.equals("user.marker")) entry.getJSONObject("data").put("label", detail);
      events.println(entry);
      events.flush();
    } catch (JSONException e) {
      throw new IllegalStateException(e);
    }
  }

  synchronized void cut(String reason) {
    endMovie();
    segment++;
    note("segment", reason);
  }

  void endMovie() {
    if (movie != null) {
      movie.close();
      if (!movie.saved() && warning.isEmpty()) {
        warning = "未能保存录像";
        note("warning", warning);
      }
      movie = null;
    }
  }

  void save(Bitmap image, long ms) {
    if (!warning.isEmpty()) return;
    if (ms >= nextSpace) {
      nextSpace = ms + 3000;
      if (dir.getUsableSpace() < 256L * 1024 * 1024 || otherBytes + size(dir) >= cap) {
        spaceFull = true;
        warning = "空间不足，已停止保存素材";
        endMovie();
        note("warning", warning);
        return;
      }
    }
    try {
      if (movie == null) {
        File path = new File(dir, "video-" + (++clip) + ".mp4");
        movie = new Movie(path, image);
        synchronized (this) {
          events.println(event("video", ms).put("detail", path.getName()));
        }
      }
      movie.add(image, ms);
    } catch (IOException | RuntimeException | JSONException ex) {
      warning = "录像失败，继续分析";
      endMovie();
      note("warning", warning + " " + ex);
    }
  }

  private static JSONObject scores(float[] values) throws JSONException {
    JSONObject obj = new JSONObject();
    for (int i = 0; i < values.length; i++) obj.put(Temporal.KEYS[i], values[i]);
    return obj;
  }

  synchronized void frame(long ms, Vision.Result r, long costMs) throws JSONException {
    frames++;
    detectTime += r.detectNs;
    matchTime += r.matchNs;
    expressionTime += r.expressionNs;
    latencies.add(costMs);
    pipeline.merge(costMs, 1, Integer::sum);
    JSONObject row =
        event("face.expression", ms)
            .put("source", "pyfeat-2.8")
            .put("detect_ms", r.detectNs / 1e6)
            .put("match_ms", r.matchNs / 1e6);
    if (r.selected != null) {
      detected++;
      row.put("pyfeat_ms", r.expressionNs / 1e6);
      Vision.Box b = r.selected;
      JSONObject d =
          new JSONObject()
              .put("scores", scores(r.expression))
              .put("top", Temporal.KEYS[argmax(r.expression)])
              .put("box_px", new JSONArray(new float[] {b.x, b.y, b.w, b.h}))
              .put("au", new JSONArray(r.au))
              .put(
                  "pose",
                  new JSONObject()
                      .put("yaw_deg", Math.toDegrees(r.pose[0]))
                      .put("pitch_deg", Math.toDegrees(r.pose[1]))
                      .put("roll_deg", Math.toDegrees(r.pose[2])))
              .put("valence", r.va[0])
              .put("arousal", r.va[1])
              .put("action", r.action);
      if (r.temporal != null) {
        JSONObject values = scores(r.temporal);
        values.remove("surprise");
        d.put(
            "temporal",
            new JSONObject()
                .put("scores", values)
                .put("model", "conv16-v1")
                .put("from_ms", r.temporalFrom)
                .put("to_ms", ms)
                .put("top", Temporal.KEYS[argmax(r.temporal)]));
      }
      if (r.dynamics != null) {
        JSONObject values = new JSONObject();
        for (int i = 0; i < 6; i++) values.put(Temporal.KEYS[Dynamics.ORDER[i]], r.dynamics[i]);
        d.put(
            "dynamics",
            new JSONObject()
                .put("scores", values)
                .put("model", "deep32-anchored-v1")
                .put("from_ms", r.deepFrom)
                .put("to_ms", ms)
                .put("smile", r.dynamics[6])
                .put("direction", new JSONArray(Arrays.copyOfRange(r.dynamics, 7, 10)))
                .put("adjusted_smile", r.dynamics[10]));
      }
      row.put("quality", r.quality);
      row.put("track_id", "F" + r.id).put("status", "ok").put("data", d);
    } else
      row.put("status", "unavailable").put("reason", r.locked ? "unmatched_face" : "face_lost");
    events.println(row.put("latency_ms", costMs));
    if (r.selected != null) {
      JSONObject au = new JSONObject();
      int i = 0;
      for (String key :
          "AU01 AU02 AU04 AU05 AU06 AU07 AU09 AU10 AU11 AU12 AU14 AU15 AU17 AU20 AU23 AU24 AU25 AU26 AU28 AU43"
              .split(" ")) au.put(key, r.au[i++]);
      emit(
          segment,
          "face.au",
          "pyfeat-2.8",
          "F" + r.id,
          ms,
          ms,
          new JSONObject().put("scale", "probability").put("values", au));
      Vision.Box b = r.selected;
      if (r.width > 0 && r.height > 0)
        emit(
            segment,
            "face.box",
            "yunet",
            "F" + r.id,
            ms,
            ms,
            new JSONObject()
                .put(
                    "xywh",
                    new JSONArray(
                        new float[] {b.x / r.width, b.y / r.height, b.w / r.width, b.h / r.height}))
                .put("det_score", b.score));
    }
    if (fusion != null) fusion.frame(ms, r, row.getString("event_id"));
  }

  Fusion fusion;
  volatile String speechStats = "";
  volatile int utterances;

  static int argmax(float[] f) {
    int k = 0;
    for (int j = 1; j < f.length; j++) if (f[j] > f[k]) k = j;
    return k;
  }

  synchronized String emit(
      int seg, String topic, String source, String track, long start, long end, JSONObject data)
      throws JSONException {
    JSONObject e =
        event(topic, start)
            .put("source", source)
            .put("segment_id", seg)
            .put("end_ms", end)
            .put("track_id", track == null ? JSONObject.NULL : track)
            .put("data", data);
    events.println(e);
    return e.getString("event_id");
  }

  static String f(double x) {
    return Double.isFinite(x) ? String.format(Locale.ROOT, "%.1f", x) : "";
  }

  private static String property(BatteryManager b, int key) {
    try {
      long n = b.getLongProperty(key);
      return n == Long.MIN_VALUE || n == Integer.MIN_VALUE ? "" : Long.toString(n);
    } catch (RuntimeException e) {
      return "";
    }
  }

  void sample() {
    sample(false);
  }

  private void sample(boolean finalSample) {
    long ms = now(), dt = ms - prevMs;
    if (dt <= 0 || (dt < 1000 && !finalSample)) return;
    BatteryManager battery = context.getSystemService(BatteryManager.class);
    Intent i = context.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
    int plugged = -1, mv = 0;
    double temp = Double.NaN, pct = Double.NaN, watts = Double.NaN;
    if (i != null) {
      plugged = i.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1);
      mv = i.getIntExtra(BatteryManager.EXTRA_VOLTAGE, 0);
      if (i.hasExtra(BatteryManager.EXTRA_TEMPERATURE))
        temp = i.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) / 10.;
      if (i.hasExtra(BatteryManager.EXTRA_LEVEL))
        pct =
            i.getIntExtra(BatteryManager.EXTRA_LEVEL, 0)
                * 100.
                / i.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
    }
    String ua = property(battery, BatteryManager.BATTERY_PROPERTY_CURRENT_NOW);
    if (plugged == 0 && mv > 0 && ua.startsWith("-")) watts = -Double.parseDouble(ua) * mv / 1e9;
    int thermal = context.getSystemService(PowerManager.class).getCurrentThermalStatus();
    long cpu = android.os.Process.getElapsedCpuTime();
    double percent = (cpu - prevCpu) * 100. / dt, mem = Debug.getPss() / 1024.;
    int n = frames - prevFrames, face = detected - prevDetections;
    double hz = n * 1000. / dt, faceHz = face * 1000. / dt;
    Collections.sort(latencies);
    long p95 = n == 0 ? -1 : latencies.get((int) Math.ceil(n * .95) - 1);
    double yun = detectTime / 1e6 / n,
        match = matchTime / 1e6 / n,
        expr = expressionTime / 1e6 / face;
    stats.println(
        String.join(
            ",",
            Long.toString(ms),
            f(percent),
            f(mem),
            f(pct),
            f(temp),
            "" + thermal,
            "" + plugged,
            ua,
            mv > 0 ? "" + mv : "",
            f(watts),
            property(battery, 1),
            property(battery, 5),
            f(hz),
            f(faceHz),
            "" + frames,
            "" + skips,
            f(yun),
            f(match),
            f(expr),
            p95 < 0 ? "" : "" + p95));
    stats.flush();
    events.flush();
    if (events.checkError() || stats.checkError()) throw new IllegalStateException("存储写入失败");
    if (Double.isFinite(temp)) {
      if (!Double.isFinite(firstTemp)) firstTemp = temp;
      peakTemp = Math.max(peakTemp, temp);
      lastTemp = temp;
    }
    if (Double.isFinite(watts)) {
      powerSum += watts * dt;
      dischargeMs += dt;
    }
    peakPss = Math.max(peakPss, mem);
    cpuMs += cpu - prevCpu;
    numbers =
        "采样  "
            + f(hz)
            + " Hz     表情  "
            + f(faceHz)
            + " Hz\n"
            + "本秒 P95  "
            + (p95 >= 0 ? p95 + " ms" : "—")
            + "     跳过  "
            + skips
            + " 次\n"
            + "检测  "
            + display(yun, " ms")
            + "     匹配  "
            + display(match, " ms")
            + "\nPy-Feat  "
            + display(expr, " ms")
            + "\n\nCPU  "
            + f(percent)
            + "%（单核计）    PSS  "
            + f(mem)
            + " MB\n"
            + "电池  "
            + display(temp, " °C")
            + "     整机  "
            + display(watts, " W")
            + "\n热状态  "
            + thermal
            + "     剩余  "
            + display(pct, "%")
            + "\n\nConv16 · Deep32 · CPU";
    prevMs = ms;
    prevCpu = cpu;
    prevFrames = frames;
    prevDetections = detected;
    latencies.clear();
    detectTime = matchTime = expressionTime = 0;
  }

  static String display(double v, String unit) {
    return Double.isFinite(v) ? f(v) + unit : "—";
  }

  long p95() {
    long left = (long) Math.ceil(frames * .95);
    for (Map.Entry<Long, Integer> entry : pipeline.entrySet()) {
      left -= entry.getValue();
      if (left <= 0) return entry.getKey();
    }
    return -1;
  }

  public void close() {
    try {
      sample(true);
    } catch (RuntimeException ex) {
      warning = "资源记录未完整写入";
    }
    endMovie();
    stats.close();
    events.close();
    String summary = String.format(Locale.ROOT, "%d:%02d", prevMs / 60000, prevMs / 1000 % 60);
    if (frames > 0) summary += "   ·   " + detected + " 帧表情";
    if (frames > 0) summary += "\n处理 " + frames + " 帧，跳过 " + skips + " 次，P95 " + p95() + " ms";
    if (prevMs > 0)
      summary += "\n平均 CPU " + f(cpuMs * 100 / prevMs) + "%（单核） · 峰值 PSS " + f(peakPss) + " MB";
    if (Double.isFinite(firstTemp))
      summary += "\n电池 " + f(firstTemp) + " → " + f(lastTemp) + " °C，峰值 " + f(peakTemp) + " °C";
    if (dischargeMs > 0)
      summary +=
          "\n整机估算 "
              + f(powerSum / dischargeMs)
              + " W · "
              + f(powerSum / 3600)
              + " mWh（"
              + Math.round(dischargeMs / 1000.)
              + " 秒）";
    if (utterances > 0) summary += "\n" + utterances + " 段语音";
    if (!warning.isEmpty()) summary += "\n" + warning;
    try {
      Files.write(new File(dir, "summary.txt").toPath(), summary.getBytes(StandardCharsets.UTF_8));
    } catch (IOException ignored) {
    }
  }
}
