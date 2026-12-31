# SPDX-License-Identifier: AGPL-3.0-only
# backend/schemas/slices.py

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


SliceMode = Literal[
    "nodes",
    "edges",
    "cycles",
    "directories",
    "tests",
    "blast-radius",
    "hubs",
    "entrypoints",
    "semantics",
    "full",
    # Framework, call-graph and test-impact modes
    "frameworks",
    "framework-target",
    "call-diagnostics",
    "affected-tests",
    # 0003: the slice form's Symbol Detail mode, and the Phase 5 modes
    "symbol",
    "code-quality",
    "dependency-path",
    "external-deps",
]

# The 29 public slice ids of the slicer (backend/pviz_engine/slicer).
# snapshot-diff is deliberately not public.
SliceId = Literal[
    "node-summary",
    "node-list",
    "edge-summary",
    "edge-list",
    "scc-summary",
    "scc-list",
    "scc-graph",
    "directory-tree",
    "directory-metrics",
    "test-summary",
    "test-list",
    "blast-radius",
    "hub-summary",
    "entrypoint-candidates",
    "language-facts",
    "language-facts-summary",
    "symbol-list",
    "symbol-detail",
    "affected-tests",
    "call-diagnostics",
    "framework-detail",
    "framework-diagnostics",
    "framework-inventory",
    "framework-path",
    "framework-summary",
    # REMEDIATION Phase 5 item 4
    "dead-code",
    "duplicates",
    "shortest-path",
    "external-deps",
]

OutputFormat = Literal["standard"]    # the compressed and "both" forms were retired on 2026-12-12
ArtifactFormat = Literal["standard"]
BlastRadiusDirection = Literal["outgoing", "incoming", "both"]
SymbolMatchMode = Literal["exact", "suffix", "contains"]

SliceJobStatus = Literal[
    "idle",
    "validating",
    "ready",
    "submitting",
    "queued",
    "running",
    "complete",
    "failed",
    "expired",
]


class BlastRadiusParams(BaseModel):
    targetNodeId: str = Field(..., min_length=1)
    direction: BlastRadiusDirection = "both"
    depth: int = Field(2, ge=0, le=25)
    maxNodes: int = Field(500, ge=1, le=100_000)
    maxEdges: int = Field(2000, ge=0, le=500_000)


class HubSummaryParams(BaseModel):
    topN: int = Field(25, ge=1, le=10_000)
    topReasonN: int = Field(8, ge=1, le=1_000)


class SccGraphParams(BaseModel):
    topN: int = Field(25, ge=1, le=10_000)
    topReasonN: int = Field(8, ge=1, le=1_000)
    topDirectoryN: int = Field(8, ge=1, le=1_000)


class DirectorySliceParams(BaseModel):
    minNodes: int = Field(1, ge=1, le=1_000_000)
    maxDepth: Optional[int] = Field(None, ge=0, le=100)


class EntrypointCandidateParams(BaseModel):
    topN: int = Field(100, ge=1, le=10_000)
    lowIncomingMax: int = Field(1, ge=0, le=10_000)
    highOutgoingMin: int = Field(10, ge=0, le=10_000)


class TestSummaryParams(BaseModel):
    topN: int = Field(100, ge=1, le=10_000)
    includeFixturesAsTests: bool = True
    includeTestToTestEdges: bool = False
    untouchedDirectoryTopN: int = Field(50, ge=0, le=10_000)


class TestListParams(BaseModel):
    includeFixturesAsTests: bool = True
    includeTestToTestEdges: bool = False
    maxEdges: int = Field(0, ge=0, le=500_000)


class LanguageFactsParams(BaseModel):
    includeEmpty: bool = False


class LanguageFactsSummaryParams(BaseModel):
    topN: int = Field(25, ge=1, le=10_000)


class SymbolListParams(BaseModel):
    language: Optional[str] = None
    kind: Optional[str] = None
    frameworkRole: Optional[str] = None
    maxRows: int = Field(0, ge=0, le=1_000_000)


class SymbolDetailParams(BaseModel):
    symbol: str = Field(..., min_length=1)
    match: SymbolMatchMode = "exact"
    includeNeighbors: bool = True
    maxEdges: int = Field(500, ge=0, le=500_000)


# ---- Framework, call-graph and test-impact params (FLAG) ---------------------------------------------
# Validated per slice id (SliceRequest.slice_params_by_id), never through the
# ParamsBySlice union.

FrameworkLanguage = Literal["cpp", "csharp", "go", "java", "kotlin", "php", "python", "ruby", "rust", "scala", "swift",
                            "typescript_javascript"]  # csharp / php: LANGUAGE-EXPANSION-01; cpp / scala / swift 2026-12-02
FrameworkStatus = Literal["EXACT", "AMBIGUOUS", "UNRESOLVED", "EXTERNAL"]
DiagnosticStatus = Literal["AMBIGUOUS", "UNRESOLVED", "EXTERNAL"]
CallStatus = Literal["RESOLVED_INTERNAL", "UNRESOLVED", "AMBIGUOUS", "EXTERNAL", "DYNAMIC", "MACRO", "all"]

_KEY_RE = re.compile(r"^[A-Za-z0-9_.:+-]{1,64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _keys(values: Optional[List[str]]) -> Optional[List[str]]:
    """Framework / reason keys: short identifiers only."""
    for v in values or []:
        if not _KEY_RE.match(v):
            raise ValueError(f"invalid key {v!r}")
    return values


def _text(value: Optional[str]) -> Optional[str]:
    """Free-text queries (symbol, route, file): no control characters."""
    if value is not None:
        value = value.strip()
        if _CONTROL_RE.search(value):
            raise ValueError("control characters are not allowed")
        if not value:
            return None
    return value


def _required_text(value: str) -> str:
    """A required free-text query: as _text, and not blank."""
    value = _text(value)
    if not value:
        raise ValueError("must not be blank")
    return value


class _FlagParams(BaseModel):
    model_config = {"extra": "forbid"}


class FrameworkSummaryParams(_FlagParams):
    framework: Optional[List[str]] = Field(None, max_length=20)
    language: Optional[List[FrameworkLanguage]] = Field(None, max_length=7)
    maxRows: int = Field(200, ge=0, le=100_000)

    check_framework = field_validator("framework")(_keys)


class FrameworkInventoryParams(_FlagParams):
    kind: Optional[str] = None
    framework: Optional[List[str]] = Field(None, max_length=20)
    language: Optional[List[FrameworkLanguage]] = Field(None, max_length=7)
    status: Optional[List[FrameworkStatus]] = Field(None, max_length=4)
    symbol: Optional[str] = Field(None, max_length=500)
    match: SymbolMatchMode = "exact"
    maxRows: int = Field(200, ge=0, le=100_000)

    check_framework = field_validator("framework")(_keys)
    check_symbol = field_validator("symbol")(_text)

    @field_validator("kind")
    @classmethod
    def check_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not re.match(r"^[A-Za-z_]{1,64}$", v):
            raise ValueError(f"invalid kind {v!r}")
        return v


class FrameworkDiagnosticsParams(_FlagParams):
    framework: Optional[List[str]] = Field(None, max_length=20)
    language: Optional[List[FrameworkLanguage]] = Field(None, max_length=7)
    status: Optional[List[DiagnosticStatus]] = Field(None, max_length=3)
    reason: Optional[List[str]] = Field(None, max_length=20)
    maxRows: int = Field(200, ge=0, le=100_000)

    check_keys = field_validator("framework", "reason")(_keys)


class FrameworkDetailParams(_FlagParams):
    target: str = Field(..., min_length=1, max_length=500)
    match: SymbolMatchMode = "exact"
    maxRows: int = Field(50, ge=0, le=100_000)

    check_target = field_validator("target")(_required_text)


class FrameworkPathParams(_FlagParams):
    target: str = Field(..., min_length=1, max_length=500)
    match: SymbolMatchMode = "exact"
    depth: int = Field(6, ge=0, le=50)
    testDepth: int = Field(8, ge=0, le=50)
    maxNodes: int = Field(500, ge=1, le=100_000)
    maxPaths: int = Field(20, ge=1, le=1_000)
    maxRows: int = Field(50, ge=0, le=100_000)

    check_target = field_validator("target")(_required_text)


class CallDiagnosticsParams(_FlagParams):
    language: Optional[List[FrameworkLanguage]] = Field(None, max_length=7)
    status: Optional[List[CallStatus]] = Field(None, max_length=6)
    reason: Optional[List[str]] = Field(None, max_length=20)
    symbol: Optional[str] = Field(None, max_length=500)
    match: SymbolMatchMode = "exact"
    identityOnly: bool = False
    maxRows: int = Field(500, ge=0, le=100_000)

    check_reason = field_validator("reason")(_keys)
    check_symbol = field_validator("symbol")(_text)


class AffectedTestsParams(_FlagParams):
    symbol: Optional[str] = Field(None, max_length=500)
    file: Optional[str] = Field(None, max_length=500)
    match: SymbolMatchMode = "exact"
    depth: int = Field(8, ge=0, le=50)
    maxNodes: int = Field(5000, ge=1, le=100_000)
    maxRows: int = Field(100, ge=0, le=100_000)
    # 2026-12-02 (M18): also follow candidate edges (unknown receiver, the one method with the name)
    includeCandidates: bool = False

    check_queries = field_validator("symbol", "file")(_text)

    @model_validator(mode="after")
    def check_seed(self) -> "AffectedTestsParams":
        if not self.symbol and not self.file:
            raise ValueError("affected-tests requires symbol or file")
        return self


# ---- Code quality, path and dependency params (REMEDIATION Phase 5 item 4; FLAG) ---------------------

DeadCodeFindingType = Literal["unused_function", "unused_class", "unused_method", "unused_variable",
                              "unused_import", "unused_export", "dead_module"]
DuplicateMatch = Literal["exact_normalized", "near_miss"]
PathDirection = Literal["forward", "reverse", "undirected"]
ExternalDepKind = Literal["third_party", "stdlib", "all"]


class DeadCodeParams(_FlagParams):
    findingType: Optional[List[DeadCodeFindingType]] = Field(None, max_length=7)
    minConfidence: float = Field(0.0, ge=0.0, le=1.0)
    pathPrefix: Optional[str] = Field(None, max_length=500)
    includeTests: bool = False
    maxRows: int = Field(200, ge=1, le=100_000)

    check_prefix = field_validator("pathPrefix")(_text)


class DuplicatesParams(_FlagParams):
    match: Optional[List[DuplicateMatch]] = Field(None, max_length=2)
    minLines: int = Field(0, ge=0, le=100_000)
    minSimilarity: float = Field(0.0, ge=0.0, le=1.0)
    pathPrefix: Optional[str] = Field(None, max_length=500)
    crossZoneOnly: bool = False
    maxRows: int = Field(100, ge=1, le=100_000)

    check_prefix = field_validator("pathPrefix")(_text)


class ShortestPathParams(_FlagParams):
    fromNode: str = Field(..., min_length=1, max_length=500)
    toNode: str = Field(..., min_length=1, max_length=500)
    direction: PathDirection = "forward"
    maxPaths: int = Field(5, ge=1, le=50)

    check_nodes = field_validator("fromNode", "toNode")(_required_text)


class ExternalDepsParams(_FlagParams):
    kind: ExternalDepKind = "third_party"
    language: Optional[List[str]] = Field(None, max_length=20)
    pathPrefix: Optional[str] = Field(None, max_length=500)
    package: Optional[str] = Field(None, max_length=500)
    topN: int = Field(100, ge=1, le=10_000)
    sampleFiles: int = Field(5, ge=0, le=1_000)

    check_language = field_validator("language")(_keys)
    check_text = field_validator("pathPrefix", "package")(_text)


# Params model of each slice id that takes params, validated per slice id
# (SliceRequest.slice_params_by_id). CORE: passed as the slicer's historical options;
# FLAG: every field is a --flag (services.slice_runner._flag_slice_args) and the model
# is required even without params.
CORE_PARAM_MODELS: Dict[str, type] = {
    "blast-radius": BlastRadiusParams,
    "hub-summary": HubSummaryParams,
    "scc-graph": SccGraphParams,
    "directory-tree": DirectorySliceParams,
    "directory-metrics": DirectorySliceParams,
    "entrypoint-candidates": EntrypointCandidateParams,
    "test-summary": TestSummaryParams,
    "test-list": TestListParams,
    "language-facts": LanguageFactsParams,
    "language-facts-summary": LanguageFactsSummaryParams,
    "symbol-list": SymbolListParams,
    "symbol-detail": SymbolDetailParams,
}

FLAG_PARAM_MODELS: Dict[str, type] = {
    "affected-tests": AffectedTestsParams,
    "call-diagnostics": CallDiagnosticsParams,
    "framework-detail": FrameworkDetailParams,
    "framework-diagnostics": FrameworkDiagnosticsParams,
    "framework-inventory": FrameworkInventoryParams,
    "framework-path": FrameworkPathParams,
    "framework-summary": FrameworkSummaryParams,
    "dead-code": DeadCodeParams,
    "duplicates": DuplicatesParams,
    "shortest-path": ShortestPathParams,
    "external-deps": ExternalDepsParams,
}


ParamsBySlice = Dict[
    SliceId,
    Union[
        BlastRadiusParams,
        HubSummaryParams,
        SccGraphParams,
        DirectorySliceParams,
        EntrypointCandidateParams,
        TestSummaryParams,
        TestListParams,
        LanguageFactsParams,
        LanguageFactsSummaryParams,
        SymbolListParams,
        SymbolDetailParams,
        dict,
    ],
]


class SliceRequest(BaseModel):
    bundleJobId: str = Field(..., min_length=1)
    mode: SliceMode
    slices: List[SliceId] = Field(..., min_length=1)
    outputFormat: OutputFormat = "standard"   # 2026-12-12: the compressed encoding is retired (see services/analyzer.py)
    paramsBySlice: ParamsBySlice = Field(default_factory=dict)

    @model_validator(mode="wrap")
    @classmethod
    def slice_params_by_id(cls, data: Any, handler: Any) -> "SliceRequest":
        """
        Params are validated by the model of their own slice id. The
        ParamsBySlice union picks a model by best field match, not by slice
        id, so it used to accept invalid values by reinterpreting them as
        another slice's params (e.g. hub-summary {"topN": 0} silently ran
        with defaults); such params are now rejected (422). Valid params keep
        their values. Ids without a params model still go through the union.

        Every requested FLAG_PARAM_MODELS slice id gets a validated params model
        (defaults filled), so the stored request carries complete params.
        """
        if not isinstance(data, dict):
            return handler(data)
        models = {**CORE_PARAM_MODELS, **FLAG_PARAM_MODELS}
        raw = dict(data.get("paramsBySlice") or {})
        own = {k: raw.pop(k) for k in list(raw) if k in models}
        request = handler({**data, "paramsBySlice": raw})
        required = [s for s in request.slices if s in FLAG_PARAM_MODELS]
        for sid in dict.fromkeys(list(own) + required):
            value = own.get(sid, {})
            if hasattr(value, "model_dump"):
                value = value.model_dump()
            try:
                request.paramsBySlice[sid] = models[sid].model_validate(value or {})
            except ValidationError as exc:
                problems = "; ".join(
                    f"{'.'.join(str(p) for p in e['loc']) or sid}: {e['msg']}" for e in exc.errors()
                )
                raise ValueError(f"paramsBySlice[{sid!r}]: {problems}") from None
        return request


class SliceArtifact(BaseModel):
    sliceId: SliceId
    format: ArtifactFormat
    filename: str
    sizeBytes: Optional[int] = None
    downloadUrl: str


class SliceCapabilities(BaseModel):
    """Slice ids the slicer can run (GET /api/slices/capabilities): every public id."""
    availableSliceIds: List[SliceId] = Field(default_factory=list)
    unavailableSliceIds: List[SliceId] = Field(default_factory=list)


class SliceResultManifest(BaseModel):
    sliceJobId: str
    status: SliceJobStatus
    expiresAt: Optional[str] = None
    artifacts: List[SliceArtifact] = Field(default_factory=list)
    error: Optional[str] = None
    # Failed jobs: SLICE_FAILED, or SLICE_BUDGET_EXCEEDED (a command ran past its time budget; P7-optimize)
    errorCode: Optional[str] = None
