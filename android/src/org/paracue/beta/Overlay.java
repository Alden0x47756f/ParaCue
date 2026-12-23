package org.paracue.beta;

import static org.paracue.beta.Ui.*;

import android.content.*;
import android.graphics.*;
import android.view.*;
import android.widget.*;

final class Overlay {
  final Capture service;
  final Context c;
  final WindowManager manager;
  final WindowManager.LayoutParams params;
  LinearLayout root;
  TextView title, detail, toggle, unlock, link;
  Trace trace;
  Preview preview;
  boolean expanded;

  Overlay(Capture s) {
    service = s;
    c =
        s.createDisplayContext(
                s.getSystemService(android.hardware.display.DisplayManager.class)
                    .getDisplay(Display.DEFAULT_DISPLAY))
            .createWindowContext(WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, null);
    manager = c.getSystemService(WindowManager.class);
    params =
        new WindowManager.LayoutParams(
            -2,
            -2,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_SECURE,
            PixelFormat.TRANSLUCENT);
    params.gravity = Gravity.TOP | Gravity.START;
    params.x = dp(c, 14);
    params.y = dp(c, 72);
    params.windowAnimations = 0;
  }

  void hide() {
    service.choose = false;
    if (root != null && root.isAttachedToWindow()) {
      try {
        manager.removeViewImmediate(root);
      } catch (IllegalArgumentException ignored) {
      }
    }
    root = null;
    preview = null;
  }

  void show() {
    if (root != null) {
      hide();
      return;
    }
    root = stack(c, false);
    root.setBackground(bg(c, Color.WHITE, 20));
    root.setElevation(dp(c, 6));
    pad(root, 10, 7);
    drawPanel();
    try {
      manager.addView(root, params);
    } catch (RuntimeException e) {
      root = null;
      service.toast("无法显示悬浮窗，请检查权限");
    }
  }

  private void clamp() {
    Rect r = manager.getCurrentWindowMetrics().getBounds();
    params.x = Math.max(0, Math.min(params.x, r.width() - params.width));
    params.y = Math.max(0, Math.min(params.y, r.height() - root.getMeasuredHeight() - dp(c, 40)));
  }

  private void drawPanel() {
    root.removeAllViews();
    preview = null;
    params.width =
        Math.min(
            dp(c, expanded ? 302 : 220),
            manager.getCurrentWindowMetrics().getBounds().width() - dp(c, 16));
    title = add(root, text(c, "", 15, INK, true), 0);
    title.setGravity(Gravity.CENTER);
    title.setSingleLine(true);
    pad(title, 2, 9);
    title.setOnClickListener(
        v -> {
          expanded = !expanded;
          service.choose = false;
          drawPanel();
        });
    title.setOnTouchListener(
        new View.OnTouchListener() {
          int x, y;
          float a, b;
          boolean drag;

          public boolean onTouch(View v, MotionEvent e) {
            switch (e.getActionMasked()) {
              case MotionEvent.ACTION_DOWN:
                x = params.x;
                y = params.y;
                a = e.getRawX();
                b = e.getRawY();
                drag = false;
                break;
              case MotionEvent.ACTION_MOVE:
                float dx = e.getRawX() - a, dy = e.getRawY() - b;
                if (Math.hypot(dx, dy) > dp(c, 5)) drag = true;
                if (drag) {
                  params.x = x + Math.round(dx);
                  params.y = y + Math.round(dy);
                  clamp();
                  manager.updateViewLayout(root, params);
                }
                break;
              case MotionEvent.ACTION_UP:
                if (!drag) v.performClick();
                break;
            }
            return true;
          }
        });
    trace = new Trace(c);
    root.addView(trace, -1, dp(c, expanded ? 42 : 14));
    if (expanded) {
      detail = add(root, text(c, "", 13, MUTED, false), 6);
      pad(detail, 6, 4);
      detail.setMaxLines(5);
      if (service.choose) {
        preview = new Preview(c);
        preview.choosing = true;
        int height =
            Math.min(dp(c, 245), manager.getCurrentWindowMetrics().getBounds().height() / 3);
        root.addView(preview, -1, height);
        preview.setOnTouchListener(
            (v, e) -> {
              if (e.getAction() == MotionEvent.ACTION_UP) {
                Vision.Box box = preview.hit(e.getX(), e.getY());
                if (box != null) {
                  service.select(preview.frame, box);
                  drawPanel();
                }
              }
              return true;
            });
        add(
            root,
            button(
                c,
                "取消选人",
                false,
                () -> {
                  service.choose = false;
                  drawPanel();
                }),
            6);
      } else {
        LinearLayout a = add(root, stack(c, true), 6);
        weight(
            a,
            button(
                c,
                "选人",
                false,
                () -> {
                  service.choose = true;
                  drawPanel();
                }),
            0);
        weight(
            a,
            button(
                c,
                "标记",
                false,
                () -> {
                  service.mark();
                  service.toast("已标记");
                }),
            6);
        toggle = button(c, "暂停", false, service::pause);
        weight(a, toggle, 6);
        link = add(root, button(c, "", false, service::bind), 6);
        unlock = add(root, button(c, "解除锁定", false, () -> service.select(null, null)), 6);
        LinearLayout b = add(root, stack(c, true), 6);
        weight(b, button(c, "隐藏", false, this::hide), 0);
        weight(b, button(c, "停止", true, () -> service.end("已保存会话")), 6);
      }
    }
    update();
    root.measure(
        View.MeasureSpec.makeMeasureSpec(params.width, View.MeasureSpec.EXACTLY),
        View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED));
    clamp();
    if (root.isAttachedToWindow()) manager.updateViewLayout(root, params);
  }

  void update() {
    if (root == null) return;
    if (!android.provider.Settings.canDrawOverlays(service)) {
      hide();
      return;
    }
    Capture.Frame f = service.latest;
    String s = service.paused ? "已暂停" : service.status;
    String shortTone = service.voice(true);
    if (!expanded && !shortTone.isEmpty()) s += " · " + shortTone;
    title.setText(s + (expanded ? "     " + service.elapsed() + "  ·  收起" : "   ⌄"));
    trace.invalidate();
    if (!expanded) return;
    String warning = service.session == null ? "" : service.session.warning;
    if (preview != null) {
      detail.setText("点选画面中的人脸");
      preview.frame = f;
      preview.invalidate();
    } else {
      detail.setText(
          (f != null && f.result.selected != null
                  ? "F" + f.result.id + (f.result.locked ? " · 已锁定" : " · 自动") + "    "
                  : "")
              + service.action
              + (service.voice(false).isEmpty() ? "" : "\n" + service.voice(false))
              + (warning.isEmpty() ? "" : "  " + warning));
      detail.setVisibility(detail.length() == 0 ? View.GONE : View.VISIBLE);
      link.setText(service.binding());
      link.setVisibility(link.length() == 0 ? View.GONE : View.VISIBLE);
      toggle.setText(service.paused ? "继续" : "暂停");
      unlock.setVisibility(f != null && f.result.locked ? View.VISIBLE : View.GONE);
    }
  }
}
