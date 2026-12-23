package org.paracue.beta;

import android.media.*;
import android.media.projection.MediaProjection;
import java.io.*;
import java.nio.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

final class AudioPipe implements Speech.Sink, AutoCloseable {
  static final int OFF = 0, MIC = 1, PLAYBACK = 2, FILE = 3;

  static final class Packet {
    final int seg;
    final long ms;
    final short[] pcm;

    Packet(int seg, long ms, short[] pcm) {
      this.seg = seg;
      this.ms = ms;
      this.pcm = pcm;
    }
  }

  final Capture service;
  final Session s;
  final int kind;
  final MediaProjection projection;
  final ArrayBlockingQueue<Packet> queue = new ArrayBlockingQueue<>(500);
  final Thread consumer, reader;
  volatile boolean closing, failed;
  volatile String status = "准备声音";
  volatile long through;
  volatile AudioRecord input;
  private int seg = -1;
  private long next, heard;
  private SpeechModels models;
  private Speech speech;
  private PrintWriter stats;
  private Wav wav;
  private boolean muted;

  AudioPipe(Capture service, int kind, MediaProjection projection, boolean follow)
      throws Exception {
    this.service = service;
    this.kind = kind;
    this.projection = projection;
    s = service.session;
    models = new SpeechModels(service.assets());
    speech = new Speech(models, follow, this);
    stats = new PrintWriter(new File(s.dir, "speech.csv"), "UTF-8");
    stats.println(
        "segment_id,start_ms,end_ms,asr_ms,lag_ms,speaker_id,mixed,vad_total_ms,speaker_total_ms,asr_total_ms");
    s.note("sound", kind == MIC ? "麦克风" : kind == PLAYBACK ? "应用声音" : "文件音轨");
    consumer = new Thread(this::process, "ParaCue speech");
    reader = kind == FILE ? null : new Thread(this::capture, "ParaCue PCM");
    consumer.start();
    if (reader != null) reader.start();
  }

  @android.annotation.SuppressLint("MissingPermission")
  private AudioRecord open(String app) throws Exception {
    AudioFormat fmt =
        new AudioFormat.Builder()
            .setSampleRate(16000)
            .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .build();
    AudioRecord.Builder b =
        new AudioRecord.Builder()
            .setAudioFormat(fmt)
            .setBufferSizeInBytes(
                Math.max(
                    16384,
                    AudioRecord.getMinBufferSize(
                            16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
                        * 2));
    if (kind == PLAYBACK) {
      int uid = service.getPackageManager().getPackageUid(app, 0);
      b.setAudioPlaybackCaptureConfig(
          new AudioPlaybackCaptureConfiguration.Builder(projection)
              .addMatchingUid(uid)
              .addMatchingUsage(AudioAttributes.USAGE_MEDIA)
              .addMatchingUsage(AudioAttributes.USAGE_GAME)
              .addMatchingUsage(AudioAttributes.USAGE_UNKNOWN)
              .build());
    } else b.setAudioSource(MediaRecorder.AudioSource.MIC);
    AudioRecord rec = b.build();
    try {
      rec.startRecording();
      if (rec.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING)
        throw new IOException("无法录音");
      return rec;
    } catch (Exception e) {
      rec.release();
      throw e;
    }
  }

  private void release() {
    AudioRecord r = input;
    input = null;
    if (r != null) {
      try {
        r.stop();
      } catch (RuntimeException ignored) {
      }
      r.release();
    }
  }

  private void capture() {
    try {
      int current = -1;
      long clock = 0;
      while (!closing && !failed && !service.ending) {
        int id = service.audioSegment();
        if (id < 0 && current >= 0 && service.rechecking(current)) {
          Thread.sleep(12);
          continue;
        }
        if (id != current) {
          release();
          if (current >= 0) queue.offer(new Packet(current, clock, null));
          current = id;
          if (id >= 0) {
            try {
              input = open(service.current);
              clock = s.now();
              status = "等待声音";
            } catch (Exception e) {
              status = "声音不可用";
              if (service.modeIndex() == 3) service.end("麦克风不可用");
              s.note("audio_unavailable", e.getClass().getSimpleName());
            }
          }
        }
        AudioRecord rec = input;
        if (rec == null) {
          Thread.sleep(40);
          continue;
        }
        short[] pcm = new short[512];
        int n = rec.read(pcm, 0, 512, AudioRecord.READ_BLOCKING);
        if (closing || service.ending) break;
        if (n != 512) {
          release();
          status = "声音中断";
          s.note("audio_gap", "read " + n);
          continue;
        }
        long now = s.now();
        if (Math.abs(now - clock - 32) > 120) clock = Math.max(clock, now - 32);
        if (id == service.audioSegment() && !queue.offer(new Packet(id, clock, pcm)))
          status = "声音处理延迟";
        clock += 32;
      }
    } catch (InterruptedException ignored) {
      Thread.currentThread().interrupt();
    } catch (Exception ex) {
      if (!closing) {
        status = "声音不可用";
        s.note("audio_unavailable", ex.getClass().getSimpleName());
      }
    } finally {
      release();
    }
  }

  void submit(int segment, long at, short[] pcm) throws InterruptedException {
    while (!failed
        && !closing
        && !service.ending
        && !queue.offer(new Packet(segment, at, pcm), 100, TimeUnit.MILLISECONDS)) {}
  }

  private void finish() throws Exception {
    try {
      if (seg >= 0) speech.end();
    } finally {
      if (wav != null) {
        wav.close();
        wav = null;
      }
    }
    seg = -1;
  }

  private void process() {
    try {
      while (!closing || !queue.isEmpty()) {
        Packet p = queue.poll(100, TimeUnit.MILLISECONDS);
        if (p == null) continue;
        if (p.pcm == null) {
          finish();
          continue;
        }
        if (p.seg != seg || Math.abs(p.ms - next) > 24) {
          boolean gap = p.seg == seg;
          finish();
          seg = p.seg;
          heard = p.ms;
          if (gap) {
            warning("audio_gap");
            s.fusion.clear(p.ms);
          }
        }
        next = p.ms + p.pcm.length / 16;
        float[] x = new float[512];
        int peak = 0;
        for (int i = 0; i < p.pcm.length; i++) {
          x[i] = p.pcm[i] / 32768f;
          peak = Math.max(peak, Math.abs((int) p.pcm[i]));
        }
        if (peak > 1) {
          heard = next;
          muted = false;
        }
        if (next - heard >= 2000 && !muted) {
          muted = true;
          warning("silent_source");
        }
        if (kind != FILE && !s.spaceFull) {
          try {
            if (wav == null) {
              if (s.dir.getUsableSpace() < 268435456L
                  || s.otherBytes + Session.size(s.dir) >= s.cap) throw new IOException();
              wav = new Wav(new File(s.dir, "audio-" + seg + "-" + p.ms + ".wav"));
              s.emit(
                  seg,
                  "recording.audio",
                  "pcm16",
                  "a1",
                  p.ms,
                  p.ms,
                  new JSONObject().put("file", wav.file.getName()));
            }
            if (wav.bytes % 1048576 == 0
                && (s.otherBytes + Session.size(s.dir) >= s.cap
                    || s.dir.getUsableSpace() < 268435456L)) throw new IOException();
            wav.add(p.pcm);
          } catch (IOException e) {
            s.spaceFull = true;
            s.warning = "无法保存完整素材，仅保留读数";
            s.note("warning", s.warning);
          }
        } else if (wav != null) {
          wav.close();
          wav = null;
        }
        speech.accept(x, p.ms, next);
        through = next;
      }
      finish();
    } catch (Exception | OutOfMemoryError e) {
      failed = true;
      status = "声音处理失败";
      android.util.Log.e("ParaCue", "speech", e);
      s.note("audio_failed", e.getClass().getSimpleName());
    } finally {
      if (wav != null)
        try {
          wav.close();
        } catch (IOException ignored) {
        }
      stats.close();
      models.close();
    }
  }

  public void block(Speech.Block b) throws Exception {
    if (seg == s.segment) status = muted ? "未收到声音" : b.voice ? "正在说话" : "等待语音";
    s.emit(
        seg,
        "audio.vad",
        "silero-1",
        "a1",
        b.ms,
        b.end,
        new JSONObject().put("speech", b.voice).put("p_speech", b.p));
    JSONObject d =
        new JSONObject()
            .put("pause_ms", b.pause)
            .put("rms_dbfs", Double.isFinite(b.db) ? b.db : JSONObject.NULL)
            .put("f0_hz", Double.isFinite(b.hz) ? b.hz : JSONObject.NULL);
    if (Double.isFinite(b.ratio)) d.put("spectral_ratio_db", b.ratio);
    s.emit(seg, "audio.prosody", "prosody-1", "a1", b.ms, b.end, d);
  }

  public void warning(String reason) throws JSONException {
    synchronized (s) {
      JSONObject d =
          new JSONObject()
              .put("module", "audio")
              .put("reason", reason)
              .put("lag_ms", 0)
              .put("effective_hz", 0)
              .put("dropped", 0);
      s.events.println(
          s.event("system.quality", next)
              .put("segment_id", seg)
              .put("data", d)
              .put("status", "unavailable")
              .put("reason", reason));
    }
  }

  public void utterance(Speech.Utterance u) throws Exception {
    SpeechModels.Prediction p = u.pred;
    if (!u.text.isEmpty()) {
      JSONObject d =
          new JSONObject()
              .put("language", p.language)
              .put("text", u.text)
              .put("final", true)
              .put("tokens", new JSONArray(p.words))
              .put("timestamps_ms", new JSONArray(p.ms))
              .put("speaker_id", u.speaker);
      s.emit(seg, "speech.text", "sensevoice-202407", "a1", u.start, u.end, d);
    }
    JSONArray events = new JSONArray();
    if (p.hasEvent) events.put(p.event);
    JSONObject info =
        new JSONObject()
            .put("label", u.label)
            .put("raw_label", u.voice ? p.raw : JSONObject.NULL)
            .put("score", JSONObject.NULL)
            .put("events", events)
            .put("speaker_id", u.speaker)
            .put("mixed", u.mixed);
    if (u.solo != null) {
      JSONArray spans = new JSONArray();
      for (long[] pair : u.solo) spans.put(new JSONArray(pair));
      info.put("solo_ms", spans);
    }
    synchronized (s) {
      String ref = s.emit(seg, "audio.expression", "sensevoice-202407", "a1", u.start, u.end, info);
      if ((service.modeIndex() == 3 || (service.file != null && !service.file.video))
          && u.voice
          && !u.label.equals("unknown")) {
        s.emit(
            seg,
            "state.expression",
            "evidence-1",
            "a1",
            u.start,
            u.end,
            new JSONObject()
                .put("basis", new JSONArray().put(ref))
                .put("top", u.label)
                .put("scores", new JSONObject())
                .put("attribution", "audio")
                .put("conflict", false));
      }
      s.utterances++;
      s.fusion.voice(seg, u, ref, s.now());
    }
    long lag = kind == FILE ? Math.max(0, service.mediaTime - u.end) : Math.max(0, s.now() - u.end);
    stats.println(
        seg
            + ","
            + u.start
            + ","
            + u.end
            + ","
            + p.costMs
            + ","
            + lag
            + ","
            + (u.speaker == null ? "" : u.speaker)
            + ","
            + u.mixed
            + ","
            + models.vadNs / 1000000
            + ","
            + models.speakerNs / 1000000
            + ","
            + models.asrNs / 1000000);
    stats.flush();
    s.speechStats =
        "\n\n语音  "
            + s.utterances
            + " 段    上次识别  "
            + p.costMs
            + " ms\n待处理  "
            + (queue.size() * 32)
            + " ms";
  }

  public void close() {
    closing = true;
    if (reader != null) {
      AudioRecord r = input;
      if (r != null)
        try {
          r.stop();
        } catch (RuntimeException ignored) {
        }
      reader.interrupt();
      join(reader);
    }
    join(consumer);
  }

  private static void join(Thread t) {
    boolean interrupted = false;
    while (t.isAlive())
      try {
        t.join();
      } catch (InterruptedException e) {
        interrupted = true;
      }
    if (interrupted) Thread.currentThread().interrupt();
  }

  static final class Wav implements AutoCloseable {
    final RandomAccessFile f;
    final File file;
    int bytes;

    Wav(File file) throws IOException {
      this.file = file;
      f = new RandomAccessFile(file, "rw");
      header();
    }

    void header() throws IOException {
      f.seek(0);
      f.writeBytes("RIFF");
      f.writeInt(Integer.reverseBytes(bytes + 36));
      f.writeBytes("WAVEfmt ");
      f.writeInt(Integer.reverseBytes(16));
      f.writeInt(0x01000100);
      f.writeInt(Integer.reverseBytes(16000));
      f.writeInt(Integer.reverseBytes(32000));
      f.writeInt(0x02001000);
      f.writeBytes("data");
      f.writeInt(Integer.reverseBytes(bytes));
    }

    void add(short[] pcm) throws IOException {
      ByteBuffer buf = ByteBuffer.allocate(pcm.length * 2).order(ByteOrder.LITTLE_ENDIAN);
      buf.asShortBuffer().put(pcm);
      f.write(buf.array());
      bytes += buf.capacity();
      if (bytes % 65536 == 0) {
        header();
        f.seek(44L + bytes);
      }
    }

    public void close() throws IOException {
      try {
        header();
      } finally {
        f.close();
      }
    }
  }
}
