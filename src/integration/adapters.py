"""Native predictor boundaries. No model download happens on import."""
from __future__ import annotations

from dataclasses import dataclass, replace
from .schemas import ModelResult, SentenceResult, finite


SAFE_REASONS = frozenset((
    "invalid_query", "invalid_text", "empty_text", "invalid_score", "invalid_scores",
    "score_vs_threshold", "max_window_score", "relevance_not_confirmed",
    "body_extraction_not_confirmed", "body_too_short", "missing_query_or_body",
    "query_title_exceeds_budget", "empty_body_tokens", "too_many_windows",
    "mock_result", "mock_defer", "sentence_score", "model_deferred",
))


@dataclass(frozen=True)
class ModelSpec:
    """Caller-verified identity and matching threshold/config version; no defaults."""
    version: str
    threshold: float

    def __post_init__(self):
        if not isinstance(self.version, str) or not self.version.strip() or finite(self.threshold) is None:
            raise ValueError("invalid_model_spec")


@dataclass(frozen=True)
class SentenceInput:
    """Offsets into the normalized body supplied by an explicit segmenter."""
    sentence_id: str
    text: str
    char_start: int
    char_end: int


class _Adapter:
    score_type = ""

    def __init__(self, predictor=None, *, loader=None, spec=None, mode="real"):
        if mode not in ("real", "mock") or (predictor is not None and loader is not None):
            raise ValueError("invalid_adapter_configuration")
        self.mode, self.spec = mode, spec
        if spec is not None and not isinstance(spec, ModelSpec):
            raise ValueError("invalid_model_spec")
        if spec is not None and self.score_type != "raw_logit" and finite(spec.threshold, probability=True) is None:
            raise ValueError("invalid_threshold")
        self.predictor, self.load_failed = predictor, False
        if loader is not None:
            try:
                self.predictor = loader()  # once, never silently retried or replaced by a Mock
            except Exception:
                self.load_failed = True
        if self.predictor is not None:
            if bool(getattr(self.predictor, "is_mock", False)) != (mode == "mock"):
                raise ValueError("predictor_mode_mismatch")

    def state(self, status, reason):
        return ModelResult(status, "defer", self.score_type, reason,
                           model_version=self.spec.version if self.spec else None,
                           is_mock=self.mode == "mock")

    def unavailable(self):
        if self.load_failed:
            return self.state("error", "model_load_failed")
        if self.predictor is None:
            return self.state("defer", "model_not_ready")
        if self.spec is None:
            return self.state("defer", "model_configuration_missing")
        return None

    def convert(self, row, actions, score_key="score"):
        if not isinstance(row, dict) or row.get("action") not in actions:
            raise ValueError("invalid_model_output")
        action = row["action"]
        native_reason = row.get("reason")
        reason = native_reason if isinstance(native_reason, str) and native_reason in SAFE_REASONS else "model_deferred"
        if isinstance(native_reason, str) and native_reason.startswith("scoring_failed:"):
            return self.state("error", "model_inference_failed")
        raw_cut = finite(row.get("threshold"), probability=self.score_type != "raw_logit")
        if raw_cut is None or raw_cut != self.spec.threshold:
            return self.state("defer", "threshold_mismatch")
        score = finite(row.get(score_key), probability=self.score_type != "raw_logit")
        if action != "defer" and score is not None:
            positive, negative = actions[:2]
            if self.score_type == "sentence_softmax":
                positive, negative = negative, positive
            if action != (positive if score >= raw_cut else negative):
                return self.state("error", "inconsistent_model_output")
        return ModelResult("defer" if action == "defer" else "ok", action, self.score_type,
                           reason, score, raw_cut, self.spec.version, self.mode == "mock")


class RelevanceAdapter(_Adapter):
    score_type = "raw_logit"

    def predict(self, query, results):
        missing = self.unavailable()
        if missing is not None:
            return [missing for _ in results]
        if getattr(self.predictor, "condition", "snippet") != "snippet":
            return [self.state("defer", "snippet_configuration_required") for _ in results]
        try:
            rows = self.predictor.predict(query, [{"title": r.title, "text": r.snippet} for r in results])
            if not isinstance(rows, (list, tuple)) or len(rows) != len(results):
                raise ValueError("output_count_mismatch")
        except Exception:
            return [self.state("error", "model_inference_failed") for _ in results]
        out = []
        for result, row in zip(results, rows):
            try:
                # Optional IDs must match; native predictor guarantees positional order.
                if isinstance(row, dict) and "result_id" in row and row["result_id"] != result.result_id:
                    raise ValueError("output_id_mismatch")
                value = self.convert(row, ("keep", "low_relevance", "defer"))
                if not (result.title.strip() or result.snippet.strip()):
                    value = self.state("defer", "empty_text")
                out.append(value)
            except Exception:
                out.append(self.state("error", "invalid_model_output"))
        return out


class _CheckedSufficiency:
    """Run existing predict unchanged, intercept only its score count boundary."""
    def __init__(self, predictor):
        self.predictor = predictor

    def __getattr__(self, name):
        return getattr(self.predictor, name)

    def score_windows(self, windows):
        scores = list(self.predictor.score_windows(windows))
        if len(scores) != len(windows):
            raise ValueError("window_score_count_mismatch")
        return scores

    def predict(self, *args, **kwargs):
        from src.klue_mrc.predict import SufficiencyPredictor
        return SufficiencyPredictor.predict(self, *args, **kwargs)


class SufficiencyAdapter(_Adapter):
    score_type = "max_window_softmax"

    def predict(self, query, result, *, relevance_passed=False, extraction_ok=False):
        if relevance_passed is not True:
            return self.state("skipped", "relevance_not_confirmed")
        if extraction_ok is not True or result.body_status != "complete" or not result.body:
            return self.state("skipped", "body_extraction_not_confirmed")
        missing = self.unavailable()
        if missing is not None:
            return missing
        try:
            from src.klue_mrc.predict import SufficiencyPredictor
            predictor = self.predictor
            if isinstance(predictor, SufficiencyPredictor):
                predictor = _CheckedSufficiency(predictor)
            row = predictor.predict(query, result.title, result.body, relevance_passed=True,
                                    extraction_ok=True, include_windows=False)
            value = self.convert(row, ("keep", "blur_candidate", "defer"), "p_sufficient")
            count = row.get("n_windows", 0)
            if type(count) is not int or count < 0 or (value.status == "ok" and count == 0):
                raise ValueError("invalid_window_count")
            return replace(value, n_windows=count)
        except Exception:
            return self.state("error", "model_inference_failed")


class TopicDriftAdapter(_Adapter):
    score_type = "sentence_softmax"

    def __init__(self, *args, segmenter=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Callable(body) -> (normalized_body, list[SentenceInput]); no default rule.
        self.segmenter = segmenter

    def predict(self, result):
        if result.body_status != "complete" or not result.body:
            return self.state("skipped", "body_extraction_not_confirmed")
        missing = self.unavailable()
        if missing is not None:
            return missing
        if self.segmenter is None:
            return self.state("defer", "sentence_segmentation_not_configured")
        try:
            normalized, sentences = self.segmenter(result.body)
            if not isinstance(normalized, str) or not isinstance(sentences, (list, tuple)):
                raise ValueError("invalid_segmentation")
            ids = set()
            previous_end = 0
            for s in sentences:
                if not isinstance(s, SentenceInput) or not isinstance(s.sentence_id, str) or not s.sentence_id.strip():
                    raise ValueError("invalid_sentence")
                if s.sentence_id in ids or type(s.char_start) is not int or type(s.char_end) is not int:
                    raise ValueError("invalid_sentence_identity")
                if not 0 <= previous_end <= s.char_start < s.char_end <= len(normalized):
                    raise ValueError("invalid_sentence_offsets")
                if not isinstance(s.text, str) or not s.text.strip() or normalized[s.char_start:s.char_end] != s.text:
                    raise ValueError("invalid_sentence_text")
                ids.add(s.sentence_id)
                previous_end = s.char_end
            if not sentences:
                return self.state("defer", "no_sentences")
            rows = self.predictor.predict(result.title, sentences)
            if not isinstance(rows, (list, tuple)) or len(rows) != len(sentences):
                raise ValueError("sentence_count_mismatch")
            output = []
            for s, row in zip(sentences, rows):
                if not isinstance(row, dict) or row.get("sentence_id") != s.sentence_id:
                    raise ValueError("sentence_id_mismatch")
                value = self.convert(row, ("on_topic", "off_topic", "defer"))
                output.append(SentenceResult(s.sentence_id, s.char_start, s.char_end, value.status,
                                            value.action, value.score, value.score_type, value.threshold,
                                            value.reason, value.model_version, value.is_mock))
            status = "error" if any(s.status == "error" for s in output) else (
                "defer" if any(s.status != "ok" for s in output) else "ok")
            return ModelResult(status, "defer", self.score_type, "sentence_results",
                               model_version=self.spec.version, is_mock=self.mode == "mock",
                               sentences=tuple(output))
        except Exception:
            return self.state("error", "model_inference_failed")
