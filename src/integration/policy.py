"""STEP 1 conservative display draft, independent of model execution."""
from dataclasses import dataclass


@dataclass(frozen=True)
class DisplayDecision:
    action: str
    reasons: tuple[str, ...]
    warnings: tuple[str, ...] = ()


class DraftPolicy:
    version = "draft-v1"

    def decide(self, relevance, sufficiency, topic_drift, *, mode):
        warnings = ("topic_drift_detected",) if any(
            s.status == "ok" and s.action == "off_topic" for s in topic_drift.sentences) else ()
        if mode == "mock":
            return DisplayDecision("keep", ("mock_mode",), warnings)
        if relevance.status == "ok" and relevance.action == "low_relevance":
            return DisplayDecision("blur_candidate", ("low_relevance",), warnings)
        if relevance.status != "ok" or relevance.action != "keep":
            return DisplayDecision("keep", (relevance.reason,), warnings)
        if sufficiency.status != "ok" or topic_drift.status != "ok":
            reasons = tuple(dict.fromkeys(r.reason for r in (sufficiency, topic_drift) if r.status != "ok"))
            return DisplayDecision("keep", reasons, warnings)
        if sufficiency.action == "blur_candidate":
            return DisplayDecision("blur_candidate", ("insufficient_answer",), warnings)
        return DisplayDecision("keep", ("sufficient_answer",), warnings)
