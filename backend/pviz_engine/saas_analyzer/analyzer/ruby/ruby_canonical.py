# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence


@dataclass(frozen=True)
class ResolveResult:
    kind: str          # "internal" | "external" | "dynamic"
    spec: str          # normalized spec as given
    resolved: Optional[str]  # rel_path of the target file, or None
    reason: str = ""


# ---------------------------------------------------------------------------
# Ruby stdlib / gem prefixes
#
# Rule: a require spec whose first path segment matches one of these is
# treated as external. The prefixes end with "/" so that "json" matches
# "json" and "json/add/core" but NOT a user gem named "jsonify".
# ---------------------------------------------------------------------------
RUBY_STDLIB_PREFIXES = (
    # Core stdlib (Ruby 3.x)
    "abbrev", "base64", "benchmark", "bigdecimal", "bundler",
    "cgi", "coverage", "csv", "date", "dbm", "debug",
    "delegate", "digest", "drb", "English", "erb", "etc",
    "expect", "fcntl", "fiddle", "fileutils", "find", "forwardable",
    "gdbm", "getoptlong", "io/", "ipaddr", "irb", "json",
    "logger", "matrix", "monitor", "mutex_m", "net/", "nkf",
    "objspace", "observer", "open-uri", "open3", "openssl", "optparse",
    "ostruct", "pathname", "pp", "prettyprint", "prime", "pstore",
    "psych", "pty", "rake", "rbconfig", "rdoc", "readline",
    "resolv", "rexml/", "rinda/", "ripper", "rss/", "rubygems",
    "securerandom", "set", "shellwords", "singleton", "socket",
    "stringio", "strscan", "sync", "syslog", "tempfile", "time",
    "timeout", "tmpdir", "tracer", "tsort", "un", "unicode_normalize",
    "uri", "weakref", "webrick", "win32ole", "yaml", "zlib",
    # Common gems that are never internal
    "rails", "active_record", "active_support", "active_model",
    "action_controller", "action_view", "action_mailer", "action_cable",
    "action_dispatch", "sprockets", "turbo", "stimulus",
    "sidekiq", "resque", "delayed_job",
    "devise", "pundit", "cancancan",
    "carrierwave", "shrine", "active_storage",
    "httparty", "faraday", "rest-client", "typhoeus",
    "nokogiri", "mechanize",
    "rspec", "minitest", "factory_bot", "faker", "capybara", "webmock",
    "pry", "byebug", "amazing_print",
    "dotenv", "figaro",
    "redis", "hiredis", "connection_pool",
    "pg", "mysql2", "sqlite3",
    "bootsnap", "listen", "spring",
    "thor", "gli", "highline",
    "jwt", "bcrypt", "rack",
)

_STDLIB_BARE: frozenset[str] = frozenset({
    "json", "yaml", "csv", "set", "date", "time", "logger",
    "pathname", "fileutils", "tempfile", "open-uri",
    "rubygems", "bundler", "rake", "rails",
    "active_record", "active_support",
    "rspec", "minitest",
})


def normalize_ruby_require_spec(spec: str) -> str:
    """Normalize a static Ruby require spec without resolving it."""
    s = (spec or "").strip().replace("\\", "/")
    if not s:
        return ""

    while s.startswith("./"):
        s = s[2:]

    if s.endswith(".rb"):
        s = s[:-3]

    return s.strip("/")


def is_stdlib_or_gem_require(spec: str) -> bool:
    """
    Return True when a spec is an unambiguous stdlib or known-gem request.

    The decision is intentionally based on Ruby's request string, not on a
    coincidental local filename. Folder-index provider resolution remains the
    authority for project-local paths.
    """
    s = normalize_ruby_require_spec(spec)
    if not s:
        return False

    first_segment = s.split("/", 1)[0]
    if first_segment in _STDLIB_BARE:
        return True

    # Match package namespaces, not arbitrary string prefixes.  For example,
    # ``rails`` and ``rails/all`` are known external requests, while a local
    # ``rails_helper`` must remain eligible for a proven internal provider.
    # The same distinction matters for ``capybara_helper`` and
    # ``json_with_indifferent_access``.
    for raw_prefix in RUBY_STDLIB_PREFIXES:
        package = raw_prefix.rstrip("/")
        if s == package or s.startswith(f"{package}/"):
            return True

    return False


def fq_decl(module_name: Optional[str], simple: str) -> Optional[str]:
    """Build a fully-qualified Ruby constant name: Module::Simple."""
    mod = (module_name or "").strip()
    name = (simple or "").strip()
    if not name:
        return None
    return f"{mod}::{name}" if mod else name


def _normalized_paths(values: object) -> List[str]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple, set, frozenset)):
        return []

    out = {
        str(value).replace("\\", "/").strip("/")
        for value in values
        if str(value).strip()
    }
    return sorted(out)


def _provider_files_for_spec(
    *,
    spec: str,
    require_spec_to_files: Mapping[str, Sequence[str]],
) -> List[str]:
    """
    Look up a static request in the provider index.

    The index is expected to be `normalized require spec -> provider files`, but
    accepts either suffix form to preserve compatibility with older extractors.
    """
    candidates = (spec, f"{spec}.rb")
    for key in candidates:
        files = require_spec_to_files.get(key)
        normalized = _normalized_paths(files)
        if normalized:
            return normalized
    return []


def _unique_decl_file(
    *,
    fq_name: str,
    fq_decl_to_file: Mapping[str, str],
    fq_decl_to_files: Optional[Mapping[str, Sequence[str]]],
) -> Optional[str]:
    """
    Return an exact declaration owner only when it is unique.

    `fq_decl_to_files` is the authoritative map when supplied. The legacy
    single-owner map remains a compatibility fallback for callers that have
    already filtered ambiguity upstream.
    """
    if fq_decl_to_files is not None:
        candidates = _normalized_paths(fq_decl_to_files.get(fq_name))
        return candidates[0] if len(candidates) == 1 else None

    legacy = str(fq_decl_to_file.get(fq_name) or "").replace("\\", "/").strip("/")
    return legacy or None


def resolve_ruby_require(
    spec: str,
    *,
    kind: str = "require",
    require_spec_to_files: Mapping[str, Sequence[str]],
    fq_decl_to_file: Mapping[str, str],
    fq_decl_to_files: Optional[Mapping[str, Sequence[str]]] = None,
) -> List[ResolveResult]:
    """
    Resolve one static Ruby require request into internal/external results.

    Resolution order:
      1. Empty request -> no result.
      2. Known stdlib/gem request -> external.
      3. Provider index -> internal provider file(s).
      4. Camelized declaration fallback -> one uniquely owned internal file.
      5. No exact resolution -> external.

    This function does not rank ambiguous provider candidates. The FolderIndex
    layer owns source-aware provider ranking. It also does not attempt to infer
    relative paths from `require_relative` without the caller path; extractor
    provider indexes must supply that resolution.
    """
    if not spec or not str(spec).strip():
        return []

    norm = normalize_ruby_require_spec(spec)
    if not norm:
        return []

    if is_stdlib_or_gem_require(norm):
        return [
            ResolveResult(
                kind="external",
                spec=norm,
                resolved=None,
                reason="stdlib_or_gem",
            )
        ]

    providers = _provider_files_for_spec(
        spec=norm,
        require_spec_to_files=require_spec_to_files,
    )
    if providers:
        reason = (
            "require_relative_provider_index"
            if kind == "require_relative"
            else "require_provider_index"
        )
        return [
            ResolveResult(
                kind="internal",
                spec=norm,
                resolved=provider,
                reason=reason,
            )
            for provider in providers
        ]

    camelled = _camelize_path(norm)
    if camelled:
        declared_file = _unique_decl_file(
            fq_name=camelled,
            fq_decl_to_file=fq_decl_to_file,
            fq_decl_to_files=fq_decl_to_files,
        )
        if declared_file:
            return [
                ResolveResult(
                    kind="internal",
                    spec=norm,
                    resolved=declared_file,
                    reason="fq_decl_match_exact",
                )
            ]

    return [
        ResolveResult(
            kind="external",
            spec=norm,
            resolved=None,
            reason=(
                "require_relative_not_indexed"
                if kind == "require_relative"
                else "spec_not_found"
            ),
        )
    ]


def _camelize_path(spec: str) -> str:
    """
    Convert a require path to a Ruby constant name heuristic.

    Example: ``my_module/my_class`` -> ``MyModule::MyClass``.
    """
    segments: List[str] = []
    for part in spec.split("/"):
        words = part.split("_")
        segment = "".join(word.capitalize() for word in words if word)
        if segment:
            segments.append(segment)
    return "::".join(segments)
