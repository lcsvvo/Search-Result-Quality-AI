"""Real model wiring for IntegrationPipeline. Importing this module loads no weights.

build_real_pipeline() plugs three models into the integration adapters:
  relevance   KURE-Reranker-nano, snippet, -3.25   (Hugging Face, pinned revision)
  sufficiency klue_mrc_07_model_package, 0.86      (shared outside Git; package ships 0.0376)
  topic shift topic_shift_final_handoff            (shared outside Git)
Weights load once, through the adapters' loader; a load failure becomes an
adapter error state and the pipeline keeps the original result.
"""

from __future__ import annotations

import hashlib
import json
import importlib.util
import re
import unicodedata
from pathlib import Path

from .adapters import ModelSpec, RelevanceAdapter, SentenceInput, SufficiencyAdapter, TopicDriftAdapter
from .pipeline import IntegrationPipeline

# SHA-256 of model.safetensors in each handed-off package.
SUFFICIENCY_SHA256 = "8eb1fb82b9bed68a28ecfe719ee10eb5021923e4f1b607a8a268f1026b9aaf60"
TOPIC_SHIFT_SHA256 = "18eb2cf39e046fc902a24ce8dc9560edef5a6cbc300856426dddab9b1c300ee9"

RELEVANCE_VERSION = "kure_rr_nano@8514b9e1/snippet"
SUFFICIENCY_VERSION = "klue_mrc_07/full_imp_cap2@8eb1fb82/blog_t0.86"
TOPIC_SHIFT_VERSION = "topic_shift/round1_weighted_life@18eb2cf3"
TOPIC_PROFILES = {
    "final": (TOPIC_SHIFT_SHA256, 0.34246155619621277, TOPIC_SHIFT_VERSION),
    "round3": ("3757ae10cfe297cc83dc07302822fd7bced854ab6a2baf663e33eabea8ea7f62",
               0.5931674838066101, "topic_shift/round3_life3_adapted@3757ae10"),
}

# Values the packages ship with; build_real_pipeline checks the loaded configs against them.
RELEVANCE_THRESHOLD = -3.25
SUFFICIENCY_PACKAGE_THRESHOLD = 0.03760552033782
TOPIC_SHIFT_THRESHOLD = 0.34246155619621277

# Service threshold for sufficiency, replacing the package value after the check above.
# Blog scores sit mostly in 0.84-0.95, so the package recall95 cut keeps nearly every post.
# Agreed with the model owner after a grouped 5-fold CV on the Naver blog set
# (fold cuts 0.84-0.88); confirm on new blog data before treating it as final.
SUFFICIENCY_THRESHOLD = 0.86


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_package(path: Path, expected: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"model file not found: {path}")
    if sha256_file(path) != expected:
        raise ValueError(f"checksum_mismatch: {path.name}")


def normalize_body(body: str) -> str:
    """NFC and single spaces; sentence offsets refer to this string."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", body)).strip()


class KssSegmenter:
    """Callable(body) -> (normalized_body, [SentenceInput]) using the topic-shift package's KSS call."""

    def __init__(self):
        self._split = None

    def __call__(self, body: str):
        if self._split is None:
            from kss import Kss
            self._split = Kss("split_sentences")
        normalized = normalize_body(body)
        out, pos = [], 0
        for sent in (s.strip() for s in self._split(normalized, backend="fast", num_workers=1)):
            if not sent:
                continue
            start = normalized.find(sent, pos)
            if start < 0:
                raise ValueError("sentence_not_found_in_body")
            out.append(SentenceInput(f"s{len(out) + 1}", sent, start, start + len(sent)))
            pos = start + len(sent)
        return normalized, out


class TopicShiftForAdapter:
    """Maps the package's Y/N sentence output onto the adapter's on_topic/off_topic contract."""
    is_mock = False

    def __init__(self, predictor):
        self.predictor = predictor
        self.threshold = float(predictor.cfg["threshold"])

    def predict(self, title, sentences):
        rows = self.predictor.predict_sentences(title, [s.text for s in sentences])
        if not isinstance(rows, (list, tuple)) or len(rows) != len(sentences):
            raise ValueError("sentence_count_mismatch")
        if any(not isinstance(r, dict) or type(r.get("label")) is not int or r["label"] not in (0, 1) for r in rows):
            raise ValueError("invalid_topic_label")
        return [{"sentence_id": s.sentence_id, "action": "off_topic" if r["label"] else "on_topic",
                 "score": r["score"], "threshold": self.threshold, "reason": "sentence_score"}
                for s, r in zip(sentences, rows)]


def load_topic_shift(package_dir: Path, device: str | None = None) -> TopicShiftForAdapter:
    """Loads TopicShiftPredictor from the package's own predict.py (not vendored in Git)."""
    spec = importlib.util.spec_from_file_location("topic_shift_package_predict", package_dir / "predict.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return TopicShiftForAdapter(module.TopicShiftPredictor(package_dir / "topic_shift_model", device=device))


def _checked(predictor, threshold: float, name: str):
    if float(predictor.threshold) != threshold:
        raise ValueError(f"threshold_mismatch: {name}")
    return predictor


def service_sufficiency(predictor):
    """Checks the package threshold, then applies the service threshold the adapter expects."""
    _checked(predictor, SUFFICIENCY_PACKAGE_THRESHOLD, "sufficiency")
    predictor.threshold = SUFFICIENCY_THRESHOLD
    return predictor


def build_real_pipeline(sufficiency_dir, topic_shift_dir, *, device: str | None = None,
                        verify_checksums: bool = True, policy=None, topic_profile="final") -> IntegrationPipeline:
    """sufficiency_dir: unzipped klue_mrc_07_model_package; topic_shift_dir: unzipped topic_shift."""
    if topic_profile not in TOPIC_PROFILES:
        raise ValueError("unsupported_topic_profile")
    topic_hash, topic_threshold, topic_version = TOPIC_PROFILES[topic_profile]
    sufficiency_dir, topic_shift_dir = Path(sufficiency_dir), Path(topic_shift_dir)
    if verify_checksums:
        check_package(sufficiency_dir / "model" / "model.safetensors", SUFFICIENCY_SHA256)
        check_package(topic_shift_dir / "topic_shift_model" / "model.safetensors", topic_hash)
    config = json.loads((topic_shift_dir / "topic_shift_model" / "inference_config.json").read_text())
    if float(config.get("threshold", -1)) != topic_threshold or config.get("label2id") != {"Y": 0, "N": 1}:
        raise ValueError("topic_config_mismatch")
    if config.get("max_length") != 192 or config.get("score") != "softmax(logits)[1]":
        raise ValueError("topic_input_contract_mismatch")

    def relevance():
        from src.model_selection.predict import RelevancePredictor
        return _checked(RelevancePredictor("snippet", device=device), RELEVANCE_THRESHOLD, "relevance")

    def sufficiency():
        from src.klue_mrc.predict import SufficiencyPredictor
        return service_sufficiency(SufficiencyPredictor(sufficiency_dir, device=device))

    def topic_shift():
        return _checked(load_topic_shift(topic_shift_dir, device), topic_threshold, "topic_shift")

    return IntegrationPipeline(
        RelevanceAdapter(loader=relevance, spec=ModelSpec(RELEVANCE_VERSION, RELEVANCE_THRESHOLD)),
        SufficiencyAdapter(loader=sufficiency, spec=ModelSpec(SUFFICIENCY_VERSION, SUFFICIENCY_THRESHOLD)),
        TopicDriftAdapter(loader=topic_shift, spec=ModelSpec(topic_version, topic_threshold),
                          segmenter=KssSegmenter()),
        mode="real", policy=policy)
