package org.paracue.beta;

import java.util.*;

final class WindowPolicy {
  static final class Area {
    final String app;
    final float l, t, r, b;
    final boolean pip;

    Area(String name, float left, float top, float right, float bottom, boolean small) {
      app = name;
      l = left;
      t = top;
      r = right;
      b = bottom;
      pip = small;
    }

    float area() {
      return (r - l) * (b - t);
    }

    float intersection(Area v) {
      return Math.max(0, Math.min(r, v.r) - Math.max(l, v.l))
          * Math.max(0, Math.min(b, v.b) - Math.max(t, v.t));
    }
  }

  final List<Area> masks = new ArrayList<>();
  String app = "";
  boolean split;

  WindowPolicy(List<Area> topFirst, boolean divider) {
    Area main = null;
    for (Area a : topFirst) if (!a.pip && (main == null || a.area() > main.area())) main = a;
    if (divider) {
      split = true;
      return;
    }
    if (main == null) return;
    for (Area a : topFirst) {
      if (a == main) continue;
      if (!a.pip
          && a.area() > .13
          && a.area() + main.area() > .66
          && main.intersection(a) < .1 * a.area()) {
        split = true;
        return;
      }
    }
    if (main.area() < .60) return;
    for (Area a : topFirst) {
      if (a == main) break;
      if (a.area() > .60 && !a.pip) return;
      masks.add(a);
    }
    app = main.app;
  }

  boolean allowed(Set<String> excluded, String own) {
    return !split && !app.isEmpty() && !own.equals(app) && !excluded.contains(app);
  }
}
