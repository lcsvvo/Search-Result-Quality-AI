"""KURE-Reranker-nano relevance scoring for the local analysis pipeline."""

from __future__ import annotations

import math
from typing import Callable, Sequence

MODEL_ID = "nlpai-lab/KURE-Reranker-nano"
MODEL_REVISION = "8514b9e113f3b27c441ed9c2b50f81d80388b2fd"
MODEL_KEY = "kure_rr_nano"
SNIPPET_CHARS = 150
MAX_LENGTH = 512
BATCH_SIZE = 32

# Thresholds selected on the MIRACL Korean training split.
THRESHOLDS = {"snippet": -3.25, "full": -0.275390625}

Scorer = Callable[[str, list[str]], list[float]]


def build_text(title: str, text: str, condition: str = "snippet") -> str:
    """Join the title and the text for the selected scoring condition."""
    if condition not in THRESHOLDS:
        raise ValueError(f"unknown condition: {condition}")
    body = text if condition == "full" else text[:SNIPPET_CHARS]
    return title + "\n" + body


def decide(score: float | None, threshold: float) -> str:
    """keep at or above the cut; low_relevance below; defer when unscorable."""
    if score is None or not math.isfinite(score):
        return "defer"
    return "keep" if score >= threshold else "low_relevance"


class RelevancePredictor:
    """Load once at start-up, then call ``predict`` per search page.

    ``scorer`` replaces the model, for tests and for wiring other rerankers.
    """

    def __init__(self, condition: str = "snippet", *, device: str | None = None,
                 batch_size: int = BATCH_SIZE, max_length: int = MAX_LENGTH,
                 scorer: Scorer | None = None):
        if condition not in THRESHOLDS:
            raise ValueError(f"unknown condition: {condition}")
        self.condition = condition
        self.threshold = THRESHOLDS[condition]
        self.batch_size = batch_size
        self.max_length = max_length
        self._scorer = scorer if scorer is not None else self._load(device)

    def _load(self, device: str | None) -> Scorer:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        # Same dtype as the comparison run, so scores line up with the cut.
        dtype = torch.float16 if device == "cuda" else torch.float32
        tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=MODEL_REVISION, trust_remote_code=True)
        model = AutoModelForSequenceClassification.from_pretrained(
            MODEL_ID, revision=MODEL_REVISION, trust_remote_code=True, dtype=dtype).to(device).eval()

        def score(query: str, texts: list[str]) -> list[float]:
            out: list[float] = []
            with torch.inference_mode():
                for start in range(0, len(texts), self.batch_size):
                    batch = texts[start:start + self.batch_size]
                    encoded = tokenizer([query] * len(batch), batch, padding=True,
                                        truncation=True, max_length=self.max_length,
                                        return_tensors="pt").to(device)
                    out.extend(model(**encoded).logits[:, -1].float().cpu().tolist())
            return out

        return score

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[float]:
        """Raw scores for ready-made (query, text) pairs, in input order.

        For callers that build the text themselves, such as a pipeline adapter
        that already joins title and snippet. The text is used as given, so it
        must follow build_text for THRESHOLDS to apply. Errors propagate.
        """
        out: list[float] = [math.nan] * len(pairs)
        by_query: dict[str, list[int]] = {}
        for i, (query, _) in enumerate(pairs):
            by_query.setdefault(query, []).append(i)
        for query, rows in by_query.items():
            scores = list(self._scorer(query, [pairs[i][1] for i in rows]))
            if len(scores) != len(rows):
                raise ValueError("scorer returned a different number of scores")
            for i, value in zip(rows, scores):
                out[i] = float(value)
        return out

    def predict(self, query: str, results: Sequence[dict]) -> list[dict]:
        """results: [{"title": ..., "text": snippet or body}, ...] in page order.

        Returns one dict per result, same order. A result that cannot be scored
        is deferred, and defer means keep it on the page.
        """
        base = {"threshold": self.threshold, "model": MODEL_KEY, "condition": self.condition}
        out = [dict(base, action="defer", reason=None, score=None, rank=None)
               for _ in results]
        if not isinstance(query, str) or not query.strip():
            for row in out:
                row["reason"] = "invalid_query"
            return out

        usable = []
        for i, item in enumerate(results):
            title, text = item.get("title"), item.get("text")
            if not isinstance(title, str) or not isinstance(text, str):
                out[i]["reason"] = "invalid_text"
            elif not (title.strip() or text.strip()):
                out[i]["reason"] = "empty_text"
            else:
                usable.append(i)
        if not usable:
            return out

        texts = [build_text(results[i]["title"], results[i]["text"], self.condition)
                 for i in usable]
        try:
            scores = list(self._scorer(query, texts))
            if len(scores) != len(usable):
                raise ValueError("scorer returned a different number of scores")
        except Exception as exc:  # the page must still render; upstream keeps everything
            for i in usable:
                out[i]["reason"] = f"scoring_failed:{type(exc).__name__}"
            return out

        for i, value in zip(usable, scores):
            action = decide(value, self.threshold)
            out[i].update(action=action,
                          reason="invalid_score" if action == "defer" else "score_vs_threshold",
                          score=float(value) if action != "defer" else None)
        scored = sorted((i for i in usable if out[i]["score"] is not None),
                        key=lambda i: out[i]["score"], reverse=True)
        for rank, i in enumerate(scored, start=1):
            out[i]["rank"] = rank
        return out
