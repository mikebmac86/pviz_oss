// SPDX-License-Identifier: AGPL-3.0-only
package com.pviz.javaparsercli;

import com.github.javaparser.*;
import com.github.javaparser.ast.*;
import com.github.javaparser.ast.body.*;
import com.github.javaparser.ast.expr.*;
import com.github.javaparser.ast.modules.*;
import com.github.javaparser.ast.nodeTypes.NodeWithAnnotations;
import com.github.javaparser.ast.nodeTypes.NodeWithTypeParameters;
import com.github.javaparser.ast.stmt.*;
import com.github.javaparser.ast.type.*;
import com.github.javaparser.ast.visitor.VoidVisitorAdapter;
import static com.pviz.javaparsercli.Support.*;

import com.github.javaparser.resolution.UnsolvedSymbolException;
import com.github.javaparser.resolution.declarations.ResolvedAnnotationDeclaration;
import com.github.javaparser.resolution.types.ResolvedReferenceType;
import com.github.javaparser.resolution.types.ResolvedType;
import com.github.javaparser.symbolsolver.JavaSymbolSolver;
import com.github.javaparser.symbolsolver.resolution.typesolvers.*;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;

/**
 * PViz JavaParser CLI.
 *
 * Modes:
 *   Single file:
 *     --file <path> [--root <repoRoot>] [--classpath <cp>] [--lang <JAVA_17|JAVA_21|BLEEDING_EDGE>]
 *
 *   Batch file list:
 *     --file-list <path> [--format jsonl|json] [--root <repoRoot>] [--classpath <cp>] [--lang <...>]
 *
 * Batch mode reads one file path per line. It keeps one JVM / JavaParser setup
 * alive and parses all listed files, avoiding JVM startup per source file.
 */
public class Main {

  // ----------------------------
  // Minimal JSON writer helpers
  // ----------------------------

  /** PVIZ-219 (PASS-82): like jsonArrayStrings, but positional -- a null
   *  or empty item is emitted as JSON null instead of being skipped. */

  /** An annotation member value: string | number | bool | char | name
   *  (enum constant / constant reference text) | class (`X.class`) |
   *  annotation (nested, by name) | array (items, <= MAX_ARRAY_ITEMS) |
   *  concat (folded, `{?}` partial) | other (text). */

  static String errorJson(String file, String message) {
    StringBuilder out = new StringBuilder();
    out.append("{");
    out.append("\"ok\":false,");
    out.append("\"error\":").append(jsonEscape(message == null ? "unknown error" : message)).append(",");
    out.append("\"file\":").append(jsonStringOrNull(file)).append(",");
    out.append("\"parse_status\":\"error\",");
    out.append("\"package\":null,");
    out.append("\"declared_types\":[],");
    out.append("\"declared_types_fq\":[],");
    out.append("\"local_declared_types_fq\":[],");
    out.append("\"solver_rejected_bindings\":[],");
    out.append("\"methods\":[],");
    out.append("\"fields\":[],");
    out.append("\"enum_constants\":[],");
    out.append("\"record_components\":[],");
    out.append("\"method_calls\":[],");
    out.append("\"method_decls\":[],");
    out.append("\"producer_hints\":[],");
    out.append("\"receiver_binds\":[],");
    out.append("\"class_supertypes\":[],");
    out.append("\"local_types\":[],");
    out.append("\"local_method_decls\":[],");
    out.append("\"constructor_decls\":[],");
    out.append("\"lombok_types\":[],");
    out.append("\"local_class_supertypes\":[],");
    out.append("\"type_interfaces\":[],");
    out.append("\"imports\":[],");
    out.append("\"exports\":[]");
    out.append("}");
    return out.toString();
  }

  static void usage() {
    System.out.println(
      "{"
        + "\"ok\":false,"
        + "\"error\":\"usage: --file <path> OR --file-list <path> [--format jsonl|json] [--root <repoRoot>] [--classpath <cp>] [--lang <JAVA_17|JAVA_21|BLEEDING_EDGE>]\""
        + "}"
    );
  }

  // ----------------------------
  // Data structures
  // ----------------------------

  static class BuildArgs {
    String file;
    String fileList;
    String root;
    String classpath;
    String lang;
    String format;
    // PVIZ-151 (PASS-51): optional path; the type-solver report is written
    // there as one JSON object after all files were parsed.
    String solverReport;
  }

  static class ParserRuntime {
    final ParserConfiguration cfg;
    final JavaParser parser;
    final CombinedTypeSolver typeSolver;

    ParserRuntime(ParserConfiguration cfg, JavaParser parser, CombinedTypeSolver typeSolver) {
      this.cfg = cfg;
      this.parser = parser;
      this.typeSolver = typeSolver;
    }
  }

  /**
   * PVIZ-151 (PASS-51): what the type solver was built from and how it
   * behaved, for the analyzer's call-graph meta / bundle summary. Paths are
   * relative to --root ("." = the root itself) so reports do not embed the
   * scan location.
   */

  static final int MAX_DERIVED_SCAN_DEPTH = 24;
  static final int MAX_PACKAGE_HEADER_CHARS = 65536;

  // ----------------------------
  // Main entry
  // ----------------------------

  public static void main(String[] args) {
    BuildArgs a = parseArgs(args);

    if (a == null || ((a.file == null || a.file.isEmpty()) && (a.fileList == null || a.fileList.isEmpty()))) {
      usage();
      return;
    }

    if (a.file != null && !a.file.isEmpty() && a.fileList != null && !a.fileList.isEmpty()) {
      System.out.println(errorJson(null, "choose either --file or --file-list, not both"));
      return;
    }

    ParserRuntime runtime = buildRuntime(a);

    if (a.fileList != null && !a.fileList.isEmpty()) {
      runBatch(a, runtime);
      writeSolverReport(a);
      return;
    }

    Path filePath = Paths.get(a.file);
    System.out.print(parseOneFileToJson(filePath, a, runtime));
    writeSolverReport(a);
  }

  static void writeSolverReport(BuildArgs a) {
    if (a.solverReport == null || a.solverReport.isEmpty()) return;
    try {
      Files.write(Paths.get(a.solverReport), SOLVER_REPORT.toJson().getBytes(StandardCharsets.UTF_8));
    } catch (Throwable t) {
      // the report is the helper's only way to say what it absorbed: if it cannot be written, say so where the engine reads stderr
      System.err.println("pviz-javaparser: solver report not written (" + t.getClass().getName() + ": " + t.getMessage() + ")");
    }
  }

  static void runBatch(BuildArgs a, ParserRuntime runtime) {
    Path listPath = Paths.get(a.fileList);
    if (!Files.exists(listPath) || !Files.isRegularFile(listPath)) {
      System.out.println(errorJson(a.fileList, "file-list not found"));
      return;
    }

    List<Path> files = readFileList(listPath);
    String format = (a.format == null || a.format.isEmpty()) ? "jsonl" : a.format.trim().toLowerCase(Locale.ROOT);

    if (!format.equals("jsonl") && !format.equals("json")) {
      System.out.println(errorJson(a.fileList, "unsupported --format; expected jsonl or json"));
      return;
    }

    if (format.equals("json")) {
      List<String> rows = new ArrayList<>();
      for (Path file : files) {
        rows.add(parseOneFileToJson(file, a, runtime));
      }

      StringBuilder out = new StringBuilder();
      out.append("{");
      out.append("\"ok\":true,");
      out.append("\"count\":").append(rows.size()).append(",");
      out.append("\"files\":").append(jsonArrayObjects(rows));
      out.append("}");
      System.out.print(out.toString());
      return;
    }

    boolean first = true;
    for (Path file : files) {
      if (!first) {
        System.out.print("\n");
      }
      first = false;
      System.out.print(parseOneFileToJson(file, a, runtime));
    }
  }

  static List<Path> readFileList(Path listPath) {
    List<Path> out = new ArrayList<>();

    try {
      List<String> lines = Files.readAllLines(listPath, StandardCharsets.UTF_8);
      for (String raw : lines) {
        if (raw == null) continue;
        String s = raw.trim();
        if (s.isEmpty()) continue;
        if (s.startsWith("#")) continue;
        out.add(Paths.get(s));
      }
    } catch (IOException e) {
      out.add(Paths.get("__PVIZ_FILE_LIST_READ_ERROR__:" + e.getMessage()));
    }

    return out;
  }

  // ----------------------------
  // Parse implementation
  // ----------------------------

  static ParserRuntime buildRuntime(BuildArgs a) {
    ParserConfiguration cfg = new ParserConfiguration();
    cfg.setLanguageLevel(parseLanguageLevel(a.lang));

    CombinedTypeSolver typeSolver = null;
    try {
      typeSolver = buildTypeSolver(a.root, a.classpath);
      if (typeSolver != null) {
        cfg.setSymbolResolver(new JavaSymbolSolver(typeSolver));
      }
    } catch (Throwable ignored) {
      typeSolver = null;
    }

    return new ParserRuntime(cfg, new JavaParser(cfg), typeSolver);
  }

  static String parseOneFileToJson(Path filePath, BuildArgs a, ParserRuntime runtime) {
    if (filePath == null) {
      return errorJson(null, "missing file path");
    }

    String fileString = filePath.toString();
    Diag.file(fileString);

    if (fileString.startsWith("__PVIZ_FILE_LIST_READ_ERROR__:")) {
      return errorJson(null, fileString.substring("__PVIZ_FILE_LIST_READ_ERROR__:".length()));
    }

    if (!Files.exists(filePath)) {
      return errorJson(fileString, "file not found");
    }

    if (!Files.isRegularFile(filePath)) {
      return errorJson(fileString, "not a regular file");
    }

    String src;
    try {
      src = Files.readString(filePath, StandardCharsets.UTF_8);
    } catch (IOException e) {
      return errorJson(fileString, "io: " + e.getMessage());
    }

    int locCode = 0;
    if (src != null && !src.isEmpty()) {
      locCode = (int) src.lines().count();
    }

    ParseResult<CompilationUnit> result;
    try {
      result = runtime.parser.parse(src);
    } catch (Throwable t) {
      return errorJson(fileString, "parse exception: " + t.getMessage());
    }

    if (result.getResult().isEmpty()) {
      String msg = "parse failed";
      if (!result.getProblems().isEmpty()) {
        msg = result.getProblems().get(0).toString();
      }
      return errorJson(fileString, msg);
    }

    CompilationUnit cu = result.getResult().get();

    boolean parseSuccessful = result.isSuccessful();
    List<String> problems = new ArrayList<>();
    if (!result.getProblems().isEmpty()) {
      for (Problem p : result.getProblems()) {
        if (p != null) problems.add(p.toString());
      }
    }

    String parseStatus = (parseSuccessful && problems.isEmpty()) ? "ok" : "warn";
    String pkg = cu.getPackageDeclaration().map(pd -> pd.getNameAsString()).orElse(null);

    List<ImportInfo> imports = new ArrayList<>();
    for (ImportDeclaration id : cu.getImports()) {
      boolean isStatic = id.isStatic();
      boolean isWildcard = id.isAsterisk();
      String target = id.getNameAsString();
      imports.add(new ImportInfo(target, isWildcard, isStatic));
    }
    SOLVER_REPORT.filesParsed++;
    Diag.imports(imports);

    FileVisitor visitor = new FileVisitor(cu, pkg, imports, runtime.typeSolver);
    cu.accept(visitor, null);
    return visitor.toJson(filePath, parseStatus, problems, locCode);
  }

  // ----------------------------
  // Args / config
  // ----------------------------

  static BuildArgs parseArgs(String[] args) {
    BuildArgs a = new BuildArgs();

    for (int i = 0; i < args.length; i++) {
      String k = args[i];

      if ("--file".equals(k) && i + 1 < args.length) {
        a.file = args[++i];
      } else if ("--file-list".equals(k) && i + 1 < args.length) {
        a.fileList = args[++i];
      } else if ("--root".equals(k) && i + 1 < args.length) {
        a.root = args[++i];
      } else if ("--classpath".equals(k) && i + 1 < args.length) {
        a.classpath = args[++i];
      } else if ("--lang".equals(k) && i + 1 < args.length) {
        a.lang = args[++i];
      } else if ("--format".equals(k) && i + 1 < args.length) {
        a.format = args[++i];
      } else if ("--solver-report".equals(k) && i + 1 < args.length) {
        a.solverReport = args[++i];
      }
    }

    return a;
  }

  static ParserConfiguration.LanguageLevel parseLanguageLevel(String s) {
    if (s == null || s.isEmpty()) {
      return ParserConfiguration.LanguageLevel.BLEEDING_EDGE;
    }

    String v = s.trim().toUpperCase(Locale.ROOT);

    try {
      if ("JAVA_8".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_8;
      if ("JAVA_9".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_9;
      if ("JAVA_10".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_10;
      if ("JAVA_11".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_11;
      if ("JAVA_12".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_12;
      if ("JAVA_13".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_13;
      if ("JAVA_14".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_14;
      if ("JAVA_15".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_15;
      if ("JAVA_16".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_16;
      if ("JAVA_17".equals(v)) return ParserConfiguration.LanguageLevel.JAVA_17;
      if ("JAVA_18".equals(v)) return ParserConfiguration.LanguageLevel.valueOf("JAVA_18");
      if ("JAVA_19".equals(v)) return ParserConfiguration.LanguageLevel.valueOf("JAVA_19");
      if ("JAVA_20".equals(v)) return ParserConfiguration.LanguageLevel.valueOf("JAVA_20");
      if ("JAVA_21".equals(v)) return ParserConfiguration.LanguageLevel.valueOf("JAVA_21");
      if ("BLEEDING_EDGE".equals(v)) return ParserConfiguration.LanguageLevel.BLEEDING_EDGE;

      return ParserConfiguration.LanguageLevel.valueOf(v);
    } catch (Throwable ignored) {
      return ParserConfiguration.LanguageLevel.BLEEDING_EDGE;
    }
  }

  /**
   * Build a best-effort type solver.
   *
   * Inputs:
   *  - root: repository root. If provided, auto-discovers source roots.
   *  - classpath: optional path-separated list of jars/dirs.
   */

  /**
   * Nearest type scope lexically enclosing `n` (exclusive): a
   * TypeDeclaration, an anonymous ObjectCreationExpr (only when `n` is
   * inside its class BODY, not its constructor arguments), or an enum
   * constant class body (returned so callers can treat it as unsupported).
   */

  /**
   * Fork patch 0005: a source-root type solver. With -Dpviz.javaparser.solverCacheSize=N (N > 0)
   * its parsed-file, parsed-directory and found-type caches keep at most N entries each, so the
   * heap no longer grows with the whole source tree; evicted entries are parsed again on demand.
   * Unset (the default): unbounded caches, exactly as before.
   */
  static JavaParserTypeSolver sourceTypeSolver(Path srcRoot) {
    long limit = Long.getLong("pviz.javaparser.solverCacheSize", -1L);
    if (limit <= 0) {
      return new JavaParserTypeSolver(srcRoot);
    }
    ParserConfiguration cfg = new ParserConfiguration().setLanguageLevel(ParserConfiguration.LanguageLevel.BLEEDING_EDGE);
    return new JavaParserTypeSolver(srcRoot, cfg, limit);
  }

  static CombinedTypeSolver buildTypeSolver(String root, String classpath) {
    if ((root == null || root.isEmpty()) && (classpath == null || classpath.isEmpty())) {
      return null;
    }

    CombinedTypeSolver solver = new CombinedTypeSolver();
    SOLVER_REPORT.enabled = true;

    try {
      solver.add(new ReflectionTypeSolver());
      SOLVER_REPORT.reflection = true;
    } catch (Throwable ignored) {
      Diag.swallowed("Main.buildTypeSolver#1", ignored);
    }

    if (root != null && !root.isEmpty()) {
      Path r = Paths.get(root);
      if (Files.exists(r) && Files.isDirectory(r)) {
        List<Path> conventionRoots = discoverJavaSourceRoots(r);
        for (Path srcRoot : conventionRoots) {
          try {
            solver.add(sourceTypeSolver(srcRoot));
            SOLVER_REPORT.conventionRoots.add(relRoot(r, srcRoot));
          } catch (Throwable ignored) {
            Diag.swallowed("Main.buildTypeSolver#2", ignored);
          }
        }
        // PVIZ-151 (PASS-51): flat / Eclipse-style layouts.
        for (Path srcRoot : derivePackageSourceRoots(r, conventionRoots)) {
          try {
            solver.add(sourceTypeSolver(srcRoot));
          } catch (Throwable ignored) {
            Diag.swallowed("Main.buildTypeSolver#3", ignored);
          }
        }
      }
    }

    if (classpath != null && !classpath.isEmpty()) {
      String sep = FileSystems.getDefault().getSeparator().equals("\\") ? ";" : ":";
      List<String> parts = splitClasspath(classpath, sep);

      for (String part : parts) {
        if (part == null || part.trim().isEmpty()) continue;
        Path cp = Paths.get(part.trim());
        if (!Files.exists(cp)) continue;

        try {
          if (Files.isDirectory(cp)) {
            solver.add(new JavaParserTypeSolver(cp));
            SOLVER_REPORT.classpathEntries++;
          } else {
            String fn = cp.getFileName().toString().toLowerCase(Locale.ROOT);
            if (fn.endsWith(".jar")) {
              solver.add(new JarTypeSolver(cp.toString()));
              SOLVER_REPORT.classpathEntries++;
            }
          }
        } catch (Throwable ignored) {
          Diag.swallowed("Main.buildTypeSolver#4", ignored);
        }
      }
    }

    return solver;
  }

  static List<String> splitClasspath(String cp, String osSep) {
    List<String> out = new ArrayList<>();

    if (cp.indexOf(osSep) >= 0) {
      out.addAll(Arrays.asList(cp.split(java.util.regex.Pattern.quote(osSep))));
      return out;
    }

    String other = osSep.equals(";") ? ":" : ";";
    if (cp.indexOf(other) >= 0) {
      out.addAll(Arrays.asList(cp.split(java.util.regex.Pattern.quote(other))));
      return out;
    }

    out.add(cp);
    return out;
  }

  /**
   * Auto-discover Java source roots under repo root.
   */
  static List<Path> discoverJavaSourceRoots(Path repoRoot) {
    List<Path> roots = new ArrayList<>();
    int maxDepth = 8;

    try {
      Files.walk(repoRoot, maxDepth)
        .filter(Files::isDirectory)
        .forEach(p -> {
          // PVIZ-135 (PASS-43): leading "/" so a single-module layout with
          // src/main/java directly under the repo root is a source root too.
          String norm = "/" + repoRoot.relativize(p).toString().replace('\\', '/');
          if (norm.endsWith("/src/main/java")
              || norm.endsWith("/src/test/java")
              || norm.matches(".*?/src/[^/]+/java$")) {
            roots.add(p);
          }
        });
    } catch (IOException ignored) {
      Diag.swallowed("Main.discoverJavaSourceRoots#1", ignored);
    }

    TreeSet<String> seen = new TreeSet<>();
    List<Path> out = new ArrayList<>();

    for (Path p : roots) {
      String s = p.toAbsolutePath().normalize().toString();
      if (seen.add(s)) out.add(p);
    }

    return out;
  }

  static String relRoot(Path repoRoot, Path p) {
    try {
      String rel = repoRoot.toAbsolutePath().normalize()
          .relativize(p.toAbsolutePath().normalize()).toString().replace('\\', '/');
      return rel.isEmpty() ? "." : rel;
    } catch (Throwable t) {
      return p.toString().replace('\\', '/');
    }
  }

  static final java.util.regex.Pattern PACKAGE_HEADER = java.util.regex.Pattern.compile(
      "\\A\\s*(?:@[\\w.]+(?:\\s*\\([^)]*\\))?\\s*)*package\\s+([A-Za-z_$][\\w$]*(?:\\s*\\.\\s*[A-Za-z_$][\\w$]*)*)\\s*;");

  /** Package named by a .java file's header (comments stripped), "" for the
   *  default package, null when unreadable. */
  static String declaredPackageOf(Path file) {
    String text;
    try (java.io.Reader rd = Files.newBufferedReader(file, StandardCharsets.UTF_8)) {
      char[] buf = new char[MAX_PACKAGE_HEADER_CHARS];
      int n = 0;
      int k;
      while (n < buf.length && (k = rd.read(buf, n, buf.length - n)) > 0) n += k;
      text = new String(buf, 0, n);
    } catch (Throwable t) {
      return null;
    }
    if (!text.isEmpty() && text.charAt(0) == '\uFEFF') text = text.substring(1);
    text = text.replaceAll("(?s)/\\*.*?\\*/", " ").replaceAll("//[^\\n]*", " ");
    java.util.regex.Matcher m = PACKAGE_HEADER.matcher(text);
    if (!m.find()) return "";
    return m.group(1).replaceAll("\\s+", "");
  }

  static boolean isSkippedScanDir(Path dir, Path repoRoot) {
    if (dir.equals(repoRoot)) return false;
    Path name = dir.getFileName();
    if (name == null) return false;
    String n = name.toString();
    return n.startsWith(".") || n.equals("node_modules") || n.equals("target") || n.equals("build");
  }

  /**
   * PVIZ-151 (PASS-51): javac-sourcepath-style source roots for files
   * outside every convention root (flat `src/`, Eclipse projects, plain
   * package trees). A file `<dir>/a/b/X.java` declaring `package a.b;`
   * proves `<dir>` is a source root. Bounded and conservative:
   *   - only files under repoRoot, at most MAX_DERIVED_SCAN_FILES files and
   *     MAX_DERIVED_SCAN_DEPTH levels; hidden, node_modules, target and
   *     build directories are not scanned;
   *   - default-package files never derive a root (default-package types
   *     are not importable; a root for them could only mis-bind names);
   *   - files whose package does not match their directory are skipped;
   *   - at most MAX_DERIVED_ROOTS roots, most-populated first (ties by
   *     path), so the solver set is deterministic.
   */
  static List<Path> derivePackageSourceRoots(Path repoRoot, List<Path> conventionRoots) {
    final Path base = repoRoot.toAbsolutePath().normalize();
    final List<Path> conv = new ArrayList<>();
    for (Path c : conventionRoots) conv.add(c.toAbsolutePath().normalize());
    final TreeMap<String, Integer> counts = new TreeMap<>();
    final List<Path> javaFiles = new ArrayList<>();
    try {
      Files.walkFileTree(base, EnumSet.noneOf(FileVisitOption.class), MAX_DERIVED_SCAN_DEPTH,
          new SimpleFileVisitor<Path>() {
            @Override
            public FileVisitResult preVisitDirectory(Path dir, java.nio.file.attribute.BasicFileAttributes attrs) {
              if (isSkippedScanDir(dir, base)) return FileVisitResult.SKIP_SUBTREE;
              for (Path c : conv) {
                if (dir.startsWith(c)) return FileVisitResult.SKIP_SUBTREE;
              }
              return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFile(Path file, java.nio.file.attribute.BasicFileAttributes attrs) {
              String fn = file.getFileName().toString();
              if (attrs.isRegularFile() && fn.endsWith(".java") && !fn.equals("module-info.java")) {
                javaFiles.add(file);
              }
              return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFileFailed(Path file, IOException exc) {
              return FileVisitResult.CONTINUE;
            }
          });
    } catch (Throwable ignored) {
      Diag.swallowed("Main.visitFileFailed#1", ignored);
    }
    Collections.sort(javaFiles);
    int scanned = 0;
    for (Path f : javaFiles) {
      if (scanned >= MAX_DERIVED_SCAN_FILES) {
        SOLVER_REPORT.derivedScanTruncated = true;
        break;
      }
      scanned++;
      String pkg = declaredPackageOf(f);
      if (pkg == null) continue;
      if (pkg.isEmpty()) {
        SOLVER_REPORT.derivedDefaultPackageFiles++;
        continue;
      }
      String[] segs = pkg.split("\\.");
      Path dir = f.getParent();
      boolean ok = dir != null;
      for (int i = segs.length - 1; ok && i >= 0; i--) {
        if (dir == null || dir.getFileName() == null || !dir.getFileName().toString().equals(segs[i])) {
          ok = false;
        } else {
          dir = dir.getParent();
        }
      }
      if (!ok || dir == null || !dir.startsWith(base)) {
        SOLVER_REPORT.derivedPackagePathMismatches++;
        continue;
      }
      SOLVER_REPORT.derivedFilesMatched++;
      counts.merge(dir.toString(), 1, Integer::sum);
    }
    SOLVER_REPORT.derivedFilesScanned = scanned;
    SOLVER_REPORT.derivedCandidateRoots = counts.size();
    List<Map.Entry<String, Integer>> ranked = new ArrayList<>(counts.entrySet());
    ranked.sort((x, y) -> {
      int c = Integer.compare(y.getValue(), x.getValue());
      return c != 0 ? c : x.getKey().compareTo(y.getKey());
    });
    if (ranked.size() > MAX_DERIVED_ROOTS) {
      SOLVER_REPORT.derivedRootsTruncated = true;
      ranked = new ArrayList<>(ranked.subList(0, MAX_DERIVED_ROOTS));
    }
    ranked.sort(Map.Entry.comparingByKey());
    List<Path> out = new ArrayList<>();
    for (Map.Entry<String, Integer> e : ranked) {
      Path p = Paths.get(e.getKey());
      out.add(p);
      SOLVER_REPORT.derivedRoots.add(relRoot(base, p));
      SOLVER_REPORT.derivedRootFiles.add(e.getValue());
    }
    return out;
  }
}