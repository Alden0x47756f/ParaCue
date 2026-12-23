package org.paracue.beta;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.graphics.*;
import android.media.Image;
import android.os.*;
import android.provider.Settings;
import android.widget.Toast;
import java.io.*;
import java.util.*;

public final class Capture extends Service {
  static volatile Capture live;
  static final String END = "org.paracue.beta.END", BUBBLE = "org.paracue.beta.BUBBLE";
  static final String[] SOURCES = {"屏幕", "前置摄像头", "后置摄像头", "麦克风", "本地音视频"};

  static final class Frame {
    final Bitmap bitmap;
    final Vision.Result result;
    final long time;
    final int generation;

    Frame(Bitmap b, Vision.Result r, long ms, int g) {
      bitmap = b;
      result = r;
      time = ms;
      generation = g;
    }
  }

  final Handler main = new Handler(Looper.getMainLooper());
  final HandlerThread thread = new HandlerThread("ParaCue vision");
  Handler worker;
  boolean screen;
  String name;
  volatile boolean paused, ending;
  volatile Frame latest;
  volatile String status = "启动中", action = "";
  volatile Session session;
  volatile boolean choose;
  volatile long since;
  volatile int generation;
  volatile WindowPolicy policy;
  volatile long touched;
  final ArrayDeque<Float> trace = new ArrayDeque<>();
  private volatile Set<String> excluded;
  private Vision vision;
  private Source source;
  private Overlay panel;
  private long next, actionAt;
  volatile String current = "";
  volatile long mediaTime;
  volatile FileSource file;
  volatile AudioPipe audio;
  int sound;
  volatile String unavailable = "";

  volatile Acceleration engine;

  Vision.Assets assets() {
    return engine;
  }

  boolean rechecking(int id) {
    return screen
        && !paused
        && !ending
        && !suspended
        && session.segment == id
        && Windows.connected != null
        && policy != null
        && policy.app.equals(current)
        && touched != Windows.revision;
  }

  int audioSegment() {
    WindowPolicy p = policy;
    return !suspended && allowed(p) && (!screen || p.app.equals(current)) ? session.segment : -1;
  }

  void bind() {
    if (session != null && session.fusion != null) session.fusion.bind();
  }

  String binding() {
    if (session == null
        || session.fusion == null
        || paused
        || suspended
        || (screen && (policy == null || !policy.app.equals(current)))) return "";
    Fusion f = session.fusion;
    return f.confirmed ? "解除声画关联" : f.canBind && session.now() - f.shown <= 10000 ? "确认声音来自此人" : "";
  }

  String voice(boolean brief) {
    if (sound == 0
        || session == null
        || paused
        || (screen && (suspended || policy == null || !policy.app.equals(current)))) return "";
    if (audio == null) return unavailable;
    Fusion f = session.fusion;
    if (f == null || f.shown < 0 || session.now() - f.shown > 6500)
      return brief ? (audio.status.contains("声音") ? audio.status : "") : audio.status;
    if (brief) return f.tone;
    return f.tone
        + (f.result.isEmpty() ? "" : "    " + f.result)
        + (f.caption.isEmpty() ? "" : "\n" + f.caption);
  }

  private volatile boolean suspended = true;
  private Intent consent;
  private int mode;

  int modeIndex() {
    return mode;
  }

  private final BroadcastReceiver lockScreen =
      new BroadcastReceiver() {
        public void onReceive(Context c, Intent i) {
          end("屏幕已锁定");
        }
      };

  @Override
  public IBinder onBind(Intent i) {
    return null;
  }

  @Override
  public void onCreate() {
    super.onCreate();
    registerReceiver(lockScreen, new IntentFilter(Intent.ACTION_SCREEN_OFF), RECEIVER_NOT_EXPORTED);
    thread.start();
    worker = new Handler(thread.getLooper());
  }

  private Notification notification() {
    NotificationManager nm = getSystemService(NotificationManager.class);
    nm.createNotificationChannel(
        new NotificationChannel("analysis", "实时分析", NotificationManager.IMPORTANCE_LOW));
    int flags = PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT;
    PendingIntent open =
        PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), flags);
    Notification.Builder b =
        new Notification.Builder(this, "analysis")
            .setSmallIcon(R.drawable.pulse)
            .setOngoing(true)
            .setContentTitle("ParaCue Beta · " + name)
            .setContentText(
                paused
                    ? "已暂停"
                    : (mode == 4
                        ? "正在分析文件"
                        : mode == 3 ? "录音分析中" : sound != 0 ? "正在保存画面和声音" : "正在保存画面 · 5 Hz"))
            .setContentIntent(open)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
    if (Settings.canDrawOverlays(this))
      b.addAction(
          new Notification.Action.Builder(
                  null,
                  "悬浮窗",
                  PendingIntent.getService(
                      this, 1, new Intent(this, Capture.class).setAction(BUBBLE), flags))
              .build());
    b.addAction(
        new Notification.Action.Builder(
                null,
                "停止",
                PendingIntent.getService(
                    this, 2, new Intent(this, Capture.class).setAction(END), flags))
            .build());
    return b.build();
  }

  @Override
  public int onStartCommand(Intent intent, int flags, int startId) {
    if (intent == null || END.equals(intent.getAction())) {
      end("已停止");
      return START_NOT_STICKY;
    }
    if (ending) return START_NOT_STICKY;
    if (live != null) {
      if (BUBBLE.equals(intent.getAction()) && panel != null) panel.show();
      return START_NOT_STICKY;
    }
    if (!intent.hasExtra("mode")) {
      stopSelf();
      return START_NOT_STICKY;
    }
    mode = intent.getIntExtra("mode", 0);
    name = SOURCES[mode];
    screen = mode == 0;
    sound = intent.getIntExtra("sound", 0);
    consent = intent.getParcelableExtra("projection", Intent.class);
    since = SystemClock.elapsedRealtime();
    live = this;
    try {
      startForeground(
          10,
          notification(),
          (mode == 4
                  ? (Build.VERSION.SDK_INT >= 35
                      ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING
                      : ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
                  : screen
                      ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
                      : mode == 3 ? 0 : ServiceInfo.FOREGROUND_SERVICE_TYPE_CAMERA)
              | (sound == AudioPipe.MIC ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE : 0));
      reload();
      if (Settings.canDrawOverlays(this)) {
        panel = new Overlay(this);
        if (screen) panel.show();
      }
      main.post(monitor);
      worker.post(
          () -> {
            try {
              engine = new Acceleration(this);
              source = new Source(this, worker);
              if (screen) source.project(consent);
              else if (mode < 3) source.camera(mode == 1);
              consent = null;
              if (mode < 3) vision = new Vision(assets());
              if (ending) return;
              session = new Session(this, name);
              since = session.started;
              if (mode == 4) {
                file =
                    new FileSource(
                        this,
                        intent.getBooleanExtra("follow", false),
                        intent.getLongExtra("offset", 0));
                file.open(
                    intent.getParcelableExtra("input", android.net.Uri.class),
                    intent.getParcelableExtra("side", android.net.Uri.class));
                if (file.video) {
                  vision = new Vision(assets());
                  vision.enter(name);
                }
                sound = file.hasAudio ? AudioPipe.FILE : 0;
              }
              if (sound != 0) {
                try {
                  session.fusion =
                      new Fusion(
                          session,
                          new Valence(engine.open("valence.bin")),
                          MainActivity.settings(this).getBoolean("adjusted", false));
                  audio =
                      new AudioPipe(this, sound, source.projection, file != null && file.follow);
                } catch (Exception | OutOfMemoryError e) {
                  if (mode == 3 || (file != null && !file.video)) throw e;
                  unavailable = "声音模型不可用";
                  session.note("audio_failed", e.toString());
                }
              }
              if (mode == 3) {
                session.cut(name);
                current = name;
                suspended = false;
                status = "录音中";
              } else if (file != null) {
                suspended = false;
                file.begin();
              } else status = "等待画面";
              worker.post(measure);
            } catch (Exception | OutOfMemoryError | LinkageError error) {
              fail(error);
            }
          });
    } catch (RuntimeException e) {
      fail(e);
    }
    return START_NOT_STICKY;
  }

  void reload() {
    excluded =
        new HashSet<>(MainActivity.settings(this).getStringSet("excluded", Collections.emptySet()));
  }

  private final Runnable measure =
      new Runnable() {
        @Override
        public void run() {
          if (ending) return;
          try {
            session.sample();
          } catch (RuntimeException e) {
            fail(e);
            return;
          }
          worker.postDelayed(this, 1000);
        }
      };
  private final Runnable monitor =
      new Runnable() {
        @Override
        public void run() {
          if (ending) return;
          if (screen) {
            Windows windows = Windows.connected;
            if (windows == null) {
              end("窗口服务已断开");
              return;
            }
            try {
              long version = Windows.revision;
              WindowPolicy p = windows.current();
              if (p.split) {
                end("检测到分屏，已结束");
                return;
              }
              WindowPolicy old = policy;
              policy = p;
              touched = version;
              boolean changed = old != null && !old.app.equals(p.app);
              if (changed || !p.allowed(excluded, getPackageName()) || paused) {
                latest = null;
                status = paused ? "已暂停" : "等待主应用";
                action = "";
                synchronized (trace) {
                  trace.clear();
                }
                if (!changed || !p.allowed(excluded, getPackageName()))
                  worker.post(() -> suspend(paused ? "已暂停" : "等待主应用"));
              }
            } catch (RuntimeException ex) {
              fail(ex);
              return;
            }
          }
          if (panel != null) panel.update();
          main.postDelayed(this, 150);
        }
      };

  private void suspend(String why) {
    if (ending || session == null) return;
    if (!suspended) {
      generation++;
      session.endMovie();
      if (session.fusion != null) session.fusion.clear(session.now());
      session.note("pause", why);
      if (vision != null) vision.reset(false);
      suspended = true;
      synchronized (trace) {
        trace.clear();
      }
      action = "";
    }
    latest = null;
    status = why;
    next = 0;
  }

  void pause() {
    paused = !paused;
    if (mode == 4) {
      worker.post(
          () -> {
            if (file != null && !ending) file.pause(paused);
          });
    } else if (paused) worker.post(() -> suspend("已暂停"));
    else if (mode == 3)
      worker.post(
          () -> {
            if (session != null && !ending) {
              session.cut(name);
              suspended = false;
              status = "录音中";
            }
          });
    getSystemService(NotificationManager.class).notify(10, notification());
  }

  void showBubble() {
    if (Settings.canDrawOverlays(this)) {
      if (panel == null) panel = new Overlay(this);
      panel.show();
    }
  }

  void mark() {
    worker.post(
        () -> {
          if (session != null && !ending) {
            if (file == null) session.note("user.marker", "标记");
            else
              try {
                session.emit(
                    session.segment,
                    "user.marker",
                    "manual",
                    null,
                    mediaTime,
                    mediaTime,
                    new org.json.JSONObject().put("label", "标记"));
              } catch (org.json.JSONException ignored) {
              }
          }
        });
  }

  void select(Frame shot, Vision.Box face) {
    choose = false;
    worker.post(
        () -> {
          if (ending || vision == null || session == null) return;
          if (session.fusion != null) session.fusion.clear(mode == 4 ? mediaTime : session.now());
          if (face == null) {
            vision.reset(true);
            session.note("unlock", "自动选人");
          } else if (shot != null && generation == shot.generation && !suspended) {
            try {
              vision.lock(face);
              session.note("lock", "手动选人");
            } catch (IllegalArgumentException e) {
              main.post(() -> toast(e.getMessage()));
            }
          } else main.post(() -> toast("画面已切换，请重新选择"));
        });
  }

  void toast(String s) {
    Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
  }

  private boolean allowed(WindowPolicy p) {
    return !paused
        && !ending
        && (!screen
            || (Windows.connected != null
                && p != null
                && touched == Windows.revision
                && p.allowed(excluded, getPackageName())));
  }

  void frame(Image image) throws Exception {
    WindowPolicy p = policy;
    if (ending || session == null || vision == null) return;
    if (!allowed(p)) {
      if (paused || p == null || !p.allowed(excluded, getPackageName()))
        suspend(paused ? "已暂停" : "等待主应用");
      return;
    }
    String app = screen ? p.app : name;
    long now = session.now();
    if (suspended || !app.equals(current)) {
      generation++;
      vision.enter(app);
      current = app;
      synchronized (session) {
        session.cut(app);
        if (session.fusion != null) session.fusion.clear(now);
      }
      next = 0;
      latest = null;
      action = "";
      synchronized (trace) {
        trace.clear();
      }
      suspended = false;
    }
    if (now < next) return;
    if (next == 0) next = now;
    int skip = (int) ((now - next) / 200);
    session.skips += skip;
    next += 200L * (1 + skip);
    analyze(source.bitmap(image), now, session.started + now, p, app);
  }

  void analyze(Bitmap bitmap, long now, long start, WindowPolicy p, String app) throws Exception {
    int w = bitmap.getWidth(), h = bitmap.getHeight();
    int[] pixels = new int[w * h];
    bitmap.getPixels(pixels, 0, w, 0, 0, w, h);
    List<Vision.Box> masks = new ArrayList<>();
    if (screen)
      for (WindowPolicy.Area rect : p.masks) {
        Vision.Box b = new Vision.Box();
        b.x = rect.l * w;
        b.y = rect.t * h;
        b.w = (rect.r - rect.l) * w;
        b.h = (rect.b - rect.t) * h;
        masks.add(b);
      }
    Vision.Result r = vision.process(pixels, w, h, now, masks, choose);
    if (!allowed(policy) || (screen && !policy.app.equals(app))) {
      vision.reset(false);
      return;
    }
    if (mode != 4) session.save(bitmap, now);
    session.frame(now, r, SystemClock.elapsedRealtime() - start);
    Frame prev = latest;
    if (prev != null && prev.result.id != r.id) {
      action = "";
      synchronized (trace) {
        trace.clear();
      }
    }
    if (!r.action.isEmpty()) {
      action = r.action;
      actionAt = now;
    }
    if (now - actionAt > 2500 || r.selected == null) action = "";
    synchronized (trace) {
      if (trace.size() >= 48) trace.removeFirst();
      trace.addLast(r.selected == null ? Float.NaN : r.va[0]);
    }
    status = r.label();
    latest = new Frame(bitmap, r, now, generation);
  }

  String elapsed() {
    long t = mode == 4 ? mediaTime / 1000 : (SystemClock.elapsedRealtime() - since) / 1000;
    return String.format(Locale.ROOT, "%02d:%02d", t / 60, t % 60);
  }

  void fail(Throwable e) {
    android.util.Log.e("ParaCue", "capture", e);
    end("分析中断 · " + (e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage()));
  }

  synchronized void end(String reason) {
    if (ending) return;
    ending = true;
    main.post(
        () -> {
          main.removeCallbacks(monitor);
          if (panel != null) panel.hide();
          status = "正在结束";
        });
    worker.post(
        () -> {
          try {
            try {
              if (file != null) file.close();
            } finally {
              try {
                if (source != null) source.close();
              } finally {
                if (audio != null) audio.close();
              }
            }
          } catch (RuntimeException e) {
            android.util.Log.w("ParaCue", "release capture", e);
          }
          try {
            if (vision != null) vision.close();
            if (session != null) {
              if (engine != null) session.note("backend", engine.describe());
              session.note("stop", reason);
              session.close();
            }
            latest = null;
          } finally {
            main.post(
                () -> {
                  if (live == this) live = null;
                  stopForeground(STOP_FOREGROUND_REMOVE);
                  toast(reason);
                  stopSelf();
                  thread.quitSafely();
                });
          }
        });
  }

  @Override
  public void onTimeout(int startId, int type) {
    end("系统已结束媒体处理");
  }

  @Override
  public void onDestroy() {
    unregisterReceiver(lockScreen);
    if (!ending) end("服务已结束");
    super.onDestroy();
  }
}
