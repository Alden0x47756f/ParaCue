package org.paracue.beta;

import ai.onnxruntime.*;
import java.nio.*;
import java.util.*;

/** Single owner. Inputs are ARGB pixels in display orientation. No template is written to disk. */
final class Vision implements AutoCloseable {
  interface Assets {
    ByteBuffer open(String name) throws Exception;

    default Net session(String name, int threads) throws Exception {
      return new Net(Net.cpu(open(name), threads));
    }
  }

  static final int SIZE = 320;

  static final class Box {
    float x, y, w, h, score;
    final float[] landmarks = new float[10];
    float[] vector;
    float[] patch;

    float area() {
      return w * h;
    }

    float overlap(Box b) {
      float iw = Math.min(x + w, b.x + b.w) - Math.max(x, b.x);
      float ih = Math.min(y + h, b.y + b.h) - Math.max(y, b.y);
      return iw <= 0 || ih <= 0 ? 0 : iw * ih / (area() + b.area() - iw * ih);
    }
  }

  static final class Result {
    List<Box> faces;
    Box selected;
    int id, top;
    boolean locked;
    float[] expression, au, va, pose, temporal, shapes;
    float[] dynamics;
    double quality;
    long temporalFrom, deepFrom;
    int width, height;
    long detectNs, matchNs, expressionNs;
    String action = "";

    float[] scores() {
      return temporal == null ? expression : temporal;
    }

    String label() {
      if (expression == null) return locked ? "正在找回" : "未检测到人脸";
      return Temporal.LABELS[top] + "  " + Math.round(100 * scores()[top]) + "%";
    }
  }

  static final class Person {
    final int id;
    final List<float[]> samples = new ArrayList<>();

    Person(int id, float[] vector) {
      this.id = id;
      samples.add(vector);
    }

    void add(float[] v) {
      if (samples.size() < 8) samples.add(v);
    }

    float affinity(float[] v) {
      float best = -1, second = -1;
      for (float[] s : samples) {
        float d = dot(v, s);
        if (d > best) {
          second = best;
          best = d;
        } else second = Math.max(second, d);
      }
      return samples.size() == 1
          ? (best >= .68f ? best : -1)
          : second >= .40f ? (best + second) * .5f : -1;
    }
  }

  private final OrtEnvironment env = OrtEnvironment.getEnvironment();
  private Net yunet, sface, pyfeat;
  private final Temporal sequence;
  private final Dynamics deep;
  private final FloatBuffer det = direct(3 * SIZE * SIZE * 4).asFloatBuffer();
  private final FloatBuffer face = direct(3 * 112 * 112 * 4).asFloatBuffer();
  private final ByteBuffer rgb = direct(3 * 256 * 256);
  private final List<Person> people = new ArrayList<>();
  private float[] lock;
  private final Map<String, Person> selections = new HashMap<>();
  private String scope = "";
  private int lockId, priorId, nextId = 1;
  private Box prior;
  private long lastCheck, lastFace;
  private float[] previousPose;
  private boolean blink, smile;

  private static ByteBuffer direct(int bytes) {
    return ByteBuffer.allocateDirect(bytes).order(ByteOrder.nativeOrder());
  }

  private Net open(Assets assets, String file, int threads) throws Exception {
    return assets.session(file, threads);
  }

  Vision(Assets assets) throws Exception {
    sequence = new Temporal(assets.open("conv16.bin"));
    deep = new Dynamics(assets.open("deep32.bin"));
    try {
      yunet = open(assets, "yunet.onnx", 2);
      sface = open(assets, "sface.int8.onnx", 2);
      pyfeat = open(assets, "pyfeat-v28.onnx", 4);
    } catch (Exception e) {
      close();
      throw e;
    }
  }

  public void close() {
    for (Net s : new Net[] {yunet, sface, pyfeat})
      if (s != null)
        try {
          s.close();
        } catch (OrtException ignored) {
        }
    people.clear();
    selections.clear();
    reset(true);
  }

  void enter(String app) {
    if (lock != null) selections.put(scope, new Person(lockId, lock));
    else selections.remove(scope);
    reset(true);
    scope = app;
    Person saved = selections.get(app);
    if (saved != null) {
      lock = saved.samples.get(0);
      lockId = saved.id;
    }
  }

  void reset(boolean release) {
    prior = null;
    priorId = 0;
    sequence.clear();
    deep.clear();
    previousPose = null;
    blink = smile = false;
    if (release) {
      lock = null;
      lockId = 0;
    }
  }

  void lock(Box b) {
    if (b.vector == null) throw new IllegalArgumentException("请点选更清晰的正脸");
    int id = b == prior ? priorId : identify(b.vector);
    reset(true);
    lock = b.vector;
    lockId = id;
  }

  private static float[] values(OrtSession.Result result, String name) {
    FloatBuffer f = ((OnnxTensor) result.get(name).get()).getFloatBuffer();
    float[] a = new float[f.remaining()];
    f.get(a);
    return a;
  }

  private static int pixel(int[] p, int w, int h, int x, int y) {
    return x < 0 || x >= w || y < 0 || y >= h ? 0 : p[y * w + x];
  }

  private static int sample(int[] p, int w, int h, float x, float y) {
    int ix = (int) Math.floor(x), iy = (int) Math.floor(y);
    int a = pixel(p, w, h, ix, iy), b = pixel(p, w, h, ix + 1, iy);
    int c = pixel(p, w, h, ix, iy + 1), d = pixel(p, w, h, ix + 1, iy + 1);
    int u = Math.round((x - ix) * 32), v = Math.round((y - iy) * 32);
    int result = 0;
    for (int shift = 0; shift <= 16; shift += 8) {
      int top = ((a >> shift) & 255) * (32 - u) + ((b >> shift) & 255) * u;
      int bot = ((c >> shift) & 255) * (32 - u) + ((d >> shift) & 255) * u;
      result |= ((top * (32 - v) + bot * v + 512) >> 10) << shift;
    }
    return result;
  }

  private List<Box> detect(int[] p, int w, int h) throws OrtException {
    float scale = (float) SIZE / Math.max(w, h);
    int sw = Math.round(w * scale),
        sh = Math.round(h * scale),
        padX = (SIZE - sw) / 2,
        padY = (SIZE - sh) / 2;
    int plane = SIZE * SIZE;
    for (int j = 0; j < SIZE; j++)
      for (int i = 0; i < SIZE; i++) {
        int x = i - padX, y = j - padY;
        int color =
            x >= 0 && x < sw && y >= 0 && y < sh
                ? sample(p, w, h, (x + .5f) / scale - .5f, (y + .5f) / scale - .5f)
                : 0;
        int k = j * SIZE + i;
        det.put(k, color & 255);
        det.put(k + plane, (color >> 8) & 255);
        det.put(k + 2 * plane, (color >> 16) & 255);
      }
    List<Box> all = new ArrayList<>(), keep = new ArrayList<>();
    try (OnnxTensor input = OnnxTensor.createTensor(env, det, new long[] {1, 3, SIZE, SIZE});
        OrtSession.Result r = yunet.run(Collections.singletonMap("input", input))) {
      for (int d : new int[] {8, 16, 32}) {
        float[] cls = values(r, "cls_" + d), obj = values(r, "obj_" + d);
        float[] boxes = values(r, "bbox_" + d), pts = values(r, "kps_" + d);
        for (int i = 0; i < cls.length; i++) {
          float score = (float) Math.sqrt(cls[i] * obj[i]);
          if (!(score >= .75)) continue;
          int col = i % (SIZE / d), row = i / (SIZE / d);
          float width = (float) Math.exp(boxes[4 * i + 2]) * d / scale;
          float height = (float) Math.exp(boxes[4 * i + 3]) * d / scale;
          float left = ((col + boxes[4 * i]) * d - padX) / scale - width / 2;
          float top = ((row + boxes[4 * i + 1]) * d - padY) / scale - height / 2;
          Box b = new Box();
          b.score = score;
          b.x = Math.max(0, left);
          b.y = Math.max(0, top);
          b.w = Math.min(w, left + width) - b.x;
          b.h = Math.min(h, top + height) - b.y;
          if (Math.min(b.w, b.h) < 36) continue;
          for (int j = 0; j < 10; j += 2) {
            b.landmarks[j] = ((col + pts[i * 10 + j]) * d - padX) / scale;
            b.landmarks[j + 1] = ((row + pts[i * 10 + j + 1]) * d - padY) / scale;
          }
          all.add(b);
        }
      }
    }
    all.sort((a, b) -> Float.compare(b.score, a.score));
    outer:
    for (Box b : all) {
      for (Box k : keep) if (b.overlap(k) > .3) continue outer;
      keep.add(b);
      if (keep.size() == 8) break;
    }
    return keep;
  }

  // Least-squares similarity transform to the canonical 112x112 SFace landmarks.
  private static final float[] TARGET = {
    38.2946f, 51.6963f, 73.5318f, 51.5014f, 56.0252f, 71.7366f, 41.5493f, 92.3655f, 70.7299f,
    92.2041f
  };

  private void embed(int[] p, int w, int h, Box b) throws OrtException {
    if (b.vector != null) return;
    float[] l = b.landmarks;
    if (Math.hypot(l[0] - l[2], l[1] - l[3]) < 10) return;
    float x = 0, y = 0, u = 0, v = 0;
    for (int i = 0; i < 10; i += 2) {
      x += l[i] / 5;
      y += l[i + 1] / 5;
      u += TARGET[i] / 5;
      v += TARGET[i + 1] / 5;
    }
    float a = 0, t = 0, n = 0;
    for (int i = 0; i < 10; i += 2) {
      float dx = l[i] - x, dy = l[i + 1] - y, du = TARGET[i] - u, dv = TARGET[i + 1] - v;
      a += dx * du + dy * dv;
      t += dx * dv - dy * du;
      n += dx * dx + dy * dy;
    }
    float factor = n / (a * a + t * t);
    if (!Float.isFinite(factor)) return;
    a *= factor;
    t *= factor;
    for (int j = 0; j < 112; j++)
      for (int i = 0; i < 112; i++) {
        int c = sample(p, w, h, x + a * (i - u) + t * (j - v), y - t * (i - u) + a * (j - v));
        int k = j * 112 + i;
        face.put(k, (c >> 16) & 255);
        face.put(k + 12544, (c >> 8) & 255);
        face.put(k + 25088, c & 255);
      }
    try (OnnxTensor input = OnnxTensor.createTensor(env, face, new long[] {1, 3, 112, 112});
        OrtSession.Result r = sface.run(Collections.singletonMap("data", input))) {
      float[] z = values(r, "fc1");
      float norm = (float) Math.sqrt(dot(z, z));
      if (norm > 1e-6f) {
        for (int i = 0; i < z.length; i++) z[i] /= norm;
        b.vector = z;
      }
    }
  }

  static float dot(float[] a, float[] b) {
    if (a == null || b == null) return -1;
    float sum = 0;
    for (int i = 0; i < a.length; i++) sum += a[i] * b[i];
    return sum;
  }

  private static float[] signature(int[] pixels, int w, int h, Box b) {
    float[] q = new float[400];
    float mean = 0;
    for (int i = 0; i < 400; i++) {
      int x = (int) (b.x + (i % 20 + .5f) * b.w / 20);
      int y = (int) (b.y + (i / 20 + .5f) * b.h / 20);
      int c = pixel(pixels, w, h, x, y);
      q[i] = ((c >> 16) & 255) * .3f + ((c >> 8) & 255) * .59f + (c & 255) * .11f;
      mean += q[i] / 400;
    }
    for (int i = 0; i < 400; i++) q[i] -= mean;
    float norm = (float) Math.sqrt(Math.max(1, dot(q, q)));
    for (int i = 0; i < 400; i++) q[i] /= norm;
    return q;
  }

  private int identify(float[] v) {
    Person match = null;
    float best = -1, second = -1;
    for (Person p : people) {
      float d = p.affinity(v);
      if (d > best) {
        second = best;
        best = d;
        match = p;
      } else second = Math.max(second, d);
    }
    if (match != null && best >= .53 && best - second >= .10) {
      match.add(v);
      return match.id;
    }
    Person next = new Person(nextId++, v);
    if (people.size() >= 128) people.remove(0);
    people.add(next);
    return next.id;
  }

  private void infer(int[] p, int w, int h, Box box, Result out, long ms) throws OrtException {
    float x0 = Math.round(box.x - .1f * box.w), y0 = Math.round(box.y - .1f * box.h);
    float dx = (Math.round(box.x + 1.1f * box.w) - x0) / 256,
        dy = (Math.round(box.y + 1.1f * box.h) - y0) / 256;
    rgb.clear();
    for (int j = 0; j < 256; j++)
      for (int i = 0; i < 256; i++) {
        int c =
            sample(
                p,
                w,
                h,
                (x0 + (i + .5f) * dx) * w / (w - 1) - .5f,
                (y0 + (j + .5f) * dy) * h / (h - 1) - .5f);
        rgb.put((byte) (c >> 16)).put((byte) (c >> 8)).put((byte) c);
      }
    rgb.flip();
    try (OnnxTensor input =
            OnnxTensor.createTensor(env, rgb, new long[] {1, 256, 256, 3}, OnnxJavaType.UINT8);
        OrtSession.Result r = pyfeat.run(Collections.singletonMap("rgb", input))) {
      out.expression = values(r, "emotion");
      out.au = values(r, "au");
      out.va = values(r, "va");
      out.pose = values(r, "pose");
      out.shapes = values(r, "blendshapes");
      out.dynamics = deep.update(ms, Dynamics.row(out, values(r, "unified")));
      out.deepFrom = deep.t.get(0);
    }
    out.temporal = sequence.update(ms, out.expression, out.au, out.va);
    out.temporalFrom = sequence.start();
    out.width = w;
    out.height = h;
    out.quality = quality(p, w, h, box, Math.toDegrees(out.pose[0]));
    float[] scores = out.scores();
    for (int i = 1; i < scores.length; i++) if (scores[i] > scores[out.top]) out.top = i;
    boolean blinkNow = (out.shapes[9] + out.shapes[10]) * .5 > .55;
    boolean smileNow = out.au[9] > .55;
    if (previousPose != null) {
      if (blinkNow && !blink) out.action = "闭眼";
      else if (smileNow && !smile) out.action = "嘴角上扬";
      else if (Math.abs(out.pose[0] - previousPose[0]) > .20) out.action = "转头";
      else if (Math.abs(out.pose[1] - previousPose[1]) > .15) out.action = "俯仰变化";
    }
    previousPose = out.pose;
    blink = blinkNow;
    smile = smileNow;
  }

  Result process(int[] pixels, int w, int h, long ms, List<Box> ignore, boolean choosing)
      throws OrtException {
    Result o = new Result();
    o.locked = lock != null;
    long start = System.nanoTime();
    o.faces = detect(pixels, w, h);
    o.faces.removeIf(
        b -> {
          float x = b.x + b.w / 2, y = b.y + b.h / 2;
          for (Box m : ignore)
            if (x >= m.x && x < m.x + m.w && y >= m.y && y < m.y + m.h) return true;
          return false;
        });
    long detected = System.nanoTime();
    o.detectNs = detected - start;
    float best = -1, second = -1;
    if (ms - lastFace > 500) reset(false);
    for (Box b : o.faces) {
      if (choosing || lock != null) embed(pixels, w, h, b);
      float score =
          lock != null
              ? dot(lock, b.vector)
              : b.area() * (1 + (prior == null ? 0 : prior.overlap(b))) * b.score;
      if (score > best) {
        second = best;
        best = score;
        o.selected = b;
      } else second = Math.max(second, score);
    }
    if (lock != null && (best < .48 || best - second < .09)) o.selected = null;
    Box b = o.selected;
    if (b == null) {
      sequence.missing();
      deep.lost = true;
      o.matchNs = System.nanoTime() - detected;
      return o;
    }
    b.patch = signature(pixels, w, h, b);
    boolean continuous = prior != null && prior.overlap(b) > .4 && dot(prior.patch, b.patch) > .55;
    if (lock != null) o.id = lockId;
    else if (continuous && ms - lastCheck < 800 && !choosing) o.id = priorId;
    else {
      embed(pixels, w, h, b);
      if (b.vector == null) o.id = continuous ? priorId : nextId++;
      else if (continuous && dot(prior.vector, b.vector) > .48f) {
        o.id = priorId;
        for (Person person : people) if (person.id == o.id) person.add(b.vector);
      } else o.id = identify(b.vector);
      lastCheck = ms;
    }
    if (continuous && b.vector == null) b.vector = prior.vector;
    if (o.id != priorId || ms - lastFace > 500) {
      sequence.clear();
      deep.clear();
      previousPose = null;
    }
    prior = b;
    priorId = o.id;
    lastFace = ms;
    long matched = System.nanoTime();
    o.matchNs = matched - detected;
    infer(pixels, w, h, b, o, ms);
    o.expressionNs = System.nanoTime() - matched;
    return o;
  }

  private static double quality(int[] p, int w, int h, Box b, double yaw) {
    float[] img = new float[96 * 96];
    double mean = 0, var = 0, avg = 0;
    for (int j = 0; j < 96; j++)
      for (int i = 0; i < 96; i++) {
        int c = sample(p, w, h, b.x + (i + .5f) * b.w / 96 - .5f, b.y + (j + .5f) * b.h / 96 - .5f);
        mean +=
            (img[j * 96 + i] =
                Math.round(
                    ((c >> 16) & 255) * .299f + ((c >> 8) & 255) * .587f + (c & 255) * .114f));
      }
    for (int j = 0; j < 96; j++)
      for (int i = 0; i < 96; i++) {
        int k = j * 96 + i;
        double d =
            img[k + (j == 0 ? 96 : -96)]
                + img[k + (j == 95 ? -96 : 96)]
                + img[k + (i == 0 ? 1 : -1)]
                + img[k + (i == 95 ? -1 : 1)]
                - 4 * img[k];
        avg += d;
        var += d * d;
      }
    double clarity = Math.min(1, (var / img.length - Math.pow(avg / img.length, 2)) / 100);
    double edge =
        Math.min(Math.min(b.x, w - b.x - b.w) / w, Math.min(b.y, h - b.y - b.h) / h) < .003
            ? .7
            : 1;
    return Math.max(
        0,
        Math.min(1, Math.min(b.w, b.h) / 100)
            * edge
            * Math.min(1, (80 - Math.abs(yaw)) / 45)
            * Math.min(1, (128 - Math.abs(mean / img.length - 128)) / 65)
            * (.5 + .5 * clarity));
  }
}
