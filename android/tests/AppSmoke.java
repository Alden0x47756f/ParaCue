package org.paracue.beta;

import static org.junit.Assert.*;

import android.app.*;
import android.content.Context;
import android.content.DialogInterface;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.util.zip.*;
import org.junit.*;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.*;

@RunWith(RobolectricTestRunner.class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(manifest = Config.NONE, sdk = 35)
public class AppSmoke {
  static TextView find(View v, String s) {
    if (v instanceof TextView && ((TextView) v).getText().toString().contains(s))
      return (TextView) v;
    if (v instanceof ViewGroup) {
      ViewGroup g = (ViewGroup) v;
      for (int i = 0; i < g.getChildCount(); i++) {
        TextView t = find(g.getChildAt(i), s);
        if (t != null) return t;
      }
    }
    return null;
  }

  static void draw(View v, String file) throws Exception {
    android.graphics.Bitmap b =
        android.graphics.Bitmap.createBitmap(1080, 2310, android.graphics.Bitmap.Config.ARGB_8888);
    v.measure(
        View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
        View.MeasureSpec.makeMeasureSpec(2310, View.MeasureSpec.EXACTLY));
    v.layout(0, 0, 1080, 2310);
    v.draw(new android.graphics.Canvas(b));
    try (FileOutputStream o = new FileOutputStream(file + ".png")) {
      android.graphics.Bitmap.createScaledBitmap(b, 432, 924, true)
          .compress(android.graphics.Bitmap.CompressFormat.PNG, 100, o);
    }
  }

  @Test
  @Config(qualifiers = "w400dp-h860dp-420dpi")
  public void navigation() throws Exception {
    try (var c = Robolectric.buildActivity(MainActivity.class)) {
      c.get().setTheme(android.R.style.Theme_Material_Light_NoActionBar);
      c.setup();
      MainActivity a = c.get();
      View root = a.getWindow().getDecorView();
      assertNotNull(find(root, "ParaCue"));
      assertEquals("Beta", find(root, "Beta").getText().toString());
      draw(root, "home");
      ((View) find(root, "前置摄像头").getParent()).performClick();
      assertEquals(1, MainActivity.settings(a).getInt("mode", 0));
      find(root, "设置").performClick();
      assertNotNull(find(root, "排除应用"));
      assertEquals("ParaCue Beta", find(root, "ParaCue Beta").getText().toString());
      assertNotNull(find(root, "导入 Py-Feat"));
      draw(root, "settings");
      find(root, "历史").performClick();
      assertNotNull(find(root, "暂无会话"));
      find(root, "首页").performClick();
      assertNotNull(find(root, "导入表情模型"));
      find(root, "导入表情模型").performClick();
      AlertDialog dialog = org.robolectric.shadows.ShadowAlertDialog.getLatestAlertDialog();
      assertTrue(dialog.isShowing());
      assertEquals("选择文件", dialog.getButton(DialogInterface.BUTTON_POSITIVE).getText().toString());
      dialog.dismiss();
      ((View) find(root, "麦克风").getParent()).performClick();
      assertNotNull(find(root, "开始分析"));
      System.out.println("Navigation OK");
    }
  }

  @Test
  public void history() throws Exception {
    Context c = RuntimeEnvironment.getApplication();
    Session s = new Session(c, "screen");
    s.note("user.marker", "mark");
    s.frame(100, new Vision.Result(), 42);
    Vision.Result hit = new Vision.Result();
    hit.selected = new Vision.Box();
    hit.id = 1;
    hit.expression = new float[7];
    hit.au = new float[20];
    hit.va = new float[2];
    hit.pose = new float[3];
    hit.temporal = hit.expression.clone();
    for (int i = 1; i <= 19; i++) s.frame(100 + 200 * i, hit, 42 + i);
    assertEquals(60, s.p95());
    android.os.SystemClock.sleep(4000);
    s.sample();
    s.close();
    assertTrue(Session.read(s.dir, "events.jsonl").contains("marker"));
    assertTrue(Session.read(s.dir, "events.jsonl").contains("conv16"));
    assertTrue(Session.read(s.dir, "summary.txt").contains("P95 60 ms"));
    assertTrue(Session.read(s.dir, "resources.csv").contains(",20,0,"));
    File video = new File(s.dir, "video-1.mp4");
    assertTrue(video.createNewFile());
    ByteArrayOutputStream bytes = new ByteArrayOutputStream();
    Session.export(s.dir, bytes);
    try (ZipInputStream zip = new ZipInputStream(new ByteArrayInputStream(bytes.toByteArray()))) {
      int n = 0;
      while (zip.getNextEntry() != null) n++;
      assertEquals(4, n);
    }
    Session.remove(c, s.dir);
    assertFalse(s.dir.exists());
    assertFalse(video.exists());
    System.out.println("History OK");
  }

  @Test
  public void attribution() throws Exception {
    Context c = RuntimeEnvironment.getApplication();
    Session s = new Session(c, "双路");
    s.cut("one");
    var b =
        java.nio.ByteBuffer.wrap(
            java.nio.file.Files.readAllBytes(
                java.nio.file.Paths.get("../../out/android/models/valence.bin")));
    Fusion f = s.fusion = new Fusion(s, new Valence(b), false);
    Vision.Result r = new Vision.Result();
    r.expression = new float[] {1, 0, 0, 0, 0, 0, 0};
    r.id = 1;
    r.au = new float[20];
    r.va = new float[2];
    r.pose = new float[6];
    r.selected = new Vision.Box();
    r.quality = .9;
    for (int i = 0; i < 10; i++) s.frame(i * 200, r, 45);
    Speech.Utterance u = new Speech.Utterance();
    u.start = 0;
    u.end = 2000;
    u.speaker = "s1";
    u.pred = new SpeechModels.Prediction();
    u.pred.language = "zh";
    u.text = "谢谢";
    u.label = "happy";
    u.acoustic = new double[28];
    f.voice(1, u, "sample", 2000);
    assertTrue(f.canBind);
    assertFalse(f.confirmed);
    assertFalse(f.result.contains("综合"));
    f.bind();
    assertTrue(f.confirmed);
    assertTrue(f.result.contains("综合"));
    u.mixed = true;
    f.voice(1, u, "mixed", 2100);
    assertFalse(f.result.contains("综合"));
    u.mixed = false;
    u.pred.language = "en";
    f.voice(1, u, "en", 2200);
    assertFalse(f.result.contains("综合"));
    s.cut("two");
    f.clear(2300);
    f.voice(1, u, "late", 2600);
    assertEquals("", f.caption);
    assertFalse(f.confirmed);
    s.close();
    String events = Session.read(s.dir, "events.jsonl");
    assertTrue(events.contains("source_conflict"));
    java.nio.file.Files.writeString(java.nio.file.Paths.get("mock.jsonl"), events);
    Session.remove(c, s.dir);
  }

  @Test
  public void exchange() throws Exception {
    Context c = RuntimeEnvironment.getApplication();
    attribution();
    byte[] raw = java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("mock.jsonl"));
    File restored = Journal.restore(c, new ByteArrayInputStream(raw));
    Journal j = Journal.load(restored);
    assertEquals(10, j.faces.size());
    assertTrue(j.items.size() >= 2);
    File sound = new File(restored, "audio-1-0.wav");
    try (AudioPipe.Wav w = new AudioPipe.Wav(sound)) {
      w.add(new short[512]);
    }
    assertEquals(1068, sound.length());
    ByteArrayOutputStream zip = new ByteArrayOutputStream();
    Journal.export(restored, zip, true);
    android.os.SystemClock.sleep(2);
    File second = Journal.restore(c, new ByteArrayInputStream(zip.toByteArray()));
    assertEquals(1068, new File(second, sound.getName()).length());
    Session.remove(c, restored);
    Session.remove(c, second);
    ByteArrayOutputStream invalid = new ByteArrayOutputStream();
    try (ZipOutputStream z = new ZipOutputStream(invalid)) {
      z.putNextEntry(new ZipEntry("../escape"));
      z.closeEntry();
    }
    try {
      Journal.restore(c, new ByteArrayInputStream(invalid.toByteArray()));
      fail();
    } catch (IOException expected) {
    }
  }

  @Test
  public void selection() throws Exception {
    org.json.JSONObject times = new org.json.JSONObject().put("CPU", 100).put("GPU", 97);
    assertEquals(1, Acceleration.choose(0, times));
    assertEquals(2, Acceleration.choose(2, times));
    assertEquals(1, Acceleration.choose(3, times));
    times.put("NPU", 55);
    assertEquals(3, Acceleration.choose(0, times));
    assertEquals(
        " + CPU",
        Acceleration.providers(
            "[{\"args\":{\"provider\":\"CPUExecutionProvider\"}},{\"args\":{\"provider\":"
                + " \"QNNExecutionProvider\"}}]"));
    try {
      Acceleration.providers("QNNExecutionProvider");
      fail();
    } catch (IOException ok) {
    }
    assertEquals(1, Acceleration.choose(1, times));
  }

  @Test
  public void pcReturn() throws Exception {
    File sample = new File("back.jsonl");
    org.junit.Assume.assumeTrue(sample.isFile());
    Context c = RuntimeEnvironment.getApplication();
    File dir = Journal.restore(c, new FileInputStream(sample));
    Journal j = Journal.load(dir);
    assertEquals(10, j.faces.size());
    Session.remove(c, dir);
  }

  @Test
  public void stop() throws Exception {
    var controller = Robolectric.buildService(Capture.class).create();
    Capture c = controller.get();
    c.session = new Session(c, "camera");
    Capture.live = c;
    c.end("已停止");
    c.end("重复结束");
    for (int i = 0; i < 50 && Capture.live != null; i++) {
      Shadows.shadowOf(c.thread.getLooper()).idle();
      Shadows.shadowOf(android.os.Looper.getMainLooper()).idle();
    }
    assertNull(Capture.live);
    String log = Session.read(c.session.dir, "events.jsonl");
    assertTrue(log.contains("已停止"));
    assertFalse(log.contains("重复结束"));
    controller.destroy();
    System.out.println("Service stop OK");
  }
}
