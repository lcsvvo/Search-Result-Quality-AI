"""One pipeline per lifespan, explicit mock mode, bounded inference concurrency."""
from threading import Lock
import os

from src.integration import (
    IntegrationPipeline, ModelSpec, RelevanceAdapter, SufficiencyAdapter, TopicDriftAdapter,
)
from src.integration.mock_models import mock_row, whole_body_fixture


class ServiceUnavailable(Exception):
    pass


class _DemoRelevance:
    # Stateless fixtures: never retain search queries, bodies or URLs.
    is_mock = True
    condition = "snippet"

    def predict(self, query, results):
        return [mock_row("keep", .8) for _ in results]


class _DemoSufficiency:
    is_mock = True

    def predict(self, query, title, body, **flags):
        return mock_row("keep", .8, sufficiency=True)


class _DemoTopic:
    is_mock = True

    def predict(self, title, sentences):
        return [mock_row("on_topic", .1, sentence_id=s.sentence_id) for s in sentences]


def build_pipeline(mode):
    if mode == "real":
        from src.integration.real_models import build_real_pipeline
        suff = os.environ.get("SEARCH_QUALITY_SUFFICIENCY_DIR")
        topic = os.environ.get("SEARCH_QUALITY_TOPIC_SHIFT_DIR")
        if not suff or not topic:
            raise ValueError("model_package_paths_required")
        device = os.environ.get("SEARCH_QUALITY_DEVICE", "cpu")
        if device not in ("cpu", "mps", "cuda"):
            raise ValueError("unsupported_device")
        pipeline = build_real_pipeline(suff, topic, device=device,
                                       topic_profile=os.environ.get("SEARCH_QUALITY_TOPIC_PROFILE", "final"))
        if all(a.predictor is not None for a in (pipeline.relevance, pipeline.sufficiency, pipeline.topic_drift)):
            # Warm lazy model kernels and KSS before reporting inference readiness.
            result = pipeline.analyze({"query": "여권 재발급 방법", "results": [{
                "result_id": "startup", "title": "여권 재발급 안내", "snippet": "여권 재발급 준비물과 신청 방법 안내",
                "body": "여권 재발급은 신분증과 여권 사진을 준비한 뒤 가까운 여권 민원실을 방문하여 신청합니다. 기존 여권을 지참하며 여권 종류에 따라 수수료가 다릅니다.",
                "body_status": "complete"}]}).results[0]
            if any(value.status != "ok" for value in (result.relevance, result.sufficiency, result.topic_drift)):
                raise ValueError("model_warmup_failed")
        return pipeline
    spec = ModelSpec("api-demo-fixture-v1", .5)
    return IntegrationPipeline(
        RelevanceAdapter(_DemoRelevance(), spec=spec, mode="mock"),
        SufficiencyAdapter(_DemoSufficiency(), spec=spec, mode="mock"),
        TopicDriftAdapter(_DemoTopic(), spec=spec, mode="mock", segmenter=whole_body_fixture),
        mode="mock",
    )


class ModelManager:
    def __init__(self, mode="real", *, pipeline_factory=build_pipeline):
        if mode not in ("real", "mock"):
            raise ValueError("unsupported_api_mode")
        self.mode = mode
        self._factory = pipeline_factory
        self.pipeline = None
        self._started = False
        self._load_error = False
        self._lock = Lock()

    def start(self):
        if self._started:
            return
        self._started = True
        try:
            pipeline = self._factory(self.mode)
            if not isinstance(pipeline, IntegrationPipeline) or pipeline.mode != self.mode:
                raise ValueError("invalid_pipeline_configuration")
            self.pipeline = pipeline
        except Exception:
            self._load_error = True

    def snapshot(self):
        models = {}
        for key, name in (("relevance", "KURE-Reranker-nano"),
                          ("sufficiency", "KLUE-RoBERTa sufficiency"),
                          ("topic_drift", "KLUE-RoBERTa topic drift")):
            adapter = getattr(self.pipeline, key, None)
            loaded = adapter is not None and adapter.predictor is not None
            failed = self._load_error or bool(adapter and adapter.load_failed)
            configured = bool(adapter and adapter.spec is not None)
            if key == "topic_drift":
                configured = configured and adapter.segmenter is not None
            if key == "relevance" and loaded:
                configured = configured and getattr(adapter.predictor, "condition", "snippet") == "snippet"
            ready = loaded and configured and not failed
            error = ("model_load_failed" if failed else "model_not_ready" if not loaded else
                     "model_configuration_missing" if not configured else None)
            models[key] = dict(model_name=name, model_version=adapter.spec.version if adapter and adapter.spec else None,
                               mode=self.mode, is_mock=self.mode == "mock", loaded=loaded,
                               inference_ready=ready, configuration_ready=configured,
                               loading_status="error" if failed else "loaded" if loaded else "unavailable",
                               error=error)
        return dict(mode=self.mode, model_profile=os.environ.get("SEARCH_QUALITY_TOPIC_PROFILE", "final") if self.mode == "real" else "mock", analysis_ready=all(m["inference_ready"] for m in models.values()), models=models)

    def analyze(self, request):
        if not self.snapshot()["analysis_ready"]:
            raise ServiceUnavailable("analysis_not_ready")
        if not self._lock.acquire(blocking=False):
            raise ServiceUnavailable("analysis_busy")
        try:
            return self.pipeline.analyze(request).to_dict()
        finally:
            self._lock.release()

    def close(self):
        # A loader may supply a predictor with close(); close each shared object once.
        seen = set()
        with self._lock:
            if self.pipeline is not None:
                for key in ("relevance", "sufficiency", "topic_drift"):
                    adapter = getattr(self.pipeline, key)
                    predictor = adapter.predictor
                    if predictor is not None and id(predictor) not in seen:
                        seen.add(id(predictor))
                        try:
                            close = getattr(predictor, "close", None)
                            if callable(close):
                                close()
                        except Exception:
                            pass
                    adapter.predictor = None
            self.pipeline = None
            self._started = False
            self._load_error = False
