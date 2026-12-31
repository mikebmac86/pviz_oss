# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/candidate_edges.py
"""Candidate call edges for receivers of unknown type (REMEDIATION Phase 4, finding M18; owner decision
2026-11-12, option b).

    app.get('/', function (req, res) { res.send('ok') })      # JavaScript: `res` is a callback parameter
    @app.call(env)                                             # Ruby: `@app` is whatever was assigned

The receiver has no declared or provable type, so every resolution rule refuses the call: it stays
UNRESOLVED and there is no edge. That is right for `RESOLVED_INTERNAL`, whose edges are proven (sampled
precision 100%), and it leaves dynamically typed frameworks with a thin graph.

A CANDIDATE is a second, weaker kind of answer, kept apart from the first:

  - the call site keeps its status (UNRESOLVED) and its reason; nothing is added to RESOLVED_INTERNAL,
    to `call_graph.edges` or to any count derived from them;
  - the record gains `candidate_callee_file` / `candidate_callee_symbol` / `candidate_basis`, and the bundle
    lists the grouped result under `call_graph.candidate_edges` with its own totals in the summary;
  - the basis is stated. Today there is one: UNIQUE_NAME - the repository declares exactly ONE function or
    method with the called name, and the name is not one that the language's own objects answer
    (`push`, `get`, `to_s`, `each`: see BUILTIN_METHOD_NAMES). "The only thing in this repository that
    is called `sendFile`" is evidence, not proof: the receiver may be a library object with a method of
    the same name.

Consumers that want proven edges read `edges` exactly as before. Consumers that want reach (impact
analysis, "who might call this") may add `candidate_edges`, knowing what they are. The measured
precision of candidates is reported separately from the precision of resolved edges (tests/accuracy).
"""
from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

CANDIDATE_BASIS_UNIQUE_NAME = "unique_callable_name_in_repository"
# Go (Phase 4 audit G7): a call through an interface value whose interface has exactly ONE implementing type
# in the repository. Dynamic dispatch has no proven target (another package, a test double or a value
# built by reflection may implement the interface too), but there is one place the call can go in this
# repository: offered as a candidate, never an edge.
CANDIDATE_BASIS_SOLE_IMPLEMENTATION = "sole_internal_implementation_of_interface"
CANDIDATE_CONFIDENCE = 0.3

# Method names the language's own objects answer. A call of one of these on an unknown receiver says
# nothing about the repository, however unique the repository's own declaration of that name is.
_JS_BUILTIN_METHODS = frozenset("""
apply bind call toString toLocaleString valueOf hasOwnProperty isPrototypeOf propertyIsEnumerable constructor
at concat copyWithin entries every fill filter find findIndex findLast findLastIndex flat flatMap forEach includes
indexOf join keys lastIndexOf map pop push reduce reduceRight reverse shift slice some sort splice toReversed
toSorted toSpliced unshift values with length
charAt charCodeAt codePointAt endsWith localeCompare match matchAll normalize padEnd padStart repeat replace
replaceAll search split startsWith substring substr toLowerCase toUpperCase toLocaleLowerCase toLocaleUpperCase
trim trimEnd trimStart
toFixed toPrecision toExponential
then catch finally
get set has delete clear add size
getTime getDate getDay getFullYear getHours getMinutes getMonth getSeconds getMilliseconds toISOString toJSON
toDateString toTimeString setTime setDate setFullYear setHours setMinutes setMonth setSeconds
test exec
on once off emit addListener removeListener removeAllListeners listeners prependListener addEventListener
removeEventListener dispatchEvent
write end pipe unpipe read destroy pause resume close open abort
next return throw
log error warn info debug trace assert
""".split())

_RUBY_BUILTIN_METHODS = frozenset("""
new class is_a? kind_of? instance_of? respond_to? send public_send __send__ method methods instance_variable_get
instance_variable_set instance_variables instance_variable_defined? nil? frozen? freeze dup clone tap then
yield_self itself inspect to_s to_str to_sym to_i to_f to_a to_ary to_h to_hash to_proc to_r to_c to_json hash
eql? equal? object_id display extend instance_eval instance_exec define_singleton_method singleton_class
== != === =~ !~ <=> < > <= >= + - * / % ** << >> & | ^ ~ ! [] []= -@ +@
call curry arity parameters lambda? source_location owner receiver unbind bind name
each each_with_index each_with_object each_slice each_cons each_entry each_key each_value each_pair each_char
each_line each_byte map map! flat_map collect collect! select select! filter filter! filter_map reject reject!
find find_all find_index detect inject reduce sum count min max min_by max_by minmax sort sort! sort_by sort_by!
group_by partition zip uniq uniq! compact compact! flatten flatten! reverse reverse! rotate shuffle sample take
take_while drop drop_while first last include? member? any? all? none? one? empty? size length entries lazy
chunk_while slice_when tally cycle step times upto downto
push pop shift unshift append prepend insert delete delete_at delete_if keep_if clear concat fill index rindex
join slice slice! values_at fetch dig assoc at combination permutation product transpose bsearch pack
key key? has_key? value? has_value? keys values merge merge! update store default default= to_set invert
transform_keys transform_values compare_by_identity any each_entry fetch_values except
sub sub! gsub gsub! tr delete squeeze strip strip! lstrip rstrip chomp chomp! chop chars bytes lines split
start_with? end_with? match match? scan upcase downcase capitalize swapcase upcase! downcase! center ljust rjust
encode encoding force_encoding unpack unpack1 format succ next ord chr hex oct intern replace
abs ceil floor round truncate divmod zero? positive? negative? even? odd? between? clamp
read write puts print printf gets close closed? open flush rewind seek eof? binmode sync
raise fail catch throw loop sleep require require_relative load exit abort at_exit warn p pp
message backtrace full_message cause exception
year month day hour min sec strftime utc localtime
""".split()) | frozenset("""
status status= headers body body= finish redirect set_cookie delete_cookie set_header get_header add_header
delete_header has_header content_type content_type= content_length location location= write each close
path path_info request_method query_string params env session cookies get? post? put? delete? xhr? host port
scheme url base_url fullpath script_name media_type user_agent referer ip
""".split())
# 2026-12-02 (M18): the Rack request / response API (`response.status`, `request.params`). In sinatra 11 of the
# 17 wrong candidates were these names on a Rack object; a repository's one `status` method is not what they call.

# 2026-12-02 (M18, Python): methods of the builtin types and of the standard library objects code most often holds
# in an untyped variable (files, threads, futures, locks, loggers, sockets, regex matches).
_PY_BUILTIN_METHODS = frozenset("""
append extend insert remove pop clear index count sort reverse copy
keys values items get setdefault update fromkeys popitem
add discard union intersection difference symmetric_difference issubset issuperset isdisjoint
format format_map join split rsplit splitlines strip lstrip rstrip lower upper title capitalize casefold swapcase
replace startswith endswith find rfind rindex encode decode partition rpartition zfill center ljust rjust
isdigit isalpha isalnum isspace islower isupper isidentifier isnumeric isdecimal expandtabs translate maketrans
removeprefix removesuffix
read readline readlines write writelines close flush seek tell truncate fileno isatty readable writable seekable
open exists is_file is_dir mkdir unlink rename resolve relative_to with_suffix with_name iterdir glob rglob
read_text write_text read_bytes write_bytes stat touch rmdir joinpath as_posix
start run join is_alive acquire release wait notify notify_all set is_set locked
result done cancel cancelled add_done_callback exception running set_result set_exception
submit map shutdown
debug info warning warn error exception critical log setLevel getLogger addHandler removeHandler
send recv sendall connect bind listen accept settimeout
group groups groupdict span match search fullmatch findall finditer sub subn
getvalue getbuffer readinto detach
terminate kill poll communicate send_signal
add_option add_argument add_argument_group add_parser add_subparsers parse_args parse_known_args format_help
print_help format_usage print_usage set_defaults error
total_seconds isoformat strftime timestamp date time replace astimezone weekday
__enter__ __exit__ __aenter__ __aexit__ __call__ __iter__ __next__ __len__ __getitem__ __setitem__ __contains__
__init__ __new__ __repr__ __str__ __eq__ __hash__ __getattr__ __setattr__
""".split())

# 2026-12-02 (M18, PHP): methods of PHP's own classes and interfaces (Throwable, DateTime, Closure, iterators,
# ArrayAccess, Countable, JsonSerializable, PDO, SPL) and the magic methods.
_PHP_BUILTIN_METHODS = frozenset("""
getMessage getCode getPrevious getTrace getTraceAsString getFile getLine
format modify getTimestamp setTimestamp getTimezone setTimezone setDate setTime add sub diff getOffset
bind bindTo call fromCallable
current key next rewind valid getIterator count offsetGet offsetSet offsetExists offsetUnset jsonSerialize
prepare execute fetch fetchAll fetchColumn fetchObject query exec lastInsertId beginTransaction commit rollBack
rowCount bindValue bindParam errorInfo errorCode quote
getArrayCopy append asort ksort uasort uksort exchangeArray setFlags getFlags
getFilename getPathname getExtension getRealPath isFile isDir getSize openFile fwrite fgets fread fclose
getName getShortName newInstance newInstanceArgs getMethods getProperties getAttributes invoke invokeArgs
__construct __destruct __call __callStatic __get __set __isset __unset __toString __invoke __clone __serialize
__unserialize __sleep __wakeup __set_state __debugInfo
""".split())

BUILTIN_METHOD_NAMES: Dict[str, FrozenSet[str]] = {
    "typescript_javascript": _JS_BUILTIN_METHODS,
    "ruby": _RUBY_BUILTIN_METHODS,
    "python": _PY_BUILTIN_METHODS,
    "php": _PHP_BUILTIN_METHODS,
}


def _get(c: Any, k: str) -> Any:
    return c.get(k) if isinstance(c, Mapping) else getattr(c, k, None)


def _set(c: Any, k: str, v: Any) -> None:
    if isinstance(c, dict):
        c[k] = v
    else:
        setattr(c, k, v)


def unique_name_index(declarations: Iterable[Tuple[str, str, str]]) -> Dict[str, Tuple[str, str]]:
    """{called name: (file, symbol id)} for the names that exactly ONE declaration carries.
    `declarations` yields (name, file, symbol id); the same declaration may be yielded twice."""
    seen: Dict[str, Set[Tuple[str, str]]] = {}
    for name, file_id, symbol in declarations:
        if name and file_id and symbol:
            seen.setdefault(name, set()).add((file_id, symbol))
    return {name: next(iter(decls)) for name, decls in seen.items() if len(decls) == 1}


def attach_unique_name_candidates(
    calls: Sequence[Any], index: Mapping[str, Tuple[str, str]], *, language: str, reasons: FrozenSet[str],
    excluded_names: Optional[Iterable[str]] = None, statuses: FrozenSet[str] = frozenset({"UNRESOLVED"}),
) -> int:
    """Give every call record in `calls` with one of `statuses` (default UNRESOLVED) whose reason is one of
    `reasons` (a member call on a receiver of unknown type) its candidate, when `index` has exactly one
    declaration of the called name. The record's status, reason, confidence and callee fields are not
    touched. Returns the number of records that received a candidate. `excluded_names`: names declared in
    ways `index` cannot see (generated accessors, computed definitions) - never a candidate, the one
    declaration may not be it. Records are objects (ResolvedCall) or dicts (the structural languages' rows)."""
    builtin = BUILTIN_METHOD_NAMES.get(language, frozenset())
    excluded = set(excluded_names or ())
    n = 0
    for c in calls:
        if _get(c, "status") not in statuses or _get(c, "reason") not in reasons:
            continue
        name = _get(c, "callee_name")
        if not name or name in builtin or name in excluded:
            continue
        hit = index.get(name)
        if hit is None:
            continue
        _set(c, "candidate_callee_file", hit[0])
        _set(c, "candidate_callee_symbol", hit[1])
        _set(c, "candidate_basis", CANDIDATE_BASIS_UNIQUE_NAME)
        n += 1
    return n


def group_candidate_edges(per_language: Mapping[str, Sequence[Mapping[str, Any]]], *, sample_lines_cap: Optional[int] = None
                          ) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[str, int]]:
    """(candidate edges, edges per language, call sites with a candidate per language) from the call
    records of every language's artifact. One edge per (language, caller symbol, callee symbol, basis)."""
    grouped: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    sites: Dict[str, int] = {}
    for lang, calls in per_language.items():
        for call in calls:
            callee = call.get("candidate_callee_symbol")
            if not callee or str(call.get("status") or "") == "RESOLVED_INTERNAL":
                continue
            basis = str(call.get("candidate_basis") or "")
            caller = str(call.get("caller_symbol") or "")
            key = (lang, caller, str(callee), basis)
            entry = grouped.get(key)
            if entry is None:
                entry = grouped[key] = {
                    "language": lang,
                    "caller_file": str(call.get("caller_file") or ""),
                    "caller_symbol": caller,
                    "callee_file": str(call.get("candidate_callee_file") or ""),
                    "callee_symbol": str(callee),
                    "basis": basis,
                    "confidence": CANDIDATE_CONFIDENCE,
                    "call_site_count": 0,
                    "_lines": set(),
                }
            entry["call_site_count"] += 1
            if isinstance(call.get("line"), int):
                entry["_lines"].add(call["line"])
            sites[lang] = sites.get(lang, 0) + 1
    edges = sorted(grouped.values(), key=lambda e: (e["language"], e["caller_file"], e["caller_symbol"],
                                                    e["callee_symbol"], e["basis"]))
    by_language: Dict[str, int] = {}
    for e in edges:
        e["lines"] = sorted(e.pop("_lines"))[:sample_lines_cap]
        by_language[e["language"]] = by_language.get(e["language"], 0) + 1
    return edges, dict(sorted(by_language.items())), dict(sorted(sites.items()))
