// SPDX-License-Identifier: AGPL-3.0-only
package com.pviz.javaparsercli;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.LongAdder;

/**
 * What the helper deliberately absorbs (accuracy overhaul, trace component). The parser and the symbol solver throw all the time on
 * code they cannot resolve (UnsolvedSymbolException, UnsupportedOperationException), and the visitor catches Throwable around each such
 * lookup and carries on. That is the design; but with no record, a helper that hit a StackOverflowError or a bug in 100 files looks the
 * same as one that met 100 unresolvable names. Every absorbing catch block calls swallowed(site, throwable); the counts, by site and
 * exception class, plus the first message and file of each, go into the solver report (SolverReport.toJson, "swallowed"), which the
 * engine reads (analyzer/java/java_type_solver_report.py) and turns into trace events and, for an Error, a degradation.
 * Never throws; bounded in memory.
 */
final class Diag {
  private static final int MAX_KEYS = 400;
  private static final int MAX_MESSAGE = 200;
  private static final ConcurrentHashMap<String, LongAdder> COUNTS = new ConcurrentHashMap<>();
  private static final ConcurrentHashMap<String, String[]> FIRST = new ConcurrentHashMap<>();   // key -> {message, file, isError}
  private static final ThreadLocal<String> FILE = new ThreadLocal<>();
  private static final LongAdder OVERFLOW = new LongAdder();
  // What the solver could not find, by package root (`org.junit.Assert` -> `org.junit`): the libraries missing from the classpath.
  private static final int MAX_ROOTS = 120;
  // The imports of the file being parsed: a bare name (`PostConstruct`, an annotation `@CanIgnoreReturnValue`) is attributed to the library its
  // import line names. Single-type and static imports map by simple name; a wildcard import cannot say which of its classes a name is.
  private static final ThreadLocal<java.util.Map<String, String>> IMPORTS = new ThreadLocal<>();
  private static final ThreadLocal<Boolean> WILDCARD = new ThreadLocal<>();
  private static final ConcurrentHashMap<String, LongAdder> ROOTS = new ConcurrentHashMap<>();
  private static final LongAdder ROOTS_OVERFLOW = new LongAdder();

  private Diag() {}

  /** The file being parsed, for the first-sample context of what follows. */
  static void file(String path) {
    FILE.set(path);
  }

  static void swallowed(String site, Throwable t) {
    try {
      String cls = t == null ? "?" : t.getClass().getName();
      String key = site + "\u0000" + cls;
      if (t instanceof com.github.javaparser.resolution.UnsolvedSymbolException) {
        root(((com.github.javaparser.resolution.UnsolvedSymbolException) t).getName());
      }
      LongAdder n = COUNTS.get(key);
      if (n == null) {
        if (COUNTS.size() >= MAX_KEYS) {
          OVERFLOW.increment();
          return;
        }
        n = COUNTS.computeIfAbsent(key, k -> new LongAdder());
        String msg = t == null || t.getMessage() == null ? "" : t.getMessage();
        if (msg.length() > MAX_MESSAGE) msg = msg.substring(0, MAX_MESSAGE);
        FIRST.putIfAbsent(key, new String[] {msg.replace('\n', ' '), String.valueOf(FILE.get()), (t instanceof Error) ? "1" : "0"});
      }
      n.increment();
    } catch (Throwable ignored) {
      // recording must never become the failure
    }
  }

  /** `org.junit.Assert` -> `org.junit`; `com.google.gson.stream.JsonReader` -> `com.google.gson`; a simple name -> `(unqualified)`. */
  static String rootOf(String name) {
    if (name == null || name.isEmpty()) return "(unknown)";
    String[] parts = name.split("\\.");
    StringBuilder b = new StringBuilder();
    int used = 0;
    for (String p : parts) {
      if (p.isEmpty() || !Character.isLowerCase(p.charAt(0)) || used == 3) break;
      if (used > 0) b.append('.');
      b.append(p);
      used++;
    }
    return used < 2 ? "(unqualified)" : b.toString();
  }

  /** The file being parsed: its single-type and static imports (simple name -> fully qualified), and whether it has a wildcard import. */
  static void imports(List<Support.ImportInfo> list) {
    java.util.Map<String, String> m = new java.util.HashMap<>();
    boolean wild = false;
    try {
      for (Support.ImportInfo i : list) {
        if (i.isWildcard) {
          wild = true;
          continue;
        }
        String t = i.target;
        int dot = t.lastIndexOf('.');
        m.put(dot >= 0 ? t.substring(dot + 1) : t, t);
      }
    } catch (Throwable ignored) {
      // attribution is best effort
    }
    IMPORTS.set(m);
    WILDCARD.set(wild);
  }

  private static final String ANNOTATION_MSG = "We are unable to find the annotation declaration corresponding to ";

  /**
   * What an UnsolvedSymbolException's name stands for: a package root (`org.junit.Assert` -> `org.junit`); for a bare class or annotation
   * name the root of the file's import of it; `(expression)` for expression text (`n.getBegin()`); `(same package or java.lang)` for a bare
   * name nothing imports; `(via wildcard import)` when a wildcard import could be the source.
   */
  static String classify(String name) {
    if (name == null || name.isEmpty()) return "(unknown)";
    if (name.startsWith(ANNOTATION_MSG)) {
      name = name.substring(ANNOTATION_MSG.length()).trim();
      if (name.startsWith("@")) name = name.substring(1);
      return viaImport(name);
    }
    if (name.startsWith("Corresponding declaration not available")) return "(no declaration for an unsolved symbol)";
    if (name.indexOf('(') >= 0 || name.indexOf(' ') >= 0) return "(expression)";
    if (name.indexOf('.') < 0) return viaImport(name);
    String r = rootOf(name);
    return "(unqualified)".equals(r) ? "(expression)" : r;
  }

  private static String viaImport(String simple) {
    java.util.Map<String, String> m = IMPORTS.get();
    String fq = m == null ? null : m.get(simple);
    if (fq != null) {
      String r = rootOf(fq);
      return "(unqualified)".equals(r) ? fq : r;
    }
    return Boolean.TRUE.equals(WILDCARD.get()) ? "(via wildcard import)" : "(same package or java.lang)";
  }

  private static void root(String name) {
    String r = classify(name);
    LongAdder n = ROOTS.get(r);
    if (n == null) {
      if (ROOTS.size() >= MAX_ROOTS) {
        ROOTS_OVERFLOW.increment();
        return;
      }
      n = ROOTS.computeIfAbsent(r, k -> new LongAdder());
    }
    n.increment();
  }

  static String toJson() {
    try {
      List<String> keys = new ArrayList<>(COUNTS.keySet());
      keys.sort(Comparator.comparingLong((String k) -> -COUNTS.get(k).sum()).thenComparing(k -> k));
      long total = 0;
      long errors = 0;
      StringBuilder rows = new StringBuilder();
      for (String k : keys) {
        long c = COUNTS.get(k).sum();
        String[] first = FIRST.get(k);
        boolean isErr = first != null && "1".equals(first[2]);
        total += c;
        if (isErr) errors += c;
        int cut = k.indexOf('\u0000');
        if (rows.length() > 0) rows.append(",");
        rows.append("{\"site\":").append(Support.jsonEscape(k.substring(0, cut)))
            .append(",\"exception\":").append(Support.jsonEscape(k.substring(cut + 1)))
            .append(",\"count\":").append(c)
            .append(",\"is_error\":").append(isErr ? "true" : "false")
            .append(",\"sample\":").append(Support.jsonEscape(first == null ? "" : first[0]))
            .append(",\"file\":").append(Support.jsonEscape(first == null ? "" : first[1])).append("}");
      }
      List<String> roots = new ArrayList<>(ROOTS.keySet());
      roots.sort(Comparator.comparingLong((String k) -> -ROOTS.get(k).sum()).thenComparing(k -> k));
      StringBuilder rr = new StringBuilder();
      for (String r : roots) {
        if (rr.length() > 0) rr.append(",");
        rr.append("{\"root\":").append(Support.jsonEscape(r)).append(",\"count\":").append(ROOTS.get(r).sum()).append("}");
      }
      return "{\"total\":" + total + ",\"errors\":" + errors + ",\"overflow\":" + OVERFLOW.sum() + ",\"by_site\":[" + rows
          + "],\"unsolved_roots\":[" + rr + "],\"unsolved_roots_overflow\":" + ROOTS_OVERFLOW.sum() + "}";
    } catch (Throwable ignored) {
      return "{\"total\":-1,\"errors\":0,\"overflow\":0,\"by_site\":[]}";
    }
  }
}
