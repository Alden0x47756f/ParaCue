package org.paracue.beta;

import android.content.Context;
import android.media.*;
import android.net.Uri;
import java.io.*;
import java.nio.*;
import java.util.*;

/** Extract source-timed mono blocks with continuous fractional resampling across codec buffers. */
final class AudioDecoder implements AutoCloseable {
  final MediaExtractor extractor = new MediaExtractor();
  MediaCodec codec;
  private final MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
  private final ArrayDeque<AudioPipe.Packet> ready = new ArrayDeque<>();
  private int rate, channels, encoding;
  private short[] pcm = new short[512];
  private int n;
  private long origin = -1, samples, output;
  private double last;
  private boolean eof, done;
  final int seg;
  final long offset;

  AudioDecoder(Context c, Uri uri, int seg, long offset) throws Exception {
    this.seg = seg;
    this.offset = offset;
    try {
      extractor.setDataSource(c, uri, null);
      for (int i = 0; i < extractor.getTrackCount(); i++) {
        MediaFormat f = extractor.getTrackFormat(i);
        String mime = f.getString(MediaFormat.KEY_MIME);
        if (mime != null && mime.startsWith("audio/")) {
          extractor.selectTrack(i);
          format(f);
          codec = MediaCodec.createDecoderByType(mime);
          codec.configure(f, null, null, 0);
          codec.start();
          return;
        }
      }
    } catch (Exception e) {
      close();
      throw e;
    }
  }

  private void format(MediaFormat f) {
    rate = f.getInteger(MediaFormat.KEY_SAMPLE_RATE);
    channels = f.getInteger(MediaFormat.KEY_CHANNEL_COUNT);
    encoding = f.getInteger(MediaFormat.KEY_PCM_ENCODING, AudioFormat.ENCODING_PCM_16BIT);
    if (rate < 4000
        || rate > 384000
        || channels < 1
        || channels > 32
        || (encoding != AudioFormat.ENCODING_PCM_16BIT
            && encoding != AudioFormat.ENCODING_PCM_FLOAT))
      throw new IllegalArgumentException("暂不支持该音轨格式");
  }

  private void push() {
    if (n == 0) return;
    ready.add(
        new AudioPipe.Packet(
            seg,
            Math.max(0, offset + Math.round((origin + (output - n) * 62.5) / 1000)),
            n == 512 ? pcm : Arrays.copyOf(pcm, n)));
    n = 0;
    pcm = new short[512];
  }

  private void decode(ByteBuffer b, long pts) {
    if (origin < 0 || Math.abs(pts - origin - samples * 1000000. / rate) > 24000) {
      push();
      origin = Math.max(0, pts);
      samples = output = 0;
    }
    b.order(ByteOrder.LITTLE_ENDIAN);
    while (b.remaining() >= channels * (encoding == AudioFormat.ENCODING_PCM_FLOAT ? 4 : 2)) {
      double y = 0;
      for (int i = 0; i < channels; i++)
        y += encoding == AudioFormat.ENCODING_PCM_FLOAT ? b.getFloat() * 32768. : b.getShort();
      y /= channels;
      if (samples == 0) last = y;
      while (output * rate <= samples * 16000L) {
        double fraction = samples - output * rate / 16000.;
        pcm[n++] = (short) Math.round(Math.max(-32768, Math.min(32767, y + (last - y) * fraction)));
        output++;
        if (n == 512) push();
      }
      last = y;
      samples++;
    }
  }

  private void pump() throws IOException {
    if (!eof) {
      int index = codec.dequeueInputBuffer(3000);
      if (index >= 0) {
        ByteBuffer b = codec.getInputBuffer(index);
        int bytes = extractor.readSampleData(b, 0);
        if (bytes < 0) {
          codec.queueInputBuffer(index, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM);
          eof = true;
        } else {
          codec.queueInputBuffer(index, 0, bytes, extractor.getSampleTime(), 0);
          extractor.advance();
        }
      }
    }
    int index = codec.dequeueOutputBuffer(info, 5000);
    if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) format(codec.getOutputFormat());
    else if (index >= 0) {
      try {
        if (info.size > 0) {
          ByteBuffer b = codec.getOutputBuffer(index);
          b.limit(info.offset + info.size).position(info.offset);
          decode(b, info.presentationTimeUs);
        }
        if ((info.flags & MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
          done = true;
          push();
        }
      } finally {
        codec.releaseOutputBuffer(index, false);
      }
    }
  }

  void through(long end, AudioPipe pipe) throws Exception {
    long deadline = android.os.SystemClock.elapsedRealtime() + 5000;
    while (!pipe.service.ending && !pipe.failed) {
      if (ready.isEmpty()) {
        if (done) return;
        if (android.os.SystemClock.elapsedRealtime() > deadline) throw new IOException("解码超时");
        pump();
        continue;
      }
      AudioPipe.Packet p = ready.peekFirst();
      if (p.ms >= end) return;
      ready.removeFirst();
      pipe.submit(seg, p.ms, p.pcm);
    }
  }

  public void close() {
    try {
      if (codec != null) codec.release();
    } finally {
      extractor.release();
    }
  }
}
