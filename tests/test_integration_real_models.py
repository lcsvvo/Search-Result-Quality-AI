"""Real-model wiring checks that need no weights (fake predictors, fake files)."""
import pytest

from src.integration import SentenceInput
from src.integration import real_models


class FakeTopic:
    cfg = {"threshold": real_models.TOPIC_SHIFT_THRESHOLD}

    def predict_sentences(self, title, sentences):
        return [{"label": int("주식" in s), "score": 0.99 if "주식" in s else 0.01} for s in sentences]


def test_topic_wrapper_maps_package_labels_to_adapter_actions():
    wrapper = real_models.TopicShiftForAdapter(FakeTopic())
    sentences = [SentenceInput("s1", "여권 사진을 준비합니다.", 0, 13),
                 SentenceInput("s2", "반도체 주식이 올랐습니다.", 14, 28)]
    rows = wrapper.predict("여권 재발급 방법", sentences)
    assert [r["sentence_id"] for r in rows] == ["s1", "s2"]
    assert [r["action"] for r in rows] == ["on_topic", "off_topic"]
    assert all(r["threshold"] == real_models.TOPIC_SHIFT_THRESHOLD for r in rows)


def test_segmenter_offsets_point_into_the_normalized_body():
    pytest.importorskip("kss")
    normalized, sentences = real_models.KssSegmenter()("여권 사진을 준비합니다.\n\n  최근 반도체 주식이 상승했습니다. ")
    assert normalized == "여권 사진을 준비합니다. 최근 반도체 주식이 상승했습니다."
    assert [s.sentence_id for s in sentences] == ["s1", "s2"]
    assert all(normalized[s.char_start:s.char_end] == s.text for s in sentences)


def test_wrong_model_file_stops_before_any_weight_loads(tmp_path):
    (tmp_path / "suff" / "model").mkdir(parents=True)
    (tmp_path / "suff" / "model" / "model.safetensors").write_bytes(b"not the handed-off model")
    (tmp_path / "topic" / "topic_shift_model").mkdir(parents=True)
    with pytest.raises(ValueError, match="checksum_mismatch"):
        real_models.build_real_pipeline(tmp_path / "suff", tmp_path / "topic")


def test_missing_package_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        real_models.build_real_pipeline(tmp_path / "none", tmp_path / "none")


def test_loaded_threshold_must_match_the_handed_off_value():
    class Wrong:
        threshold = 0.5
    with pytest.raises(ValueError, match="threshold_mismatch"):
        real_models.service_sufficiency(Wrong())


def test_service_threshold_replaces_the_package_value_and_decides():
    from src.klue_mrc.predict import decide

    class Package:
        threshold = real_models.SUFFICIENCY_PACKAGE_THRESHOLD
    predictor = real_models.service_sufficiency(Package())
    assert predictor.threshold == real_models.SUFFICIENCY_THRESHOLD == 0.86
    assert decide([0.30, 0.84], predictor.threshold)[0] == "blur_candidate"
    assert decide([0.30, 0.92], predictor.threshold)[0] == "keep"


@pytest.mark.parametrize('rows', [[], [{'label': 2, 'score': .9}], [{'label': 'N', 'score': .9}]])
def test_topic_wrapper_rejects_wrong_count_and_labels(rows):
    class Broken(FakeTopic):
        def predict_sentences(self, title, sentences):
            return rows
    with pytest.raises(ValueError):
        real_models.TopicShiftForAdapter(Broken()).predict('title', [SentenceInput('s1', 'text', 0, 4)])


def test_round3_is_explicit_and_keeps_its_own_threshold():
    digest, threshold, version = real_models.TOPIC_PROFILES['round3']
    assert digest == '3757ae10cfe297cc83dc07302822fd7bced854ab6a2baf663e33eabea8ea7f62'
    assert threshold == 0.5931674838066101
    assert 'round3' in version
    assert real_models.TOPIC_PROFILES['final'][1] == real_models.TOPIC_SHIFT_THRESHOLD
