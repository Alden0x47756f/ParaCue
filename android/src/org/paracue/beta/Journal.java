package org.paracue.beta;

import android.content.Context;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;
import java.util.zip.*;
import org.json.*;

final class Journal {
  static final Set<String> METADATA =
      new HashSet<>(
          Arrays.asList(
              "events.jsonl",
              "source.txt",
              "summary.txt",
              "resources.csv",
              "speech.csv",
              "edits.jsonl",
              "offset.txt"));

  static boolean media(String name) {
    return name.matches(
        "video-[0-9]{1,9}\\.mp4|audio-[0-9]{1,9}-[0-9]{1,16}\\.wav|source\\.(media|wav)");
  }

  static void export(File dir, OutputStream target, boolean include) throws IOException {
    if (target == null) throw new IOException("无法打开目标文件");
    try (ZipOutputStream z = new ZipOutputStream(new BufferedOutputStream(target))) {
      for (File f : Session.list(dir)) {
        String name = f.getName();
        if (!f.isFile() || !METADATA.contains(name) && !(include && media(name))) continue;
        z.setLevel(media(name) ? 0 : 4);
        z.putNextEntry(new ZipEntry(name));
        Files.copy(f.toPath(), z);
        z.closeEntry();
      }
    }
  }

  static void copy(InputStream in, File target, long limit) throws IOException {
    limit = Math.min(limit, target.getParentFile().getUsableSpace() - 268435456);
    try (OutputStream out = new BufferedOutputStream(new FileOutputStream(target))) {
      byte[] buf = new byte[65536];
      int n;
      while ((n = in.read(buf)) != -1) {
        limit -= n;
        if (limit < 0) throw new IOException("超过存储上限");
        out.write(buf, 0, n);
      }
    }
  }

  static String line(BufferedReader reader) throws IOException {
    StringBuilder text = new StringBuilder();
    int ch;
    while ((ch = reader.read()) != -1 && ch != '\n') {
      if (text.length() > 1048576) throw new IOException("单条记录过大");
      text.append((char) ch);
    }
    return ch < 0 && text.length() == 0 ? null : text.toString();
  }

  static File restore(Context c, InputStream source) throws Exception {
    if (source == null) throw new IOException("无法读取源文件");
    File root = Session.root(c), dir = new File(root, Long.toString(System.currentTimeMillis()));
    File tmp = new File(root, "import-" + UUID.randomUUID());
    long cap = MainActivity.settings(c).getInt("limit", 4) * 1073741824L - Session.size(root);
    try (BufferedInputStream in = new BufferedInputStream(source)) {
      if (!tmp.mkdirs()) throw new IOException("无法创建目录");
      in.mark(4);
      int first = in.read();
      in.reset();
      if (first == 'P') {
        try (ZipInputStream z = new ZipInputStream(in)) {
          ZipEntry e;
          int count = 0;
          while ((e = z.getNextEntry()) != null) {
            String name = e.getName();
            if (++count > 10000 || (!METADATA.contains(name) && !media(name)))
              throw new IOException("会话文件不支持");
            File target = new File(tmp, name);
            if (target.exists()) throw new IOException("会话条目重复");
            copy(z, target, name.endsWith(".txt") ? Math.min(65536, cap) : cap);
            cap -= target.length();
          }
        }
      } else copy(in, new File(tmp, "events.jsonl"), cap);
      Journal journal = load(tmp);
      if (journal.seq == 0) throw new IOException("未找到有效事件");
      if (!new File(tmp, "source.txt").exists())
        Files.writeString(new File(tmp, "source.txt").toPath(), "导入会话");
      if (!new File(tmp, "summary.txt").exists())
        Files.writeString(new File(tmp, "summary.txt").toPath(), journal.seq + " 条记录");
      Files.move(tmp.toPath(), dir.toPath());
      return dir;
    } finally {
      for (File f : Session.list(tmp)) Files.deleteIfExists(f.toPath());
      Files.deleteIfExists(tmp.toPath());
    }
  }

  static final class Clip {
    File media, side;
    long start, offset;
    int segment;

    Clip(File f, long t, int seg) {
      media = f;
      start = t;
      segment = seg;
    }
  }

  static final class Item {
    long start, end;
    int seg;
    String text = "", speaker = "", label = "", tip = "", owner = "";
    JSONObject words, voice, comparison;

    String key() {
      return seg + "-" + start + "-" + end;
    }
  }

  long seq;
  final ArrayList<Clip> clips = new ArrayList<>();
  final ArrayList<Item> items = new ArrayList<>();
  final TreeMap<Long, String> faces = new TreeMap<>();
  final Map<String, Item> byRange = new HashMap<>();
  private String session;

  static Journal load(File dir) throws Exception {
    Journal j = new Journal();
    File events = new File(dir, "events.jsonl");
    try (BufferedReader r = Files.newBufferedReader(events.toPath(), StandardCharsets.UTF_8)) {
      String raw;
      while ((raw = line(r)) != null) {
        if (raw.isEmpty()) continue;
        JSONObject e = new JSONObject(raw);
        String sid = e.getString("session_id");
        if (j.session == null) j.session = sid;
        if (!sid.equals(j.session)
            || e.getLong("start_ms") < 0
            || e.getLong("end_ms") < e.getLong("start_ms")
            || e.getInt("seq") <= 0) throw new IOException("无效时间或会话");
        j.seq = Math.max(j.seq, e.getLong("seq"));
        String topic = e.getString("topic");
        JSONObject d = e.optJSONObject("data");
        int seg = Integer.parseInt(e.getString("segment_id").replaceFirst("^s", ""));
        long at = e.getLong("start_ms");
        if (topic.equals("video") || topic.equals("recording.audio")) {
          String name = e.optString("detail", d == null ? "" : d.optString("file"));
          if (media(name) && new File(dir, name).isFile())
            j.clips.add(new Clip(new File(dir, name), at, seg));
        } else if (topic.equals("face.expression")) {
          JSONObject preferred = d != null && d.has("temporal") ? d.optJSONObject("temporal") : d;
          String label = preferred == null ? "" : preferred.optString("top", "");
          j.faces.put(
              at,
              label.isEmpty() ? "" : e.optString("track_id") + " · " + Fusion.translated(label));
        } else if (topic.equals("user.marker") || topic.equals("segment")) {
          Item m = new Item();
          m.seg = seg;
          m.start = m.end = at;
          m.text =
              topic.equals("segment")
                  ? "片段 " + seg
                  : e.optString("detail", d == null ? "标记" : d.optString("label", "标记"));
          j.items.add(m);
        } else if (d != null
            && (topic.equals("speech.text")
                || topic.equals("audio.expression")
                || topic.equals("analysis.valence"))) {
          if (!e.optString("status", "ok").equals("ok")) continue;
          Item item = new Item();
          item.seg = seg;
          item.start = at;
          item.end = e.getLong("end_ms");
          if (!j.byRange.containsKey(item.key())) {
            j.byRange.put(item.key(), item);
            j.items.add(item);
          } else item = j.byRange.get(item.key());
          if (topic.equals("speech.text")) {
            if (newer(e, item.words)) {
              item.words = e;
              item.text = d.optString("text");
            }
          } else if (topic.equals("audio.expression")) {
            if (newer(e, item.voice)) {
              item.voice = e;
              item.label = Fusion.translated(d.optString("label"));
            }
          } else if (newer(e, item.comparison)) {
            item.comparison = e;
            item.tip = d.optString("result", "");
            item.owner =
                d.optString("attribution").equals("confirmed_single")
                    ? e.optString("track_id", "")
                    : "";
          }
          if (!d.isNull("speaker_id")) item.speaker = d.getString("speaker_id");
        }
      }
    }
    File local = new File(dir, "source.media");
    if (local.isFile()) {
      Clip clip = new Clip(local, 0, 1);
      File side = new File(dir, "source.wav");
      if (side.isFile()) {
        clip.side = side;
        clip.offset = Long.parseLong(Session.read(dir, "offset.txt").trim());
      }
      j.clips.add(clip);
    }
    j.items.sort(Comparator.comparingLong(i -> i.start));
    j.clips.sort(Comparator.comparingLong(i -> i.start));
    for (Clip video : j.clips)
      if (video.media.getName().endsWith(".mp4")) {
        for (Clip sound : j.clips)
          if (sound.segment == video.segment && sound.media.getName().endsWith(".wav")) {
            video.side = sound.media;
            video.offset = sound.start - video.start;
            break;
          }
      }
    j.clips.removeIf(a -> j.clips.stream().anyMatch(b -> a.media.equals(b.side)));
    return j;
  }

  static boolean newer(JSONObject a, JSONObject b) {
    return b == null
        || a.optInt("rev", 1) > b.optInt("rev", 1)
        || a.optInt("rev", 1) == b.optInt("rev", 1) && a.optLong("seq") > b.optLong("seq");
  }

  static double[] vector(JSONArray arr) throws JSONException {
    if (arr == null) return null;
    double[] a = new double[arr.length()];
    for (int i = 0; i < a.length; i++) a[i] = arr.getDouble(i);
    return a;
  }

  synchronized void edit(File dir, Item item, String words, String owner, Valence model)
      throws Exception {
    List<JSONObject> updates = new ArrayList<>();
    if (item.words != null && !words.equals(item.text)) {
      JSONObject e = new JSONObject(item.words.toString());
      JSONObject d = e.getJSONObject("data");
      d.put("original", d.optString("original", item.text)).put("text", words).put("edited", true);
      d.remove("timestamps_ms");
      d.remove("tokens");
      updates.add(e);
    }
    if (item.comparison != null) {
      JSONObject e = new JSONObject(item.comparison.toString());
      JSONObject d = e.getJSONObject("data");
      boolean link =
          !owner.isEmpty() && !d.optBoolean("mixed") && owner.equals(e.optString("track_id"));
      d.put("attribution", link ? "confirmed_single" : "unknown").put("manual", true);
      d.remove("result");
      for (String key : new String[] {"baseline", "adjusted", "AT", "T", "voice_share", "conflict"})
        d.remove(key);
      double[] v = vector(d.optJSONArray("visual_features")),
          a = vector(d.optJSONArray("audio_features"));
      if (v != null && (v.length != 64 && v.length != 108) || a != null && a.length != 28)
        throw new IOException("特征尺寸不匹配");
      Valence.Score r =
          model.score(
              v,
              a,
              words,
              link && a != null && d.optBoolean("supported"),
              a != null && a[1] + a[3] > .15);
      if (r.text != null) d.put("T", new JSONArray(r.text));
      if (r.at != null) d.put("AT", new JSONArray(r.at));
      if (r.base != null)
        d.put("baseline", new JSONArray(r.base))
            .put("adjusted", new JSONArray(r.adjusted))
            .put("voice_share", d.optBoolean("rule") ? r.share : .5)
            .put("conflict", r.conflict)
            .put(
                "result",
                "综合  "
                    + Valence.LABELS[Valence.top(d.optBoolean("rule") ? r.adjusted : r.base)]
                    + (r.conflict ? " · 声画分歧" : ""));
      updates.add(e);
    }
    try (BufferedWriter out =
        Files.newBufferedWriter(
            new File(dir, "events.jsonl").toPath(),
            StandardCharsets.UTF_8,
            java.nio.file.StandardOpenOption.APPEND)) {
      for (JSONObject e : updates) {
        e.put("rev", e.optInt("rev", 1) + 1).put("seq", ++seq);
        out.write(e.toString());
        out.newLine();
      }
    }
  }
}
