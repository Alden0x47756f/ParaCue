package org.paracue.beta;

import java.util.*;
import org.json.*;

/** Session monitor protects the visual journal and delayed speech commits. */
final class Fusion {
  final Session s;
  final Valence model;
  final boolean adjusted;
  final ArrayDeque<Photo> frames = new ArrayDeque<>();
  volatile String caption = "", tone = "", result = "";
  volatile long shown = -1;
  volatile boolean confirmed, canBind;
  private int face;
  private String speaker;
  private long barrier = -1;
  private Speech.Utterance recent;
  private String recentId;

  static final class Photo {
    final long ms;
    final int person;
    final double quality;
    final String key, top;
    final float[] v, deep;
    final boolean multiple;

    Photo(long ms, Vision.Result r, String id) {
      this.ms = ms;
      person = r.id;
      quality = r.quality;
      key = id;
      deep = r.dynamics;
      top = Temporal.KEYS[r.top];
      multiple = r.faces != null && r.faces.size() > 1;
      v = new float[16];
      for (int i = 0; i < 7; i++) v[i] = r.scores()[Dynamics.ORDER[i]];
      int j = 7;
      for (int k : new int[] {2, 4, 5, 9, 11, 16, 17}) v[j++] = r.au[k];
      v[14] = r.va[0];
      v[15] = r.va[1];
    }
  }

  Fusion(Session s, Valence model, boolean adjusted) {
    this.s = s;
    this.model = model;
    this.adjusted = adjusted;
  }

  void clear(long at) {
    synchronized (s) {
      confirmed = false;
      canBind = false;
      speaker = null;
      frames.clear();
      face = 0;
      recent = null;
      tone = caption = result = "";
      shown = -1;
      barrier = at;
    }
  }

  static String translated(String label) {
    for (int i = 0; i < 7; i++) if (Temporal.KEYS[i].equals(label)) return Temporal.LABELS[i];
    switch (label) {
      case "surprised":
        return "惊讶";
      case "fearful":
        return "恐惧";
      case "disgusted":
        return "厌恶";
      default:
        return "未定";
    }
  }

  private void state(Photo p, String ref, String label) throws JSONException {
    boolean linked = ref != null, conflict = linked && !label.equals(p.top);
    JSONArray basis = new JSONArray().put(p.key);
    if (linked) basis.put(ref);
    JSONObject scores = new JSONObject();
    if (!linked) for (int j = 0; j < 7; j++) scores.put(Temporal.KEYS[Dynamics.ORDER[j]], p.v[j]);
    JSONObject data =
        new JSONObject()
            .put("basis", basis)
            .put("top", conflict ? JSONObject.NULL : p.top)
            .put("scores", scores)
            .put("attribution", linked ? "confirmed_single" : "unknown")
            .put("conflict", conflict);
    JSONObject e =
        s.event("state.expression", p.ms)
            .put("event_id", "state-" + p.key)
            .put("track_id", "F" + p.person)
            .put("source", "evidence-1")
            .put("rev", linked ? 2 : 1)
            .put("quality", p.quality)
            .put("data", data);
    if (conflict) e.put("status", "ambiguous").put("reason", "source_conflict");
    s.events.println(e);
  }

  void frame(long ms, Vision.Result r, String id) throws JSONException {
    if (r.selected == null) {
      if (!frames.isEmpty()) {
        frames.clear();
        canBind = false;
        result = "";
        recent = null;
      }
      return;
    }
    if (face != 0 && face != r.id) clear(ms);
    Photo p = new Photo(ms, r, id);
    if (p.multiple && confirmed) clear(ms);
    face = r.id;
    frames.addLast(p);
    while (!frames.isEmpty() && frames.peekFirst().ms < ms - 16000) frames.removeFirst();
    state(p, null, null);
  }

  void bind() {
    synchronized (s) {
      if (confirmed) {
        clear(s.mediaClock >= 0 ? s.mediaClock : s.now());
        s.note("unlink", "解除声画归属");
        return;
      }
      if (!canBind || recent == null || recent.speaker == null || frames.isEmpty()) return;
      speaker = recent.speaker;
      confirmed = true;
      s.note("link", "F" + face + " / " + speaker);
      try {
        compare(recent, recentId);
      } catch (JSONException ex) {
        clear(s.mediaClock >= 0 ? s.mediaClock : s.now());
      }
    }
  }

  private void compare(Speech.Utterance u, String ref) throws JSONException {
    List<Photo> run = new ArrayList<>(), currentRun = new ArrayList<>();
    boolean multi = false;
    for (Photo p : frames)
      if (p.ms >= u.start && p.ms < u.end) {
        if (!currentRun.isEmpty() && p.ms - currentRun.get(currentRun.size() - 1).ms > 260)
          currentRun = new ArrayList<>();
        currentRun.add(p);
        if (currentRun.size() > run.size()) run = currentRun;
        multi |= p.multiple;
      }
    boolean linked =
        confirmed
            && Objects.equals(u.speaker, speaker)
            && !u.mixed
            && !multi
            && run.stream().anyMatch(p -> p.quality > .45);
    canBind =
        !multi
            && !u.mixed
            && u.speaker != null
            && !run.isEmpty()
            && run.get(run.size() - 1).quality > .45;
    if (linked && !u.label.equals("unknown"))
      for (Photo p : run) if (p.quality > .45) state(p, ref, u.label);
    List<float[]> v = new ArrayList<>(), deep = new ArrayList<>();
    for (Photo p : run) {
      v.add(p.v);
      if (p.deep != null) deep.add(p.deep);
    }
    boolean covered = false;
    if (run.size() >= 8) {
      long[] steps = new long[run.size() - 1];
      for (int i = 0; i < steps.length; i++) steps[i] = run.get(i + 1).ms - run.get(i).ms;
      Arrays.sort(steps);
      long step = (steps[steps.length / 2] + steps[(steps.length - 1) / 2]) / 2;
      covered =
          Math.min(u.end, run.get(run.size() - 1).ms + step) - run.get(0).ms
              >= .6 * (u.end - u.start);
    }
    double[] visual = covered ? Valence.stats(v) : null;
    if (covered && !deep.isEmpty()) visual = Valence.concat(visual, Valence.stats(deep));
    boolean supported =
        u.pred
            .language
            .toLowerCase(Locale.ROOT)
            .split("-")[0]
            .matches("zh|yue|cmn|chinese|auto|unknown");
    boolean eligible = linked && supported && u.acoustic != null;
    Valence.Score score =
        model.score(visual, u.acoustic, u.text, eligible, u.label.matches("angry|sad"));
    JSONObject d =
        new JSONObject()
            .put("speaker_id", u.speaker)
            .put("attribution", linked ? "confirmed_single" : "unknown")
            .put("basis", ref)
            .put("mixed", u.mixed || multi)
            .put("vision_model", score.model)
            .put("supported", supported)
            .put("conflict", score.conflict);
    if (visual != null) d.put("visual_features", new JSONArray(visual));
    if (u.acoustic != null) d.put("audio_features", new JSONArray(u.acoustic));
    d.put("rule", adjusted);
    int i = 0;
    for (double[] part :
        new double[][] {
          score.visual, score.sound, score.text, score.at, score.base, score.adjusted
        }) {
      String key = new String[] {"V", "A", "T", "AT", "baseline", "adjusted"}[i++];
      if (part != null) d.put(key, new JSONArray(part));
    }
    result = "";
    if (score.base != null) {
      result =
          "综合  "
              + Valence.LABELS[Valence.top(adjusted ? score.adjusted : score.base)]
              + (score.conflict ? " · 声画分歧" : "");
      d.put("voice_share", adjusted ? score.share : .5).put("result", result);
    } else if (u.mixed) result = "多人同时说话";
    else if (!supported) result = "当前语言分开显示";
    else if (linked && !covered) result = "连续画面不足";
    else if (confirmed && !linked) result = "声音未匹配";
    else if (canBind) result = "声画归属待确认";
    s.emit(
        s.segment,
        "analysis.valence",
        "segment-v1",
        run.isEmpty() ? null : "F" + face,
        u.start,
        u.end,
        d);
  }

  void voice(int seg, Speech.Utterance u, String ref, long now) throws JSONException {
    if (seg != s.segment || u.start < barrier) return;
    shown = now;
    caption = u.text;
    tone =
        (u.speaker != null ? u.speaker + "  " : "")
            + "语气 "
            + translated(u.label)
            + (u.pred.hasEvent ? " · " + u.pred.event : "");
    recent = u;
    recentId = ref;
    compare(u, ref);
  }
}
