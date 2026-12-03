"""Explicit, deterministic fixtures, never evidence of real model performance."""
from copy import deepcopy

from .adapters import SentenceInput


class _Mock:
    is_mock = True

    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def emit(self, value):
        if isinstance(value, Exception):
            raise value
        return deepcopy(value)


class MockRelevancePredictor(_Mock):
    condition = "snippet"

    def predict(self, query, results):
        self.calls.append((query, deepcopy(results)))
        return self.emit(self.outputs)


class MockSufficiencyPredictor(_Mock):
    def predict(self, query, title, body, **flags):
        self.calls.append((query, title, body, flags))
        return self.emit(self.outputs)


class MockTopicDriftPredictor(_Mock):
    def predict(self, title, sentences):
        self.calls.append((title, tuple(sentences)))
        return self.emit(self.outputs)


def whole_body_fixture(body):
    """Synthetic fixture ONLY; not the project's proposed sentence splitter."""
    return body, [SentenceInput("s1", body, 0, len(body))]


def mock_row(action, score=None, *, threshold=0.5, sufficiency=False, sentence_id=None):
    row = {"action": action, "reason": "mock_defer" if action == "defer" else "mock_result",
           "threshold": threshold, "p_sufficient" if sufficiency else "score": score}
    if sufficiency:
        row["n_windows"] = 0 if action == "defer" else 1
    if sentence_id is not None:
        row["sentence_id"] = sentence_id
    return row
