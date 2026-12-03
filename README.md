# Search Result Quality AI

## Overview

BOAZ 분석 프로젝트에서 개발한 Chrome 확장 프로그램. 네이버 블로그와 Google 웹 검색 결과를 **검색어 관련성, 답변 충분성, 주제 이탈** 기준으로 분석함. 관련성이 낮거나 답변 근거가 부족한 결과는 흐림, 숨김, 접기로 표시하고 사용자가 원본을 복원할 수 있음.

## Tech Stack

![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat&logo=fastapi&logoColor=white) ![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?style=flat&logo=pytorch&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=flat&logo=javascript&logoColor=black) ![Chrome](https://img.shields.io/badge/Chrome-4285F4?style=flat&logo=googlechrome&logoColor=white)

## Data

| 대상 | 단위 및 규모 | 활용 | 출처 및 접근 |
|---|---|---|---|
| MIRACL 한국어 v1.0 | 검색어, 문단 판정 **15,824쌍** | 관련성 모델 비교 | [MIRACL](https://huggingface.co/datasets/miracl/miracl) |
| Ko-Triplet v1.0 | 질의, 관련 문서, 비관련 문서 **744,862행** | 관련성 학습 후보 검토 | [Ko-Triplet](https://huggingface.co/datasets/nlpai-lab/ko-triplet-v1.0) |
| KLUE-MRC v1.1 | 질문, 지문, 정답 위치 | 답변 충분성 학습 | [KLUE](https://github.com/KLUE-benchmark/KLUE) |
| AI-Hub 낚시성 기사 탐지 Part2 | 기사 제목, 본문 문장, 이탈 라벨 | 주제 이탈 학습 | [AI-Hub](https://www.aihub.or.kr/aihubdata/data/view.do?dataSetSn=71338), 이용 신청 필요 |
| 네이버 블로그 평가셋 | 검색어 **20개**, 문서 **100건** | 통합 평가 | 직접 수집, [평가 지표 공개](#integrated-evaluation) |

저장소에는 확장 프로그램, 로컬 추론 코드, 합성 테스트 사례와 집계 결과를 포함함.

## Research Design

1. **KURE-Reranker-nano로 관련성 판단**
   - 검색어와 검색 결과의 제목, 요약 앞 150자를 함께 입력해 관련성 점수 산출.
   - 점수가 기준값 미만인 결과를 가림 후보로 표시함.

2. **KLUE-RoBERTa로 답변 근거 확인**
   - 관련성 기준을 통과하고 본문을 확보한 결과를 대상으로 분석함.
   - 본문을 겹치는 토큰 구간으로 나누고 가장 높은 충분성 점수를 문서 점수로 사용함.

3. **KLUE-RoBERTa로 문장별 주제 이탈 판단**
   - 문서 제목과 본문 문장을 비교해 이탈 문장이 있으면 경고를 표시함.
   - 관련성, 충분성 판정과 실행 상태를 종합해 확장 프로그램의 표시 여부를 결정함.

## Analysis Workflow

```mermaid
flowchart LR
    A["검색어, 제목, 요약"] --> B["관련성 판단<br/>KURE-Reranker-nano"]
    B -->|기준 미달| D["표시 정책"]
    B -->|기준 통과 및 본문 확보| C["답변 충분성, 주제 이탈<br/>KLUE-RoBERTa"]
    B -->|판정 보류 또는 본문 미확보| D
    C --> D
    D --> E["원본 유지 또는 가림<br/>주제 이탈 경고"]
```

## Key Results

### Chrome Extension

- 검색 결과에서 가림 사유, 모델 점수, 주제 이탈 경고 확인, 결과별 원본 보기와 전체 복원 지원.

<p align="center"><img src="docs/images/extension_demo.png" width="520" alt="네이버 블로그 검색 화면에서 확장 프로그램 적용 전과 흐림, 숨김, 접기를 비교한 화면"></p>

<p align="center"><sub>네이버 블로그 검색 결과의 확장 프로그램 적용 전후 화면. 흐림, 숨김, 접기로 표시된 결과는 사용자가 원본으로 복원할 수 있음.</sub></p>

- 분석 범위 설정과 피드백 사용법은 [Chrome Setup](docs/chrome_setup.md#search-results) 참조.

### Integrated Evaluation

검색어 20개, 네이버 블로그 문서 100건 중 판정 불가 1건을 제외한 **99건** 평가.

| 평가 조건 | Macro F1 | 불충분 문서 필터링률 | 유용 문서 보존율 |
|---|---:|---:|---:|
| 최초 평가 | 0.61 | 35% (20/57) | 100% (42/42) |
| 정답 기준 변경 | 0.85 | 65% (20/31) | 100% (68/68) |
| 충분성 임계값 조정 | **0.88** | **81%** | 94% |

일부 답변 문서 26건을 유지 대상으로 재분류해 불충분 문서 분모가 57건에서 31건으로 줄어듦. 임계값 조정 결과는 같은 평가셋에서 검색어 단위 5-fold 교차검증으로 추정함.

### Relevance

#### Relevance Candidates

MIRACL 한국어 dev에서 제목과 본문 앞 150자를 입력해 검색어별 후보를 재정렬함. 처리 시간은 RTX 5080에서 결과 10개를 일괄 채점한 시간의 15회 중앙값임.

| 모델 | nDCG@10 | 10개 채점 시간 |
|---|---:|---:|
| Qwen3-Reranker-0.6B | **0.8665** | 56.5 ms |
| KURE-Reranker-nano | 0.8496 | **13.4 ms** |
| KURE-v1 | 0.8115 | 43.6 ms |

처리 시간을 고려해 KURE-Reranker-nano를 선택함.

#### KURE-v1 Fine-Tuning

MIRACL 공식 dev, 본문 전체 입력을 최대 256토큰으로 제한한 조건의 결과임.

| 학습 조건 | nDCG@10 |
|---|---:|
| 원본 KURE-v1 | 0.8164 |
| 기존 라벨 LoRA | **0.8265** |
| 검수 라벨 LoRA | 0.8199 |

### Answer Sufficiency

- KLUE-MRC v1.1의 별도 테스트 **14,616구간**에서 KLUE-RoBERTa-base의 ROC-AUC는 **0.9047**.
- 검증에서 고정한 임계값 **0.0376**을 적용했을 때 충분 구간 보존율 **94.46%**, 불충분 구간 필터링률 **64.75%**.

<p align="center"><img src="docs/images/klue_mrc_test_roc.png" width="420" alt="KLUE-MRC 테스트 ROC 곡선. 선택한 답변 충분성 모델 AUC 0.905, 질문만 사용한 비교 모델 AUC 0.672"></p>

<p align="center"><sub>KLUE-MRC 테스트에서 선택 모델과 질문만 사용한 비교 모델의 구간 단위 ROC 곡선. 두 모델의 학습 구성은 서로 다름.</sub></p>

### Topic Drift

- 생활정보 평가에서 뉴스 기반 1차 모델의 F1 **0.4848**, 합성 생활정보로 추가 학습한 3차 모델의 F1 **0.8261**.
- 같은 비교에서 뉴스 평가 F1은 1차 **0.7984**, 3차 **0.5669**.

<p align="center"><img src="docs/images/topic_drift_comparison.png" width="420" alt="주제 이탈 후보 모델의 뉴스와 생활정보 평가 F1 비교"></p>

<p align="center"><sub>점은 뉴스와 합성 생활정보 문장 평가의 F1 점수. 선은 같은 모델의 두 점수를 연결함.</sub></p>

## Limitations

- 답변이 포함되어 있는지 판단하는 방식으로, 답변의 사실 여부는 검증 범위 밖임.
- 통합 평가는 네이버 블로그의 소규모 표본에 한정됨. Google 검색 결과의 성능과 새 표본에서의 임계값 효과는 미검증.
- 본문 분석은 페이지 구조와 사이트 권한에 따라 제한됨.
- 공개 코드는 가중치 없이 Mock 모드로 실행 가능함. 실제 판정에는 호환되는 답변 충분성, 주제 이탈 모델 패키지가 필요함.

## Repository Structure

```text
src/
├── extension/         Chrome Manifest V3 확장
├── api/               로컬 FastAPI 서버
├── integration/       모델 호출과 표시 정책
├── model_selection/   관련성 추론
└── klue_mrc/          답변 충분성 추론
scripts/               로컬 서버 실행
tests/                 합성 사례 기반 테스트
docs/                  설치 안내와 README 그림
```

- 로컬 서버 실행과 확장 설치 방법은 [Chrome Setup](docs/chrome_setup.md) 참조.
