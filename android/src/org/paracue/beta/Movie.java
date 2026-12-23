package org.paracue.beta;

import android.graphics.*;
import android.media.*;
import android.view.Surface;
import java.io.*;
import java.nio.ByteBuffer;

/** Silent AVC of the sampled source, before analysis graphics or face masks. */
final class Movie implements AutoCloseable {
  private MediaCodec codec;
  private MediaMuxer muxer;
  private Surface surface;
  private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
  private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
  private int track = -1;
  private long origin = -1;
  private final java.util.ArrayDeque<Long> times = new java.util.ArrayDeque<>();
  private final File file;

  Movie(File file, Bitmap frame) throws IOException {
    this.file = file;
    int w = frame.getWidth() / 16 * 16, h = frame.getHeight() / 16 * 16;
    MediaFormat fmt = MediaFormat.createVideoFormat("video/avc", w, h);
    fmt.setInteger(
        MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface);
    fmt.setInteger(MediaFormat.KEY_BIT_RATE, 1300000);
    fmt.setInteger(MediaFormat.KEY_FRAME_RATE, 5);
    fmt.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
    fmt.setInteger(MediaFormat.KEY_MAX_B_FRAMES, 0);
    try {
      codec = MediaCodec.createEncoderByType("video/avc");
      codec.configure(fmt, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE);
      surface = codec.createInputSurface();
      codec.start();
      muxer = new MediaMuxer(file.getPath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
    } catch (IOException | RuntimeException ex) {
      close();
      throw ex;
    }
  }

  void add(Bitmap frame, long ms) {
    drain(false);
    times.addLast(ms * 1000);
    Canvas c = surface.lockHardwareCanvas();
    try {
      c.drawColor(Color.BLACK);
      float ratio =
          Math.min(
              (float) c.getWidth() / frame.getWidth(), (float) c.getHeight() / frame.getHeight());
      float w = frame.getWidth() * ratio, h = frame.getHeight() * ratio;
      float x = (c.getWidth() - w) / 2, y = (c.getHeight() - h) / 2;
      c.drawBitmap(frame, null, new RectF(x, y, x + w, y + h), paint);
    } finally {
      surface.unlockCanvasAndPost(c);
    }
    drain(false);
  }

  private void drain(boolean ending) {
    long until = System.nanoTime() + 1000000000L;
    while (System.nanoTime() < until) {
      int i = codec.dequeueOutputBuffer(info, ending ? 10000 : 0);
      if (i == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
        track = muxer.addTrack(codec.getOutputFormat());
        muxer.start();
      } else if (i >= 0) {
        try {
          if ((info.flags & MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0
              && info.size > 0
              && track >= 0) {
            ByteBuffer out = codec.getOutputBuffer(i);
            long captureUs = times.removeFirst();
            if (origin < 0) origin = captureUs;
            info.presentationTimeUs = captureUs - origin;
            muxer.writeSampleData(track, out, info);
          }
          if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) return;
        } finally {
          codec.releaseOutputBuffer(i, false);
        }
      } else if (!ending) return;
    }
  }

  boolean saved() {
    return origin >= 0;
  }

  public void close() {
    if (codec != null) {
      if (muxer != null)
        try {
          codec.signalEndOfInputStream();
          drain(true);
        } catch (RuntimeException ignored) {
        }
      try {
        codec.release();
      } catch (RuntimeException ignored) {
      }
    }
    if (surface != null)
      try {
        surface.release();
      } catch (RuntimeException ignored) {
      }
    if (muxer != null) {
      try {
        if (track >= 0) muxer.stop();
      } catch (RuntimeException ignored) {
        origin = -1;
      }
      try {
        muxer.release();
      } catch (RuntimeException ignored) {
      }
    }
    if (origin < 0) file.delete();
  }
}
