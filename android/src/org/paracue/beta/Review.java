package org.paracue.beta;

import android.media.MediaPlayer;
import android.widget.*;
import java.io.*;
import java.util.*;

final class Review implements AutoCloseable {
  final VideoView video;
  final TextView now;
  final Journal journal;
  Journal.Clip clip;
  private MediaPlayer companion;
  private boolean ready;

  Review(VideoView video, TextView now, Journal j) {
    this.video = video;
    this.now = now;
    journal = j;
    MediaController controller = new MediaController(video.getContext());
    video.setMediaController(controller);
    video.setOnPreparedListener(
        p -> {
          if (!video.isPlaying()) video.seekTo(1);
        });
    video.setOnCompletionListener(p -> pause());
    video.setOnErrorListener(
        (m, a, b) -> {
          pause();
          now.setText("该片段无法播放");
          return true;
        });
    load(j.clips.get(0));
  }

  void load(Journal.Clip c) {
    if (clip == c) return;
    close();
    clip = c;
    video.setVideoPath(c.media.getPath());
    if (c.side != null) {
      try {
        companion = new MediaPlayer();
        companion.setDataSource(c.side.getPath());
        companion.setOnPreparedListener(
            m -> {
              if (companion == m) ready = true;
            });
        companion.setOnErrorListener(
            (m, a, b) -> {
              ready = false;
              return true;
            });
        companion.prepareAsync();
      } catch (Exception ex) {
        ready = false;
        now.setText("录音无法播放");
      }
    }
  }

  void jump(Journal.Item i) {
    Journal.Clip selected = null;
    for (Journal.Clip c : journal.clips)
      if (c.segment == i.seg && (selected == null || c.start <= i.start)) selected = c;
    if (selected == null) return;
    load(selected);
    video.seekTo((int) Math.max(0, i.start - selected.start));
    video.start();
  }

  void update() {
    long position = video.getCurrentPosition();
    if (ready) {
      long target = position - clip.offset;
      try {
        if (!video.isPlaying() || target < 0 || target >= companion.getDuration()) pause();
        else {
          if (Math.abs(companion.getCurrentPosition() - target) > 150)
            companion.seekTo((int) target);
          if (!companion.isPlaying()) companion.start();
        }
      } catch (IllegalStateException e) {
        ready = false;
      }
    }
    long ms = position + clip.start;
    Map.Entry<Long, String> face = journal.faces.floorEntry(ms);
    String label = face != null && ms - face.getKey() < 500 ? face.getValue() : "";
    for (Journal.Item i : journal.items) {
      if (i.start > ms) break;
      if (i.seg == clip.segment && ms < i.end) {
        label += "    " + i.speaker + " " + i.label + "  " + i.tip + "\n" + i.text;
        break;
      }
    }
    now.setText(label.trim());
  }

  void pause() {
    if (ready && companion.isPlaying()) companion.pause();
  }

  public void close() {
    ready = false;
    if (companion != null) companion.release();
    companion = null;
    video.stopPlayback();
  }
}
