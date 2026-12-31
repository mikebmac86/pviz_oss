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

/** Helpers shared by Main and FileVisitor: JSON writers, size limits, import records, the solver report. */
final class Support {

  static String jsonEscape(String s) {
    if (s == null) return "null";
    StringBuilder b = new StringBuilder();
    b.append("\"");
    for (int i = 0; i < s.length(); i++) {
      char c = s.charAt(i);
      switch (c) {
        case '\\': b.append("\\\\"); break;
        case '"': b.append("\\\""); break;
        case '\n': b.append("\\n"); break;
        case '\r': b.append("\\r"); break;
        case '\t': b.append("\\t"); break;
        default:
          if (c < 32) b.append(String.format("\\u%04x", (int) c));
          else b.append(c);
      }
    }
    b.append("\"");
    return b.toString();
  }

  static String jsonBool(boolean v) {
    return v ? "true" : "false";
  }

  static String jsonArrayStrings(Collection<String> items) {
    StringBuilder b = new StringBuilder();
    b.append("[");
    boolean first = true;
    if (items != null) {
      for (String s : items) {
        if (s == null || s.isEmpty()) continue;
        if (!first) b.append(",");
        first = false;
        b.append(jsonEscape(s));
      }
    }
    b.append("]");
    return b.toString();
  }

  static String jsonArrayNullableStrings(Collection<String> items) {
    StringBuilder b = new StringBuilder();
    b.append("[");
    boolean first = true;
    if (items != null) {
      for (String s : items) {
        if (!first) b.append(",");
        first = false;
        b.append(s == null || s.isEmpty() ? "null" : jsonEscape(s));
      }
    }
    b.append("]");
    return b.toString();
  }

  static String jsonArrayObjects(Collection<String> objectJsons) {
    StringBuilder b = new StringBuilder();
    b.append("[");
    boolean first = true;
    if (objectJsons != null) {
      for (String o : objectJsons) {
        if (o == null || o.isEmpty()) continue;
        if (!first) b.append(",");
        first = false;
        b.append(o);
      }
    }
    b.append("]");
    return b.toString();
  }

  static List<String> boundedList(Collection<String> items) {
    List<String> out = new ArrayList<>();
    for (String s : items) {
      if (out.size() >= MAX_REJECTED_BINDINGS_PER_FILE) break;
      out.add(s);
    }
    return out;
  }

  static String jsonStringOrNull(String s) {
    return (s == null) ? "null" : jsonEscape(s);
  }

  // FW-08/FW-09/FW-10 (pass F02): bounds of the registration-evidence facts.
  static final int MAX_CALL_ARGS = 6;

  static final int MAX_ARG_TEXT = 256;

  static final int MAX_ANNOTATION_MEMBERS = 16;

  static final int MAX_ARRAY_ITEMS = 16;

  static String bound(String s) {
    if (s == null) return "";
    return s.length() <= MAX_ARG_TEXT ? s : s.substring(0, MAX_ARG_TEXT);
  }

  static int[] posOf(Node n) {
    if (n == null || !n.getBegin().isPresent()) return null;
    return new int[] { n.getBegin().get().line, n.getBegin().get().column };
  }

  static Expression unwrapExpr(Expression e) {
    Expression x = e;
    while (x != null && (x.isEnclosedExpr() || x.isCastExpr())) {
      x = x.isEnclosedExpr() ? x.asEnclosedExpr().getInner() : x.asCastExpr().getExpression();
    }
    return x;
  }

  static String memberValueJson(Expression raw, int depth) {
    Expression e = unwrapExpr(raw);
    if (e.isStringLiteralExpr()) {
      String v = e.asStringLiteralExpr().asString();
      return "{\"kind\":\"string\",\"value\":" + jsonEscape(bound(v)) + (v.length() > MAX_ARG_TEXT ? ",\"truncated\":true" : "") + "}";
    }
    if (e.isIntegerLiteralExpr() || e.isLongLiteralExpr() || e.isDoubleLiteralExpr()) {
      return "{\"kind\":\"number\",\"value\":" + jsonEscape(e.toString()) + "}";
    }
    if (e.isBooleanLiteralExpr()) return "{\"kind\":\"bool\",\"value\":" + jsonEscape(e.toString()) + "}";
    if (e.isCharLiteralExpr()) return "{\"kind\":\"char\",\"value\":" + jsonEscape(e.asCharLiteralExpr().getValue()) + "}";
    if (e.isNameExpr() || e.isFieldAccessExpr()) return "{\"kind\":\"name\",\"value\":" + jsonEscape(bound(e.toString())) + "}";
    if (e.isClassExpr()) return "{\"kind\":\"class\",\"value\":" + jsonEscape(e.asClassExpr().getType().asString()) + "}";
    if (e.isAnnotationExpr()) return "{\"kind\":\"annotation\",\"value\":" + jsonEscape(e.asAnnotationExpr().getNameAsString()) + "}";
    if (e.isArrayInitializerExpr() && depth == 0) {
      List<String> items = new ArrayList<>();
      for (Expression x : e.asArrayInitializerExpr().getValues()) {
        if (items.size() >= MAX_ARRAY_ITEMS) break;
        items.add(memberValueJson(x, depth + 1));
      }
      return "{\"kind\":\"array\",\"items\":[" + String.join(",", items) + "]"
          + (e.asArrayInitializerExpr().getValues().size() > MAX_ARRAY_ITEMS ? ",\"truncated\":true" : "") + "}";
    }
    if (e.isBinaryExpr() && e.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS) {
      String[] c = staticConcat(e);
      if (c != null) return "{\"kind\":\"concat\",\"value\":" + jsonEscape(bound(c[0])) + ("1".equals(c[1]) ? ",\"partial\":true" : "") + "}";
    }
    return "{\"kind\":\"other\",\"value\":" + jsonEscape(bound(e.toString())) + "}";
  }

  static String[] staticConcat(Expression raw) {
    Expression x = unwrapExpr(raw);
    if (x.isStringLiteralExpr()) return new String[] { x.asStringLiteralExpr().asString(), "0" };
    if (x.isBinaryExpr() && x.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS) {
      String[] l = staticConcat(x.asBinaryExpr().getLeft());
      String[] r = staticConcat(x.asBinaryExpr().getRight());
      if (l == null && r == null) return null;
      if (l == null) l = new String[] { "{?}", "1" };
      if (r == null) r = new String[] { "{?}", "1" };
      return new String[] { l[0] + r[0], ("1".equals(l[1]) || "1".equals(r[1])) ? "1" : "0" };
    }
    return null;
  }

  static class ImportInfo {
    final String target;
    final boolean isWildcard;
    final boolean isStatic;

    ImportInfo(String target, boolean isWildcard, boolean isStatic) {
      this.target = target;
      this.isWildcard = isWildcard;
      this.isStatic = isStatic;
    }

    String toJson() {
      return "{"
        + "\"target\":" + jsonStringOrNull(target) + ","
        + "\"is_wildcard\":" + jsonBool(isWildcard) + ","
        + "\"is_static\":" + jsonBool(isStatic)
        + "}";
    }
  }

  static class SolverReport {
    boolean enabled = false;
    boolean reflection = false;
    String rootPath = null;
    final List<String> conventionRoots = new ArrayList<>();
    final List<String> derivedRoots = new ArrayList<>();
    final List<Integer> derivedRootFiles = new ArrayList<>();
    int derivedFilesScanned = 0;
    int derivedFilesMatched = 0;
    int derivedDefaultPackageFiles = 0;
    int derivedPackagePathMismatches = 0;
    int derivedCandidateRoots = 0;
    boolean derivedRootsTruncated = false;
    boolean derivedScanTruncated = false;
    int classpathEntries = 0;
    int filesParsed = 0;
    int importContradictionsRejected = 0;

    String toJson() {
      List<String> derived = new ArrayList<>();
      for (int i = 0; i < derivedRoots.size(); i++) {
        derived.add("{\"root\":" + jsonEscape(derivedRoots.get(i)) + ",\"files\":" + derivedRootFiles.get(i) + "}");
      }
      StringBuilder o = new StringBuilder();
      o.append("{");
      o.append("\"schema_version\":\"java_type_solver@v1\",");
      o.append("\"enabled\":").append(jsonBool(enabled)).append(",");
      o.append("\"reflection_solver\":").append(jsonBool(reflection)).append(",");
      o.append("\"convention_source_roots\":").append(jsonArrayStrings(conventionRoots)).append(",");
      o.append("\"derived_source_roots\":").append(jsonArrayObjects(derived)).append(",");
      o.append("\"source_roots_total\":").append(conventionRoots.size() + derivedRoots.size()).append(",");
      o.append("\"derived_scan\":{");
      o.append("\"files_scanned\":").append(derivedFilesScanned).append(",");
      o.append("\"files_matched\":").append(derivedFilesMatched).append(",");
      o.append("\"default_package_files\":").append(derivedDefaultPackageFiles).append(",");
      o.append("\"package_path_mismatches\":").append(derivedPackagePathMismatches).append(",");
      o.append("\"candidate_roots\":").append(derivedCandidateRoots).append(",");
      o.append("\"roots_truncated\":").append(jsonBool(derivedRootsTruncated)).append(",");
      o.append("\"scan_truncated\":").append(jsonBool(derivedScanTruncated)).append(",");
      o.append("\"max_roots\":").append(MAX_DERIVED_ROOTS).append(",");
      o.append("\"max_files\":").append(MAX_DERIVED_SCAN_FILES);
      o.append("},");
      o.append("\"classpath_entries\":").append(classpathEntries).append(",");
      o.append("\"files_parsed\":").append(filesParsed).append(",");
      o.append("\"import_contradictions_rejected\":").append(importContradictionsRejected).append(",");
      o.append("\"swallowed\":").append(Diag.toJson());
      o.append("}");
      return o.toString();
    }
  }

  static final SolverReport SOLVER_REPORT = new SolverReport();

  static final int MAX_DERIVED_ROOTS = 64;

  static final int MAX_DERIVED_SCAN_FILES = 20000;

  static final int MAX_REJECTED_BINDINGS_PER_FILE = 32;

  // PVIZ-047 (PASS-33) type-scope helpers.
  static boolean isAnonBodyMember(ObjectCreationExpr oce, Node child) {
    if (!oce.getAnonymousClassBody().isPresent()) return false;
    for (BodyDeclaration<?> b : oce.getAnonymousClassBody().get()) {
      if (b == child) return true;
    }
    return false;
  }

  static boolean isEnumConstantBodyMember(EnumConstantDeclaration ecd, Node child) {
    for (BodyDeclaration<?> b : ecd.getClassBody()) {
      if (b == child) return true;
    }
    return false;
  }

  static boolean isLocalTypeDecl(Node n) {
    Node p = n.getParentNode().orElse(null);
    return p instanceof LocalClassDeclarationStmt || p instanceof LocalRecordDeclarationStmt;
  }

  static Node enclosingTypeScope(Node n) {
    if (n == null) return null;
    Node child = n;
    Node cur = n.getParentNode().orElse(null);
    while (cur != null) {
      if (cur instanceof TypeDeclaration) return cur;
      if (cur instanceof ObjectCreationExpr && isAnonBodyMember((ObjectCreationExpr) cur, child)) return cur;
      if (cur instanceof EnumConstantDeclaration && isEnumConstantBodyMember((EnumConstantDeclaration) cur, child)) return cur;
      child = cur;
      cur = cur.getParentNode().orElse(null);
    }
    return null;
  }

}
