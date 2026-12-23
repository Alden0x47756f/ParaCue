package org.paracue.beta;

import android.graphics.*;
import android.media.*;
import android.net.Uri;
import android.os.SystemClock;
import java.io.*;
import java.nio.file.Files;

/** One source-time step per worker message. Keep controls responsive during offline analysis. */
final class FileSource implements AutoCloseable, Runnable {
  final Capture c;
  final boolean follow;
  final Session s;
  final MediaMetadataRetriever meta = new MediaMetadataRetriever();
  AudioDecoder audio;
  MediaPlayer player;
  boolean video, hasAudio, finished;
  int width, height;
  long duration, at;
  final long offset;

  private File keep(Uri uri, String name) throws IOException {
    File copy = new File(s.dir, name);
    if ("file".equals(uri.getScheme())) {
      File original = new File(uri.getPath()).getCanonicalFile();
      if (!original.getParentFile().getParentFile().equals(Session.root(c).getCanonicalFile()))
        throw new IOException("无效素材");
      try {
        Files.createLink(copy.toPath(), original.toPath());
        return copy;
      } catch (IOException | UnsupportedOperationException ignored) {
      }
    }
    try (InputStream src = c.getContentResolver().openInputStream(uri);
        OutputStream dst = new BufferedOutputStream(new FileOutputStream(copy))) {
      if (src == null) throw new IOException("读取文件失败");
      long size = s.otherBytes + Session.size(s.dir);
      byte[] buf = new byte[262144];
      int n;
      while ((n = src.read(buf)) != -1) {
        if (c.ending) throw new InterruptedIOException();
        size += n;
        if (size > s.cap || s.dir.getUsableSpace() < 268435456L)
          throw new IOException("录制空间不足，请调整上限");
        dst.write(buf, 0, n);
      }
    } catch (Exception ex) {
      copy.delete();
      throw ex;
    }
    return copy;
  }

  FileSource(Capture c, boolean follow, long offset) {
    this.c = c;
    this.s = c.session;
    this.follow = follow;
    this.offset = offset;
  }

  private int number(int key) {
    String value = meta.extractMetadata(key);
    return value == null ? 0 : Integer.parseInt(value);
  }

  void open(Uri original, Uri sidecar) throws Exception {
    c.status = "准备素材";
    File path = keep(original, "source.media");
    Uri uri = Uri.fromFile(path);
    meta.setDataSource(path.getPath());
    duration = number(MediaMetadataRetriever.METADATA_KEY_DURATION);
    video = "yes".equals(meta.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO));
    hasAudio =
        sidecar != null
            || "yes".equals(meta.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO));
    if (duration <= 0 || (!video && !hasAudio)) throw new IOException("没有可分析的音视频轨道");
    width = number(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH);
    height = number(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT);
    if (video && (width <= 0 || height <= 0)) throw new IOException("无效视频尺寸");
    if (number(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION) % 180 != 0) {
      int tmp = width;
      width = height;
      height = tmp;
    }
    if (video) {
      double scale = Math.min(1, 960. / Math.max(width, height));
      width = Math.max(2, (int) (width * scale));
      height = Math.max(2, (int) (height * scale));
    }
    s.cut("file");
    s.note("file.mode", follow ? "follow" : "fast");
    Uri sound = uri;
    if (sidecar != null) {
      sound = Uri.fromFile(keep(sidecar, "source.wav"));
      Files.writeString(new File(s.dir, "offset.txt").toPath(), Long.toString(offset));
    }
    if (hasAudio) {
      try {
        audio = new AudioDecoder(c, sound, s.segment, offset);
        if (audio.codec == null) throw new IOException("音轨不可用");
      } catch (Exception ex) {
        if (!video) throw ex;
        hasAudio = false;
        s.note("audio_failed", ex.toString());
        c.unavailable = "音轨不可用";
      }
    }
    if (follow) {
      player = new MediaPlayer();
      player.setDataSource(c, sound);
      player.setOnCompletionListener(mp -> finished = true);
      player.setOnErrorListener(
          (mp, a, b) -> {
            c.end("播放中断");
            return true;
          });
      player.prepare();
    }
  }

  void begin() {
    c.status = video ? "准备画面" : "正在分析声音";
    if (player != null && !c.paused) player.start();
    c.worker.post(this);
  }

  void pause(boolean paused) {
    if (player != null) {
      if (paused) player.pause();
      else player.start();
    }
  }

  public void run() {
    if (c.ending) return;
    try {
      if (c.paused) {
        c.worker.postDelayed(this, 70);
        return;
      }
      if (at >= duration) {
        c.end("分析完成");
        return;
      }
      if (follow && !finished) {
        long position = player.getCurrentPosition();
        if (at > position + 40) {
          c.worker.postDelayed(this, Math.min(80, at - position));
          return;
        }
        if (position - at >= 400) {
          long missed = (position - at) / 200;
          s.skips += missed;
          at += missed * 200;
        }
      }
      if (!follow && c.audio != null && c.audio.queue.size() > 180 && !c.audio.failed) {
        c.worker.postDelayed(this, 20);
        return;
      }
      c.mediaTime = at;
      s.mediaClock = at;
      long start = SystemClock.elapsedRealtime();
      if (video) {
        Bitmap b =
            meta.getScaledFrameAtTime(
                at * 1000, MediaMetadataRetriever.OPTION_CLOSEST, width, height);
        if (b == null) {
          s.skips++;
          s.note("capture_gap", "frame " + at);
        } else {
          if (b.getConfig() == Bitmap.Config.HARDWARE) b = b.copy(Bitmap.Config.ARGB_8888, false);
          c.analyze(b, at, start, null, c.name);
        }
      }
      long until = Math.min(at + 200, duration);
      if (audio != null && c.audio != null && !c.audio.failed) {
        try {
          audio.through(until, c.audio);
        } catch (Exception e) {
          if (!video) throw e;
          audio.close();
          audio = null;
          s.note("audio_gap", e.getClass().getSimpleName());
          c.audio.status = "音轨中断";
        }
      }
      at = until;
      c.worker.post(this);
    } catch (Exception | OutOfMemoryError e) {
      c.fail(e);
    }
  }

  public void close() {
    if (player != null) player.release();
    try {
      if (audio != null) audio.close();
    } finally {
      try {
        meta.release();
      } catch (IOException ignored) {
      }
    }
  }
}
