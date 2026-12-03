"""Synthetic control-flow tests. No weights, evaluation datasets or network."""
from dataclasses import replace
import json

import pytest

from src.integration import (
    InputError, IntegrationPipeline, ModelSpec, RelevanceAdapter, RequestLimits,
    SearchRequest, SearchResult, SentenceInput, SufficiencyAdapter, TopicDriftAdapter,
)
from src.integration.mock_models import (
    MockRelevancePredictor, MockSufficiencyPredictor, MockTopicDriftPredictor,
    mock_row, whole_body_fixture,
)
from src.integration.policy import DraftPolicy


BODY = "합성 문서는 신청 자격과 제출 서류를 설명한다. " * 4


def request(status="complete", **fields):
    item = SearchResult("r1", "합성 제목", "합성 요약", body=BODY if status == "complete" else None,
                        body_status=status)
    return SearchRequest("합성 질문", (replace(item, **fields),))


def setup(rel="keep", suff="keep", topic="on_topic", mode="mock"):
    r = MockRelevancePredictor([mock_row(rel, {"keep": .8, "low_relevance": .1, "defer": None}[rel])])
    s = MockSufficiencyPredictor(mock_row(suff, {"keep": .8, "blur_candidate": .1, "defer": None}[suff], sufficiency=True))
    t = MockTopicDriftPredictor([mock_row(topic, {"on_topic": .1, "off_topic": .8, "defer": None}[topic], sentence_id="s1")])
    if mode == "real":
        # Test double for a real boundary; no model or performance claim.
        class PredictorDouble:
            def __init__(self, fixture):
                self.fixture = fixture
            def predict(self, *args, **kwargs):
                return self.fixture.predict(*args, **kwargs)
        predictors = [PredictorDouble(x) for x in (r, s, t)]
    else:
        predictors = [r, s, t]
    spec = ModelSpec("synthetic-fixture-v1", .5)
    pipe = IntegrationPipeline(RelevanceAdapter(predictors[0], spec=spec, mode=mode),
        SufficiencyAdapter(predictors[1], spec=spec, mode=mode),
        TopicDriftAdapter(predictors[2], spec=spec, mode=mode, segmenter=whole_body_fixture), mode=mode)
    return pipe, r, s, t


@pytest.mark.parametrize("rel,expected,calls", [("keep", "keep", 1), ("low_relevance", "blur_candidate", 0), ("defer", "keep", 0)])
def test_relevance_gates(rel, expected, calls):
    pipe, r, s, t = setup(rel=rel, mode="real")
    row = pipe.analyze(request()).results[0]
    assert row.display_action == expected
    assert len(r.calls) == 1 and len(s.calls) == calls and len(t.calls) == calls
    if calls:
        assert s.calls[0][3] == {"relevance_passed": True, "extraction_ok": True, "include_windows": False}
    else:
        assert row.sufficiency.status == row.topic_drift.status == "skipped"


@pytest.mark.parametrize("suff,topic,display,warning", [
    ("keep", "on_topic", "keep", False), ("blur_candidate", "on_topic", "blur_candidate", False),
    ("keep", "off_topic", "keep", True), ("blur_candidate", "off_topic", "blur_candidate", True),
    ("defer", "defer", "keep", False), ("blur_candidate", "defer", "keep", False),
    ("defer", "off_topic", "keep", True),
])
def test_step1_display_policy(suff, topic, display, warning):
    pipe, _, s, t = setup(suff=suff, topic=topic, mode="real")
    row = pipe.analyze(request()).results[0]
    assert row.display_action == display
    assert bool(row.warnings) == warning
    assert len(s.calls) == len(t.calls) == 1
    assert row.topic_drift.action == "defer" and row.topic_drift.score is None
    if warning:
        sentence = row.topic_drift.sentences[0]
        assert sentence.sentence_id == "s1" and sentence.char_end == len(BODY)


@pytest.mark.parametrize("status", ["partial", "failed", "not_requested"])
def test_body_gate(status):
    pipe, _, s, t = setup()
    row = pipe.analyze(request(status, body=BODY if status == "partial" else None)).results[0]
    assert row.display_action == "keep"
    assert row.sufficiency.status == row.topic_drift.status == "skipped"
    assert row.sufficiency.reason == "body_extraction_not_confirmed"
    assert not s.calls and not t.calls


@pytest.mark.parametrize("rel,suff,topic", [("low_relevance", "keep", "on_topic"), ("keep", "blur_candidate", "off_topic")])
def test_mock_never_filters(rel, suff, topic):
    pipe, *_ = setup(rel, suff, topic)
    response = pipe.analyze(request())
    row = response.results[0]
    assert row.display_action == "keep" and row.display_reasons == ("mock_mode",)
    assert response.mode == "mock"
    assert all(x.is_mock for x in (row.relevance, row.sufficiency, row.topic_drift))
    json.dumps(response.to_dict(), allow_nan=False)


@pytest.mark.parametrize("body", [None, "", "   "])
def test_complete_requires_body(body):
    with pytest.raises(InputError):
        request(body=body)


@pytest.mark.parametrize("query", [None, "", "  ", 123])
def test_invalid_query(query):
    with pytest.raises(InputError):
        SearchRequest(query, ())


def test_ids_order_and_empty_request():
    pipe, r, s, t = setup()
    r.outputs = [mock_row("keep", .9), mock_row("low_relevance", .1)]
    items = (request().results[0], replace(request().results[0], result_id="r2"))
    result = pipe.analyze(SearchRequest("q", items))
    assert [x.result_id for x in result.results] == ["r1", "r2"]
    assert len(s.calls) == len(t.calls) == 1
    assert IntegrationPipeline().analyze(SearchRequest("q", ())).results == ()
    with pytest.raises(InputError):
        SearchRequest("q", (items[0], items[0]))


def test_dict_contract_and_limits():
    payload = {"query": "q", "results": [{"result_id": "a", "title": "", "snippet": ""}]}
    assert SearchRequest.from_dict(payload).results[0].body is None
    assert IntegrationPipeline().analyze(payload).results[0].display_action == "keep"
    with pytest.raises(InputError):
        SearchRequest.from_dict(payload | {"unexpected": 1})
    with pytest.raises(InputError):
        SearchRequest("long", (), RequestLimits(max_query_chars=1))
    with pytest.raises(InputError):
        SearchRequest("q", request().results, RequestLimits(max_body_chars=1))


@pytest.mark.parametrize("url", ["file:///tmp/a", "javascript:alert(1)", "https://u:secret@example.org", "https://", 12, "https://x:bad"])
def test_invalid_urls(url):
    with pytest.raises(InputError):
        request(url=url)


def test_missing_real_models_and_load_once():
    loads = []
    def fail():
        loads.append(1)
        raise RuntimeError("secret path and query")
    rel = RelevanceAdapter(loader=fail, spec=ModelSpec("fixture", .5))
    pipe = IntegrationPipeline(rel)
    for _ in range(2):
        row = pipe.analyze(request()).results[0]
        assert row.relevance.status == "error" and row.relevance.reason == "model_load_failed"
        assert not row.relevance.is_mock and row.display_action == "keep"
    assert len(loads) == 1
    assert IntegrationPipeline().analyze(request()).results[0].relevance.reason == "model_not_ready"


@pytest.mark.parametrize("which", ["relevance", "sufficiency", "topic_drift"])
def test_independent_errors(which):
    pipe, r, s, t = setup(suff="blur_candidate", topic="off_topic", mode="real")
    {"relevance": r, "sufficiency": s, "topic_drift": t}[which].outputs = RuntimeError("sensitive/path content")
    row = pipe.analyze(request()).results[0]
    assert getattr(row, which).status == "error"
    assert row.display_action == "keep"
    if which != "relevance":
        assert len(s.calls) == len(t.calls) == 1
        other = row.topic_drift if which == "sufficiency" else row.sufficiency
        assert other.status == "ok"
    assert "sensitive" not in json.dumps(pipe.analyze(request()).to_dict())


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), "secret", True, None])
def test_bad_relevance_scores(bad):
    pipe, r, s, t = setup()
    r.outputs[0]["score"] = bad
    row = pipe.analyze(request()).results[0]
    assert row.relevance.score is None and row.relevance.status == "defer"
    assert not s.calls and not t.calls
    json.dumps(pipe.analyze(request()).to_dict(), allow_nan=False)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -.1, 1.1, None])
def test_bad_softmax_scores(bad):
    pipe, _, s, t = setup()
    s.outputs["p_sufficient"] = bad
    t.outputs[0]["score"] = bad
    row = pipe.analyze(request()).results[0]
    assert row.sufficiency.status == "defer" and row.sufficiency.score is None
    assert row.topic_drift.sentences[0].score is None
    assert row.display_action == "keep"


@pytest.mark.parametrize("outputs", [[], [mock_row("keep", .9)] * 2, None, {"action": "keep"}])
def test_bad_batch_count(outputs):
    pipe, r, s, t = setup()
    r.outputs = outputs
    row = pipe.analyze(request()).results[0]
    assert row.relevance.status == "error" and not s.calls and not t.calls


def test_relevance_malformed_document_isolation():
    pipe, r, *_ = setup()
    r.outputs = [None, mock_row("keep", .8)]
    items = (request().results[0], replace(request().results[0], result_id="r2"))
    rows = pipe.analyze(SearchRequest("q", items)).results
    assert rows[0].relevance.status == "error" and rows[1].relevance.status == "ok"


def test_threshold_and_action_validation():
    pipe, r, *_ = setup()
    r.outputs[0]["threshold"] = -.1
    assert pipe.analyze(request()).results[0].relevance.reason == "threshold_mismatch"
    r.outputs = [mock_row("low_relevance", .9)]
    assert pipe.analyze(request()).results[0].relevance.status == "error"


def test_mock_mode_mismatch():
    with pytest.raises(ValueError):
        RelevanceAdapter(MockRelevancePredictor([]), mode="real")
    with pytest.raises(ValueError):
        IntegrationPipeline(RelevanceAdapter(mode="mock"))


def test_policy_error_keeps_evidence_and_each_document():
    class BrokenPolicy(DraftPolicy):
        def decide(self, *args, **kwargs):
            raise RuntimeError("private error")
    pipe, r, *_ = setup(mode="real", suff="blur_candidate")
    pipe.policy = BrokenPolicy()
    r.outputs = [mock_row("low_relevance", .1), mock_row("keep", .8)]
    items = (request().results[0], replace(request().results[0], result_id="r2"))
    rows = pipe.analyze(SearchRequest("q", items)).results
    assert all(x.display_action == "keep" and x.display_reasons == ("integration_error",) for x in rows)
    assert rows[0].sufficiency.status == "skipped" and rows[1].sufficiency.action == "blur_candidate"


@pytest.mark.parametrize("kind", ["count", "id", "offset", "missing_segmenter"])
def test_topic_contract_errors(kind):
    pipe, _, _, t = setup()
    if kind == "count":
        t.outputs = []
    elif kind == "id":
        t.outputs[0]["sentence_id"] = "wrong"
    elif kind == "offset":
        pipe.topic_drift.segmenter = lambda b: (b, [SentenceInput("s1", b, 1, len(b))])
    else:
        pipe.topic_drift.segmenter = None
    row = pipe.analyze(request()).results[0]
    assert row.topic_drift.status == ("defer" if kind == "missing_segmenter" else "error")
    assert row.display_action == "keep"


class CharTokenizer:
    cls_token_id, sep_token_id = 1, 2
    def encode(self, text, **kwargs):
        return [3] * len(text)
    def __call__(self, text, **kwargs):
        return {"input_ids": [3] * len(text), "offset_mapping": [(i, i + 1) for i in range(len(text))]}


def native_sufficiency(scores):
    from src.klue_mrc.predict import SufficiencyPredictor
    predictor = object.__new__(SufficiencyPredictor)
    predictor.threshold = .5
    predictor.tokenizer = CharTokenizer()
    predictor.config = {"min_body_chars": 40, "max_len": 256, "stride": 64, "max_windows": 64}
    predictor.score_windows = lambda windows: scores(len(windows))
    return predictor


@pytest.mark.parametrize("delta", [-1, 1])
def test_native_window_count_guard(delta):
    predictor = native_sufficiency(lambda n: [.8] * (n + delta))
    adapter = SufficiencyAdapter(predictor, spec=ModelSpec("native-fixture", .5))
    row = adapter.predict("q", request().results[0], relevance_passed=True, extraction_ok=True)
    assert row.status == "error"


def test_existing_predictors_reused_without_weights():
    from src.model_selection.predict import RelevancePredictor, build_text
    seen = []
    def scorer(query, texts):
        seen.extend(texts)
        return [-3.25] * len(texts)
    native = RelevancePredictor(scorer=scorer)
    adapter = RelevanceAdapter(native, spec=ModelSpec("native-fixture", -3.25))
    item = replace(request().results[0], snippet="a" * 200)
    assert adapter.predict("q", [item])[0].action == "keep"
    assert seen == [build_text(item.title, item.snippet)]
    suff = SufficiencyAdapter(native_sufficiency(lambda n: [.8] * n), spec=ModelSpec("native-fixture", .5))
    assert suff.predict("q", item, relevance_passed=True, extraction_ok=True).action == "keep"
    assert suff.predict("q", replace(item, body="short"), relevance_passed=True, extraction_ok=True).reason == "body_too_short"
    assert suff.predict("q", item).status == "skipped"


def test_adapter_exception_and_invalid_output_are_isolated():
    pipe, *_ = setup()
    pipe.sufficiency.predict = lambda *a, **k: None
    pipe.topic_drift.predict = lambda *a, **k: (_ for _ in ()).throw(RuntimeError())
    row = pipe.analyze(request()).results[0]
    assert row.sufficiency.status == row.topic_drift.status == "error"


def test_no_configuration_never_calls_predictor():
    fixture = MockRelevancePredictor([])
    adapter = RelevanceAdapter(fixture, mode="mock")
    assert adapter.predict("q", request().results)[0].reason == "model_configuration_missing"
    assert not fixture.calls


def test_successful_loader_runs_once_for_multiple_requests():
    from src.model_selection.predict import RelevancePredictor
    loads = []
    def load():
        loads.append(1)
        return RelevancePredictor(scorer=lambda q, texts: [0.] * len(texts))
    pipe = IntegrationPipeline(RelevanceAdapter(loader=load, spec=ModelSpec("fixture", -3.25)))
    pipe.analyze(request())
    pipe.analyze(request())
    assert loads == [1]


def test_one_document_error_does_not_stop_next_document():
    pipe, r, s, t = setup(mode="real")
    r.outputs = [mock_row("keep", .9), mock_row("keep", .9)]
    original = pipe.sufficiency.predict
    calls = []
    def fail_first(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("synthetic failure")
        return original(*args, **kwargs)
    pipe.sufficiency.predict = fail_first
    items = (request().results[0], replace(request().results[0], result_id="r2"))
    rows = pipe.analyze(SearchRequest("q", items)).results
    assert rows[0].sufficiency.status == "error" and rows[1].sufficiency.status == "ok"
    assert len(t.calls) == 2


def test_independent_sentence_defer_preserves_known_warning():
    pipe, _, _, t = setup(mode="real")
    def segment(body):
        return body, [SentenceInput("a", body[:10], 0, 10), SentenceInput("b", body[10:], 10, len(body))]
    pipe.topic_drift.segmenter = segment
    t.outputs = [mock_row("off_topic", .9, sentence_id="a"), mock_row("defer", sentence_id="b")]
    row = pipe.analyze(request()).results[0]
    assert row.topic_drift.status == "defer" and row.warnings == ("topic_drift_detected",)
    assert row.display_action == "keep"


def test_empty_title_and_snippet_never_pass_relevance():
    pipe, _, s, t = setup()
    row = pipe.analyze(request(title="", snippet="")).results[0]
    assert row.relevance.reason == "empty_text" and not s.calls and not t.calls


def test_sentence_schema_sanitizes_nonfinite_score():
    from src.integration.schemas import SentenceResult
    row = SentenceResult("s1", 0, 2, "ok", "off_topic", float("nan"),
                         "sentence_softmax", .5, "sentence_score", "fixture")
    assert row.score is None and row.status == "defer" and row.action == "defer"


def test_complete_but_short_body_skips_both_followup_models():
    pipe, _, s, t = setup(mode='real')
    pipe.sufficiency.predictor.config = {'min_body_chars': 40}
    row = pipe.analyze(request(body='짧은 본문')).results[0]
    assert row.sufficiency.status == row.topic_drift.status == 'skipped'
    assert row.display_action == 'keep'
    assert not s.calls and not t.calls
