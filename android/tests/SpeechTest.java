package org.paracue.beta;

import java.nio.*;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.util.*;

public class SpeechTest {
  static ByteBuffer read(String name) throws Exception {
    Path p = Paths.get("models", name);
    if (!Files.isRegularFile(p)) p = Paths.get("out/android/models", name);
    try (FileChannel c = FileChannel.open(p)) {
      return c.map(FileChannel.MapMode.READ_ONLY, 0, c.size()).order(ByteOrder.LITTLE_ENDIAN);
    }
  }

  public static void main(String[] args) throws Exception {
    FloatBuffer b0 =
        ByteBuffer.wrap(Files.readAllBytes(Paths.get(args[0])))
            .order(ByteOrder.LITTLE_ENDIAN)
            .asFloatBuffer();
    Dynamics deep = new Dynamics(read("deep32.bin"));
    float[] result = null;
    for (int i = 0; i < 26; i++) {
      float[] row = new float[1108];
      b0.get(row);
      result = deep.update(i * 200, row);
    }
    double err = 0, diff = 0;
    for (float x : result) err = Math.max(err, Math.abs(x - b0.get()));
    Valence model = new Valence(read("valence.bin"));
    double[] visual = new double[108], audio = new double[28];
    for (int i = 0; i < 108; i++) visual[i] = b0.get();
    for (int i = 0; i < 28; i++) audio[i] = b0.get();
    Valence.Score scores = model.score(visual, audio, "真好啊，我很开心，谢谢你！", true, true);
    for (double[] v :
        new double[][] {
          scores.visual, scores.sound, scores.text, scores.at, scores.base, scores.adjusted
        }) for (double x : v) diff = Math.max(diff, Math.abs(x - b0.get()));
    Files.writeString(Paths.get(args[0] + ".stats"), "Deep32=" + err + " Valence=" + diff);
    if (!(err < .0001 && diff < .0001)) throw new AssertionError(err + " " + diff);
    try (SpeechModels m = new SpeechModels(SpeechTest::read)) {
      for (String s : Arrays.copyOfRange(args, 1, args.length)) {
        ByteBuffer b =
            ByteBuffer.wrap(Files.readAllBytes(Paths.get(s))).order(ByteOrder.LITTLE_ENDIAN);
        float[] x = new float[b.remaining() / 4];
        b.asFloatBuffer().get(x);
        SpeechModels.Prediction p = m.decode(x, 0, 0, x.length / 16);
        System.out.println(
            p.language + " " + p.label + " " + p.event + " " + p.text + " " + p.costMs + " ms");
        float[] v = m.embed(x);
        ByteBuffer ref =
            ByteBuffer.allocate(4 * (192 + x.length / 512 * 4)).order(ByteOrder.LITTLE_ENDIAN);
        for (float value : v) ref.putFloat(value);
        m.reset();
        float[] prev = null;
        for (int j = 0; j + 512 <= x.length; j += 512) {
          float[] block = Arrays.copyOfRange(x, j, j + 512);
          double[] a = Sound.voiced(prev, block);
          ref.putFloat(m.vad(block))
              .putFloat((float) Sound.db(block))
              .putFloat((float) a[0])
              .putFloat((float) a[1]);
          prev = block;
        }
        Files.write(Paths.get(s + ".metrics"), ref.array());
        Files.writeString(
            Paths.get(s + ".txt"),
            p.language + "\n" + p.label + "\n" + p.event + "\n" + p.text + "\n" + p.ms.toString());
        m.reset();
        for (boolean follow : new boolean[] {false, true}) {
          List<String> journal = new ArrayList<>();
          Speech live =
              new Speech(
                  m,
                  follow,
                  new Speech.Sink() {
                    public void block(Speech.Block b) {}

                    public void warning(String reason) {
                      throw new AssertionError(reason);
                    }

                    public void utterance(Speech.Utterance u) {
                      if (!u.text.isEmpty())
                        journal.add(
                            u.start
                                + "\t"
                                + u.end
                                + "\t"
                                + (u.speaker == null ? "-" : u.speaker)
                                + "\t"
                                + u.label
                                + "\t"
                                + u.text);
                    }
                  });
          for (int j = 0; j < x.length; j += 512)
            live.accept(
                Arrays.copyOfRange(x, j, j + 512),
                j / 16,
                Math.round(Math.min(j + 512, x.length) / 16.));
          live.end();
          Files.write(Paths.get(s + (follow ? ".follow" : ".live")), journal);
        }
        Speakers sp = new Speakers();
        System.out.println(
            "turns="
                + sp.turns(m, Arrays.copyOf(x, x.length / 512 * 512)).size()
                + " "
                + m.warnings);
      }
    }
  }
}
