"""HTTP contracts using synthetic fixtures only; no model performance claims."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from threading import Event

import pytest
from fastapi.testclient import TestClient

from src.api.main import LocalRequestBoundary, create_app
from src.api.model_manager import ModelManager
from src.api.schemas import API_LIMITS, MAX_REQUEST_BYTES
from src.integration import IntegrationPipeline, RelevanceAdapter, ModelSpec
from src.integration.schemas import SearchRequest
# Reuse STEP 2's scenario builder; its mode=real uses synthetic test doubles.
from test_integration import BODY, setup


BASE = "http://127.0.0.1:8000"
SECRET = "private_query_body_or_path"


def payload(status="complete", count=1):
    return {"query": "합성 질문", "results": [
        {"result_id": f"r{i}", "title": "합성 제목", "snippet": "합성 요약",
         "url": "https://example.org/synthetic", "body_status": status,
         "body": BODY if status in ("complete", "partial") else None} for i in range(count)]}


@contextmanager
def client_for(pipe=None, *, manager=None):
    if manager is None:
        manager = ModelManager(pipe.mode, pipeline_factory=lambda mode: pipe) if pipe else ModelManager("mock")
    app = create_app(manager=manager)
    with TestClient(app, base_url=BASE) as client:
        yield client, manager


def test_health_models_docs_and_default_real(monkeypatch):
    monkeypatch.delenv("SEARCH_QUALITY_MODE", raising=False)
    with TestClient(create_app(), base_url=BASE) as client:
        assert client.get("/health").json() == {"status": "ok", "analysis_ready": False, "mode": "real"}
        state = client.get("/models").json()
        assert len(state["models"]) == 3
        assert all(not x["is_mock"] and not x["loaded"] for x in state["models"].values())
        assert client.post("/analyze", json=payload()).status_code == 503
        assert client.get("/docs").status_code == 200
        spec = client.get("/openapi.json").json()
        assert set(spec["paths"]) == {"/health", "/models", "/analyze"}
        assert "AnalysisResponse" in spec["components"]["schemas"]


def test_mock_and_ids_order_and_direct_equivalence():
    pipe, r, _, _ = setup()
    r.outputs *= 3
    data = payload(count=3)
    data["results"][0]["result_id"] = "z"
    data["results"][2]["result_id"] = "a"
    expected = pipe.analyze(SearchRequest.from_dict(data)).to_dict()
    with client_for(pipe) as (client, manager):
        response = client.post("/analyze", json=data)
        assert response.status_code == 200
        assert response.json() == expected
        assert [x["result_id"] for x in response.json()["results"]] == ["z", "r1", "a"]
        assert all(x["relevance"]["is_mock"] for x in response.json()["results"])
        assert client.get("/health").json()["analysis_ready"]


@pytest.mark.parametrize("rel,suff,topic,display,warn", [
    ("low_relevance", "keep", "on_topic", "blur_candidate", False),
    ("defer", "keep", "on_topic", "keep", False),
    ("keep", "blur_candidate", "on_topic", "blur_candidate", False),
    ("keep", "keep", "off_topic", "keep", True),
    ("keep", "blur_candidate", "off_topic", "blur_candidate", True),
])
def test_step2_policy_via_http(rel, suff, topic, display, warn):
    pipe, _, s, t = setup(rel, suff, topic, mode="real")
    data = payload()
    expected = pipe.analyze(data).to_dict()
    with client_for(pipe) as (client, _):
        response = client.post("/analyze", json=data)
        assert response.status_code == 200
        assert response.json() == expected
        row = response.json()["results"][0]
        assert row["display_action"] == display
        assert bool(row["warnings"]) == warn
        if warn:
            assert row["topic_drift"]["sentences"][0]["action"] == "off_topic"
        if rel != "keep":
            assert row["sufficiency"]["status"] == "skipped" and not s.calls and not t.calls


@pytest.mark.parametrize("status", ["not_requested", "failed", "partial"])
def test_missing_body_is_not_insufficient(status):
    with client_for() as (client, _):
        row = client.post("/analyze", json=payload(status)).json()["results"][0]
        assert row["relevance"]["status"] == "ok"
        assert row["sufficiency"]["status"] == row["topic_drift"]["status"] == "skipped"
        assert row["sufficiency"]["score"] is None
        assert row["display_action"] == "keep"


@pytest.mark.parametrize("change", [
    lambda d: d.update(query=" "), lambda d: d.pop("query"),
    lambda d: d.update(query=123), lambda d: d.update(results={}),
    lambda d: d["results"][0].pop("snippet"),
    lambda d: d["results"][0].update(title=123),
    lambda d: d["results"][0].update(snippet=[]),
    lambda d: d["results"][0].update(body=123),
    lambda d: d["results"][0].update(body_status="unknown"),
    lambda d: d["results"][0].update(body_status="complete", body=None),
    lambda d: d["results"][0].update(body_status="partial", body=""),
    lambda d: d["results"][0].update(body_status="not_requested"),
    lambda d: d["results"][0].update(body_status="failed"),
    lambda d: d["results"][0].update(url="file:///private/secret"),
    lambda d: d["results"][0].update(result_id=" "),
    lambda d: d["results"].append(d["results"][0].copy()),
    lambda d: d.update(unexpected=SECRET),
    lambda d: d["results"][0].update(unexpected=SECRET),
    lambda d: d.update(results=d["results"] * (API_LIMITS.max_results + 1)),
    lambda d: d["results"][0].update(body="a" * (API_LIMITS.max_body_chars + 1)),
    lambda d: d.update(query="q" * (API_LIMITS.max_query_chars + 1)),
])
def test_invalid_request_is_private(change):
    data = payload()
    data["query"] = SECRET
    change(data)
    with client_for() as (client, _):
        response = client.post("/analyze", json=data)
        assert response.status_code == 422
        assert response.json() == {"detail": "invalid_request"}
        assert SECRET not in response.text and BODY not in response.text
        assert client.get("/health").status_code == 200


@pytest.mark.parametrize("raw", ['{"query":"' + SECRET + '",', 'null', '[]', '{"query": NaN, "results": []}'])
def test_bad_json(raw):
    with client_for() as (client, _):
        response = client.post("/analyze", content=raw, headers={"content-type": "application/json"})
        assert response.status_code == 422 and SECRET not in response.text


def test_total_character_budget_and_empty_results():
    with client_for() as (client, _):
        data = payload(count=5)
        for item in data["results"]:
            item["body"] = "x" * 90_000
        assert client.post("/analyze", json=data).status_code == 422
        assert client.post("/analyze", json={"query": "q", "results": []}).json()["results"] == []


def test_body_size_declared_streamed_and_encoding():
    with client_for() as (client, _):
        assert client.post("/analyze", content=b"{}", headers={"content-type": "application/json", "content-length": str(MAX_REQUEST_BYTES + 1)}).status_code == 413
        def chunks():
            yield b"x" * (MAX_REQUEST_BYTES // 2)
            yield b"x" * (MAX_REQUEST_BYTES // 2 + 1)
        assert client.post("/analyze", content=chunks(), headers={"content-type": "application/json"}).status_code == 413
        assert client.post("/analyze", content=b"{}", headers={"content-type": "text/plain"}).status_code == 415
        assert client.post("/analyze", json=payload(), headers={"content-encoding": "gzip"}).status_code == 415
        assert client.post("/analyze", json=payload(), headers={"content-length": "oops"}).status_code == 400


def test_stream_boundary_counts_each_chunk():
    import asyncio
    async def run():
        called, output = [], []
        async def downstream(scope, receive, send):
            called.append(1)
        chunks = iter([{"type": "http.request", "body": b"123", "more_body": True},
                       {"type": "http.request", "body": b"456", "more_body": False}])
        async def receive():
            return next(chunks)
        async def send(message):
            output.append(message)
        await LocalRequestBoundary(downstream, max_bytes=5)(
            {"type": "http", "method": "POST", "path": "/analyze", "scheme": "http",
             "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/json")]}, receive, send)
        assert not called and output[0]["status"] == 413
    asyncio.run(run())


@pytest.mark.parametrize("origin", ["https://untrusted.example", "null", "chrome-extension://unapproved"])
def test_foreign_origins_rejected(origin):
    with client_for() as (client, _):
        response = client.post("/analyze", json=payload(), headers={"Origin": origin})
        assert response.status_code == 403
        assert "access-control-allow-origin" not in response.headers
        assert client.options("/analyze", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}).status_code == 403


def test_same_origin_and_host_validation():
    with client_for() as (client, _):
        assert client.post("/analyze", json=payload(), headers={"Origin": BASE}).status_code == 200
        assert client.get("/health", headers={"Host": "attacker.example"}).status_code == 400


def test_explicit_extension_origin_allowlist():
    origin = "chrome-extension://" + "a" * 32
    with TestClient(create_app(mode="mock", extension_origin=origin), base_url=BASE) as client:
        response = client.options("/analyze", headers={"Origin": origin,
            "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Content-Type"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        response = client.post("/analyze", json=payload(), headers={"Origin": origin})
        assert response.status_code == 200 and response.headers["access-control-allow-origin"] == origin
        assert client.get("/health", headers={"Origin": "chrome-extension://" + "b" * 32}).status_code == 403
    with pytest.raises(ValueError, match="invalid_extension_origin"):
        create_app(extension_origin="*")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("which", ["relevance", "sufficiency", "topic_drift"])
def test_nonfinite_model_output(bad, which):
    pipe, r, s, t = setup()
    if which == "sufficiency":
        s.outputs["p_sufficient"] = bad
    else:
        (r if which == "relevance" else t).outputs[0]["score"] = bad
    with client_for(pipe) as (client, _):
        response = client.post("/analyze", json=payload())
        assert response.status_code == 200
        row = response.json()["results"][0]
        assert row[which]["score"] is None and row[which]["status"] == "defer"
        json.loads(response.text, parse_constant=lambda x: pytest.fail("nonstandard JSON"))


@pytest.mark.parametrize("rel,suff,topic", [("low_relevance", "keep", "on_topic"),
                                          ("keep", "blur_candidate", "off_topic")])
def test_mock_never_blurs(rel, suff, topic):
    pipe, *_ = setup(rel, suff, topic)
    with client_for(pipe) as (client, _):
        row = client.post("/analyze", json=payload()).json()["results"][0]
        assert row["display_action"] == "keep" and row["display_reasons"] == ["mock_mode"]
        assert all(row[key]["is_mock"] for key in ("relevance", "sufficiency", "topic_drift"))


@pytest.mark.parametrize("which", ["relevance", "sufficiency", "topic_drift"])
def test_individual_failure_preserves_other_evidence(which):
    pipe, r, s, t = setup(suff="blur_candidate", topic="off_topic", mode="real")
    {"relevance": r, "sufficiency": s, "topic_drift": t}[which].outputs = RuntimeError(SECRET)
    with client_for(pipe) as (client, _):
        response = client.post("/analyze", json=payload())
        assert response.status_code == 200 and SECRET not in response.text
        row = response.json()["results"][0]
        assert row[which]["status"] == "error" and row["display_action"] == "keep"
        if which != "relevance":
            assert row["topic_drift" if which == "sufficiency" else "sufficiency"]["status"] == "ok"


def test_load_failure_no_fallback():
    calls = []
    def fail():
        calls.append(1)
        raise RuntimeError(SECRET)
    pipe = IntegrationPipeline(RelevanceAdapter(loader=fail, spec=ModelSpec("synthetic", .5)))
    with client_for(pipe) as (client, _):
        state = client.get("/models").json()
        assert state["models"]["relevance"]["loading_status"] == "error"
        assert not state["analysis_ready"] and state["mode"] == "real"
        assert client.post("/analyze", json=payload()).status_code == 503
        assert SECRET not in json.dumps(state)
    assert len(calls) == 1


def test_factory_failure_and_initialization_shutdown_once():
    pipe, r, s, t = setup()
    starts, closes = [], []
    def factory(mode):
        starts.append(1)
        return pipe
    for predictor in (r, s, t):
        predictor.close = lambda: closes.append(1)
    manager = ModelManager("mock", pipeline_factory=factory)
    with client_for(manager=manager) as (client, _):
        manager.start()
        for _ in range(3):
            assert client.post("/analyze", json=payload()).status_code == 200
        assert len(starts) == 1
    assert len(closes) == 3 and manager.pipeline is None
    assert not manager.snapshot()["analysis_ready"]
    def fail(mode):
        raise RuntimeError(SECRET)
    with client_for(manager=ModelManager("real", pipeline_factory=fail)) as (client, _):
        assert client.post("/analyze", json=payload()).status_code == 503
        assert SECRET not in client.get("/models").text


def test_unrecoverable_failure_is_safe():
    pipe, *_ = setup()
    def fail(request):
        raise RuntimeError(SECRET)
    pipe.analyze = fail
    with client_for(pipe) as (client, _):
        response = client.post("/analyze", json=payload())
        assert response.status_code == 500
        assert response.json() == {"detail": "analysis_failed"}
        assert client.get("/health").status_code == 200


def test_busy_inference_keeps_health_responsive():
    pipe, *_ = setup()
    entered, release = Event(), Event()
    original = pipe.analyze
    def slow(request):
        entered.set()
        assert release.wait(5)
        return original(request)
    pipe.analyze = slow
    with client_for(pipe) as (client, _), ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.post, "/analyze", json=payload())
        try:
            assert entered.wait(5)
            assert client.get("/health").status_code == 200
            assert client.post("/analyze", json=payload()).json() == {"detail": "analysis_busy"}
        finally:
            release.set()
        assert future.result(timeout=5).status_code == 200


def test_explicit_mock_env_and_reject_mixed(monkeypatch):
    monkeypatch.setenv("SEARCH_QUALITY_MODE", "mock")
    with TestClient(create_app(), base_url=BASE) as client:
        assert client.get("/health").json()["mode"] == "mock"
    with pytest.raises(ValueError, match="unsupported_api_mode"):
        ModelManager("mixed")


def test_inference_timeout_keeps_lock_until_worker_finishes(monkeypatch):
    monkeypatch.setenv("SEARCH_QUALITY_TIMEOUT", "0.05")
    pipe, *_ = setup()
    entered, release = Event(), Event()
    original = pipe.analyze
    def slow(request):
        entered.set()
        release.wait(3)
        return original(request)
    pipe.analyze = slow
    with client_for(pipe) as (client, manager):
        try:
            response = client.post('/analyze', json=payload())
            assert entered.is_set() and response.status_code == 504
            assert response.json() == {'detail': 'analysis_timeout'}
            assert client.get('/health').status_code == 200
            assert client.post('/analyze', json=payload()).json() == {'detail': 'analysis_busy'}
        finally:
            release.set()


def test_real_factory_uses_verified_pipeline_and_explicit_profile(monkeypatch):
    from src.api.model_manager import build_pipeline
    from src.integration import real_models
    calls = []
    marker = IntegrationPipeline()
    def build(suff, topic, **kwargs):
        calls.append((suff, topic, kwargs))
        return marker
    monkeypatch.setattr(real_models, 'build_real_pipeline', build)
    monkeypatch.setenv('SEARCH_QUALITY_SUFFICIENCY_DIR', '/synthetic/suff')
    monkeypatch.setenv('SEARCH_QUALITY_TOPIC_SHIFT_DIR', '/synthetic/topic')
    monkeypatch.setenv('SEARCH_QUALITY_TOPIC_PROFILE', 'round3')
    monkeypatch.setenv('SEARCH_QUALITY_DEVICE', 'cpu')
    assert build_pipeline('real') is marker
    assert calls == [('/synthetic/suff', '/synthetic/topic', {'device': 'cpu', 'topic_profile': 'round3'})]
