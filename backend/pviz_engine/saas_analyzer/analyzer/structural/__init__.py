# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/structural/__init__.py
"""
Shared structural bucket builder (fork patch 0043, LANGUAGE-EXPANSION-01).

A registered bucket language (analyzer/bucket_languages.py) whose trusted helper emits the
compact fact document below gets its whole artifact set from this package: folder index,
nodefacts, file edges, call graph, method ownership (and an empty framework-facts artifact that
a language's framework adapters fill). The language package only provides the helper, the
helper's invocation options and, optionally, framework adapters.

Fact document `pviz.lang_facts@v1` (one JSON object, written by the helper):

  {"schema": "pviz.lang_facts@v1", "language": "<canonical>",
   "helper": {"name": str, "version": str},
   "analysis": {"mode": "semantic" | "syntax", ...helper-specific counts...},
   "files": {"<repo-relative posix path>": {
       "parse_status": "ok" | "recovered" | "error",   # recovered = parsed with syntax errors
       "error": str | null,
       "namespace": str | null,                        # primary namespace / package
       "imports": [{"name": str, "alias": str|null, "kind": str, "line": int,
                    "target": str|null}],              # target = internal type/function id when known
       "types":   [{"id": str, "name": str, "kind": "class"|"interface"|"struct"|"enum"|"record"|"trait",
                    "line": int, "end_line": int, "partial": bool,
                    "bases": [{"name": str, "id": str|null, "relation": "extends"|"implements"|"uses",
                               "status": "RESOLVED"|"EXTERNAL"|"UNRESOLVED"}],
                    "attributes": [{"name": str, "args": [str], "line": int}]}],
       "methods": [{"id": str, "name": str, "owner": str|null, "kind": "method"|"constructor"|"function",
                    "line": int, "end_line": int, "static": bool, "visibility": str|null,
                    "attributes": [{"name": str, "args": [str], "line": int}]}],
       "calls":   [{"caller": str|null,                # method id; null = file body
                    "name": str, "line": int,
                    "receiver": str|null,              # receiver text, for diagnostics
                    "receiver_kind": "this"|"self"|"static"|"parent"|"class"|"typed"|"variable"|
                                     "expression"|"none"|"function"|"new",
                    "receiver_type": str|null,         # owner id the receiver is known to be (class / typed / new)
                    "target": str|null,                # method id the helper resolved semantically
                    "external": str|null,              # external (non-repository) target name
                    "candidates": [str],               # helper-side ambiguity
                    "hint": "missing_dependency"|"dynamic"|null,     # why it is unresolved (patch 0044)
                    "args": [str], "type_args": [str],               # framework-relevant calls only (patch 0045)
                    "context": [str]}],                              # enclosing framework scopes (patch 0048)
       "references": [{"id": str, "line": int}]        # resolved internal type references
   }}}

Framework adapters (patch 0045): callables `adapter(model, ctx) -> {"detections", "registrations",
"declarations", "diagnostics", "extra_relations"}` built with analyzer_store.framework_facts
(make_detection / make_registration); the builder assembles them with framework_facts.build_artifact
(durable ids, REGISTERS relations, coverage), so every framework rule of the store applies.

Ids are language-native qualified names (owner ids for types, `<owner><sep><name>` for methods);
the artifacts qualify them by file exactly like the other languages (`<file>#<qualified>`).
Nothing is inferred beyond what the facts state: a call becomes RESOLVED_INTERNAL only from a
helper-resolved target or a deterministic lookup (this/self/static/parent/class/typed receivers
through declared types and their declared bases); everything else stays UNRESOLVED, EXTERNAL or
AMBIGUOUS with its reason.
"""

FACTS_SCHEMA = "pviz.lang_facts@v1"
