package org.paracue.beta;

import java.nio.*;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.util.*;

public class VisionTest {
  static Path fixtures;

  static ByteBuffer read(String name) throws Exception {
    if (name.equals(FaceImport.NAME)) {
      try (FileChannel channel = FileChannel.open(fixtures.resolve(name))) {
        ByteBuffer weights = ByteBuffer.allocateDirect((int) channel.size());
        while (weights.hasRemaining()) if (channel.read(weights) < 0) throw new AssertionError();
        return weights.flip();
      }
    }
    if (name.startsWith("test/"))
      return ByteBuffer.wrap(Files.readAllBytes(fixtures.resolve(name.substring(5))))
          .order(ByteOrder.LITTLE_ENDIAN);
    try (FileChannel c = FileChannel.open(Paths.get("out/android/" + name))) {
      return c.map(FileChannel.MapMode.READ_ONLY, 0, c.size()).order(ByteOrder.LITTLE_ENDIAN);
    }
  }

  static void check(boolean ok) {
    if (!ok) throw new AssertionError();
  }

  public static void main(String[] args) throws Exception {
    fixtures = Paths.get(args[0]);
    Temporal temporal = new Temporal(read("models/conv16.bin"));
    FloatBuffer data = read("test/ref.bin").asFloatBuffer();
    int[] map = {6, 5, 4, 1, 0, 2, 3};
    float[] raw = new float[7], au = new float[20], va = new float[2], out = null;
    for (int i = 0; i < 24; i++) {
      for (int k : map) raw[k] = data.get();
      data.get(au);
      data.get(va);
      out = temporal.update(i * 160L, raw, au, va);
      check((out == null) == (i < 7));
    }
    float max = 0;
    for (int i = 0; i < 6; i++) max = Math.max(max, Math.abs(out[map[i]] - data.get()));
    System.out.println("Conv16 max error " + max);
    check(max < 1e-5);
    check(temporal.update(4100, raw, au, va) == null);
    int[] a = new int[640 * 360], b = a.clone(), blank = a.clone();
    read("test/0.bin").asIntBuffer().get(a);
    read("test/1.bin").asIntBuffer().get(b);
    try (Vision v = new Vision(name -> read(name.startsWith("pyfeat") ? name : "models/" + name))) {
      List<Vision.Box> none = Collections.emptyList();
      v.enter("video");
      Vision.Result one = v.process(a, 640, 360, 0, none, true);
      check(one.selected != null);
      System.out.println("F" + one.id + " " + Arrays.toString(one.expression));
      Vision.Result two = v.process(b, 640, 360, 200, none, true);
      check(two.selected != null && one.id != two.id);
      System.out.println("F" + two.id + " " + Arrays.toString(two.expression));
      v.reset(true);
      Vision.Result back = v.process(a, 640, 360, 400, none, true);
      check(back.id == one.id);
      v.lock(back.selected);
      check(v.process(b, 640, 360, 600, none, false).selected == null);
      check(v.process(blank, 640, 360, 800, none, false).selected == null);
      for (int i = 0; i < 9; i++) {
        Vision.Result hit = v.process(a, 640, 360, 1000 + i * 200, none, false);
        check(hit.id == one.id && hit.locked && (hit.temporal != null) == (i >= 7));
      }
      check(
          v.process(a, 640, 360, 3000, Collections.singletonList(one.selected), false).selected
              == null);
      v.enter("other");
      Vision.Result other = v.process(b, 640, 360, 3200, none, false);
      check(!other.locked && other.id == two.id && other.temporal == null);
      v.enter("video");
      check(v.process(b, 640, 360, 3400, none, false).selected == null);
      Vision.Result again = v.process(a, 640, 360, 3600, none, false);
      check(again.locked && again.id == one.id && again.temporal == null);
      System.out.println("Identity, distractor, mask and reacquisition OK");
    }
  }
}
