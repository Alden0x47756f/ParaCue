package org.paracue.beta;

import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.view.*;
import android.widget.*;

final class Ui {
  static final int INK = 0xff0a0a0a,
      MUTED = 0xff60656b,
      CLOUD = 0xfff5f6f8,
      BLUE = 0xff1456f0,
      CORAL = 0xffff5530;

  static int dp(Context c, int n) {
    return Math.round(c.getResources().getDisplayMetrics().density * n);
  }

  static GradientDrawable bg(Context c, int color, int radius) {
    GradientDrawable d = new GradientDrawable();
    d.setColor(color);
    d.setCornerRadius(dp(c, radius));
    return d;
  }

  static LinearLayout stack(Context c, boolean row) {
    LinearLayout v = new LinearLayout(c);
    v.setOrientation(row ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
    if (row) v.setGravity(Gravity.CENTER_VERTICAL);
    return v;
  }

  static TextView text(Context c, String s, int size, int color, boolean bold) {
    TextView v = new TextView(c);
    v.setText(s);
    v.setTextColor(color);
    v.setTextSize(size);
    v.setIncludeFontPadding(false);
    v.setLineSpacing(0, 1.16f);
    if (bold) v.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
    return v;
  }

  static void pad(View view, int x, int y) {
    int h = dp(view.getContext(), x), v = dp(view.getContext(), y);
    view.setPadding(h, v, h, v);
  }

  static <T extends View> T add(LinearLayout p, T v, int margin) {
    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
    lp.topMargin = dp(p.getContext(), margin);
    p.addView(v, lp);
    return v;
  }

  static void weight(LinearLayout p, View v, int gap) {
    LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1);
    lp.leftMargin = dp(p.getContext(), gap);
    p.addView(v, lp);
  }

  static TextView button(Context c, String s, boolean black, Runnable action) {
    TextView v = text(c, s, 15, black ? Color.WHITE : INK, true);
    v.setGravity(Gravity.CENTER);
    v.setMinHeight(dp(c, 48));
    v.setBackground(bg(c, black ? INK : CLOUD, 28));
    pad(v, 10, 10);
    v.setOnClickListener(view -> action.run());
    v.setAccessibilityDelegate(
        new View.AccessibilityDelegate() {
          @Override
          public void onInitializeAccessibilityNodeInfo(
              View view, android.view.accessibility.AccessibilityNodeInfo info) {
            super.onInitializeAccessibilityNodeInfo(view, info);
            info.setClassName(Button.class.getName());
          }
        });
    return v;
  }

  static final class Trace extends View {
    final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);

    Trace(Context c) {
      super(c);
      setContentDescription("最近的面部效价变化");
    }

    @Override
    protected void onDraw(Canvas canvas) {
      float mid = getHeight() * .5f;
      paint.setStrokeWidth(dp(getContext(), 1));
      paint.setColor(0xffe2e5eb);
      canvas.drawLine(0, mid, getWidth(), mid, paint);
      Capture live = Capture.live;
      if (live == null) return;
      paint.setColor(BLUE);
      paint.setStrokeWidth(dp(getContext(), 2));
      paint.setStrokeCap(Paint.Cap.ROUND);
      float step = getWidth() / 48f, prev = Float.NaN;
      synchronized (live.trace) {
        float x = (48 - live.trace.size()) * step;
        for (float v : live.trace) {
          float y = mid - v * mid * .96f;
          if (Float.isFinite(y) && Float.isFinite(prev))
            canvas.drawLine(x - step, prev, x, y, paint);
          prev = y;
          x += step;
        }
      }
    }
  }

  static final class Preview extends View {
    Capture.Frame frame;
    final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
    final RectF image = new RectF();
    boolean choosing;
    float scale;

    Preview(Context c) {
      super(c);
      setBackgroundColor(0xff111111);
    }

    @Override
    protected void onDraw(Canvas canvas) {
      if (frame == null) return;
      Bitmap bitmap = frame.bitmap;
      scale =
          Math.min(
              (float) getWidth() / bitmap.getWidth(), (float) getHeight() / bitmap.getHeight());
      float w = scale * bitmap.getWidth(), h = scale * bitmap.getHeight();
      image.set(
          (getWidth() - w) / 2, (getHeight() - h) / 2, (getWidth() + w) / 2, (getHeight() + h) / 2);
      paint.setStyle(Paint.Style.FILL);
      canvas.drawBitmap(bitmap, null, image, paint);
      paint.setStyle(Paint.Style.STROKE);
      paint.setStrokeWidth(dp(getContext(), 2));
      for (Vision.Box b : frame.result.faces) {
        if (!choosing && b != frame.result.selected) continue;
        paint.setColor(b == frame.result.selected ? CORAL : Color.WHITE);
        float x = image.left + b.x * scale, y = image.top + b.y * scale;
        canvas.drawRoundRect(x, y, x + b.w * scale, y + b.h * scale, 12, 12, paint);
      }
    }

    Vision.Box hit(float px, float py) {
      if (frame == null || scale <= 0) return null;
      float x = (px - image.left) / scale, y = (py - image.top) / scale;
      for (Vision.Box b : frame.result.faces)
        if (x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h) return b;
      return null;
    }
  }
}
