package org.paracue.beta;

import static org.paracue.beta.Ui.*;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.graphics.*;
import android.media.projection.*;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.util.*;

public final class MainActivity extends Activity {
  private static final int HOME = 0, HISTORY = 1, SETTINGS = 2, LIVE = 3, METER = 4, DETAIL = 5;
  private static final int PROJECT = 11, NOTIFY = 12, CAMERA = 13, EXPORT = 14, FACE = 18;
  private boolean importingFace;

  static SharedPreferences settings(Context c) {
    return c.getSharedPreferences("beta", MODE_PRIVATE);
  }

  private LinearLayout body, nav;
  private ScrollView scroll;
  private int page, mode;
  private TextView link;

  int sound() {
    if (mode == 4) return 3;
    if (mode == 3) return 1;
    return settings(this).getBoolean(mode == 0 ? "internal" : "mic", true)
        ? (mode == 0 ? 2 : 1)
        : 0;
  }

  private final Handler handler = new Handler(Looper.getMainLooper());
  private TextView state, time, activity, control, meter, camChoose, unlock;
  private Preview preview;
  private Ui.Trace trace;
  private File selected, exporting;
  private VideoView video;
  private Review review;
  private boolean fullExport;
  private String dateFilter = "";
  private int pageRevision;
  private long waiting;
  private boolean visible;
  private boolean wasRunning;

  private void say(String s) {
    Toast.makeText(this, s, Toast.LENGTH_LONG).show();
  }

  private TextView line(String s, int sz, int color, boolean bold, int margin) {
    return add(body, text(this, s, sz, color, bold), margin);
  }

  private TextView key(String s, Runnable click) {
    return add(body, button(this, s, true, click), 18);
  }

  private TextView option(String label, String value, Runnable click) {
    LinearLayout row = add(body, stack(this, true), 0);
    pad(row, 0, 17);
    weight(row, text(this, label, 16, INK, false), 0);
    TextView info = text(this, value + "   ›", 14, MUTED, false);
    row.addView(info);
    row.setOnClickListener(v -> click.run());
    View rule = new View(this);
    rule.setBackgroundColor(0xffeceef0);
    body.addView(rule, -1, 1);
    return info;
  }

  private void heading(String s) {
    line(s, 28, INK, true, 12);
  }

  @Override
  protected void onCreate(Bundle state) {
    super.onCreate(state);
    LinearLayout root = stack(this, false);
    root.setBackgroundColor(Color.WHITE);
    root.setOnApplyWindowInsetsListener(
        (v, w) -> {
          Insets bars =
              w.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
          v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
          return w;
        });
    scroll = new ScrollView(this);
    scroll.setVerticalScrollBarEnabled(false);
    body = stack(this, false);
    pad(body, 22, 16);
    scroll.addView(body);
    root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
    nav = stack(this, true);
    pad(nav, 16, 9);
    root.addView(nav, -1, -2);
    setContentView(root);
    root.post(
        () ->
            getWindow()
                .getInsetsController()
                .setSystemBarsAppearance(
                    WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
                    WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS));
    mode = settings(this).getInt("mode", 0);
    page = Capture.live == null ? HOME : LIVE;
    if (state != null) {
      fullExport = state.getBoolean("fullExport", false);
      mode = state.getInt("mode", mode);
      String name = state.getString("export");
      if (name != null && name.matches("[0-9]{13}")) exporting = new File(Session.root(this), name);
    }
    open(page);
  }

  @Override
  protected void onSaveInstanceState(Bundle b) {
    super.onSaveInstanceState(b);
    b.putInt("mode", mode);
    b.putBoolean("fullExport", fullExport);
    if (exporting != null) b.putString("export", exporting.getName());
  }

  @Override
  protected void onResume() {
    super.onResume();
    visible = true;
    if (page == HOME || page == SETTINGS) open(page);
    handler.removeCallbacks(refresh);
    handler.post(refresh);
  }

  @Override
  protected void onPause() {
    visible = false;
    handler.removeCallbacks(refresh);
    if (review != null) review.pause();
    if (video != null) video.pause();
    super.onPause();
  }

  @Override
  protected void onNewIntent(Intent i) {
    super.onNewIntent(i);
    if (Capture.live != null) open(LIVE);
  }

  @Override
  public void onBackPressed() {
    if (page == HOME) moveTaskToBack(true);
    else open(page == DETAIL ? HISTORY : page == METER && Capture.live != null ? LIVE : HOME);
  }

  private void open(int next) {
    pageRevision++;
    if (review != null) {
      review.close();
      review = null;
    }
    if (video != null) {
      video.stopPlayback();
      video = null;
    }
    if (page == LIVE && preview != null && preview.choosing && Capture.live != null)
      Capture.live.choose = false;
    preview = null;
    page = next;
    body.removeAllViews();
    nav.removeAllViews();
    scroll.scrollTo(0, 0);
    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    wasRunning = Capture.live != null;
    String[] labels = {"首页", "历史", "设置"};
    for (int i = 0; i < labels.length; i++) {
      final int index = i;
      boolean picked = i == (next == DETAIL ? HISTORY : next >= LIVE ? HOME : next);
      TextView tab = button(this, labels[i], false, () -> open(index));
      tab.setBackground(bg(this, picked ? INK : Color.WHITE, 28));
      tab.setTextColor(picked ? Color.WHITE : MUTED);
      weight(nav, tab, i == 0 ? 0 : 6);
    }
    if (page == HOME) home();
    if (page == SETTINGS) options();
    if (page == HISTORY) history();
    if (page == DETAIL) detail();
    if (page == LIVE) live();
    if (page == METER) {
      line("‹  返回分析", 15, BLUE, false, 6).setOnClickListener(v -> onBackPressed());
      heading("运行状态");
      meter = line("", 16, INK, false, 26);
      meter.setLineSpacing(dp(this, 6), 1);
      line("电池温度 · 整机功耗估算", 13, MUTED, false, 24);
    }
  }

  private void home() {
    LinearLayout top = add(body, stack(this, true), 10);
    top.addView(text(this, "ParaCue", 31, INK, true));
    TextView tag = text(this, "Beta", 11, BLUE, true);
    pad(tag, 9, 5);
    tag.setBackground(bg(this, 0xffecf2ff, 16));
    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-2, -2);
    lp.leftMargin = dp(this, 9);
    top.addView(tag, lp);
    if (Capture.live != null) {
      line(Capture.live.name + "分析中", 21, INK, true, 38);
      key("回到实时分析", () -> open(LIVE));
      return;
    }
    line("分析来源", 14, MUTED, false, 24);
    for (int i = 0; i < Capture.SOURCES.length; i++) {
      final int m = i;
      LinearLayout row = add(body, stack(this, true), 10);
      row.setBackground(bg(this, mode == i ? 0xffeff4ff : CLOUD, 18));
      pad(row, 18, 14);
      weight(row, text(this, Capture.SOURCES[i], 18, INK, true), 0);
      row.addView(text(this, mode == i ? "●" : "○", 21, mode == i ? BLUE : 0xffa7a9af, false));
      row.setOnClickListener(
          v -> {
            mode = m;
            settings(this).edit().putInt("mode", mode).apply();
            open(HOME);
          });
    }
    if (mode == 0) {
      line("共享整个屏幕。分屏或锁屏时自动停止。", 14, MUTED, false, 16);
      if (Windows.connected == null) option("窗口判断", "需开启", this::access);
      if (!Settings.canDrawOverlays(this)) option("悬浮窗", "需允许", this::overlay);
    }
    if (mode == 4) {
      option(
          "处理方式",
          settings(this).getBoolean("follow", false) ? "随播放" : "尽快处理",
          () -> {
            settings(this)
                .edit()
                .putBoolean("follow", !settings(this).getBoolean("follow", false))
                .apply();
            open(HOME);
          });
      key("选择音视频", this::start);
      line("会话保存副本，原文件保留。", 13, MUTED, false, 12);
      return;
    }
    if (mode != 3)
      option(
          mode == 0 ? "录制应用声音" : "录制麦克风",
          sound() != 0 ? "开" : "关",
          () -> {
            settings(this).edit().putBoolean(mode == 0 ? "internal" : "mic", sound() == 0).apply();
            open(HOME);
          });
    key(mode < 3 && !hasFaceModel() ? "导入表情模型" : "开始分析", this::start);
    line(
            mode == 3
                ? "录音保存在手机上"
                : sound() == 2 ? "部分应用禁止录音，通话可能只有画面" : sound() == 1 ? "录像含麦克风声音" : "只录画面",
            13,
            MUTED,
            false,
            12)
        .setGravity(Gravity.CENTER);
  }

  private void access() {
    new AlertDialog.Builder(this)
        .setTitle("开启窗口判断")
        .setMessage("在无障碍设置中打开「ParaCue 窗口判断」，用窗口位置识别主画面、跳过小窗。")
        .setNegativeButton("取消", null)
        .setPositiveButton(
            "打开设置", (d, i) -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)))
        .show();
  }

  private void overlay() {
    startActivity(
        new Intent(
            Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
  }

  private boolean hasFaceModel() {
    return new File(getFilesDir(), FaceImport.NAME).isFile();
  }

  private void faceSetup() {
    if (importingFace) return;
    new AlertDialog.Builder(this)
        .setTitle("导入表情模型")
        .setMessage("从 Py-Feat 下载 " + FaceImport.SOURCE + "（159 MB），再选中这个文件。只需导入一次。\n\n仅限非商业研究。")
        .setNegativeButton("取消", null)
        .setNeutralButton(
            "下载模型",
            (d, i) -> {
              try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(FaceImport.URL)));
              } catch (ActivityNotFoundException ex) {
                say("请用浏览器打开项目页的模型链接");
              }
            })
        .setPositiveButton(
            "选择文件",
            (d, i) ->
                startActivityForResult(
                    new Intent(Intent.ACTION_OPEN_DOCUMENT)
                        .setType("*/*")
                        .addCategory(Intent.CATEGORY_OPENABLE),
                    FACE))
        .show();
  }

  private void installFace(Uri uri) {
    if (importingFace) return;
    importingFace = true;
    AlertDialog wait =
        new AlertDialog.Builder(this).setMessage("正在导入表情模型…").setCancelable(false).show();
    new Thread(
            () -> {
              String error = null;
              try (InputStream weights = getContentResolver().openInputStream(uri);
                  InputStream graph = getAssets().open("face.graph")) {
                FaceImport.install(weights, graph, getFilesDir());
              } catch (Exception ex) {
                error =
                    ex instanceof IOException && ex.getMessage() != null
                        ? ex.getMessage()
                        : "导入失败，请重新选择模型文件";
              }
              String failure = error;
              runOnUiThread(
                  () -> {
                    importingFace = false;
                    if (isDestroyed() || isFinishing()) return;
                    wait.dismiss();
                    if (failure != null) say(failure);
                    else if (page == HOME || page == SETTINGS) open(page);
                  });
            },
            "ParaCue model import")
        .start();
  }

  private void start() {
    if (Capture.live != null) {
      open(LIVE);
      return;
    }
    if (mode < 3 && !hasFaceModel()) {
      faceSetup();
      return;
    }
    if (mode == 0 && Windows.connected == null) {
      access();
      return;
    }
    if (mode == 0 && !Settings.canDrawOverlays(this)) {
      overlay();
      return;
    }
    if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        && !settings(this).getBoolean("notifyAsked", false)) {
      settings(this).edit().putBoolean("notifyAsked", true).apply();
      requestPermissions(new String[] {Manifest.permission.POST_NOTIFICATIONS}, NOTIFY);
      return;
    }
    if (mode == 4) {
      startActivityForResult(
          new Intent(Intent.ACTION_OPEN_DOCUMENT)
              .setType("*/*")
              .addCategory(Intent.CATEGORY_OPENABLE)
              .putExtra(Intent.EXTRA_MIME_TYPES, new String[] {"audio/*", "video/*"}),
          16);
      return;
    }
    if (sound() != 0
        && checkSelfPermission(Manifest.permission.RECORD_AUDIO)
            != PackageManager.PERMISSION_GRANTED) {
      requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, 15);
      return;
    }
    if (mode == 3) {
      launch(null);
      return;
    }
    if (mode == 0) {
      MediaProjectionManager m = getSystemService(MediaProjectionManager.class);
      Intent request =
          Build.VERSION.SDK_INT >= 34
              ? m.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
              : m.createScreenCaptureIntent();
      startActivityForResult(request, PROJECT);
    } else if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED)
      requestPermissions(new String[] {Manifest.permission.CAMERA}, CAMERA);
    else launch(null);
  }

  @Override
  public void onRequestPermissionsResult(int code, String[] perms, int[] grants) {
    super.onRequestPermissionsResult(code, perms, grants);
    if (code == 15) {
      if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED) start();
      else if (mode == 3) say("麦克风未授权");
      else {
        settings(this).edit().putBoolean(mode == 0 ? "internal" : "mic", false).apply();
        say("录音未授权，已关闭声音");
        open(HOME);
      }
    }
    if (code == NOTIFY) start();
    if (code == CAMERA) {
      if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED) start();
      else say("请在应用权限中允许使用摄像头");
    }
  }

  private void launch(Intent consent) {
    launch(consent, null, null, 0);
  }

  private void launch(Intent consent, Uri input, Uri side, long offset) {
    try {
      if (input != null && !hasFaceModel()) {
        String mime = getContentResolver().getType(input);
        if (side != null || mime == null || !mime.startsWith("audio/")) {
          faceSetup();
          return;
        }
      }
      Intent i = new Intent(this, Capture.class).putExtra("mode", mode).putExtra("sound", sound());
      if (consent != null) i.putExtra("projection", consent);
      if (input != null)
        i.putExtra("input", input)
            .putExtra("side", side)
            .putExtra("offset", offset)
            .putExtra("follow", settings(this).getBoolean("follow", false));
      startForegroundService(i);
      waiting = SystemClock.elapsedRealtime() + 3000;
      open(LIVE);
      if (mode == 0)
        handler.postDelayed(
            () -> {
              if (visible && Capture.live != null && Capture.live.screen) moveTaskToBack(true);
            },
            450);
    } catch (RuntimeException ex) {
      say("服务未启动 · " + ex.getMessage());
    }
  }

  @Override
  protected void onActivityResult(int code, int result, Intent data) {
    super.onActivityResult(code, result, data);
    if (result != RESULT_OK || data == null) return;
    if (code == FACE && data.getData() != null) {
      installFace(data.getData());
      return;
    }
    if (code == 16 && data.getData() != null) {
      mode = 4;
      launch(null, data.getData(), null, 0);
    }
    if (code == 17 && data.getData() != null) {
      Uri uri = data.getData();
      new Thread(
              () -> {
                try {
                  File folder = Journal.restore(this, getContentResolver().openInputStream(uri));
                  runOnUiThread(
                      () -> {
                        selected = folder;
                        open(DETAIL);
                      });
                } catch (Exception e) {
                  runOnUiThread(() -> say("导入失败 · " + e.getMessage()));
                }
              })
          .start();
      return;
    }
    if (code == PROJECT) launch(data);
    if (code == EXPORT && exporting != null && data.getData() != null) {
      File folder = exporting;
      boolean include = fullExport;
      new Thread(
              () -> {
                try {
                  Journal.export(
                      folder, getContentResolver().openOutputStream(data.getData()), include);
                  runOnUiThread(() -> say(include ? "已导出完整会话" : "已导出记录"));
                } catch (Exception ex) {
                  runOnUiThread(() -> say("导出失败 · " + ex.getMessage()));
                }
              })
          .start();
    }
  }

  private void live() {
    getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    LinearLayout h = add(body, stack(this, true), 6);
    weight(h, text(this, mode == 4 ? "文件分析" : "实时分析", 22, INK, true), 0);
    time = text(this, "正在启动", 14, BLUE, false);
    pad(time, 6, 10);
    h.addView(time);
    time.setOnClickListener(v -> open(METER));
    if (mode == 1 || mode == 2 || mode == 4) {
      preview = new Preview(this);
      LinearLayout.LayoutParams lp =
          new LinearLayout.LayoutParams(
              -1, Math.min(getResources().getDisplayMetrics().heightPixels / 3, dp(this, 340)));
      lp.topMargin = dp(this, 12);
      body.addView(preview, lp);
      preview.setOnTouchListener(
          (v, e) -> {
            if (preview.choosing
                && e.getAction() == MotionEvent.ACTION_UP
                && Capture.live != null) {
              Vision.Box hit = preview.hit(e.getX(), e.getY());
              if (hit != null) {
                Capture.live.select(preview.frame, hit);
                preview.choosing = false;
              }
            }
            return true;
          });
    }
    state = line("加载模型…", 25, INK, true, 20);
    activity = line("", 14, MUTED, false, 6);
    activity.setMaxLines(6);
    link =
        add(
            body,
            button(
                this,
                "",
                false,
                () -> {
                  if (Capture.live != null) Capture.live.bind();
                }),
            8);
    link.setVisibility(View.GONE);
    trace = new Ui.Trace(this);
    body.addView(trace, -1, dp(this, 46));
    LinearLayout tools = add(body, stack(this, true), 12);
    if (preview != null) {
      camChoose =
          button(
              this,
              "选人",
              false,
              () -> {
                preview.choosing = !preview.choosing;
                if (Capture.live != null) Capture.live.choose = preview.choosing;
              });
      weight(tools, camChoose, 0);
    }
    if (Settings.canDrawOverlays(this))
      weight(
          tools,
          button(
              this,
              "悬浮窗",
              false,
              () -> {
                if (Capture.live != null) Capture.live.showBubble();
              }),
          preview == null ? 0 : 8);
    weight(
        tools,
        button(
            this,
            "标记",
            false,
            () -> {
              if (Capture.live != null) {
                Capture.live.mark();
                say("已标记");
              }
            }),
        8);
    unlock =
        add(
            body,
            button(
                this,
                "解除锁定",
                false,
                () -> {
                  if (Capture.live != null) Capture.live.select(null, null);
                }),
            10);
    unlock.setVisibility(View.GONE);
    LinearLayout controls = add(body, stack(this, true), 12);
    control =
        button(
            this,
            "暂停",
            false,
            () -> {
              if (Capture.live != null) Capture.live.pause();
            });
    weight(controls, control, 0);
    weight(
        controls,
        button(
            this,
            "停止并保存",
            true,
            () -> {
              if (Capture.live != null) {
                waiting = 0;
                Capture.live.end("已保存会话");
              }
            }),
        8);
  }

  private final Runnable refresh =
      new Runnable() {
        @Override
        public void run() {
          if (!visible) return;
          if (review != null) review.update();
          Capture c = Capture.live;
          if (c == null
              && (page == LIVE || page == METER)
              && SystemClock.elapsedRealtime() > waiting) open(HISTORY);
          else if (page == HOME && wasRunning != (c != null)) open(HOME);
          else if (page == METER && c != null)
            meter.setText(
                c.session == null
                    ? "准备中"
                    : c.session.numbers
                        + c.session.speechStats
                        + (c.engine == null ? "" : "\n" + c.engine.describe()));
          else if (page == LIVE && c != null) {
            waiting = 0;
            mode = c.modeIndex();
            Capture.Frame frame = c.latest;
            if (preview != null) {
              preview.frame = frame;
              preview.invalidate();
              camChoose.setText(preview.choosing ? "取消" : "选人");
            }
            time.setText(c.elapsed() + "    性能 ›");
            control.setText(c.paused ? "继续" : "暂停");
            unlock.setVisibility(frame != null && frame.result.locked ? View.VISIBLE : View.GONE);
            state.setText(c.paused ? "已暂停" : c.status);
            String extra = c.session == null ? "" : c.session.warning;
            if (frame != null && frame.result.selected != null) {
              Vision.Result r = frame.result;
              extra =
                  "F"
                      + r.id
                      + (r.locked ? " · 锁定" : " · 自动")
                      + (r.temporal == null ? " · 单帧" : " · 时序")
                      + "    "
                      + c.action
                      + "    "
                      + extra;
            } else if (c.screen) extra = "切换到要分析的应用。" + extra;
            String voice = c.voice(false);
            link.setText(c.binding());
            link.setVisibility(link.length() == 0 ? View.GONE : View.VISIBLE);
            activity.setText(extra + (voice.isEmpty() ? "" : "\n" + voice));
            trace.invalidate();
          }
          handler.postDelayed(this, 180);
        }
      };

  private void calibrate(int index) {
    if (Capture.live != null) {
      say("结束分析后再校准");
      return;
    }
    startActivity(new Intent(this, Calibration.class).putExtra("model", index));
  }

  private void hardware() {
    List<String> items = new ArrayList<>();
    for (int k = 0; k < Acceleration.FILES.length; k++) {
      if (Acceleration.FILES[k].equals(FaceImport.NAME) && !hasFaceModel()) {
        items.add("Py-Feat   导入模型");
        continue;
      }
      int selection = settings(this).getInt("device" + k, 0);
      org.json.JSONObject r = Acceleration.report(this, k);
      int used = Acceleration.choose(selection, r);
      String state =
          r.has("CPU")
              ? Acceleration.MODES[used]
                  + "  "
                  + Session.f(r.optDouble(Acceleration.MODES[used]))
                  + " ms"
              : "CPU · 未校准";
      items.add(Acceleration.NAMES[k] + "   " + Acceleration.MODES[selection] + "   /   " + state);
    }
    items.add("校准全部模型");
    new AlertDialog.Builder(this)
        .setTitle("推理后端")
        .setItems(
            items.toArray(new String[0]),
            (d, k) -> {
              if (k == Acceleration.FILES.length) {
                calibrate(-1);
                return;
              }
              if (Acceleration.FILES[k].equals(FaceImport.NAME) && !hasFaceModel()) {
                faceSetup();
                return;
              }
              org.json.JSONObject data = Acceleration.report(this, k);
              StringBuilder b = new StringBuilder(Acceleration.NAMES[k]);
              for (int ep = 1; ep <= 3; ep++) {
                String key = Acceleration.MODES[ep];
                b.append("\n").append(key);
                if (data.has(key))
                  b.append(data.optString(key + "_extra", ""))
                      .append("  ")
                      .append(Session.f(data.optDouble(key)))
                      .append(" ms");
                else b.append("  ").append(data.optString(key + "_reason", "未校准"));
              }
              new AlertDialog.Builder(this)
                  .setTitle(b.toString())
                  .setSingleChoiceItems(
                      Acceleration.MODES,
                      settings(this).getInt("device" + k, 0),
                      (dialog, j) -> {
                        settings(this).edit().putInt("device" + k, j).apply();
                        dialog.dismiss();
                        hardware();
                      })
                  .setNeutralButton("校准此模型", (dialog, j) -> calibrate(k))
                  .setNegativeButton("返回", (dialog, j) -> hardware())
                  .show();
            })
        .setNegativeButton("关闭", null)
        .show();
  }

  private void options() {
    heading("设置");
    line("屏幕分析", 14, MUTED, false, 24);
    option("窗口判断", Windows.connected != null ? "已开启" : "未开启", this::access);
    option("悬浮窗", Settings.canDrawOverlays(this) ? "已允许" : "未允许", this::overlay);
    option(
        "排除应用",
        settings(this).getStringSet("excluded", Collections.emptySet()).size() + " 个",
        this::exclusions);
    line("本机存储", 14, MUTED, false, 26);
    option(
        "录制空间上限",
        settings(this).getInt("limit", 4) + " GB",
        () -> {
          int[] caps = {1, 2, 4, 8, 16, 32};
          new AlertDialog.Builder(this)
              .setTitle("录制空间上限")
              .setItems(
                  new String[] {"1 GB", "2 GB", "4 GB", "8 GB", "16 GB", "32 GB"},
                  (d, i) -> {
                    settings(this).edit().putInt("limit", caps[i]).apply();
                    open(SETTINGS);
                  })
              .show();
        });
    line(
        "已用 " + Session.f(Session.size(Session.root(this)) / 1048576.) + " MB。存满后只保存分析记录。",
        14,
        MUTED,
        false,
        12);
    line("分析", 14, MUTED, false, 26);
    if (!hasFaceModel()) option("表情模型", "导入 Py-Feat", this::faceSetup);
    option("推理后端", "按模型设置", this::hardware);
    option(
        "声画权重",
        settings(this).getBoolean("adjusted", false) ? "按语气加权" : "等权",
        () -> {
          new AlertDialog.Builder(this)
              .setTitle("声画权重")
              .setItems(
                  new String[] {"等权", "按语气加权"},
                  (d, i) -> {
                    settings(this).edit().putBoolean("adjusted", i == 1).apply();
                    open(SETTINGS);
                  })
              .show();
        });
    line("ParaCue Beta", 14, MUTED, false, 32);
    line("Py-Feat 2.8 · 仅限非商业研究", 13, MUTED, false, 6);
  }

  private void exclusions() {
    PackageManager pm = getPackageManager();
    TreeMap<String, String> apps = new TreeMap<>();
    for (ResolveInfo r :
        pm.queryIntentActivities(
            new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)) {
      String pkg = r.activityInfo.packageName;
      if (!pkg.equals(getPackageName())) apps.put(r.loadLabel(pm) + "\n" + pkg, pkg);
    }
    Set<String> blocked =
        new HashSet<>(settings(this).getStringSet("excluded", Collections.emptySet()));
    String[] packages = apps.values().toArray(new String[0]);
    boolean[] checked = new boolean[packages.length];
    for (int i = 0; i < checked.length; i++) checked[i] = blocked.contains(packages[i]);
    new AlertDialog.Builder(this)
        .setTitle("排除应用")
        .setMultiChoiceItems(
            apps.keySet().toArray(new String[0]),
            checked,
            (d, i, b) -> {
              if (b) blocked.add(packages[i]);
              else blocked.remove(packages[i]);
            })
        .setNegativeButton("取消", null)
        .setPositiveButton(
            "保存",
            (d, i) -> {
              settings(this).edit().putStringSet("excluded", blocked).apply();
              if (Capture.live != null) Capture.live.reload();
              open(SETTINGS);
            })
        .show();
  }

  private void history() {
    heading("历史");
    File[] all = Session.list(Session.root(this));
    Arrays.sort(all, Comparator.comparing(File::getName).reversed());
    int count = 0;
    List<File> listed = new ArrayList<>();
    LinearLayout actions = add(body, stack(this, true), 15);
    weight(
        actions,
        button(
            this,
            "导入",
            false,
            () ->
                startActivityForResult(
                    new Intent(Intent.ACTION_OPEN_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE)
                        .setType("*/*"),
                    17)),
        0);
    weight(
        actions,
        button(
            this,
            dateFilter.isEmpty() ? "日期" : dateFilter.substring(5),
            false,
            () -> {
              if (!dateFilter.isEmpty()) {
                dateFilter = "";
                open(HISTORY);
                return;
              }
              Calendar day = Calendar.getInstance();
              new DatePickerDialog(
                      this,
                      (v, y, m, d) -> {
                        dateFilter = String.format(Locale.ROOT, "%04d-%02d-%02d", y, m + 1, d);
                        open(HISTORY);
                      },
                      day.get(Calendar.YEAR),
                      day.get(Calendar.MONTH),
                      day.get(Calendar.DAY_OF_MONTH))
                  .show();
            }),
        6);
    weight(actions, button(this, "管理", false, () -> manage(listed)), 6);
    for (File f : all) {
      if (!f.isDirectory() || !f.getName().matches("[0-9]{13}")) continue;
      if (Capture.live != null
          && Capture.live.session != null
          && f.equals(Capture.live.session.dir)) continue;
      if (!dateFilter.isEmpty()
          && !dateFilter.equals(
              new java.text.SimpleDateFormat("yyyy-MM-dd", Locale.ROOT)
                  .format(new Date(Long.parseLong(f.getName()))))) continue;
      listed.add(f);
      count++;
      option(
          Session.read(f, "source.txt") + "    " + Session.date(f),
          Session.f(Session.size(f) / 1048576.) + " MB",
          () -> {
            selected = f;
            open(DETAIL);
          });
    }
    if (count == 0) line("暂无会话", 15, MUTED, false, 24);
  }

  private void detail() {
    File dir = selected;
    line("‹  历史", 15, BLUE, false, 6).setOnClickListener(v -> open(HISTORY));
    heading(Session.read(dir, "source.txt") + "  " + Session.date(dir));
    String summary = Session.read(dir, "summary.txt");
    line(summary.isEmpty() ? "上次分析意外中止" : summary, 15, MUTED, false, 16);
    int generation = pageRevision;
    TextView pending = line("正在读取时间轴…", 14, MUTED, false, 18);
    new Thread(
            () -> {
              try {
                Journal journal = Journal.load(dir);
                runOnUiThread(
                    () -> {
                      if (generation != pageRevision || isDestroyed()) return;
                      body.removeView(pending);
                      showJournal(dir, journal);
                    });
              } catch (Exception ex) {
                runOnUiThread(
                    () -> {
                      if (generation == pageRevision) {
                        pending.setText("部分记录无法读取");
                        actions(dir);
                      }
                    });
              }
            })
        .start();
  }

  private void manage(List<File> files) {
    if (files.isEmpty()) return;
    Set<File> checked = new HashSet<>();
    String[] names =
        files.stream()
            .map(f -> Session.date(f) + "   " + Session.read(f, "source.txt"))
            .toArray(String[]::new);
    new AlertDialog.Builder(this)
        .setTitle("选择会话")
        .setMultiChoiceItems(
            names,
            null,
            (d, i, on) -> {
              if (on) checked.add(files.get(i));
              else checked.remove(files.get(i));
            })
        .setNegativeButton("取消", null)
        .setPositiveButton(
            "删除",
            (d, i) -> {
              if (checked.isEmpty()) return;
              new AlertDialog.Builder(this)
                  .setTitle("删除 " + checked.size() + " 个会话及素材？")
                  .setMessage("保留外部原文件和已导出的副本。")
                  .setNegativeButton("取消", null)
                  .setPositiveButton(
                      "删除",
                      (dialog, index) -> {
                        try {
                          for (File f : checked) Session.remove(this, f);
                        } catch (IOException e) {
                          say("部分记录无法删除");
                        }
                        open(HISTORY);
                      })
                  .show();
            })
        .show();
  }

  private void showJournal(File dir, Journal j) {
    if (!j.clips.isEmpty()) {
      video = new VideoView(this);
      body.addView(video, -1, dp(this, 220));
      TextView now = line("", 15, INK, false, 10);
      now.setMaxLines(3);
      review = new Review(video, now, j);
      if (j.clips.size() > 1)
        option(
            "切换片段",
            j.clips.size() + " 段",
            () -> {
              String[] labels = new String[j.clips.size()];
              for (int i = 0; i < labels.length; i++)
                labels[i] = "片段 " + (i + 1) + "    " + stamp(j.clips.get(i).start);
              new AlertDialog.Builder(this)
                  .setItems(
                      labels,
                      (d, i) -> {
                        review.load(j.clips.get(i));
                        video.start();
                      })
                  .show();
            });
      option(
          "重新分析当前片段",
          "本机",
          () -> {
            if (Capture.live != null) {
              say("请先停止当前分析");
              return;
            }
            Journal.Clip clip = review.clip;
            mode = 4;
            launch(
                null,
                Uri.fromFile(clip.media),
                clip.side == null ? null : Uri.fromFile(clip.side),
                clip.offset);
          });
    }
    if (!j.items.isEmpty()) {
      line("时间轴", 18, INK, true, 22);
      LinearLayout timeline = add(body, stack(this, false), 6);
      render(timeline, j, dir, 0);
    }
    actions(dir);
  }

  static String stamp(long ms) {
    return String.format(Locale.ROOT, "%02d:%02d", ms / 60000, (ms / 1000) % 60);
  }

  private void render(LinearLayout list, Journal j, File dir, int from) {
    list.removeAllViews();
    for (int k = from; k < Math.min(j.items.size(), from + 12); k++) {
      Journal.Item i = j.items.get(k);
      LinearLayout row = add(list, stack(this, true), 12);
      TextView label =
          text(
              this,
              stamp(i.start)
                  + "    "
                  + i.speaker
                  + " "
                  + i.label
                  + " "
                  + i.tip
                  + (i.text.isEmpty() ? "" : "\n" + i.text),
              15,
              INK,
              false);
      pad(label, 2, 7);
      label.setMaxLines(5);
      label.setOnClickListener(
          v -> {
            if (review != null) {
              review.jump(i);
              scroll.scrollTo(0, 0);
            }
          });
      weight(row, label, 0);
      if (i.words != null || i.comparison != null)
        row.addView(button(this, "校订", false, () -> edit(dir, j, i)));
    }
    LinearLayout controls = add(list, stack(this, true), 10);
    if (from > 0)
      weight(controls, button(this, "上一页", false, () -> render(list, j, dir, from - 12)), 0);
    if (from + 12 < j.items.size())
      weight(controls, button(this, "下一页", false, () -> render(list, j, dir, from + 12)), 6);
  }

  private void edit(File dir, Journal j, Journal.Item i) {
    LinearLayout form = stack(this, false);
    pad(form, 20, 8);
    EditText text = new EditText(this);
    text.setText(i.text);
    text.setMaxLines(6);
    text.setTextColor(INK);
    if (i.words != null) form.addView(text);
    String owner =
        i.comparison == null || i.comparison.isNull("track_id")
            ? ""
            : i.comparison.optString("track_id");
    CheckBox link = new CheckBox(this);
    link.setText("说话人  " + owner);
    link.setChecked(!i.owner.isEmpty());
    if (!owner.isEmpty() && !i.comparison.optJSONObject("data").optBoolean("mixed"))
      form.addView(link);
    new AlertDialog.Builder(this)
        .setTitle(stamp(i.start) + " – " + stamp(i.end))
        .setView(form)
        .setNegativeButton("取消", null)
        .setPositiveButton(
            "保存",
            (d, k) -> {
              try (java.io.InputStream in = getAssets().open("valence.bin")) {
                j.edit(
                    dir,
                    i,
                    text.getText().toString(),
                    link.isChecked() ? owner : "",
                    new Valence(java.nio.ByteBuffer.wrap(in.readAllBytes())));
                open(DETAIL);
              } catch (Exception ex) {
                say("校订保存失败");
              }
            })
        .show();
  }

  private void actions(File dir) {
    key(
        "导出会话",
        () ->
            new AlertDialog.Builder(this)
                .setTitle("导出会话")
                .setItems(
                    new String[] {"仅记录和字幕", "记录、字幕和素材"},
                    (d, i) -> {
                      exporting = dir;
                      fullExport = i == 1;
                      startActivityForResult(
                          new Intent(Intent.ACTION_CREATE_DOCUMENT)
                              .addCategory(Intent.CATEGORY_OPENABLE)
                              .setType("application/zip")
                              .putExtra(Intent.EXTRA_TITLE, "ParaCue-" + dir.getName() + ".zip"),
                          EXPORT);
                    })
                .show());
    TextView delete =
        add(
            body,
            button(
                this,
                "删除会话",
                false,
                () ->
                    new AlertDialog.Builder(this)
                        .setTitle("删除会话和素材？")
                        .setMessage("保留原文件和已导出的副本。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton(
                            "删除",
                            (d, i) -> {
                              if (video != null) video.stopPlayback();
                              try {
                                Session.remove(this, dir);
                                open(HISTORY);
                              } catch (IOException e) {
                                say("未能完全删除会话");
                              }
                            })
                        .show()),
            12);
    delete.setTextColor(0xffae281e);
  }
}
