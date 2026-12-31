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
import static com.pviz.javaparsercli.Support.*;

/**
 * Collects every fact of one parsed file (declarations, calls, annotations, receiver bindings, module info, ...)
 * as JSON fragments while it walks the compilation unit. Moved verbatim out of Main.parseOneFileToJson, where it
 * was an anonymous class; the collections below were that method's captured locals and keep their names.
 */
final class FileVisitor extends VoidVisitorAdapter<Void> {
  private final CompilationUnit cu;
  private final String pkg;
  private final List<ImportInfo> imports;
  private final CombinedTypeSolver typeSolver;

  // PVIZ-152 (PASS-51): simple name -> target of every single-type
  // (non-static, non-wildcard) import, for uncontradictedFq.
  final Map<String, String> singleTypeImports = new HashMap<>();

  final TreeSet<String> solverRejectedJson = new TreeSet<>();

  final TreeSet<String> declaredTypes = new TreeSet<>();
  final TreeSet<String> declaredTypesFq = new TreeSet<>();
  // PVIZ-110 (PASS-51): local classes/records, member types nested in
  // them, and types inside anonymous or enum-constant bodies are NOT
  // member types: they are listed here under their synthetic owner
  // identity (scopeIdentity) and never in declared_types(_fq)/exports.
  final TreeSet<String> localDeclaredTypesFq = new TreeSet<>();
  final TreeSet<String> methods = new TreeSet<>();
  final TreeSet<String> fields = new TreeSet<>();
  final TreeSet<String> enumConstants = new TreeSet<>();
  final TreeSet<String> recordComponents = new TreeSet<>();

  // Function-level call-graph evidence (PVIZ-005 PASS-9 / PVIZ-037).
  // Lists, not TreeSets: call sites are not unique by name, and declaration
  // order from a single deterministic AST visitation is already stable.
  final List<String> methodCallsJson = new ArrayList<>();
  // FW-10 (campaign PVIZ-FRAMEWORK-20261020, pass F02): per-declaration
  // annotation facts (types, methods, constructors, fields, parameters).
  final List<String> annotationFactsJson = new ArrayList<>();
  final List<String> methodDeclsJson = new ArrayList<>();
  final List<String> classSupertypesJson = new ArrayList<>();
  // PVIZ-067 (PASS-19): structurally-proven factory/producer evidence --
  // a method or classmethod-equivalent whose body provably constructs and
  // returns exactly one concrete type on every reachable return. See
  // recordProducerEvidence's doc comment for the exact agree-or-drop rules.
  final List<String> producerHintsJson = new ArrayList<>();
  // PVIZ-071 (PASS-21): bounded local receiver-binding evidence -- see
  // recordReceiverBinds's doc comment for the exact agree-or-drop rules.
  final List<String> receiverBindsJson = new ArrayList<>();
  // PVIZ-047 (PASS-33): local/anonymous class owner evidence. Kept in
  // separate lists (NOT method_decls/class_supertypes) so the existing
  // stable-owner consumers (method ownership / dead-code candidates) see
  // exactly the same facts as before; only java_call_graph.py reads these.
  final List<String> localTypesJson = new ArrayList<>();
  final List<String> localMethodDeclsJson = new ArrayList<>();
  // PVIZ-219 (PASS-82): constructor declarations (member AND local/anonymous
  // owners, the latter with owner_kind) -- signature evidence for the
  // `<init>(...)` caller identity of overloaded constructors only; never
  // method_decls (whose consumers model callable members).
  final List<String> constructorDeclsJson = new ArrayList<>();
  // Recorded gap (Lombok): one entry per type that carries a Lombok annotation on itself or on a field:
  // {owner_fq, annotations, fields: [{name, type, is_static, is_final, has_init, annotations}]}. The
  // annotation processor generates accessors, constructors and builders that are in no source file;
  // the call graph derives them from these facts (analyzer/java/java_call_graph.py).
  final List<String> lombokTypesJson = new ArrayList<>();
  // Phase 7 (2026-12-02): `static final String` fields (and interface fields) of the file's member types with
  // their initializer as an argument fact, for URLs built from constants of another type.
  final List<String> stringConstsJson = new ArrayList<>();
  // 2026-12-02: JDK superclasses of this file's classes -> every method name they have (own, inherited, and
  // protected), read by reflection, so an unqualified call can tell a JDK member from an enclosing class's
  final Map<String, Set<String>> jdkTypeMethods = new TreeMap<>();

  private void noteJdkSuper(List<String> fqs) {
    for (String fq : fqs) {
      if (fq == null || !(fq.startsWith("java.") || fq.startsWith("javax.")) || jdkTypeMethods.containsKey(fq)) continue;
      try {
        Class<?> c = Class.forName(fq, false, ClassLoader.getPlatformClassLoader());
        Set<String> names = new TreeSet<>();
        for (Class<?> k = c; k != null; k = k.getSuperclass()) {
          for (java.lang.reflect.Method m : k.getDeclaredMethods()) {
            if (!java.lang.reflect.Modifier.isPrivate(m.getModifiers())) names.add(m.getName());
          }
        }
        for (java.lang.reflect.Method m : c.getMethods()) names.add(m.getName());
        jdkTypeMethods.put(fq, names);
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.noteJdkSuper#1", ignored);
      }
    }
  }
  // nesting guard of constant folding (`A = B + ".."; B = A + ".."` is not a constant)
  private int constFolding = 0;
  final List<String> localClassSupertypesJson = new ArrayList<>();
  // PVIZ-121 (PASS-38): per-type direct superinterface evidence (see
  // recordTypeInterfaces). Separate list: no existing consumer changes.
  final List<String> typeInterfacesJson = new ArrayList<>();

  // PVIZ-047 (PASS-33): synthetic owner segment of every local class
  // ("$<k><Name>") and anonymous class body ("$<k>"), numbered 1-based in
  // pre-order source order per immediately-enclosing type scope (and per
  // simple name for local classes) -- the javac binary-name SHAPE, but a
  // PViz-own structural ordinal (never a line number, and not promised to
  // equal the binary name javac emits).
  final IdentityHashMap<Node, String> localTypeSegment = new IdentityHashMap<>();
  final Set<String> localTypeSimpleNames = new TreeSet<>();
  final TreeSet<String> annotationsRaw = new TreeSet<>();
  final TreeSet<String> annotationsFq = new TreeSet<>();

  final TreeSet<String> refsRaw = new TreeSet<>();
  final TreeSet<String> refsFq = new TreeSet<>();

  final TreeSet<String> constructsRaw = new TreeSet<>();
  final TreeSet<String> constructsFq = new TreeSet<>();

  final TreeSet<String> extendsRaw = new TreeSet<>();
  final TreeSet<String> extendsFq = new TreeSet<>();
  final TreeSet<String> implementsRaw = new TreeSet<>();
  final TreeSet<String> implementsFq = new TreeSet<>();

  final TreeSet<String> moduleRequires = new TreeSet<>();
  final TreeSet<String> moduleExports = new TreeSet<>();
  final TreeSet<String> moduleOpens = new TreeSet<>();
  final TreeSet<String> moduleUses = new TreeSet<>();
  final TreeSet<String> moduleProvides = new TreeSet<>();

  final boolean[] sawModuleInfo = new boolean[] { false };

  FileVisitor(CompilationUnit cu, String pkg, List<ImportInfo> imports, CombinedTypeSolver typeSolver) {
    this.cu = cu;
    this.pkg = pkg;
    this.imports = imports;
    this.typeSolver = typeSolver;
    for (ImportInfo ii : imports) {
      if (ii.isStatic || ii.isWildcard || ii.target == null) continue;
      int dot = ii.target.lastIndexOf('.');
      String simple = dot < 0 ? ii.target : ii.target.substring(dot + 1);
      if (!simple.isEmpty()) singleTypeImports.putIfAbsent(simple, ii.target);
    }
    numberLocalTypes();
  }

  // PVIZ-047 (PASS-33): synthetic owner segment of every local class and anonymous class body (see the comment on
  // localTypeSegment): numbered in pre-order source order per immediately-enclosing type scope.
  private void numberLocalTypes() {
    final IdentityHashMap<Node, Integer> anonCounter = new IdentityHashMap<>();
    final IdentityHashMap<Node, Map<String, Integer>> localCounter = new IdentityHashMap<>();
    cu.walk(Node.TreeTraversal.PREORDER, node -> {
      if (node instanceof ObjectCreationExpr
          && ((ObjectCreationExpr) node).getAnonymousClassBody().isPresent()) {
        Node scope = enclosingTypeScope(node);
        if (scope == null) return;
        int k = anonCounter.merge(scope, 1, Integer::sum);
        localTypeSegment.put(node, "$" + k);
      } else if (node instanceof TypeDeclaration && isLocalTypeDecl(node)) {
        String name = ((TypeDeclaration<?>) node).getNameAsString();
        localTypeSimpleNames.add(name);
        Node scope = enclosingTypeScope(node);
        if (scope == null) return;
        int k = localCounter.computeIfAbsent(scope, s -> new HashMap<>()).merge(name, 1, Integer::sum);
        localTypeSegment.put(node, "$" + k + name);
      }
    });
  }


  private String qualifyTypeName(String localOrNested) {
    if (pkg == null || pkg.isEmpty()) return localOrNested;
    if (localOrNested == null || localOrNested.isEmpty()) return localOrNested;
    return pkg + "." + localOrNested;
  }

  private String qualName(TypeDeclaration<?> n) {
    Deque<String> parts = new ArrayDeque<>();
    Node cur = n;
    while (cur != null) {
      if (cur instanceof TypeDeclaration) {
        parts.addFirst(((TypeDeclaration<?>) cur).getNameAsString());
      }
      cur = cur.getParentNode().orElse(null);
    }
    return String.join(".", parts);
  }

  private void addTypeDecl(TypeDeclaration<?> n) {
    if (!isStableTypePath(n)) {
      String[] ident = scopeIdentity(n);
      if (ident != null && ident[0] != null && !ident[0].isEmpty()) localDeclaredTypesFq.add(ident[0]);
      return;
    }
    String qn = qualName(n);
    if (qn != null && !qn.isEmpty()) {
      declaredTypes.add(qn);
      declaredTypesFq.add(qualifyTypeName(qn));
    }
  }

  /**
   * True iff every TypeDeclaration on the path from `t` up to the
   * CompilationUnit root is itself a direct member of another
   * TypeDeclaration (or of the CompilationUnit). False for a local class
   * (whose parent is a BlockStmt/Statement) or an anonymous class body
   * (whose parent is an ObjectCreationExpr) -- those have no durable,
   * collision-safe fully-qualified name, so call-graph caller/callee
   * identity must not be anchored to them (false edges are worse than
   * missing edges).
   */
  private boolean isStableTypePath(TypeDeclaration<?> t) {
    Node cur = t;
    while (cur != null) {
      Optional<Node> parentOpt = cur.getParentNode();
      if (!parentOpt.isPresent()) return true;
      Node p = parentOpt.get();
      if (p instanceof CompilationUnit) return true;
      if (p instanceof TypeDeclaration) {
        cur = p;
        continue;
      }
      return false;
    }
    return true;
  }

  /**
   * Fully-qualified, call-graph-safe owner name of the TypeDeclaration
   * directly enclosing `callable` (a method or constructor), or null if
   * `callable` lives in an anonymous class, local class, lambda, or any
   * other context without a durable owner identity.
   */
  private String stableOwnerFqOf(CallableDeclaration<?> callable) {
    Optional<Node> parentOpt = callable.getParentNode();
    if (!parentOpt.isPresent() || !(parentOpt.get() instanceof TypeDeclaration)) {
      return null;
    }
    TypeDeclaration<?> owner = (TypeDeclaration<?>) parentOpt.get();
    if (!isStableTypePath(owner)) return null;
    String qn = qualName(owner);
    if (qn == null || qn.isEmpty()) return null;
    return qualifyTypeName(qn);
  }

  // PVIZ-047 (PASS-33): owner identity of any type scope -- a
  // TypeDeclaration or an anonymous ObjectCreationExpr body. Returns
  // {owner_fq, owner_kind, lexical_enclosing_fq} or null when no exact
  // identity exists. owner_kind: "member" (the pre-existing durable
  // fq), "local" (named local class/record: <enclosing>$<k><Name>),
  // "anonymous" (<enclosing>$<k>), "local_member" (a member type nested
  // inside a local/anonymous/enum-constant body: <synthetic>.<Name>),
  // "enum_constant" (PVIZ-112, PASS-51: the class body of enum constant
  // X of enum E: <E>$X -- an implicit anonymous subclass of E; constant
  // names are unique per enum, so no ordinal is needed).
  private final IdentityHashMap<Node, String[]> scopeIdentityCache = new IdentityHashMap<>();

  /** The Lombok annotations this file can name: `lombok.X` written out, or `X` with `import lombok.X;`
   *  / `import lombok.*;`. An annotation of the same simple name from another package is not Lombok. */
  private static final Set<String> LOMBOK_ANNOTATIONS = new HashSet<>(java.util.Arrays.asList(
      "Getter", "Setter", "Data", "Value", "Builder", "NoArgsConstructor", "AllArgsConstructor",
      "RequiredArgsConstructor", "NonNull"));

  /** `Getter`, `Getter:NONE` (AccessLevel.NONE: nothing is generated), `Builder:custom` (renamed builder
   *  members), or null when the annotation is not one of Lombok's. */
  private String lombokAnnotation(AnnotationExpr a) {
    String raw = a.getNameAsString();
    String simple = raw.startsWith("lombok.") ? raw.substring("lombok.".length()) : raw;
    if (!LOMBOK_ANNOTATIONS.contains(simple)) return null;
    if (!raw.startsWith("lombok.")) {
      boolean imported = false;
      Optional<CompilationUnit> cu = a.findCompilationUnit();
      if (cu.isPresent()) {
        for (ImportDeclaration imp : cu.get().getImports()) {
          if (imp.isStatic()) continue;
          String nm = imp.getNameAsString();
          if (imp.isAsterisk() ? nm.equals("lombok") : nm.equals("lombok." + simple)) {
            imported = true;
            break;
          }
        }
      }
      if (!imported) return null;
    }
    String text = a.toString();
    if (text.contains("AccessLevel.NONE")) return simple + ":NONE";
    if ("Builder".equals(simple) && (text.contains("builderMethodName") || text.contains("builderClassName")
        || text.contains("buildMethodName") || text.contains("setterPrefix"))) {
      return simple + ":custom";
    }
    return simple;
  }

  private void recordLombokType(TypeDeclaration<?> n) {
    String[] ident = scopeIdentity(n);
    if (ident == null || ident[0] == null || ident[0].isEmpty() || !"member".equals(ident[1])) return;
    List<String> typeAnns = new ArrayList<>();
    for (AnnotationExpr a : n.getAnnotations()) {
      String l = lombokAnnotation(a);
      if (l != null) typeAnns.add(l);
    }
    boolean any = !typeAnns.isEmpty();
    List<String> fieldsJson = new ArrayList<>();
    for (FieldDeclaration fd : n.getFields()) {
      List<String> anns = new ArrayList<>();
      for (AnnotationExpr a : fd.getAnnotations()) {
        String l = lombokAnnotation(a);
        if (l != null) anns.add(l);
      }
      if (!anns.isEmpty()) any = true;
      for (VariableDeclarator v : fd.getVariables()) {
        StringBuilder f = new StringBuilder("{");
        f.append("\"name\":").append(jsonEscape(v.getNameAsString())).append(",");
        f.append("\"type\":").append(jsonEscape(v.getType().asString())).append(",");
        f.append("\"is_static\":").append(jsonBool(fd.isStatic())).append(",");
        f.append("\"is_final\":").append(jsonBool(fd.isFinal())).append(",");
        f.append("\"has_init\":").append(jsonBool(v.getInitializer().isPresent())).append(",");
        f.append("\"annotations\":").append(jsonArrayStrings(anns));
        f.append("}");
        fieldsJson.add(f.toString());
      }
    }
    if (!any) return;
    StringBuilder o = new StringBuilder("{");
    o.append("\"owner_fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"simple_name\":").append(jsonEscape(n.getNameAsString())).append(",");
    o.append("\"annotations\":").append(jsonArrayStrings(typeAnns)).append(",");
    o.append("\"fields\":[").append(String.join(",", fieldsJson)).append("]");
    o.append("}");
    lombokTypesJson.add(o.toString());
  }

  private String[] scopeIdentity(Node scope) {
    if (scope == null) return null;
    if (scopeIdentityCache.containsKey(scope)) return scopeIdentityCache.get(scope);
    String[] r = computeScopeIdentity(scope);
    scopeIdentityCache.put(scope, r);
    return r;
  }

  private String[] computeScopeIdentity(Node scope) {
    if (scope instanceof TypeDeclaration) {
      TypeDeclaration<?> t = (TypeDeclaration<?>) scope;
      if (isStableTypePath(t)) {
        String fq = qualifyTypeName(qualName(t));
        if (fq == null || fq.isEmpty()) return null;
        return new String[] { fq, "member", "" };
      }
      String[] encl = scopeIdentity(enclosingTypeScope(t));
      if (encl == null) return null;
      String seg = localTypeSegment.get(t);
      if (seg != null) return new String[] { encl[0] + seg, "local", encl[0] };
      if (t.getParentNode().orElse(null) instanceof TypeDeclaration
          || t.getParentNode().orElse(null) instanceof ObjectCreationExpr
          || t.getParentNode().orElse(null) instanceof EnumConstantDeclaration) {
        return new String[] { encl[0] + "." + t.getNameAsString(), "local_member", encl[0] };
      }
      return null;
    }
    if (scope instanceof ObjectCreationExpr) {
      String seg = localTypeSegment.get(scope);
      if (seg == null) return null;
      String[] encl = scopeIdentity(enclosingTypeScope(scope));
      if (encl == null) return null;
      return new String[] { encl[0] + seg, "anonymous", encl[0] };
    }
    if (scope instanceof EnumConstantDeclaration) {
      Node e = scope.getParentNode().orElse(null);
      if (!(e instanceof EnumDeclaration)) return null;
      String[] encl = scopeIdentity(e);
      if (encl == null) return null;
      String name = ((EnumConstantDeclaration) scope).getNameAsString();
      if (name == null || name.isEmpty()) return null;
      return new String[] { encl[0] + "$" + name, "enum_constant", encl[0] };
    }
    return null; // unknown scope
  }

  /** Name of the nearest callable lexically enclosing a local/anonymous scope (metadata only). */
  private String lexicalEnclosingCallableName(Node scope) {
    Optional<CallableDeclaration> c = scope.findAncestor(CallableDeclaration.class);
    if (!c.isPresent()) return null;
    return (c.get() instanceof ConstructorDeclaration) ? "<init>" : c.get().getNameAsString();
  }

  /** PVIZ-191 (PASS-74): paramTypesOf the callable named by
   *  lexicalEnclosingCallableName, or null. */
  private List<String> lexicalEnclosingCallableParamTypes(Node scope) {
    Optional<CallableDeclaration> c = scope.findAncestor(CallableDeclaration.class);
    if (!c.isPresent()) return null;
    try {
      return paramTypesOf((CallableDeclaration<?>) c.get());
    } catch (Throwable ignored) {
      return null;
    }
  }

  private List<String> paramTypesOf(CallableDeclaration<?> n) {
    List<String> out = new ArrayList<>();
    for (Parameter p : n.getParameters()) {
      String t = p.getType().asString();
      out.add(p.isVarArgs() ? t + "..." : t);
    }
    return out;
  }

  /** PVIZ-219 (PASS-82): the written signature in the Python
   *  java_signature spelling (type arguments, annotations and
   *  whitespace dropped). */
  private String writtenSignatureKey(CallableDeclaration<?> n) {
    StringBuilder b = new StringBuilder();
    b.append(n instanceof ConstructorDeclaration ? "<init>" : n.getNameAsString()).append("(");
    boolean first = true;
    for (Parameter p : n.getParameters()) {
      if (!first) b.append(",");
      first = false;
      String t = p.getType().asString().replaceAll("@[\\w.$]+(\\([^()]*\\))?", " ");
      int depth = 0;
      for (char ch : t.toCharArray()) {
        if (ch == '<') depth++;
        else if (ch == '>') depth--;
        else if (depth == 0 && !Character.isWhitespace(ch)) b.append(ch);
      }
      if (p.isVarArgs()) b.append("...");
    }
    return b.append(")").toString();
  }

  final IdentityHashMap<Node, Boolean> signatureCollisionMemo = new IdentityHashMap<>();

  /** PVIZ-219 (PASS-82): true when another callable of the same owner
   *  body has exactly the same written signature (e.g. `m(T)` next to
   *  `<T> m(T)`): only then does the solver-fq signature disambiguate. */
  private boolean writtenSignatureCollides(CallableDeclaration<?> n) {
    Boolean memo = signatureCollisionMemo.get(n);
    if (memo != null) return memo;
    boolean hit = false;
    try {
      Node parent = n.getParentNode().orElse(null);
      if (parent != null) {
        String key = writtenSignatureKey(n);
        for (Node sib : parent.getChildNodes()) {
          if (sib != n && sib instanceof CallableDeclaration
              && key.equals(writtenSignatureKey((CallableDeclaration<?>) sib))) {
            hit = true;
            break;
          }
        }
      }
    } catch (Throwable ignored) {
      hit = false;
    }
    signatureCollisionMemo.put(n, hit);
    return hit;
  }

  /** PVIZ-219 (PASS-82): per-parameter solver identity -- a primitive
   *  name, a type variable in scope as written, or the uncontradicted
   *  solver fq of a class/interface type, plus `[]` per dimension and
   *  `...` for varargs; null where unknown (never guessed). */
  private List<String> paramTypesFqOf(CallableDeclaration<?> n) {
    Set<String> tps = new HashSet<>(typeParamsInScope(n));
    List<String> out = new ArrayList<>();
    for (Parameter p : n.getParameters()) {
      String fq = null;
      try {
        Type t = p.getType();
        int dims = 0;
        while (t.isArrayType()) {
          t = t.asArrayType().getComponentType();
          dims++;
        }
        String base = null;
        if (t.isPrimitiveType()) {
          base = t.asPrimitiveType().asString();
        } else if (t.isClassOrInterfaceType()) {
          ClassOrInterfaceType ct = t.asClassOrInterfaceType();
          if (!ct.getScope().isPresent() && tps.contains(ct.getNameAsString())) {
            base = ct.getNameAsString();
          } else {
            base = solvedTypeFq(ct, "param_type");
          }
        }
        if (base != null && !base.isEmpty()) {
          StringBuilder b = new StringBuilder(base);
          for (int i = 0; i < dims; i++) b.append("[]");
          if (p.isVarArgs()) b.append("...");
          fq = b.toString();
        }
      } catch (Throwable ignored) {
        fq = null;
      }
      out.add(fq);
    }
    return out;
  }

  /** `,"<key>":[...]` of paramTypesFqOf(n) when n's written signature
   *  collides, else "" (field omitted). */
  private String collidingParamTypesFqField(CallableDeclaration<?> n, String key) {
    if (!writtenSignatureCollides(n)) return "";
    try {
      return ",\"" + key + "\":" + jsonArrayNullableStrings(paramTypesFqOf(n));
    } catch (Throwable ignored) {
      return "";
    }
  }

  /** PVIZ-219 (PASS-82): one constructor_decls entry (see the list). */
  private void recordConstructorDecl(ConstructorDeclaration n) {
    Node parent = n.getParentNode().orElse(null);
    if (!(parent instanceof TypeDeclaration) && !(parent instanceof ObjectCreationExpr)
        && !(parent instanceof EnumConstantDeclaration)) return;
    String[] ident = scopeIdentity(parent);
    if (ident == null || ident[0] == null || ident[0].isEmpty()) return;
    int paramCount = n.getParameters().size();
    boolean isVarArgs = paramCount > 0 && n.getParameter(paramCount - 1).isVarArgs();
    boolean isPrivate = false;
    try {
      isPrivate = n.getModifiers().stream().anyMatch(m -> m.getKeyword() == Modifier.Keyword.PRIVATE);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordConstructorDecl#1", ignored);
    }
    List<String> typeParams = new ArrayList<>();
    try {
      typeParams = typeParamsInScope(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordConstructorDecl#2", ignored);
    }
    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"owner_fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"name\":\"<init>\",");
    o.append("\"param_count\":").append(paramCount).append(",");
    o.append("\"is_vararg\":").append(jsonBool(isVarArgs)).append(",");
    o.append("\"is_private\":").append(jsonBool(isPrivate)).append(",");
    o.append("\"param_types\":").append(jsonArrayStrings(paramTypesOf(n))).append(",");
    if (!"member".equals(ident[1])) {
      o.append("\"owner_kind\":").append(jsonEscape(ident[1])).append(",");
      o.append("\"lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
    }
    o.append("\"type_params\":").append(jsonArrayStrings(typeParams));
    o.append(collidingParamTypesFqField(n, "param_types_fq"));
    o.append("}");
    constructorDeclsJson.add(o.toString());
  }

  /**
   * PVIZ-152 (PASS-51): JavaParser binds a simple name whose single-type
   * import it cannot resolve (an external library type) to a same-package
   * type of that simple name. A single-type import shadows same-package
   * types (JLS 6.4.1), so that binding is contradicted by the source and
   * is dropped (null): every *_fq list then falls back to raw-name
   * evidence. Only exactly that pattern is rejected -- a binding to an
   * enclosing member type (which legitimately shadows the import) or to
   * the imported type itself is kept.
   */
  private String uncontradictedFq(ClassOrInterfaceType ct, String fq, String context) {
    if (fq == null || fq.isEmpty() || ct == null) return fq;
    String written;
    try {
      written = ct.getNameWithScope();
    } catch (Throwable t) {
      return fq;
    }
    return uncontradictedFq(written, fq, context);
  }

  private String uncontradictedFq(String written, String fq, String context) {
    if (fq == null || fq.isEmpty()) return fq;
    if (written == null || written.isEmpty()) return fq;
    int dot = written.indexOf('.');
    String first = dot < 0 ? written : written.substring(0, dot);
    String rest = dot < 0 ? "" : written.substring(dot);
    String imported = singleTypeImports.get(first);
    if (imported == null || fq.equals(imported + rest)) return fq;
    String samePkg = (pkg == null || pkg.isEmpty()) ? written : pkg + "." + written;
    if (!fq.equals(samePkg)) return fq;
    String rec = "{\"context\":" + jsonEscape(context)
        + ",\"written\":" + jsonEscape(written)
        + ",\"solver_fq\":" + jsonEscape(fq)
        + ",\"import\":" + jsonEscape(imported) + "}";
    if (solverRejectedJson.add(rec)) SOLVER_REPORT.importContradictionsRejected++;
    return null;
  }

  /**
   * PVIZ-110 (PASS-51): the solver names a local class L in Outer.m()
   * `pkg.Outer.L` -- a member-looking fq. A declaration whose AST is a
   * non-member type of THIS compilation unit is reported under its
   * synthetic identity (scopeIdentity) instead; one that cannot be
   * mapped is dropped (null).
   */
  private String declFq(com.github.javaparser.resolution.declarations.ResolvedReferenceTypeDeclaration d) {
    String fq = d.getQualifiedName();
    try {
      Optional<Node> ast = d.toAst();
      if (ast.isPresent() && ast.get() instanceof TypeDeclaration
          && !isStableTypePath((TypeDeclaration<?>) ast.get())) {
        String[] ident = scopeIdentity(ast.get());
        return (ident == null || ident[0] == null || ident[0].isEmpty()) ? null : ident[0];
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.declFq#1", ignored);
    }
    return fq;
  }

  /** Solver fq of a written class/interface type, or null (unsolved or
   *  contradicted by a single-type import; see uncontradictedFq). */
  private String solvedTypeFq(ClassOrInterfaceType ct, String context) {
    if (ct == null) return null;
    try {
      ResolvedType rt = ct.resolve();
      if (rt != null && rt.isReferenceType()) {
        ResolvedReferenceType rrt = rt.asReferenceType();
        if (rrt.getTypeDeclaration().isPresent()) {
          return uncontradictedFq(ct, declFq(rrt.getTypeDeclaration().get()), context);
        }
      }
    } catch (UnsolvedSymbolException ignored) {
      Diag.swallowed("FileVisitor.solvedTypeFq#1", ignored);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.solvedTypeFq#2", ignored);
    }
    return null;
  }

  private void recordLocalTypeEvidence(Node scope) {
    String[] ident = scopeIdentity(scope);
    if (ident == null || "member".equals(ident[1])) return;
    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"owner_kind\":").append(jsonEscape(ident[1])).append(",");
    o.append("\"lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
    String simple = null;
    String qualnameFq = null;
    if (scope instanceof TypeDeclaration) {
      simple = ((TypeDeclaration<?>) scope).getNameAsString();
      qualnameFq = qualifyTypeName(qualName((TypeDeclaration<?>) scope));
    } else if (scope instanceof EnumConstantDeclaration) {
      simple = ((EnumConstantDeclaration) scope).getNameAsString();
    }
    o.append("\"simple_name\":").append(jsonStringOrNull(simple)).append(",");
    o.append("\"qualname_fq\":").append(jsonStringOrNull(qualnameFq)).append(",");
    o.append("\"lexical_enclosing_callable\":").append(jsonStringOrNull(lexicalEnclosingCallableName(scope)));
    // PVIZ-191 (PASS-74): the enclosing callable's written parameter
    // types (paramTypesOf form), so overloads get distinct local scopes.
    List<String> enclParams = lexicalEnclosingCallableParamTypes(scope);
    if (enclParams != null) {
      o.append(",\"lexical_enclosing_callable_param_types\":").append(jsonArrayStrings(enclParams));
    }
    // PVIZ-238 (PASS-92): the enclosing callable's solver-fq signature
    // when its written one collides (the caller_param_types_fq rule),
    // so local-name scopes key by the callable's final member name.
    try {
      Optional<CallableDeclaration> encl = scope.findAncestor(CallableDeclaration.class);
      if (encl.isPresent()) {
        o.append(collidingParamTypesFqField((CallableDeclaration<?>) encl.get(), "lexical_enclosing_callable_param_types_fq"));
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordLocalTypeEvidence#1", ignored);
    }
    o.append("}");
    localTypesJson.add(o.toString());
  }

  private void recordLocalClassSupertype(Node scope, List<String> extFq, List<String> extRaw, String creationKind) {
    recordLocalClassSupertype(scope, extFq, extRaw, creationKind, null);
  }

  // creationFq (PVIZ-132, PASS-43): the type solver's answer for an
  // anonymous body's creation type (class or interface); omitted when
  // unsolved.
  private void recordLocalClassSupertype(
      Node scope, List<String> extFq, List<String> extRaw, String creationKind, String creationFq) {
    String[] ident = scopeIdentity(scope);
    if (ident == null || "member".equals(ident[1])) return;
    boolean shadowed = false;
    for (String raw : extRaw) {
      String first = raw.split("[.<]", 2)[0].trim();
      if (localTypeSimpleNames.contains(first)) shadowed = true;
    }
    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"owner_fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"owner_kind\":").append(jsonEscape(ident[1])).append(",");
    o.append("\"lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
    o.append("\"extends_fq\":").append(jsonArrayStrings(extFq)).append(",");
    noteJdkSuper(extFq);
    o.append("\"extends_raw\":").append(jsonArrayStrings(extRaw)).append(",");
    o.append("\"creation_kind\":").append(jsonStringOrNull(creationKind)).append(",");
    if (creationFq != null) {
      o.append("\"creation_fq\":").append(jsonEscape(creationFq)).append(",");
      noteJdkSuper(java.util.Collections.singletonList(creationFq));
    }
    o.append("\"shadowed_by_local_type\":").append(jsonBool(shadowed));
    o.append("}");
    localClassSupertypesJson.add(o.toString());
  }

  // PVIZ-121 (PASS-38): one entry per class/interface/enum/record with an
  // exact (member or local) owner identity:
  //   {owner_fq, owner_kind, type_kind, superinterfaces: [{raw, fq}]}
  // superinterfaces is the `extends` clause of an interface and the
  // `implements` clause of anything else (possibly empty -- an entry with
  // no superinterfaces is positive evidence that there are none). fq is
  // null when the type solver cannot resolve the name.
  private void recordTypeInterfaces(TypeDeclaration<?> t, NodeList<ClassOrInterfaceType> supers, String typeKind) {
    String[] ident = scopeIdentity(t);
    if (ident == null) return;
    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"owner_fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"owner_kind\":").append(jsonEscape(ident[1])).append(",");
    o.append("\"type_kind\":").append(jsonEscape(typeKind)).append(",");
    o.append("\"superinterfaces\":[");
    boolean first = true;
    for (ClassOrInterfaceType s : supers) {
      if (s == null) continue;
      String fq = solvedTypeFq(s, "superinterface");
      if (!first) o.append(",");
      first = false;
      o.append("{\"raw\":").append(jsonEscape(s.asString()))
          .append(",\"fq\":").append(jsonStringOrNull(fq)).append("}");
    }
    o.append("]}");
    typeInterfacesJson.add(o.toString());
  }

  /**
   * PVIZ-134 (PASS-59): every type-parameter name declared by `n` or any
   * lexically enclosing callable/type (a conservative superset: a
   * static context's outer names are kept too). Python treats a
   * parameter/argument type whose first segment is one of these as a
   * type variable -- unknown, never a class.
   */
  private List<String> typeParamsInScope(Node n) {
    TreeSet<String> out = new TreeSet<>();
    Node cur = n;
    while (cur != null) {
      if (cur instanceof NodeWithTypeParameters) {
        try {
          for (TypeParameter tp : ((NodeWithTypeParameters<?>) cur).getTypeParameters()) {
            if (tp != null) out.add(tp.getNameAsString());
          }
        } catch (Throwable ignored) {
          Diag.swallowed("FileVisitor.typeParamsInScope#1", ignored);
        }
      }
      cur = cur.getParentNode().orElse(null);
    }
    return new ArrayList<>(out);
  }

  /**
   * PVIZ-134 (PASS-59): the static type of a call argument ONLY when it
   * is syntactically evident -- a literal, `new T(...)` (no anonymous
   * body), or a cast `(T) e` -- else null. Never an inference over
   * names, fields, calls or operators. Reference types carry the
   * written name (`raw`, no type arguments) plus the uncontradicted
   * solver fq when available; a type-variable or array type is null.
   */
  private String argTypeJson(Expression e, Set<String> typeParams) {
    try {
      while (e != null && e.isEnclosedExpr()) e = e.asEnclosedExpr().getInner();
      if (e == null) return "null";
      String lit = null;
      if (e.isStringLiteralExpr() || e.isTextBlockLiteralExpr()) lit = "java.lang.String";
      else if (e.isIntegerLiteralExpr()) lit = "int";
      else if (e.isLongLiteralExpr()) lit = "long";
      else if (e.isCharLiteralExpr()) lit = "char";
      else if (e.isBooleanLiteralExpr()) lit = "boolean";
      else if (e.isNullLiteralExpr()) lit = "null";
      else if (e.isDoubleLiteralExpr()) {
        String v = e.asDoubleLiteralExpr().getValue();
        lit = (v.endsWith("f") || v.endsWith("F")) ? "float" : "double";
      }
      if (lit != null) {
        return "{\"kind\":\"literal\",\"raw\":" + jsonEscape(lit) + ",\"fq\":" + jsonEscape(lit) + "}";
      }
      // Fork patch 0129: two more argument forms whose static type the source states.
      // `Foo.class` is a java.lang.Class.
      if (e.isClassExpr()) {
        return "{\"kind\":\"class_literal\",\"raw\":\"Class\",\"fq\":\"java.lang.Class\"}";
      }
      // A plain name that is a local variable, parameter or field with a WRITTEN type has that type
      // (JLS 6.5.6.1); javac selects the overload by it. `var`, pattern variables and names declOf cannot
      // place are null, as is a type variable. The type is passed as written; the call graph resolves it.
      if (e.isNameExpr()) {
        String[] d = declOf(e, e.asNameExpr().getNameAsString());
        if (d == null || d[0] == null) return "null";
        String written = d[0].trim();
        int lt = written.indexOf('<');
        String head = lt < 0 ? written : written.substring(0, lt);
        if (head.isEmpty() || head.indexOf('@') >= 0 || head.indexOf('?') >= 0 || head.indexOf('&') >= 0) return "null";
        String first = head.indexOf('.') < 0 ? head : head.substring(0, head.indexOf('.'));
        first = first.replace("[]", "").replace("...", "").trim();
        if (typeParams.contains(first)) return "null";
        return "{\"kind\":\"declared\",\"raw\":" + jsonEscape(written) + ",\"fq\":null}";
      }
      Type t = null;
      String kind = null;
      if (e.isObjectCreationExpr()) {
        if (e.asObjectCreationExpr().getAnonymousClassBody().isPresent()) return "null";
        t = e.asObjectCreationExpr().getType();
        kind = "new";
      } else if (e.isCastExpr()) {
        t = e.asCastExpr().getType();
        kind = "cast";
      }
      if (t == null) return "null";
      if (t.isPrimitiveType()) {
        String prim = t.asPrimitiveType().asString();
        return "{\"kind\":" + jsonEscape(kind) + ",\"raw\":" + jsonEscape(prim) + ",\"fq\":" + jsonEscape(prim) + "}";
      }
      if (!t.isClassOrInterfaceType()) return "null";
      ClassOrInterfaceType ct = t.asClassOrInterfaceType();
      String raw = ct.getNameWithScope();
      String first = raw.indexOf('.') < 0 ? raw : raw.substring(0, raw.indexOf('.'));
      if (typeParams.contains(first)) return "null";
      String fq = solvedTypeFq(ct, "argument_type");
      return "{\"kind\":" + jsonEscape(kind) + ",\"raw\":" + jsonEscape(raw)
          + ",\"fq\":" + jsonStringOrNull(fq) + "}";
    } catch (Throwable ignored) {
      return "null";
    }
  }

  private void recordMethodDecl(MethodDeclaration n) {
    Optional<Node> parentOpt = n.getParentNode();
    if (!parentOpt.isPresent()) return;
    Node parent = parentOpt.get();
    if (!(parent instanceof TypeDeclaration) && !(parent instanceof ObjectCreationExpr)
        && !(parent instanceof EnumConstantDeclaration)) return;
    String[] ident = scopeIdentity(parent);
    if (ident == null) return;
    boolean isLocalOwner = !"member".equals(ident[1]);

    String ownerFq = ident[0];
    if (ownerFq == null || ownerFq.isEmpty()) return;

    int paramCount = n.getParameters().size();
    boolean isVarArgs = paramCount > 0 && n.getParameter(paramCount - 1).isVarArgs();

    boolean isStatic = false;
    boolean isPrivate = false;
    try {
      isStatic = n.getModifiers().stream()
          .anyMatch(m -> m.getKeyword() == Modifier.Keyword.STATIC);
      isPrivate = n.getModifiers().stream()
          .anyMatch(m -> m.getKeyword() == Modifier.Keyword.PRIVATE);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordMethodDecl#1", ignored);
    }
    List<String> paramTypes = new ArrayList<>();
    try {
      paramTypes = paramTypesOf(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordMethodDecl#2", ignored);
    }

    // PVIZ-050 (PASS-17): the method's own annotation leaf names (e.g.
    // "Override", "Scheduled"), distinct from the file-wide annotations/
    // annotations_fq sets collected by collectAnnotations(). This is the
    // only per-declaration evidence recordMethodDecl carries today -
    // intentionally just the syntactic leaf name of each AnnotationExpr,
    // no symbol-solver resolution - so a parse-time failure to resolve
    // never silently drops or fabricates evidence.
    List<String> methodAnnotations = new ArrayList<>();
    try {
      for (AnnotationExpr a : n.getAnnotations()) {
        if (a == null) continue;
        String raw = a.getNameAsString();
        if (raw != null && !raw.isEmpty()) {
          methodAnnotations.add(raw);
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordMethodDecl#3", ignored);
    }

    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"owner_fq\":").append(jsonEscape(ownerFq)).append(",");
    o.append("\"name\":").append(jsonEscape(n.getNameAsString())).append(",");
    o.append("\"param_count\":").append(paramCount).append(",");
    o.append("\"is_vararg\":").append(jsonBool(isVarArgs)).append(",");
    o.append("\"is_static\":").append(jsonBool(isStatic)).append(",");
    o.append("\"is_private\":").append(jsonBool(isPrivate)).append(",");
    // PVIZ-121 (PASS-38): interface default / body-less (abstract) flags.
    o.append("\"is_default\":").append(jsonBool(n.isDefault())).append(",");
    o.append("\"is_abstract\":").append(jsonBool(!n.getBody().isPresent())).append(",");
    o.append("\"param_types\":").append(jsonArrayStrings(paramTypes)).append(",");
    // PVIZ-134 (PASS-59): type-variable names visible in the signature.
    List<String> typeParams = new ArrayList<>();
    try {
      typeParams = typeParamsInScope(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordMethodDecl#4", ignored);
    }
    o.append("\"type_params\":").append(jsonArrayStrings(typeParams)).append(",");
    if (isLocalOwner) {
      o.append("\"owner_kind\":").append(jsonEscape(ident[1])).append(",");
      o.append("\"lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
    }
    // Phase 4 audit G1: the written return type, for `a.b().c()` (the receiver of `c` is what `b` returns).
    try {
      o.append("\"return_type\":").append(jsonEscape(n.getType().asString())).append(",");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordMethodDecl#5", ignored);
    }
    o.append("\"annotations\":").append(jsonArrayStrings(methodAnnotations));
    // PVIZ-219 (PASS-82): solver-fq signature, only for a written-signature collision.
    o.append(collidingParamTypesFqField(n, "param_types_fq"));
    o.append("}");
    if (isLocalOwner) localMethodDeclsJson.add(o.toString());
    else methodDeclsJson.add(o.toString());
  }

  /**
   * PVIZ-047 (PASS-33): {callable, owner scope} of the method/constructor
   * body that lexically contains `n`, or null. Stops (null) at any type
   * boundary reached BEFORE a callable -- a field initializer or
   * initializer block of a (local/anonymous/member) class never gets
   * credited to an outer method that merely encloses that class.
   * Lambdas are transparent (pre-existing posture: lambda-body calls
   * belong to the enclosing callable).
   *
   * Recorded gap (initializers): a field initializer or an initializer block
   * is a caller context of its own -- {the FieldDeclaration /
   * InitializerDeclaration, its declaring scope}. Its calls run when the
   * class (static) or an instance is initialized; they were in no count.
   * Still null: enum constant arguments and anything that reaches a type
   * boundary first.
   */
  private Node[] callerContextOf(Node n) {
    Node child = n;
    Node cur = n.getParentNode().orElse(null);
    while (cur != null) {
      if (cur instanceof CallableDeclaration) {
        return new Node[] { cur, cur.getParentNode().orElse(null) };
      }
      if (cur instanceof FieldDeclaration || cur instanceof InitializerDeclaration) {
        return new Node[] { cur, cur.getParentNode().orElse(null) };
      }
      if (cur instanceof ObjectCreationExpr && isAnonBodyMember((ObjectCreationExpr) cur, child)) return null;
      if (cur instanceof BodyDeclaration) return null; // type/enum constant
      child = cur;
      cur = cur.getParentNode().orElse(null);
    }
    return null;
  }

  /** Caller name of a call-site context: the method's name, "<init>" for a constructor, and for a
   *  field initializer / initializer block "<clinit>" (static) or "<fieldinit>" (instance). */
  private static String callerNameOf(Node ctx) {
    if (ctx instanceof ConstructorDeclaration) return "<init>";
    if (ctx instanceof CallableDeclaration) return ((CallableDeclaration<?>) ctx).getNameAsString();
    boolean isStatic;
    if (ctx instanceof FieldDeclaration) {
      Node parent = ctx.getParentNode().orElse(null);
      isStatic = ((FieldDeclaration) ctx).isStatic()
          || (parent instanceof ClassOrInterfaceDeclaration && ((ClassOrInterfaceDeclaration) parent).isInterface());
    } else {
      isStatic = ((InitializerDeclaration) ctx).isStatic();
    }
    return isStatic ? "<clinit>" : "<fieldinit>";
  }

  /** `"caller_param_types":[..],` (+ the solver-fq signature on a collision) for a callable caller;
   *  `"caller_kind":"initializer",` for a field initializer / initializer block. Trailing comma included. */
  private String callerSignatureJson(Node ctx) {
    if (!(ctx instanceof CallableDeclaration)) return "\"caller_kind\":\"initializer\",";
    CallableDeclaration<?> callable = (CallableDeclaration<?>) ctx;
    StringBuilder o = new StringBuilder();
    // PVIZ-191 (PASS-74): the caller's written parameter types (the
    // method_decls `param_types` form) -- signature-qualified caller
    // identity for overloads.
    try {
      o.append("\"caller_param_types\":").append(jsonArrayStrings(paramTypesOf(callable))).append(",");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.callerSignatureJson#1", ignored);
    }
    // PVIZ-219 (PASS-82): the caller's solver-fq signature when its written one collides.
    String callerFq = collidingParamTypesFqField(callable, "caller_param_types_fq");
    if (!callerFq.isEmpty()) o.append(callerFq.substring(1)).append(",");
    return o.toString();
  }

  private void recordMethodCall(MethodCallExpr n) {
    recordCallSite(n, n.getNameAsString(), n.getScope().orElse(null), n.getArguments(), posOf(n.getName()));
  }

  /**
   * Recorded gap (method references): `Type::m`, `this::m`, `super::m`, `var::m` as a `method_calls`
   * entry with `"reference":true` and `arg_count` -1 (the arity is the functional interface's, which
   * is not written here); `Type::new` as a constructor entry. A method reference named no call site
   * at all, so a method used only as `this::handle` had no caller.
   */
  private void recordMethodReference(MethodReferenceExpr n) {
    Expression sc = n.getScope();
    if ("new".equals(n.getIdentifier())) {
      if (sc != null && sc.isTypeExpr() && sc.asTypeExpr().getType().isClassOrInterfaceType()) {
        recordConstructorCall(n, "new", sc.asTypeExpr().getType().asClassOrInterfaceType().getNameWithScope(),
            null, posOf(n));
      }
      return;
    }
    recordCallSite(n, n.getIdentifier(), sc, null, posOf(n));
  }

  /** A simple (undotted, non-generic, non-array) type or variable name written as a method-reference
   *  scope, else null. `x::m` parses as a type scope whether x is a type or a variable. */
  private static String simpleScopeName(Expression scope) {
    if (scope == null) return null;
    if (scope.isNameExpr()) return scope.asNameExpr().getNameAsString();
    if (!scope.isTypeExpr()) return null;
    String s = scope.toString();
    for (int i = 0; i < s.length(); i++) {
      if (!Character.isJavaIdentifierPart(s.charAt(i))) return null;
    }
    return s.isEmpty() ? null : s;
  }

  /** One `method_calls` entry. `args` null: a method reference. */
  private void recordCallSite(Node n, String calledName, Expression scopeOrNull, NodeList<Expression> args, int[] pos) {
    Node[] ctx = callerContextOf(n);
    if (ctx == null || ctx[1] == null) return;
    Node callable = ctx[0];
    Node ownerScope = ctx[1];
    if (!(ownerScope instanceof TypeDeclaration) && !(ownerScope instanceof ObjectCreationExpr)
        && !(ownerScope instanceof EnumConstantDeclaration)) return;

    String[] ident = scopeIdentity(ownerScope);
    if (ident == null) return;
    String ownerFq = ident[0];
    if (ownerFq == null || ownerFq.isEmpty()) return;

    String callerName = callerNameOf(callable);
    boolean isReference = args == null;

    String receiverKind;
    String receiverName = null;
    Optional<Expression> scopeOpt = Optional.ofNullable(scopeOrNull);

    if (!scopeOpt.isPresent()) {
      receiverKind = "none";
    } else {
      Expression scope = scopeOpt.get();
      if (scope.isThisExpr() && scope.asThisExpr().getTypeName().isPresent()) {
        // CR01-D: `Outer.this.m()` names a lexically enclosing instance,
        // not the caller's own class (it was reported as plain `this`).
        receiverKind = "qualified_this";
        receiverName = scope.asThisExpr().getTypeName().get().asString();
      } else if (scope.isThisExpr()) {
        receiverKind = "this";
      } else if (scope.isSuperExpr() && scope.asSuperExpr().getTypeName().isPresent()) {
        // PVIZ-133 (PASS-43): `T.super.m()` -- T is a direct
        // superinterface (or a lexically enclosing class); never the
        // plain superclass chain of the caller.
        receiverKind = "qualified_super";
        receiverName = scope.asSuperExpr().getTypeName().get().asString();
      } else if (scope.isSuperExpr()) {
        receiverKind = "super";
      } else if (scope.isNameExpr()) {
        receiverKind = "simple_name";
        receiverName = scope.asNameExpr().getNameAsString();
      } else if (isReference && simpleScopeName(scope) != null) {
        receiverKind = "simple_name";
        receiverName = simpleScopeName(scope);
      } else {
        receiverKind = "other";
      }
    }

    int argCount = isReference ? -1 : args.size();
    Integer line = n.getBegin().map(p -> p.line).orElse(null);

    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"caller_owner_fq\":").append(jsonEscape(ownerFq)).append(",");
    o.append("\"caller_name\":").append(jsonEscape(callerName)).append(",");
    o.append(callerSignatureJson(callable));
    if (isReference) o.append("\"reference\":true,");
    o.append("\"name\":").append(jsonEscape(calledName)).append(",");
    o.append("\"receiver_kind\":").append(jsonEscape(receiverKind)).append(",");
    o.append("\"receiver_name\":").append(jsonStringOrNull(receiverName)).append(",");
    o.append("\"arg_count\":").append(argCount).append(",");
    // PVIZ-134 (PASS-59): per-argument syntactically evident type (see
    // argTypeJson); emitted only when at least one is known.
    if (argCount > 0) {
      Set<String> tps = new HashSet<>();
      try {
        tps.addAll(typeParamsInScope(n));
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.recordCallSite#1", ignored);
      }
      List<String> argTypes = new ArrayList<>();
      boolean anyKnown = false;
      for (Expression a : args) {
        String j = argTypeJson(a, tps);
        if (!"null".equals(j)) anyKnown = true;
        argTypes.add(j);
      }
      if (anyKnown) {
        o.append("\"arg_types\":[").append(String.join(",", argTypes)).append("],");
      }
    }
    o.append("\"caller_owner_kind\":").append(jsonEscape(ident[1])).append(",");
    if (!"member".equals(ident[1])) {
      o.append("\"caller_lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
      o.append("\"caller_lexical_enclosing_callable\":")
          .append(jsonStringOrNull(lexicalEnclosingCallableName(ownerScope))).append(",");
    }
    // FW-08/FW-09/FW-11 (pass F02): registration evidence (facts only).
    try {
      o.append(callFactsJson(pos, args, scopeOpt.orElse(null)));
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordCallSite#2", ignored);
    }
    o.append("\"line\":").append(line == null ? "null" : String.valueOf(line));
    o.append("}");
    methodCallsJson.add(o.toString());
  }

  /**
   * Phase 4 audit G1: a constructor call as a `method_calls` entry named `<init>`:
   * `new T(..)` (receiver_kind "new", receiver_name = the written type), `this(..)` ("this_ctor"),
   * `super(..)` ("super_ctor"). Before, no constructor call was recorded at all: such a call was in
   * no count. Same caller identity rules as recordMethodCall. `args` null: `T::new`, a constructor
   * reference (`"reference":true`, arg_count -1).
   */
  private void recordConstructorCall(Node n, String kind, String typeWritten, NodeList<Expression> args, int[] pos) {
    Node[] ctx = callerContextOf(n);
    if (ctx == null || ctx[1] == null) return;
    Node callable = ctx[0];
    Node ownerScope = ctx[1];
    if (!(ownerScope instanceof TypeDeclaration) && !(ownerScope instanceof ObjectCreationExpr)
        && !(ownerScope instanceof EnumConstantDeclaration)) return;
    String[] ident = scopeIdentity(ownerScope);
    if (ident == null || ident[0] == null || ident[0].isEmpty()) return;
    String callerName = callerNameOf(callable);
    int argCount = args == null ? -1 : args.size();
    Integer line = n.getBegin().map(p -> p.line).orElse(null);

    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"caller_owner_fq\":").append(jsonEscape(ident[0])).append(",");
    o.append("\"caller_name\":").append(jsonEscape(callerName)).append(",");
    o.append(callerSignatureJson(callable));
    if (args == null) o.append("\"reference\":true,");
    o.append("\"name\":\"<init>\",");
    o.append("\"receiver_kind\":").append(jsonEscape(kind)).append(",");
    o.append("\"receiver_name\":").append(jsonStringOrNull(typeWritten)).append(",");
    o.append("\"arg_count\":").append(argCount).append(",");
    // Phase 7 (2026-12-02): the arguments of `new T(..)`, as for method calls (`new HttpGet("http://..")`)
    if ("new".equals(kind) && argCount > 0) {
      List<String> items = new ArrayList<>();
      for (int i = 0; i < args.size() && i < MAX_CALL_ARGS; i++) items.add(argJson(args.get(i), i, 0));
      o.append("\"args\":[").append(String.join(",", items)).append("],");
    }
    if (argCount > 0) {
      Set<String> tps = new HashSet<>();
      try {
        tps.addAll(typeParamsInScope(n));
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.recordConstructorCall#1", ignored);
      }
      List<String> argTypes = new ArrayList<>();
      boolean anyKnown = false;
      for (Expression a : args) {
        String j = argTypeJson(a, tps);
        if (!"null".equals(j)) anyKnown = true;
        argTypes.add(j);
      }
      if (anyKnown) {
        o.append("\"arg_types\":[").append(String.join(",", argTypes)).append("],");
      }
    }
    o.append("\"caller_owner_kind\":").append(jsonEscape(ident[1])).append(",");
    if (!"member".equals(ident[1])) {
      o.append("\"caller_lexical_enclosing_fq\":").append(jsonEscape(ident[2])).append(",");
      o.append("\"caller_lexical_enclosing_callable\":")
          .append(jsonStringOrNull(lexicalEnclosingCallableName(ownerScope))).append(",");
    }
    if (pos != null) o.append("\"pos\":[").append(pos[0]).append(",").append(pos[1]).append("],");
    o.append("\"line\":").append(line == null ? "null" : String.valueOf(line));
    o.append("}");
    methodCallsJson.add(o.toString());
  }

  /**
   * True only if `inner` is lexically inside `outer`'s own body without
   * crossing a lambda or anonymous-class boundary -- i.e. it belongs to
   * the SAME function-body scope `outer` represents, not a nested
   * closure with its own independent control flow. Used to keep
   * producer evidence scoped to exactly one function body, mirroring
   * every other resolver in this pipeline's refusal to reason across
   * closure boundaries.
   */
  private boolean isDirectlyInBody(Node inner, MethodDeclaration outer) {
    Node cur = inner.getParentNode().orElse(null);
    while (cur != null) {
      if (cur == outer) return true;
      if (cur instanceof LambdaExpr) return false;
      if (cur instanceof ObjectCreationExpr
          && ((ObjectCreationExpr) cur).getAnonymousClassBody().isPresent()) {
        return false;
      }
      if (cur instanceof TypeDeclaration) return false; // local/nested class
      cur = cur.getParentNode().orElse(null);
    }
    return false;
  }

  private boolean allPathsTerminate(List<Statement> stmts) {
    if (stmts.isEmpty()) return false;
    Statement last = stmts.get(stmts.size() - 1);
    if (last instanceof ReturnStmt) return true;
    if (last instanceof IfStmt) {
      IfStmt ifs = (IfStmt) last;
      if (!ifs.getElseStmt().isPresent()) return false;
      return allPathsTerminate(blockOf(ifs.getThenStmt()))
          && allPathsTerminate(blockOf(ifs.getElseStmt().get()));
    }
    if (last instanceof BlockStmt) {
      return allPathsTerminate(((BlockStmt) last).getStatements());
    }
    return false;
  }

  private List<Statement> blockOf(Statement s) {
    if (s instanceof BlockStmt) return ((BlockStmt) s).getStatements();
    List<Statement> l = new ArrayList<>();
    l.add(s);
    return l;
  }

  /**
   * PVIZ-067 (PASS-19): decide whether `n`'s body structurally proves a
   * single, unambiguous constructed type across every reachable
   * `return` -- the same agree-or-drop discipline the Python resolver
   * uses for PVIZ-017. Never guesses from the method's own name or its
   * declared return type annotation: only `new Type(...)` expressions
   * (direct, or via a once-assigned, never-reassigned local variable)
   * actually visited on a return path count as evidence. Resolution of
   * `type_simple` to a concrete (file, class) happens in Python,
   * reusing the same import/same-package index `java_call_graph.py`
   * already builds for method-call resolution -- this method only
   * proves the syntactic return-flow fact.
   */
  private void recordProducerEvidence(MethodDeclaration n) {
    if (!n.getBody().isPresent()) return;
    Optional<Node> parentOpt = n.getParentNode();
    if (!parentOpt.isPresent() || !(parentOpt.get() instanceof TypeDeclaration)) return;
    TypeDeclaration<?> owner = (TypeDeclaration<?>) parentOpt.get();
    if (!isStableTypePath(owner)) return;
    String ownerFq = qualifyTypeName(qualName(owner));
    if (ownerFq == null || ownerFq.isEmpty()) return;

    BlockStmt body = n.getBody().get();
    if (!allPathsTerminate(body.getStatements())) return;

    // Local vars bound exactly once to `new Type(...)`, never reassigned,
    // scoped to this method's own body (not a nested lambda/anon class).
    Map<String, String> localConstructed = new HashMap<>();
    Set<String> disqualified = new HashSet<>();
    for (VariableDeclarator vd : n.findAll(VariableDeclarator.class)) {
      if (!isDirectlyInBody(vd, n)) continue;
      String name = vd.getNameAsString();
      Optional<Expression> init = vd.getInitializer();
      if (init.isPresent() && init.get() instanceof ObjectCreationExpr
          && !((ObjectCreationExpr) init.get()).getAnonymousClassBody().isPresent()) {
        String simple = ((ObjectCreationExpr) init.get()).getType().getNameAsString();
        if (localConstructed.containsKey(name) || disqualified.contains(name)) {
          disqualified.add(name);
          localConstructed.remove(name);
        } else {
          localConstructed.put(name, simple);
        }
      } else {
        disqualified.add(name);
        localConstructed.remove(name);
      }
    }
    for (AssignExpr ae : n.findAll(AssignExpr.class)) {
      if (!isDirectlyInBody(ae, n)) continue;
      if (ae.getTarget() instanceof NameExpr) {
        String name = ((NameExpr) ae.getTarget()).getNameAsString();
        disqualified.add(name);
        localConstructed.remove(name);
      }
    }

    List<ReturnStmt> returns = new ArrayList<>();
    for (ReturnStmt rs : n.findAll(ReturnStmt.class)) {
      if (isDirectlyInBody(rs, n)) returns.add(rs);
    }
    if (returns.isEmpty()) return;

    // Generic type-parameter names in scope (method's own + owner's) can
    // never be a concrete produced type (negative control: unresolved
    // generic T construction).
    Set<String> genericNames = new HashSet<>();
    for (TypeParameter tp : n.getTypeParameters()) genericNames.add(tp.getNameAsString());
    if (owner instanceof NodeWithTypeParameters) {
      try {
        for (TypeParameter tp : ((NodeWithTypeParameters<?>) owner).getTypeParameters()) {
          genericNames.add(tp.getNameAsString());
        }
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.recordProducerEvidence#1", ignored);
      }
    }

    String agreedType = null;
    boolean firstIsDirect = false;
    boolean first = true;
    for (ReturnStmt rs : returns) {
      Optional<Expression> exprOpt = rs.getExpression();
      if (!exprOpt.isPresent()) return; // bare `return;` -- kills agreement
      Expression e = exprOpt.get();
      String typeSimple;
      boolean isDirect;
      if (e instanceof ObjectCreationExpr) {
        ObjectCreationExpr oce = (ObjectCreationExpr) e;
        if (oce.getAnonymousClassBody().isPresent()) return;
        typeSimple = oce.getType().getNameAsString();
        isDirect = true;
      } else if (e instanceof NameExpr) {
        String name = ((NameExpr) e).getNameAsString();
        if (disqualified.contains(name)) return;
        typeSimple = localConstructed.get(name);
        if (typeSimple == null) return; // parameter/field/unknown local
        isDirect = false;
      } else {
        return; // method call, cast, conditional, literal, reflection, etc.
      }
      if (genericNames.contains(typeSimple)) return;
      if (agreedType == null) {
        agreedType = typeSimple;
      } else if (!agreedType.equals(typeSimple)) {
        return; // conflicting return types
      }
      if (first) {
        firstIsDirect = isDirect;
        first = false;
      }
    }
    if (agreedType == null) return;

    String evidenceKind = returns.size() > 1
        ? "branch_agreement"
        : (firstIsDirect ? "direct_return" : "local_constructed_return");

    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"owner_fq\":").append(jsonEscape(ownerFq)).append(",");
    o.append("\"name\":").append(jsonEscape(n.getNameAsString())).append(",");
    o.append("\"type_simple\":").append(jsonEscape(agreedType)).append(",");
    // PVIZ-191 (PASS-74): the producer's own signature (overload identity).
    try {
      o.append("\"param_types\":").append(jsonArrayStrings(paramTypesOf(n))).append(",");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.recordProducerEvidence#2", ignored);
    }
    String producerFq = collidingParamTypesFqField(n, "param_types_fq");
    if (!producerFq.isEmpty()) o.append(producerFq.substring(1)).append(",");
    o.append("\"evidence_kind\":").append(jsonEscape(evidenceKind));
    o.append("}");
    producerHintsJson.add(o.toString());
  }

  /** PVIZ-071 (PASS-21): bounded local receiver-binding identity -- the
   * producer-call shape of a single expression, if (and only if) it is a
   * direct `f(...)` / `this.f(...)` / `Q.f(...)` call (never `super.*`
   * or any other receiver shape, matching recordMethodCall's own
   * resolvable-receiver set). Returns null for anything else. */
  private String[] producerCallIdentity(Expression e) {
    if (!(e instanceof MethodCallExpr)) return null;
    MethodCallExpr mce = (MethodCallExpr) e;
    Optional<Expression> scopeOpt = mce.getScope();
    if (!scopeOpt.isPresent()) {
      return new String[] {"none", null, mce.getNameAsString()};
    }
    Expression scope = scopeOpt.get();
    if (scope.isThisExpr()) {
      return new String[] {"this", null, mce.getNameAsString()};
    }
    if (scope.isNameExpr()) {
      return new String[] {"simple_name", scope.asNameExpr().getNameAsString(), mce.getNameAsString()};
    }
    return null; // super / other -- not a trackable producer identity.
  }

  /** Emits a ReceiverBindRef if `expr` is itself a direct top-level
   * `recv.method(...)` call whose `recv` is currently bound in `env` --
   * bounded exactly like Go's emitReceiverCallsIn: only the call
   * expression's OWN scope is checked, never a recursive descent into
   * nested argument sub-expressions (no ambiguity about evaluation
   * order, no unbounded expression walk). */
  private void emitReceiverBindIfMatches(
      Expression expr, Map<String, String[]> env, String ownerFq, String callerName) {
    if (!(expr instanceof MethodCallExpr)) return;
    MethodCallExpr mce = (MethodCallExpr) expr;
    Optional<Expression> scopeOpt = mce.getScope();
    if (!scopeOpt.isPresent() || !scopeOpt.get().isNameExpr()) return;
    String recvName = scopeOpt.get().asNameExpr().getNameAsString();
    String[] binding = env.get(recvName);
    if (binding == null) return;
    Integer line = mce.getBegin().map(p -> p.line).orElse(null);
    StringBuilder o = new StringBuilder();
    o.append("{");
    o.append("\"caller_owner_fq\":").append(jsonEscape(ownerFq)).append(",");
    o.append("\"caller_name\":").append(jsonEscape(callerName)).append(",");
    o.append("\"line\":").append(line == null ? "null" : String.valueOf(line)).append(",");
    o.append("\"receiver_name\":").append(jsonEscape(recvName)).append(",");
    o.append("\"method\":").append(jsonEscape(mce.getNameAsString())).append(",");
    o.append("\"producer_receiver_kind\":").append(jsonEscape(binding[0])).append(",");
    o.append("\"producer_receiver_name\":").append(jsonStringOrNull(binding[1])).append(",");
    o.append("\"producer_method\":").append(jsonEscape(binding[2]));
    o.append("}");
    receiverBindsJson.add(o.toString());
  }

  /** Updates `env[name]` per PVIZ-071 section 10's assignment semantics:
   * direct producer-call assignment sets a fresh binding; a simple alias
   * to another currently-bound local copies it; anything else
   * (unknown call, field/parameter read, literal, etc.) drops the
   * binding -- conservative, never a guess. */
  private void updateReceiverEnv(Map<String, String[]> env, String name, Expression rhs) {
    if (name == null || name.isEmpty()) return;
    String[] prod = producerCallIdentity(rhs);
    if (prod != null) {
      env.put(name, prod);
      return;
    }
    if (rhs instanceof NameExpr) {
      String alias = ((NameExpr) rhs).getNameAsString();
      String[] existing = env.get(alias);
      if (existing != null) {
        env.put(name, existing);
        return;
      }
    }
    env.remove(name);
  }

  private List<Statement> blockOfStmt(Statement s) {
    if (s instanceof BlockStmt) return ((BlockStmt) s).getStatements();
    List<Statement> l = new ArrayList<>();
    l.add(s);
    return l;
  }

  /** Threads a bounded local receiver-binding environment through one
   * statement list in source order (PVIZ-071 sections 10/11). Mirrors
   * goextract's walkGoBinds: sequential statements update `env` in
   * place; `if`/`else` branches are evaluated on independent clones and
   * merged back with agree-or-drop; loops/switch/try/synchronized/
   * labeled statements are scanned for receiver-call evidence against a
   * throwaway snapshot without propagating any new bindings back to the
   * outer scope (conservative: a few missed edges inside a loop body are
   * safe, a leaked/guessed binding is not); nested lambda/anonymous-class
   * bodies are never descended into (no closure capture). */
  private void walkJavaBinds(
      List<Statement> stmts, Map<String, String[]> env, String ownerFq, String callerName) {
    for (Statement stmt : stmts) {
      if (stmt instanceof ExpressionStmt) {
        Expression e = ((ExpressionStmt) stmt).getExpression();
        if (e instanceof VariableDeclarationExpr) {
          for (VariableDeclarator vd : ((VariableDeclarationExpr) e).getVariables()) {
            Optional<Expression> init = vd.getInitializer();
            if (init.isPresent()) {
              emitReceiverBindIfMatches(init.get(), env, ownerFq, callerName);
              updateReceiverEnv(env, vd.getNameAsString(), init.get());
            } else {
              env.remove(vd.getNameAsString());
            }
          }
        } else if (e instanceof AssignExpr) {
          AssignExpr ae = (AssignExpr) e;
          emitReceiverBindIfMatches(ae.getValue(), env, ownerFq, callerName);
          if (ae.getTarget() instanceof NameExpr
              && ae.getOperator() == AssignExpr.Operator.ASSIGN) {
            updateReceiverEnv(env, ((NameExpr) ae.getTarget()).getNameAsString(), ae.getValue());
          }
        } else if (e instanceof MethodCallExpr) {
          emitReceiverBindIfMatches(e, env, ownerFq, callerName);
        }
      } else if (stmt instanceof ReturnStmt) {
        ((ReturnStmt) stmt).getExpression()
            .ifPresent(ex -> emitReceiverBindIfMatches(ex, env, ownerFq, callerName));
      } else if (stmt instanceof IfStmt) {
        IfStmt ifs = (IfStmt) stmt;
        Map<String, String[]> thenEnv = new HashMap<>(env);
        walkJavaBinds(blockOfStmt(ifs.getThenStmt()), thenEnv, ownerFq, callerName);
        Map<String, String[]> elseEnv = new HashMap<>(env);
        if (ifs.getElseStmt().isPresent()) {
          walkJavaBinds(blockOfStmt(ifs.getElseStmt().get()), elseEnv, ownerFq, callerName);
        }
        Set<String> keys = new HashSet<>();
        keys.addAll(thenEnv.keySet());
        keys.addAll(elseEnv.keySet());
        env.clear();
        for (String k : keys) {
          String[] tb = thenEnv.get(k);
          String[] eb = elseEnv.get(k);
          if (tb != null && eb != null && Arrays.equals(tb, eb)) {
            env.put(k, tb);
          }
        }
      } else if (stmt instanceof BlockStmt) {
        walkJavaBinds(((BlockStmt) stmt).getStatements(), env, ownerFq, callerName);
      } else if (stmt instanceof LocalClassDeclarationStmt) {
        // A local/nested class has no durable owner identity -- never
        // descend into it (consistent with isStableTypePath elsewhere).
      } else {
        // Loops, switch, try/catch/finally, synchronized, labeled, etc.:
        // throwaway scan only, snapshot env, no bindings propagate out.
        Map<String, String[]> snap = new HashMap<>(env);
        try {
          for (MethodCallExpr mce : stmt.findAll(MethodCallExpr.class)) {
            emitReceiverBindIfMatches(mce, snap, ownerFq, callerName);
          }
        } catch (Throwable ignored) {
          Diag.swallowed("FileVisitor.blockOfStmt#1", ignored);
        }
      }
    }
  }

  /** PVIZ-071 (PASS-21) entry point: for every method declaration with a
   * durable owner identity and a body, thread a bounded local
   * receiver-binding environment through it and emit one
   * ReceiverBindRef-equivalent JSON object per `local.method(...)` call
   * site whose receiver is -- at that point -- unambiguously bound to
   * the result of exactly one producer-shaped call expression. Reuses
   * the exact same owner-identity rule (`stableOwnerFqOf`) as
   * recordMethodCall/recordProducerEvidence -- never a second identity
   * scheme. Does not itself decide whether the bound call is actually a
   * PROVEN producer (that join happens entirely in java_call_graph.py
   * against the canonical `producer_hints` evidence) -- this only
   * proves the syntactic local-binding fact. */
  private void recordReceiverBinds(MethodDeclaration n) {
    if (!n.getBody().isPresent()) return;
    String ownerFq = stableOwnerFqOf(n);
    if (ownerFq == null) return;
    Map<String, String[]> env = new HashMap<>();
    walkJavaBinds(n.getBody().get().getStatements(), env, ownerFq, n.getNameAsString());
  }

  private void collectAnnotations(Node n) {
    try {
      if (n instanceof NodeWithAnnotations) {
        @SuppressWarnings("unchecked")
        NodeWithAnnotations<?> na = (NodeWithAnnotations<?>) n;
        for (AnnotationExpr a : na.getAnnotations()) {
          if (a == null) continue;

          String raw = a.getNameAsString();
          if (raw != null && !raw.isEmpty()) {
            annotationsRaw.add(raw);
          }

          try {
            ResolvedAnnotationDeclaration ad = a.resolve();
            if (ad != null) {
              String fq = ad.getQualifiedName();
              if (fq != null && !fq.isEmpty()) {
                annotationsFq.add(fq);
              }
            }
          } catch (UnsolvedSymbolException ignored) {
            Diag.swallowed("FileVisitor.collectAnnotations#1", ignored);
          } catch (Throwable ignored) {
            Diag.swallowed("FileVisitor.collectAnnotations#2", ignored);
          }
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectAnnotations#3", ignored);
    }
  }

  private void addRefRaw(String name) {
    if (name == null) return;
    String s = name.trim();
    if (s.isEmpty()) return;
    refsRaw.add(s);
  }

  private void addRefFq(String fq) {
    if (fq == null) return;
    String s = fq.trim();
    if (s.isEmpty()) return;
    refsFq.add(s);
  }

  private void collectTypeUsage(Type t) {
    if (t == null) return;

    try {
      addRefRaw(t.asString());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectTypeUsage#1", ignored);
    }

    try {
      if (t.isClassOrInterfaceType()) {
        ClassOrInterfaceType ct = t.asClassOrInterfaceType();
        addRefFq(solvedTypeFq(ct, "type_ref"));
      } else if (t.isArrayType()) {
        collectTypeUsage(t.asArrayType().getComponentType());
      } else if (t.isWildcardType()) {
        WildcardType wt = t.asWildcardType();
        wt.getExtendedType().ifPresent(this::collectTypeUsage);
        wt.getSuperType().ifPresent(this::collectTypeUsage);
      } else if (t.isUnionType()) {
        UnionType ut = t.asUnionType();
        for (ReferenceType elem : ut.getElements()) {
          collectTypeUsage(elem);
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectTypeUsage#2", ignored);
    }
  }

  private void collectConstruction(Type t) {
    if (t == null) return;

    try {
      constructsRaw.add(t.asString());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectConstruction#1", ignored);
    }

    try {
      if (t.isClassOrInterfaceType()) {
        ClassOrInterfaceType ct = t.asClassOrInterfaceType();
        String fq = solvedTypeFq(ct, "constructs");
        if (fq != null) constructsFq.add(fq);
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectConstruction#2", ignored);
    }
  }

  private void collectTypeFromExpr(Expression e) {
    if (e == null) return;

    try {
      addRefRaw(e.toString());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectTypeFromExpr#1", ignored);
    }

    try {
      if (typeSolver != null) {
        ResolvedType resolved = e.calculateResolvedType();
        if (resolved != null && resolved.isReferenceType()) {
          ResolvedReferenceType rr = resolved.asReferenceType();
          if (rr.getTypeDeclaration().isPresent()) {
            String fq = declFq(rr.getTypeDeclaration().get());
            // `Base.m()` with Base an unresolvable single-type import.
            if (e.isNameExpr()) fq = uncontradictedFq(e.asNameExpr().getNameAsString(), fq, "type_ref");
            addRefFq(fq);
          }
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.collectTypeFromExpr#2", ignored);
    }
  }

  @Override
  public void visit(ModuleDeclaration n, Void arg) {
    sawModuleInfo[0] = true;

    try {
      if (n.getName() != null) {
        addRefRaw("module " + n.getNameAsString());
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#1", ignored);
    }

    for (ModuleDirective d : n.getDirectives()) {
      if (d == null) continue;
      try {
        if (d.isModuleRequiresDirective()) {
          ModuleRequiresDirective rd = d.asModuleRequiresDirective();
          moduleRequires.add(rd.getNameAsString());
        } else if (d.isModuleExportsDirective()) {
          ModuleExportsDirective ed = d.asModuleExportsDirective();
          moduleExports.add(ed.getNameAsString());
        } else if (d.isModuleOpensDirective()) {
          ModuleOpensDirective od = d.asModuleOpensDirective();
          moduleOpens.add(od.getNameAsString());
        } else if (d.isModuleUsesDirective()) {
          ModuleUsesDirective ud = d.asModuleUsesDirective();
          moduleUses.add(ud.getNameAsString());
        } else if (d.isModuleProvidesDirective()) {
          ModuleProvidesDirective pd = d.asModuleProvidesDirective();
          String svc = pd.getNameAsString();
          String impls = "";
          try {
            List<Name> with = pd.getWith();
            List<String> ws = new ArrayList<>();
            for (Name nm : with) ws.add(nm.asString());
            impls = String.join(",", ws);
          } catch (Throwable ignored) {
            Diag.swallowed("FileVisitor.visit#2", ignored);
          }
          if (!impls.isEmpty()) moduleProvides.add(svc + " -> " + impls);
          else moduleProvides.add(svc);
        }
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.visit#3", ignored);
      }
    }

    super.visit(n, arg);
  }

  @Override
  public void visit(ClassOrInterfaceDeclaration n, Void arg) {
    collectAnnotations(n);
    addTypeDecl(n);
    try {
      recordLombokType(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#4", ignored);
    }
    try {
      recordTypeInterfaces(n, n.isInterface() ? n.getExtendedTypes() : n.getImplementedTypes(),
          n.isInterface() ? "interface" : "class");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#5", ignored);
    }

    try {
      List<String> localExtendsFq = new ArrayList<>();
      List<String> localExtendsRaw = new ArrayList<>();

      for (ClassOrInterfaceType ext : n.getExtendedTypes()) {
        if (ext == null) continue;
        String raw = ext.asString();
        extendsRaw.add(raw);
        localExtendsRaw.add(raw);

        String fq = solvedTypeFq(ext, "extends");
        if (fq != null) {
          extendsFq.add(fq);
          localExtendsFq.add(fq);
        }
      }

      // Per-class (not file-level) supertype evidence, needed for
      // call-graph super.foo() resolution -- see recordMethodCall's
      // "super" receiver_kind handling in java_call_graph.py. Only
      // classes (not interfaces) use the `super.` call form in method
      // bodies, and only emitted for a class with a durable owner
      // identity (see isStableTypePath).
      if (!n.isInterface() && isStableTypePath(n)
          && (!localExtendsFq.isEmpty() || !localExtendsRaw.isEmpty())) {
        String ownerFq = qualifyTypeName(qualName(n));
        if (ownerFq != null && !ownerFq.isEmpty()) {
          StringBuilder o = new StringBuilder();
          o.append("{");
          o.append("\"owner_fq\":").append(jsonEscape(ownerFq)).append(",");
          o.append("\"extends_fq\":").append(jsonArrayStrings(localExtendsFq)).append(",");
          o.append("\"extends_raw\":").append(jsonArrayStrings(localExtendsRaw));
          o.append("}");
          classSupertypesJson.add(o.toString());
          noteJdkSuper(localExtendsFq);
        }
      }
      if (!isStableTypePath(n)) {
        recordLocalTypeEvidence(n);
        if (!n.isInterface()) recordLocalClassSupertype(n, localExtendsFq, localExtendsRaw, "class");
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#6", ignored);
    }

    try {
      for (ClassOrInterfaceType impl : n.getImplementedTypes()) {
        if (impl == null) continue;
        implementsRaw.add(impl.asString());

        String fq = solvedTypeFq(impl, "implements");
        if (fq != null) implementsFq.add(fq);
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#7", ignored);
    }

    super.visit(n, arg);
  }

  @Override
  public void visit(EnumDeclaration n, Void arg) {
    collectAnnotations(n);
    addTypeDecl(n);
    try {
      recordLombokType(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#8", ignored);
    }
    try {
      recordTypeInterfaces(n, n.getImplementedTypes(), "enum");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#9", ignored);
    }
    try {
      for (EnumConstantDeclaration c : n.getEntries()) {
        if (c != null) enumConstants.add(c.getNameAsString());
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#10", ignored);
    }
    super.visit(n, arg);
  }

  // PVIZ-112 (PASS-51): an enum constant with a class body is an
  // anonymous subclass of its enum: local-owner evidence <E>$X whose
  // superclass is exactly the enclosing enum (no solver involved).
  @Override
  public void visit(EnumConstantDeclaration n, Void arg) {
    try {
      if (!n.getClassBody().isEmpty()) {
        Node e = n.getParentNode().orElse(null);
        String[] enumIdent = (e instanceof EnumDeclaration) ? scopeIdentity(e) : null;
        if (enumIdent != null) {
          recordLocalTypeEvidence(n);
          List<String> extFq = new ArrayList<>();
          List<String> extRaw = new ArrayList<>();
          extFq.add(enumIdent[0]);
          extRaw.add(((EnumDeclaration) e).getNameAsString());
          recordLocalClassSupertype(n, extFq, extRaw, "class");
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#11", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(RecordDeclaration n, Void arg) {
    collectAnnotations(n);
    addTypeDecl(n);
    try {
      recordTypeInterfaces(n, n.getImplementedTypes(), "record");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#12", ignored);
    }
    try {
      if (!isStableTypePath(n)) recordLocalTypeEvidence(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#13", ignored);
    }
    try {
      for (Parameter rc : n.getParameters()) {
        if (rc != null) recordComponents.add(rc.getNameAsString());
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#14", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(AnnotationDeclaration n, Void arg) {
    collectAnnotations(n);
    addTypeDecl(n);
    super.visit(n, arg);
  }

  @Override
  public void visit(MethodDeclaration n, Void arg) {
    collectAnnotations(n);
    try {
      methods.add(n.getNameAsString());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#15", ignored);
    }
    try {
      recordMethodDecl(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#16", ignored);
    }
    try {
      recordProducerEvidence(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#17", ignored);
    }
    try {
      recordReceiverBinds(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#18", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(ConstructorDeclaration n, Void arg) {
    collectAnnotations(n);
    try {
      methods.add(n.getNameAsString() + "::<init>");
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#19", ignored);
    }
    try {
      recordConstructorDecl(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#20", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(ExplicitConstructorInvocationStmt n, Void arg) {
    try {  // Phase 4 audit G1: `this(..)` / `super(..)`
      recordConstructorCall(n, n.isThis() ? "this_ctor" : "super_ctor", null, n.getArguments(), null);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#21", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(FieldDeclaration n, Void arg) {
    collectAnnotations(n);
    try {
      for (VariableDeclarator v : n.getVariables()) {
        if (v != null) fields.add(v.getNameAsString());
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#22", ignored);
    }
    try {
      recordStringConsts(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#23", ignored);
    }
    super.visit(n, arg);
  }

  /** Phase 7: `static final String X = ..` of a member type (any field of an interface). */
  private void recordStringConsts(FieldDeclaration n) {
    Optional<Node> parent = n.getParentNode();
    if (!parent.isPresent() || !(parent.get() instanceof TypeDeclaration)) return;
    TypeDeclaration<?> td = (TypeDeclaration<?>) parent.get();
    boolean iface = td instanceof ClassOrInterfaceDeclaration && ((ClassOrInterfaceDeclaration) td).isInterface();
    if (!iface && !(n.isStatic() && n.isFinal())) return;
    String[] ident = scopeIdentity(td);
    if (ident == null || ident[0] == null || ident[0].isEmpty() || !"member".equals(ident[1])) return;
    for (VariableDeclarator v : n.getVariables()) {
      String t = v.getType().asString();
      if (!v.getInitializer().isPresent() || !("String".equals(t) || "java.lang.String".equals(t))) continue;
      stringConstsJson.add("{\"owner_fq\":" + jsonEscape(ident[0]) + ",\"name\":" + jsonEscape(v.getNameAsString())
          + ",\"init\":" + argJson(v.getInitializer().get(), 0, 0) + "}");
    }
  }

  @Override
  public void visit(ClassOrInterfaceType n, Void arg) {
    collectTypeUsage(n);
    super.visit(n, arg);
  }

  private void captureAnnotationName(AnnotationExpr n) {
    try {
      String raw = n.getNameAsString();
      if (raw != null && !raw.isEmpty()) annotationsRaw.add(raw);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.captureAnnotationName#1", ignored);
    }
  }

  @Override
  public void visit(MarkerAnnotationExpr n, Void arg) {
    captureAnnotationName(n);
    super.visit(n, arg);
  }

  @Override
  public void visit(NormalAnnotationExpr n, Void arg) {
    captureAnnotationName(n);
    super.visit(n, arg);
  }

  @Override
  public void visit(SingleMemberAnnotationExpr n, Void arg) {
    captureAnnotationName(n);
    super.visit(n, arg);
  }

  @Override
  public void visit(ObjectCreationExpr n, Void arg) {
    try {
      collectTypeUsage(n.getType());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#24", ignored);
    }
    try {  // Phase 4 audit G1
      recordConstructorCall(n, "new", n.getType().getNameWithScope(), n.getArguments(), posOf(n.getType().getName()));
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#25", ignored);
    }
    if (n.getAnonymousClassBody().isPresent()) {
      try {
        recordLocalTypeEvidence(n);
        // The creation type is the superclass only if it is a CLASS;
        // `new Iface() {}` extends Object. Only a type-solver-proven kind
        // counts -- unknown kind stops inherited inference downstream.
        List<String> extFq = new ArrayList<>();
        List<String> extRaw = new ArrayList<>();
        extRaw.add(n.getType().asString());
        String creationKind = null;
        String creationFq = null;
        try {
          ResolvedType rt = n.getType().resolve();
          if (rt != null && rt.isReferenceType()
              && rt.asReferenceType().getTypeDeclaration().isPresent()) {
            com.github.javaparser.resolution.declarations.ResolvedReferenceTypeDeclaration d =
                rt.asReferenceType().getTypeDeclaration().get();
            creationFq = uncontradictedFq(n.getType(), declFq(d), "anonymous_creation");
            if (creationFq == null) {
              creationKind = null; // the solver's kind is not trustworthy either
            } else if (d.isInterface()) {
              creationKind = "interface";
            } else if (d.isClass()) {
              creationKind = "class";
              extFq.add(creationFq);
            } else {
              creationKind = "other";
            }
          }
        } catch (UnsolvedSymbolException ignored) {
          Diag.swallowed("FileVisitor.visit#26", ignored);
        } catch (Throwable ignored) {
          Diag.swallowed("FileVisitor.visit#27", ignored);
        }
        recordLocalClassSupertype(n, extFq, extRaw, creationKind, creationFq);
      } catch (Throwable ignored) {
        Diag.swallowed("FileVisitor.visit#28", ignored);
      }
    }
    try {
      collectConstruction(n.getType());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#29", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(CastExpr n, Void arg) {
    try {
      collectTypeUsage(n.getType());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#30", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(CompilationUnit n, Void arg) {
    super.visit(n, arg);
    try {
      collectAnnotationFacts(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#31", ignored);
    }
  }

  /**
   * FW-10 (pass F02): one record per annotated declaration --
   * {target_kind: type|method|constructor|field|parameter, owner_fq,
   * name, param_types (callables), param_index / param_name
   * (parameters), line, annotations: [annotationFactJson]}. The
   * per-method `annotations` leaf list and the file-wide sets are
   * unchanged.
   */
  private void collectAnnotationFacts(CompilationUnit unit) {
    for (TypeDeclaration<?> td : unit.findAll(TypeDeclaration.class)) {
      if (td.getAnnotations().isEmpty()) continue;
      String[] ident = scopeIdentity(td);
      if (ident == null) continue;
      annotationFactsJson.add(annotationFactRecord("type", ident[0], td.getNameAsString(), null, -1, null,
          td.getBegin().map(p -> p.line).orElse(0), td.getAnnotations()));
    }
    for (CallableDeclaration<?> cd : unit.findAll(CallableDeclaration.class)) {
      String[] ident = scopeIdentity(cd.getParentNode().orElse(null));
      if (ident == null) continue;
      boolean ctor = cd instanceof ConstructorDeclaration;
      String name = ctor ? "<init>" : cd.getNameAsString();
      List<String> ptypes = paramTypesOf(cd);
      if (!cd.getAnnotations().isEmpty()) {
        annotationFactsJson.add(annotationFactRecord(ctor ? "constructor" : "method", ident[0], name, ptypes, -1, null,
            cd.getBegin().map(p -> p.line).orElse(0), cd.getAnnotations()));
      }
      for (int i = 0; i < cd.getParameters().size(); i++) {
        Parameter p = cd.getParameter(i);
        if (p.getAnnotations().isEmpty()) continue;
        annotationFactsJson.add(annotationFactRecord("parameter", ident[0], name, ptypes, i, p.getNameAsString(),
            p.getBegin().map(q -> q.line).orElse(0), p.getAnnotations()));
      }
    }
    for (FieldDeclaration fd : unit.findAll(FieldDeclaration.class)) {
      if (fd.getAnnotations().isEmpty()) continue;
      String[] ident = scopeIdentity(fd.getParentNode().orElse(null));
      if (ident == null) continue;
      for (VariableDeclarator vd : fd.getVariables()) {
        annotationFactsJson.add(annotationFactRecord("field", ident[0], vd.getNameAsString(), null, -1,
            fd.getElementType().asString(), fd.getBegin().map(q -> q.line).orElse(0), fd.getAnnotations()));
      }
    }
  }

  private String annotationFactRecord(String kind, String ownerFq, String name, List<String> ptypes, int paramIndex,
      String extra, int line, NodeList<AnnotationExpr> anns) {
    StringBuilder o = new StringBuilder("{");
    o.append("\"target_kind\":").append(jsonEscape(kind)).append(",");
    o.append("\"owner_fq\":").append(jsonEscape(ownerFq)).append(",");
    o.append("\"name\":").append(jsonEscape(name)).append(",");
    if (ptypes != null) o.append("\"param_types\":").append(jsonArrayStrings(ptypes)).append(",");
    if (paramIndex >= 0) {
      o.append("\"param_index\":").append(paramIndex).append(",");
      o.append("\"param_name\":").append(jsonEscape(extra)).append(",");
    } else if ("field".equals(kind) && extra != null) {
      o.append("\"field_type\":").append(jsonEscape(extra)).append(",");
    }
    o.append("\"line\":").append(line).append(",");
    List<String> items = new ArrayList<>();
    for (AnnotationExpr a : anns) {
      if (a != null) items.add(annotationFactJson(a));
    }
    o.append("\"annotations\":").append(jsonArrayObjects(items));
    o.append("}");
    return o.toString();
  }

  /** {name (as written), fq, fq_source: solver|qualified|import (null
   *  fq when not proven), members: {key: value}} -- a single-member
   *  annotation's value is member `value`. */
  private String annotationFactJson(AnnotationExpr a) {
    String raw = a.getNameAsString();
    String fq = null;
    String src = null;
    try {
      ResolvedAnnotationDeclaration r = a.resolve();
      if (r != null && r.getQualifiedName() != null) {
        fq = r.getQualifiedName();
        src = "solver";
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.annotationFactJson#1", ignored);
    }
    if (fq == null && raw != null && raw.contains(".")) {
      fq = raw;
      src = "qualified";
    }
    if (fq == null && raw != null) {
      for (ImportInfo ii : imports) {
        if (ii.isWildcard || ii.isStatic || ii.target == null) continue;
        String t = ii.target;
        if (t.endsWith("." + raw)) {
          fq = t;
          src = "import";
          break;
        }
      }
    }
    StringBuilder o = new StringBuilder("{");
    o.append("\"name\":").append(jsonEscape(raw)).append(",");
    o.append("\"fq\":").append(jsonStringOrNull(fq)).append(",");
    o.append("\"fq_source\":").append(jsonStringOrNull(src)).append(",");
    o.append("\"members\":{");
    List<String> members = new ArrayList<>();
    if (a.isSingleMemberAnnotationExpr()) {
      members.add(jsonEscape("value") + ":" + memberValueJson(a.asSingleMemberAnnotationExpr().getMemberValue(), 0));
    } else if (a.isNormalAnnotationExpr()) {
      int k = 0;
      for (MemberValuePair mvp : a.asNormalAnnotationExpr().getPairs()) {
        if (k++ >= MAX_ANNOTATION_MEMBERS) break;
        members.add(jsonEscape(mvp.getNameAsString()) + ":" + memberValueJson(mvp.getValue(), 0));
      }
    }
    o.append(String.join(",", members));
    o.append("}}");
    return o.toString();
  }

  // ---- FW-08/FW-09/FW-11 (pass F02): call-site registration evidence ----

  /** `"pos":[l,c],"args":[..],"args_total":n,"recv_call":{..},
   *  "receiver_decl_type":T,"receiver_decl":kind,"receiver_binding":[l,c],`
   *  (each only when known; trailing comma included). */
  private String callFactsJson(int[] pos, NodeList<Expression> args, Expression scope) {
    StringBuilder o = new StringBuilder();
    if (pos != null) o.append("\"pos\":[").append(pos[0]).append(",").append(pos[1]).append("],");
    if (args != null && !args.isEmpty()) {
      List<String> items = new ArrayList<>();
      for (int i = 0; i < args.size() && i < MAX_CALL_ARGS; i++) items.add(argJson(args.get(i), i, 0));
      o.append("\"args\":[").append(String.join(",", items)).append("],");
      if (args.size() > MAX_CALL_ARGS) o.append("\"args_total\":").append(args.size()).append(",");
    }
    if (scope != null) {
      Expression sc = unwrapExpr(scope);
      if (sc.isMethodCallExpr()) {
        int[] rp = posOf(sc.asMethodCallExpr().getName());
        if (rp != null) {
          o.append("\"recv_call\":{\"kind\":\"call\",\"name\":").append(jsonEscape(sc.asMethodCallExpr().getNameAsString()))
              .append(",\"line\":").append(rp[0]).append(",\"col\":").append(rp[1]).append("},");
        }
      } else if (sc.isNameExpr() || (args == null && simpleScopeName(sc) != null)) {
        String[] d = declOf(sc, simpleScopeName(sc));
        if (d != null) {
          if (d[0] != null) o.append("\"receiver_decl_type\":").append(jsonEscape(d[0])).append(",");
          o.append("\"receiver_decl\":").append(jsonEscape(d[1])).append(",");
          if (d[2] != null) o.append("\"receiver_binding\":[").append(d[2]).append("],");
          if (d.length > 4 && d[4] != null) o.append("\"receiver_var_init\":[").append(d[4]).append("],");
        }
      } else if (sc.isObjectCreationExpr() && !sc.asObjectCreationExpr().getAnonymousClassBody().isPresent()) {
        // Phase 4 audit G1: `new T(..).m()` -- the receiver's type is written right there.
        o.append("\"recv_new\":").append(jsonEscape(sc.asObjectCreationExpr().getType().getNameWithScope())).append(",");
      } else if (sc.isFieldAccessExpr() && sc.asFieldAccessExpr().getScope().isThisExpr()) {
        String[] d = fieldDeclOf(sc, sc.asFieldAccessExpr().getNameAsString());
        if (d != null) {
          if (d[0] != null) o.append("\"receiver_decl_type\":").append(jsonEscape(d[0])).append(",");
          o.append("\"receiver_decl\":\"field\",");
          if (d[2] != null) o.append("\"receiver_binding\":[").append(d[2]).append("],");
        }
      } else if (sc.isFieldAccessExpr() && simpleScopeName(sc.asFieldAccessExpr().getScope()) != null
          && declOf(sc, simpleScopeName(sc.asFieldAccessExpr().getScope())) == null) {
        // Java <-> Kotlin: `Type.FIELD.m()` where Type is not a visible variable -- a static field of a
        // type (`Registry.INSTANCE.lookup(..)`, `Greeter.Companion.create()`).
        o.append("\"recv_field\":{\"scope\":").append(jsonEscape(simpleScopeName(sc.asFieldAccessExpr().getScope())))
            .append(",\"name\":").append(jsonEscape(sc.asFieldAccessExpr().getNameAsString())).append("},");
      }
    }
    return o.toString();
  }

  private String argJson(Expression raw, int index, int depth) {
    Expression e = unwrapExpr(raw);
    StringBuilder o = new StringBuilder("{");
    o.append("\"index\":").append(index).append(",");
    if (e.isStringLiteralExpr()) {
      String v = e.asStringLiteralExpr().asString();
      boolean trunc = v.length() > MAX_ARG_TEXT;
      o.append("\"kind\":\"string\",\"value\":").append(jsonEscape(trunc ? v.substring(0, MAX_ARG_TEXT) : v));
      if (trunc) o.append(",\"truncated\":true");
    } else if (e.isTextBlockLiteralExpr()) {
      o.append("\"kind\":\"string\",\"value\":").append(jsonEscape(bound(e.asTextBlockLiteralExpr().asString())));
    } else if (e.isIntegerLiteralExpr() || e.isLongLiteralExpr() || e.isDoubleLiteralExpr()) {
      o.append("\"kind\":\"number\",\"value\":").append(jsonEscape(e.toString()));
    } else if (e.isBooleanLiteralExpr()) {
      o.append("\"kind\":\"bool\",\"value\":").append(jsonEscape(e.toString()));
    } else if (e.isNullLiteralExpr()) {
      o.append("\"kind\":\"null\"");
    } else if (e.isNameExpr()) {
      String nm = e.asNameExpr().getNameAsString();
      o.append("\"kind\":\"name\",\"name\":").append(jsonEscape(nm));
      String[] d = declOf(e, nm);
      if (d != null) {
        o.append(",\"decl\":").append(jsonEscape(d[1]));
        if (d[0] != null) o.append(",\"decl_type\":").append(jsonEscape(d[0]));
        if (d[2] != null) o.append(",\"binding\":[").append(d[2]).append("]");
        if (d[3] != null) o.append(",\"const_value\":").append(jsonEscape(d[3]));
      }
    } else if (e.isMethodReferenceExpr()) {
      MethodReferenceExpr mr = e.asMethodReferenceExpr();
      Expression sc = mr.getScope();
      String kind;
      if (sc.isThisExpr()) kind = "this";
      else if (sc.isSuperExpr()) kind = "super";
      else if (sc.isTypeExpr()) kind = "type";
      else if (sc.isNameExpr()) kind = "name";
      else kind = "expr";
      // `x::m` parses as a type scope; a visible variable named x wins
      String[] varDecl = null;
      String scopeName = sc.isNameExpr() ? sc.asNameExpr().getNameAsString()
          : (sc.isTypeExpr() && !sc.toString().contains(".") ? sc.toString() : null);
      if (scopeName != null) {
        varDecl = declOf(sc, scopeName);
        if (varDecl != null) kind = "name";
      }
      o.append("\"kind\":\"method_ref\",\"name\":").append(jsonEscape(mr.getIdentifier()))
          .append(",\"scope_kind\":").append(jsonEscape(kind))
          .append(",\"scope\":").append(jsonEscape(bound(sc.toString())));
      if (varDecl != null) {
        o.append(",\"decl\":").append(jsonEscape(varDecl[1]));
        if (varDecl[0] != null) o.append(",\"decl_type\":").append(jsonEscape(varDecl[0]));
      }
    } else if (e.isLambdaExpr()) {
      LambdaExpr le = e.asLambdaExpr();
      List<String> ps = new ArrayList<>();
      for (Parameter p : le.getParameters()) ps.add(p.getNameAsString());
      o.append("\"kind\":\"lambda\",\"params\":").append(jsonArrayStrings(ps));
      int ord = lambdaOrdinal(le);
      if (ord > 0) o.append(",\"lambda\":").append(ord);
    } else if (e.isMethodCallExpr()) {
      MethodCallExpr mc = e.asMethodCallExpr();
      o.append("\"kind\":\"call\",\"name\":").append(jsonEscape(mc.getNameAsString()));
      mc.getScope().ifPresent(sc -> o.append(",\"scope\":").append(jsonEscape(bound(sc.toString()))));
      int[] p = posOf(mc.getName());
      if (p != null) o.append(",\"line\":").append(p[0]).append(",\"col\":").append(p[1]);
      if (depth == 0 && !mc.getArguments().isEmpty()) {
        List<String> items = new ArrayList<>();
        for (int i = 0; i < mc.getArguments().size() && i < MAX_CALL_ARGS; i++) {
          items.add(argJson(mc.getArguments().get(i), i, depth + 1));
        }
        o.append(",\"args\":[").append(String.join(",", items)).append("]");
      }
    } else if (e.isObjectCreationExpr()) {
      ObjectCreationExpr oc = e.asObjectCreationExpr();
      o.append("\"kind\":\"new\",\"type\":").append(jsonEscape(oc.getType().getNameWithScope()));
      if (oc.getAnonymousClassBody().isPresent()) o.append(",\"anonymous\":true");
    } else if (e.isBinaryExpr() && e.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS) {
      String[] c = concatOf(e);
      if (c != null) {
        o.append("\"kind\":\"concat\",\"value\":").append(jsonEscape(bound(c[0])));
        if ("1".equals(c[1])) o.append(",\"partial\":true");
      }
      // Phase 7 (2026-12-02): the operands, left to right (a constant of another type is a field_access part)
      List<Expression> ops = new ArrayList<>();
      flattenPlus(e, ops);
      if (ops.size() <= 8 && depth < 3) {
        List<String> parts = new ArrayList<>();
        for (int i = 0; i < ops.size(); i++) parts.add(argJson(ops.get(i), i, depth + 1));
        if (c == null) o.append("\"kind\":\"other\",\"value\":").append(jsonEscape(bound(e.toString())));
        o.append(",\"parts\":[").append(String.join(",", parts)).append("]");
      } else if (c == null) {
        o.append("\"kind\":\"other\",\"value\":").append(jsonEscape(bound(e.toString())));
      }
    } else if (e.isFieldAccessExpr()) {
      o.append("\"kind\":\"field_access\",\"name\":").append(jsonEscape(e.asFieldAccessExpr().getNameAsString()))
          .append(",\"scope\":").append(jsonEscape(bound(e.asFieldAccessExpr().getScope().toString())));
    } else {
      o.append("\"kind\":\"other\",\"value\":").append(jsonEscape(bound(e.toString())));
    }
    o.append("}");
    return o.toString();
  }

  /** 1-based source-order ordinal of a lambda among the lambdas of its
   *  enclosing callable (0 outside a callable). */
  private int lambdaOrdinal(LambdaExpr le) {
    Optional<CallableDeclaration> c = le.findAncestor(CallableDeclaration.class);
    if (!c.isPresent()) return 0;
    int i = 0;
    for (LambdaExpr x : c.get().findAll(LambdaExpr.class)) {
      i++;
      if (x == le) return i;
    }
    return 0;
  }

  private void flattenPlus(Expression e, List<Expression> out) {
    Expression x = unwrapExpr(e);
    if (x.isBinaryExpr() && x.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS) {
      flattenPlus(x.asBinaryExpr().getLeft(), out);
      flattenPlus(x.asBinaryExpr().getRight(), out);
    } else {
      out.add(x);
    }
  }

  /** {folded text, "1" when some operand is not a literal / constant}. */
  private String[] concatOf(Expression e) {
    Expression x = unwrapExpr(e);
    if (x.isStringLiteralExpr()) return new String[] { x.asStringLiteralExpr().asString(), "0" };
    if (x.isBinaryExpr() && x.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS) {
      String[] l = concatOf(x.asBinaryExpr().getLeft());
      String[] r = concatOf(x.asBinaryExpr().getRight());
      if (l == null && r == null) return null;
      if (l == null) l = new String[] { "{?}", "1" };
      if (r == null) r = new String[] { "{?}", "1" };
      return new String[] { l[0] + r[0], ("1".equals(l[1]) || "1".equals(r[1])) ? "1" : "0" };
    }
    if (x.isNameExpr()) {
      String[] d = declOf(x, x.asNameExpr().getNameAsString());
      if (d != null && d[3] != null) return new String[] { d[3], "0" };
    }
    return null;
  }

  /**
   * Declaration of simple name `name` visible at `at`, walking outward:
   * earlier local declarations of enclosing blocks, for/catch/resource
   * variables, lambda and callable parameters, fields of enclosing types.
   * {written type or null (`var`, untyped lambda param), kind
   * (local|param|lambda_param|field), binding "l,c" of a method-call /
   * `new` initializer when the variable is never re-assigned (locals:
   * in the declaring block; fields: final), constant string value of a
   * final string-literal local / field}; null when not found.
   */
  private String[] declOf(Node at, String name) {
    // CR01-D: a pattern variable (`o instanceof Foo name`, switch / record
    // patterns) of this name in the enclosing callable: flow scoping is not
    // modelled, so the binding is unknown rather than an outer variable.
    Node encl = at.getParentNode().orElse(null);
    while (encl != null && !(encl instanceof CallableDeclaration) && !(encl instanceof LambdaExpr)
        && !(encl instanceof InitializerDeclaration) && !(encl instanceof TypeDeclaration)) {
      encl = encl.getParentNode().orElse(null);
    }
    if (encl != null && !(encl instanceof TypeDeclaration)) {
      for (TypePatternExpr tp : encl.findAll(TypePatternExpr.class)) {
        if (tp.getNameAsString().equals(name)) return null;
      }
    }
    boolean crossedInheritingType = false;
    Node child = at;
    Node cur = at.getParentNode().orElse(null);
    while (cur != null) {
      if (crossedInheritingType) {
        // CR01-D: beyond a class with a supertype (or an anonymous class), an
        // inherited member of that class would win over any outer variable
        // (JLS 6.4.1); inherited members are not modelled here.
        return null;
      }
      if (cur instanceof ForStmt) {
        // CR01-D: `for (T x = ..; ..; ..)` initialization variables.
        for (Expression ie : ((ForStmt) cur).getInitialization()) {
          if (ie.isVariableDeclarationExpr()) {
            for (VariableDeclarator vd : ie.asVariableDeclarationExpr().getVariables()) {
              if (vd.getNameAsString().equals(name)) {
                String t = vd.getType().asString();
                return new String[] { "var".equals(t) ? null : t, "local", null, null };
              }
            }
          }
        }
      } else if (cur instanceof TryStmt && !(child instanceof CatchClause)
          && !(((TryStmt) cur).getFinallyBlock().isPresent() && ((TryStmt) cur).getFinallyBlock().get() == child)) {
        // CR01-D: try-with-resources variables (in scope in the try block).
        for (Expression re : ((TryStmt) cur).getResources()) {
          if (re.isVariableDeclarationExpr()) {
            for (VariableDeclarator vd : re.asVariableDeclarationExpr().getVariables()) {
              if (vd.getNameAsString().equals(name)) {
                String t = vd.getType().asString();
                return new String[] { "var".equals(t) ? null : t, "local", null, null };
              }
            }
          }
        }
      } else if (cur instanceof ObjectCreationExpr && ((ObjectCreationExpr) cur).getAnonymousClassBody().isPresent()
          && child != ((ObjectCreationExpr) cur).getType() && !((ObjectCreationExpr) cur).getArguments().contains(child)) {
        // CR01-D: inside an anonymous class body: its own fields first, then
        // stop (its supertype's inherited members would shadow outer names).
        for (BodyDeclaration<?> bd : ((ObjectCreationExpr) cur).getAnonymousClassBody().get()) {
          if (bd instanceof FieldDeclaration) {
            for (VariableDeclarator vd : ((FieldDeclaration) bd).getVariables()) {
              if (vd.getNameAsString().equals(name)) return localDecl(vd, null, ((FieldDeclaration) bd).isFinal(), "field");
            }
          }
        }
        crossedInheritingType = true;
      }
      if (cur instanceof BlockStmt) {
        VariableDeclarator found = null;
        boolean isFinal = false;
        for (Statement st : ((BlockStmt) cur).getStatements()) {
          if (st == child) break;
          if (st.isExpressionStmt() && st.asExpressionStmt().getExpression().isVariableDeclarationExpr()) {
            VariableDeclarationExpr vde = st.asExpressionStmt().getExpression().asVariableDeclarationExpr();
            for (VariableDeclarator vd : vde.getVariables()) {
              if (vd.getNameAsString().equals(name)) {
                found = vd;
                isFinal = vde.isFinal();
              }
            }
          }
        }
        if (found != null) return localDecl(found, cur, isFinal, "local");
      } else if (cur instanceof LambdaExpr) {
        for (Parameter p : ((LambdaExpr) cur).getParameters()) {
          if (p.getNameAsString().equals(name)) {
            String t = p.getType() instanceof UnknownType ? null : p.getType().asString();
            return new String[] { t, "lambda_param", null, null };
          }
        }
      } else if (cur instanceof CallableDeclaration) {
        for (Parameter p : ((CallableDeclaration<?>) cur).getParameters()) {
          if (p.getNameAsString().equals(name)) return new String[] { p.getType().asString(), "param", null, null };
        }
      } else if (cur instanceof ForEachStmt) {
        for (VariableDeclarator vd : ((ForEachStmt) cur).getVariable().getVariables()) {
          if (vd.getNameAsString().equals(name)) return new String[] { vd.getType().asString(), "local", null, null };
        }
      } else if (cur instanceof CatchClause) {
        Parameter p = ((CatchClause) cur).getParameter();
        if (p.getNameAsString().equals(name)) return new String[] { p.getType().asString(), "local", null, null };
      } else if (cur instanceof TypeDeclaration) {
        String[] f = fieldDeclOf(cur, name);
        if (f != null) return f;
        if (cur instanceof ClassOrInterfaceDeclaration) {
          ClassOrInterfaceDeclaration cd = (ClassOrInterfaceDeclaration) cur;
          if (!cd.getExtendedTypes().isEmpty() || (!cd.isInterface() && !cd.getImplementedTypes().isEmpty())) {
            crossedInheritingType = true;
          }
        } else if (!(cur instanceof RecordDeclaration)) {
          crossedInheritingType = true;   // enum / annotation: implicit or unknown members
        }
      }
      child = cur;
      cur = cur.getParentNode().orElse(null);
    }
    return null;
  }

  private String[] fieldDeclOf(Node at, String name) {
    Node cur = at;
    while (cur != null && !(cur instanceof TypeDeclaration)) cur = cur.getParentNode().orElse(null);
    if (cur == null) return null;
    for (FieldDeclaration fd : ((TypeDeclaration<?>) cur).getFields()) {
      for (VariableDeclarator vd : fd.getVariables()) {
        if (vd.getNameAsString().equals(name)) return localDecl(vd, null, fd.isFinal(), "field");
      }
    }
    return null;
  }

  private String[] localDecl(VariableDeclarator vd, Node block, boolean isFinal, String kind) {
    String t = vd.getType().asString();
    boolean isVarDecl = "var".equals(t);
    if (isVarDecl) t = null;
    String binding = null;
    String constValue = null;
    boolean reassigned = false;
    if (block != null) {
      for (AssignExpr ae : block.findAll(AssignExpr.class)) {
        Expression target = ae.getTarget();
        if (target.isNameExpr() && target.asNameExpr().getNameAsString().equals(vd.getNameAsString())) reassigned = true;
      }
    } else if (!isFinal) {
      reassigned = true;
    }
    if (vd.getInitializer().isPresent() && !reassigned) {
      Expression init = unwrapExpr(vd.getInitializer().get());
      int[] p = null;
      if (init.isMethodCallExpr()) p = posOf(init.asMethodCallExpr().getName());
      else if (init.isObjectCreationExpr()) p = posOf(init.asObjectCreationExpr().getType());
      if (p != null) binding = p[0] + "," + p[1];
      if (init.isStringLiteralExpr() && (isFinal || block != null)) constValue = init.asStringLiteralExpr().asString();
      // Phase 7 (2026-12-02): a `+` of literals and constants (`LIST = BASE + "/orders"`) is a constant too
      if (constValue == null && (isFinal || block != null) && init.isBinaryExpr()
          && init.asBinaryExpr().getOperator() == BinaryExpr.Operator.PLUS && constFolding < 8) {
        constFolding++;
        try {
          String[] c = concatOf(init);
          if (c != null && "0".equals(c[1])) constValue = c[0];
        } finally {
          constFolding--;
        }
      }
    }
    // 2026-12-02: a `var` local's static type is its initializer's, whatever is assigned to it later (JLS 14.4.1).
    // A reassigned `var` gets no binding (the value may be another object), but its type is still known: written
    // in `new T(..)`, or the declared return type of the initializer call, linked by `receiver_var_init`.
    String varInit = null;
    if (isVarDecl && reassigned && block != null && vd.getInitializer().isPresent()) {
      Expression init = unwrapExpr(vd.getInitializer().get());
      if (init.isObjectCreationExpr() && !init.asObjectCreationExpr().getAnonymousClassBody().isPresent()) {
        t = init.asObjectCreationExpr().getType().getNameWithScope();
      } else if (init.isMethodCallExpr()) {
        int[] p = posOf(init.asMethodCallExpr().getName());
        if (p != null) varInit = p[0] + "," + p[1];
      }
    }
    return new String[] { t, kind, binding, constValue, varInit };
  }

  @Override
  public void visit(MethodCallExpr n, Void arg) {
    try {
      n.getScope().ifPresent(this::collectTypeFromExpr);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#32", ignored);
    }
    try {
      recordMethodCall(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#33", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(MethodReferenceExpr n, Void arg) {
    try {
      recordMethodReference(n);
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#34", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(FieldAccessExpr n, Void arg) {
    try {
      collectTypeFromExpr(n.getScope());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#35", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(VariableDeclarationExpr n, Void arg) {
    try {
      collectTypeUsage(n.getElementType());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#36", ignored);
    }
    super.visit(n, arg);
  }

  @Override
  public void visit(Parameter n, Void arg) {
    try {
      collectTypeUsage(n.getType());
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.visit#37", ignored);
    }
    super.visit(n, arg);
  }


  /** The file's JSON record, once the visitor has walked the compilation unit. */
  String toJson(Path filePath, String parseStatus, List<String> problems, int locCode) {
    TreeSet<String> exports = new TreeSet<>(declaredTypesFq);

    List<String> importsJson = new ArrayList<>();
    for (ImportInfo ii : imports) importsJson.add(ii.toJson());

    String primaryType = null;
    String primaryTypeFq = null;
    try {
      for (TypeDeclaration<?> td : cu.getTypes()) {
        if (td != null) {
          primaryType = td.getNameAsString();
          if (primaryType != null && pkg != null && !pkg.isEmpty()) primaryTypeFq = pkg + "." + primaryType;
          else primaryTypeFq = primaryType;
          break;
        }
      }
    } catch (Throwable ignored) {
      Diag.swallowed("FileVisitor.toJson#1", ignored);
    }

    StringBuilder out = new StringBuilder();
    out.append("{");
    out.append("\"ok\":true,");
    out.append("\"error\":null,");
    out.append("\"file\":").append(jsonEscape(filePath.toString())).append(",");
    out.append("\"path\":").append(jsonEscape(filePath.toString())).append(",");
    out.append("\"is_module_info\":").append(jsonBool(sawModuleInfo[0] || filePath.getFileName().toString().equals("module-info.java"))).append(",");
    out.append("\"parse_status\":").append(jsonEscape(parseStatus)).append(",");
    out.append("\"problems\":").append(jsonArrayStrings(problems)).append(",");

    out.append("\"package\":").append(pkg == null ? "null" : jsonEscape(pkg)).append(",");
    out.append("\"primary_type\":").append(jsonStringOrNull(primaryType)).append(",");
    out.append("\"primary_type_fq\":").append(jsonStringOrNull(primaryTypeFq)).append(",");

    out.append("\"loc_code\":").append(locCode).append(",");

    out.append("\"imports\":").append(jsonArrayObjects(importsJson)).append(",");

    out.append("\"declared_types\":").append(jsonArrayStrings(declaredTypes)).append(",");
    out.append("\"declared_types_fq\":").append(jsonArrayStrings(declaredTypesFq)).append(",");
    out.append("\"local_declared_types_fq\":").append(jsonArrayStrings(localDeclaredTypesFq)).append(",");

    out.append("\"methods\":").append(jsonArrayStrings(methods)).append(",");
    out.append("\"fields\":").append(jsonArrayStrings(fields)).append(",");
    out.append("\"enum_constants\":").append(jsonArrayStrings(enumConstants)).append(",");
    out.append("\"record_components\":").append(jsonArrayStrings(recordComponents)).append(",");

    out.append("\"method_calls\":").append(jsonArrayObjects(methodCallsJson)).append(",");
    out.append("\"method_decls\":").append(jsonArrayObjects(methodDeclsJson)).append(",");
    out.append("\"producer_hints\":").append(jsonArrayObjects(producerHintsJson)).append(",");
    out.append("\"receiver_binds\":").append(jsonArrayObjects(receiverBindsJson)).append(",");
    out.append("\"class_supertypes\":").append(jsonArrayObjects(classSupertypesJson)).append(",");
    out.append("\"local_types\":").append(jsonArrayObjects(localTypesJson)).append(",");
    out.append("\"local_method_decls\":").append(jsonArrayObjects(localMethodDeclsJson)).append(",");
    out.append("\"constructor_decls\":").append(jsonArrayObjects(constructorDeclsJson)).append(",");
    out.append("\"lombok_types\":").append(jsonArrayObjects(lombokTypesJson)).append(",");
    out.append("\"string_consts\":").append(jsonArrayObjects(stringConstsJson)).append(",");
    {
      List<String> jtm = new ArrayList<>();
      for (Map.Entry<String, Set<String>> e : jdkTypeMethods.entrySet()) {
        jtm.add("{\"fq\":" + jsonEscape(e.getKey()) + ",\"methods\":" + jsonArrayStrings(new ArrayList<>(e.getValue())) + "}");
      }
      out.append("\"jdk_type_methods\":").append(jsonArrayObjects(jtm)).append(",");
    }
    out.append("\"local_class_supertypes\":").append(jsonArrayObjects(localClassSupertypesJson)).append(",");
    out.append("\"type_interfaces\":").append(jsonArrayObjects(typeInterfacesJson)).append(",");
    out.append("\"solver_rejected_bindings\":").append(jsonArrayObjects(boundedList(solverRejectedJson))).append(",");

    out.append("\"annotations\":").append(jsonArrayStrings(annotationsRaw)).append(",");
    out.append("\"annotations_fq\":").append(jsonArrayStrings(annotationsFq)).append(",");
    out.append("\"annotation_facts\":").append(jsonArrayObjects(annotationFactsJson)).append(",");

    out.append("\"extends\":").append(jsonArrayStrings(extendsRaw)).append(",");
    out.append("\"extends_fq\":").append(jsonArrayStrings(extendsFq)).append(",");
    out.append("\"implements\":").append(jsonArrayStrings(implementsRaw)).append(",");
    out.append("\"implements_fq\":").append(jsonArrayStrings(implementsFq)).append(",");

    out.append("\"refs_raw\":").append(jsonArrayStrings(refsRaw)).append(",");
    out.append("\"refs_fq\":").append(jsonArrayStrings(refsFq)).append(",");

    out.append("\"constructs_raw\":").append(jsonArrayStrings(constructsRaw)).append(",");
    out.append("\"constructs_fq\":").append(jsonArrayStrings(constructsFq)).append(",");

    out.append("\"module_requires\":").append(jsonArrayStrings(moduleRequires)).append(",");
    out.append("\"module_exports\":").append(jsonArrayStrings(moduleExports)).append(",");
    out.append("\"module_opens\":").append(jsonArrayStrings(moduleOpens)).append(",");
    out.append("\"module_uses\":").append(jsonArrayStrings(moduleUses)).append(",");
    out.append("\"module_provides\":").append(jsonArrayStrings(moduleProvides)).append(",");

    out.append("\"exports\":").append(jsonArrayStrings(exports));
    out.append("}");

    return out.toString();
  }
}
