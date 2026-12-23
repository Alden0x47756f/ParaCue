package org.paracue.beta;

import java.util.*;

public class WindowTest {
  static WindowPolicy.Area a(String id, float l, float t, float r, float b, boolean pip) {
    return new WindowPolicy.Area(id, l, t, r, b, pip);
  }

  static void check(boolean b) {
    if (!b) throw new AssertionError();
  }

  public static void main(String[] args) {
    WindowPolicy.Area main = a("video", 0, 0, 1, 1, false),
        pip = a("call", .6f, .25f, 1, .6f, true);
    WindowPolicy p = new WindowPolicy(Arrays.asList(pip, main), false);
    check(!p.split && p.app.equals("video") && p.masks.size() == 1);
    check(!p.allowed(Set.of("video"), "own") && !p.allowed(Set.of(), "video"));
    check(p.allowed(Set.of(), "own"));
    check(
        new WindowPolicy(
                Arrays.asList(a("A", 0, 0, .3f, 1, false), a("B", .31f, 0, 1, 1, false)), false)
            .split);
    check(new WindowPolicy(Arrays.asList(main), true).split);
    check(new WindowPolicy(Arrays.asList(pip), false).app.isEmpty());
    check(new WindowPolicy(Collections.emptyList(), false).app.isEmpty());
    System.out.println("Window policy OK");
  }
}
