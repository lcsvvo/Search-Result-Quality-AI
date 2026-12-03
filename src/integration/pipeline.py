"""One synchronous Python entry point, ready to be called by a future API."""
import unicodedata

from .adapters import RelevanceAdapter, SufficiencyAdapter, TopicDriftAdapter
from .policy import DraftPolicy, DisplayDecision
from .schemas import AnalysisResult, AnalysisResponse, ModelResult, SearchRequest


class IntegrationPipeline:
    def __init__(self, relevance=None, sufficiency=None, topic_drift=None, *, mode="real", policy=None):
        if mode not in ("real", "mock"):
            raise ValueError("invalid_mode")
        self.mode = mode
        self.relevance = relevance if relevance is not None else RelevanceAdapter(mode=mode)
        self.sufficiency = sufficiency if sufficiency is not None else SufficiencyAdapter(mode=mode)
        self.topic_drift = topic_drift if topic_drift is not None else TopicDriftAdapter(mode=mode)
        if any(a.mode != mode for a in (self.relevance, self.sufficiency, self.topic_drift)):
            raise ValueError("adapter_mode_mismatch")
        self.policy = policy if policy is not None else DraftPolicy()

    @staticmethod
    def _invoke(adapter, *args, **kwargs):
        try:
            result = adapter.predict(*args, **kwargs)
            if not isinstance(result, ModelResult):
                raise ValueError("invalid_adapter_output")
            return result
        except Exception:
            return adapter.state("error", "adapter_failed")

    def _body_too_short(self, item):
        config = getattr(self.sufficiency.predictor, "config", {})
        minimum = config.get("min_body_chars", 0)
        normalized = " ".join(unicodedata.normalize("NFC", item.body or "").split())
        return len(normalized) < minimum

    def analyze(self, request):
        if isinstance(request, dict):
            request = SearchRequest.from_dict(request)
        if not isinstance(request, SearchRequest):
            raise ValueError("invalid_request")
        # Revalidate even objects handed in from a caller; no request logging.
        request = SearchRequest(request.query, request.results, request.limits)
        try:
            relevance = self.relevance.predict(request.query, request.results)
            if not isinstance(relevance, (list, tuple)) or len(relevance) != len(request.results):
                raise ValueError("invalid_relevance_count")
        except Exception:
            relevance = [self.relevance.state("error", "adapter_failed") for _ in request.results]
        out = []
        for item, rel in zip(request.results, relevance):
            suff = topic = None
            try:
                if not isinstance(rel, ModelResult):
                    rel = self.relevance.state("error", "invalid_adapter_output")
                if rel.status != "ok" or rel.action != "keep":
                    suff = self.sufficiency.state("skipped", "relevance_not_confirmed")
                    topic = self.topic_drift.state("skipped", "relevance_not_confirmed")
                elif item.body_status != "complete" or self._body_too_short(item):
                    suff = self.sufficiency.state("skipped", "body_extraction_not_confirmed")
                    topic = self.topic_drift.state("skipped", "body_extraction_not_confirmed")
                else:
                    suff = self._invoke(self.sufficiency, request.query, item,
                                        relevance_passed=True, extraction_ok=True)
                    topic = self._invoke(self.topic_drift, item)
                decision = self.policy.decide(rel, suff, topic, mode=self.mode)
                if not isinstance(decision, DisplayDecision) or decision.action not in ("keep", "blur_candidate"):
                    raise ValueError("invalid_policy_output")
                # A custom policy cannot accidentally enable live filtering in Mock mode.
                if self.mode == "mock":
                    decision = DisplayDecision("keep", ("mock_mode",), decision.warnings)
            except Exception:
                # Keep available model evidence; an integration failure cannot hide a result.
                if not isinstance(rel, ModelResult):
                    rel = self.relevance.state("error", "integration_error")
                suff = suff or self.sufficiency.state("error", "integration_error")
                topic = topic or self.topic_drift.state("error", "integration_error")
                decision = DisplayDecision("keep", ("integration_error",))
            out.append(AnalysisResult(item.result_id, rel, suff, topic,
                                      decision.action, decision.reasons, decision.warnings))
        return AnalysisResponse(self.mode, self.policy.version, tuple(out))
