package org.paracue.beta;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Rect;
import android.view.WindowManager;
import android.view.accessibility.*;
import java.util.*;

/** Observe window geometry only while the user has an active projection. */
public final class Windows extends AccessibilityService {
  static volatile Windows connected;
  static volatile long revision;

  @Override
  protected void onServiceConnected() {
    connected = this;
    revision++;
  }

  @Override
  public boolean onUnbind(android.content.Intent intent) {
    if (connected == this) connected = null;
    revision++;
    return super.onUnbind(intent);
  }

  @Override
  public void onDestroy() {
    if (connected == this) connected = null;
    revision++;
    super.onDestroy();
  }

  @Override
  public void onInterrupt() {
    revision++;
  }

  @Override
  public void onAccessibilityEvent(AccessibilityEvent e) {
    if (Capture.live != null && Capture.live.screen) revision++;
  }

  WindowPolicy current() {
    Rect full = getSystemService(WindowManager.class).getMaximumWindowMetrics().getBounds();
    float w = full.width(), h = full.height();
    List<WindowPolicy.Area> areas = new ArrayList<>();
    boolean split = false;
    for (AccessibilityWindowInfo win : getWindows()) {
      int type = win.getType();
      if (type == AccessibilityWindowInfo.TYPE_SPLIT_SCREEN_DIVIDER) split = true;
      if (type != AccessibilityWindowInfo.TYPE_APPLICATION) continue;
      Rect b = new Rect();
      win.getBoundsInScreen(b);
      if (!b.intersect(full) || b.isEmpty()) continue;
      // No text, descendants, clickable actions, or content change subscription.
      AccessibilityNodeInfo root = win.getRoot(0);
      CharSequence pkg = root == null ? null : root.getPackageName();
      areas.add(
          new WindowPolicy.Area(
              pkg == null ? "" : pkg.toString(),
              b.left / w,
              b.top / h,
              b.right / w,
              b.bottom / h,
              win.isInPictureInPictureMode()));
    }
    return new WindowPolicy(areas, split);
  }
}
