"""Dependency-free request and response contracts for STEP 2."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from numbers import Real
from urllib.parse import urlsplit


class InputError(ValueError):
    """Invalid request; messages deliberately exclude submitted content."""


def finite(value, *, probability=False):
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        value = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(value) or (probability and not 0 <= value <= 1):
        return None
    return value


@dataclass(frozen=True)
class RequestLimits:
    max_results: int = 100
    max_query_chars: int = 4096
    max_title_chars: int = 8192
    max_snippet_chars: int = 32768
    max_body_chars: int = 1_000_000
    max_total_chars: int = 4_000_000

    def __post_init__(self):
        if any(type(v) is not int or v <= 0 for v in asdict(self).values()):
            raise InputError("invalid_limits")


@dataclass(frozen=True)
class SearchResult:
    result_id: str
    title: str
    snippet: str
    url: str | None = None
    body: str | None = None
    body_status: str = "not_requested"

    def __post_init__(self):
        if not isinstance(self.result_id, str) or not self.result_id.strip():
            raise InputError("invalid_result_id")
        if not all(isinstance(v, str) for v in (self.title, self.snippet)):
            raise InputError("invalid_title_or_snippet")
        if self.body is not None and not isinstance(self.body, str):
            raise InputError("invalid_body")
        if self.body_status not in ("complete", "partial", "failed", "not_requested"):
            raise InputError("invalid_body_status")
        if self.body_status == "complete" and not (self.body and self.body.strip()):
            raise InputError("complete_body_required")
        if self.url is not None:
            if not isinstance(self.url, str):
                raise InputError("invalid_url")
            try:
                parsed = urlsplit(self.url)
                valid = parsed.scheme in ("http", "https") and parsed.hostname
                valid = valid and not parsed.username and not parsed.password
                valid = valid and not any(c.isspace() for c in self.url)
                parsed.port
            except ValueError:
                valid = False
            if not valid:
                raise InputError("invalid_url")


@dataclass(frozen=True)
class SearchRequest:
    query: str
    results: tuple[SearchResult, ...]
    limits: RequestLimits = field(default_factory=RequestLimits, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.query, str) or not self.query.strip():
            raise InputError("invalid_query")
        if not isinstance(self.results, (list, tuple)):
            raise InputError("invalid_results")
        if not all(isinstance(r, SearchResult) for r in self.results):
            raise InputError("invalid_result")
        object.__setattr__(self, "results", tuple(self.results))
        if not isinstance(self.limits, RequestLimits):
            raise InputError("invalid_limits")
        lim = self.limits
        if len(self.results) > lim.max_results or len(self.query) > lim.max_query_chars:
            raise InputError("request_limit_exceeded")
        ids = [r.result_id for r in self.results]
        if len(ids) != len(set(ids)):
            raise InputError("duplicate_result_id")
        total = len(self.query)
        for r in self.results:
            for value, cap in ((r.title, lim.max_title_chars), (r.snippet, lim.max_snippet_chars),
                               (r.body or "", lim.max_body_chars)):
                if len(value) > cap:
                    raise InputError("text_limit_exceeded")
                total += len(value)
            total += len(r.result_id) + len(r.url or "")
        if total > lim.max_total_chars:
            raise InputError("request_limit_exceeded")

    @classmethod
    def from_dict(cls, payload, *, limits=None):
        try:
            if not isinstance(payload, dict) or set(payload) != {"query", "results"}:
                raise InputError("invalid_request_fields")
            if not isinstance(payload["results"], (list, tuple)):
                raise InputError("invalid_results")
            rows = tuple(SearchResult(**r) for r in payload["results"])
            return cls(payload["query"], rows, limits or RequestLimits())
        except (TypeError, KeyError):
            raise InputError("invalid_request") from None


@dataclass(frozen=True)
class ModelResult:
    status: str
    action: str
    score_type: str
    reason: str
    score: float | None = None
    threshold: float | None = None
    model_version: str | None = None
    is_mock: bool = False
    n_windows: int = 0
    sentences: tuple[SentenceResult, ...] = ()

    def __post_init__(self):
        if self.status not in ("ok", "defer", "skipped", "error"):
            raise ValueError("invalid_status")
        if self.action not in ("keep", "low_relevance", "blur_candidate", "on_topic", "off_topic", "defer"):
            raise ValueError("invalid_action")
        probability = self.score_type != "raw_logit"
        score, cut = finite(self.score, probability=probability), finite(self.threshold, probability=probability)
        object.__setattr__(self, "score", score)
        object.__setattr__(self, "threshold", cut)
        if self.status != "ok" and self.action != "defer":
            raise ValueError("invalid_status_action")
        if self.status == "ok" and self.action != "defer" and (score is None or cut is None):
            object.__setattr__(self, "status", "defer")
            object.__setattr__(self, "action", "defer")
            object.__setattr__(self, "reason", "invalid_score_or_threshold")
        object.__setattr__(self, "sentences", tuple(self.sentences))


@dataclass(frozen=True)
class SentenceResult:
    sentence_id: str
    char_start: int
    char_end: int
    status: str
    action: str
    score: float | None
    score_type: str
    threshold: float | None
    reason: str
    model_version: str | None
    is_mock: bool = False

    def __post_init__(self):
        if not isinstance(self.sentence_id, str) or not self.sentence_id.strip():
            raise ValueError("invalid_sentence_id")
        if type(self.char_start) is not int or type(self.char_end) is not int or not 0 <= self.char_start < self.char_end:
            raise ValueError("invalid_sentence_offsets")
        if self.action not in ("on_topic", "off_topic", "defer") or self.score_type != "sentence_softmax":
            raise ValueError("invalid_sentence_result")
        checked = ModelResult(self.status, self.action, self.score_type, self.reason,
                              self.score, self.threshold, self.model_version, self.is_mock)
        for name in ("status", "action", "reason", "score", "threshold"):
            object.__setattr__(self, name, getattr(checked, name))


@dataclass(frozen=True)
class AnalysisResult:
    result_id: str
    relevance: ModelResult
    sufficiency: ModelResult
    topic_drift: ModelResult
    display_action: str
    display_reasons: tuple[str, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class AnalysisResponse:
    mode: str
    policy_version: str
    results: tuple[AnalysisResult, ...]

    def to_dict(self):
        # JSON roundtrip yields plain arrays and rejects any overlooked nonfinite value.
        import json
        return json.loads(json.dumps(asdict(self), ensure_ascii=False, allow_nan=False))
