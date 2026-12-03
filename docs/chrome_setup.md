# Chrome Setup

## Mock Mode

Python 3.12와 데스크톱 Chrome이 필요함. Mock 모드에서 확장과 로컬 API 연결을 확인할 수 있음.

1. Chrome에서 주소창에 `chrome://extensions` 입력, **개발자 모드** 활성화.
2. **압축해제된 확장 프로그램을 로드합니다** 선택 후 [확장 폴더](../src/extension) 선택.
3. 저장소 루트에서 가상환경 생성, API 의존성 설치, 설정 예시 복사.

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements_api.txt
   cp .env.api.example .env.local
   ```

   기존 `.env.local`이 있으면 마지막 명령을 생략하고 설정 파일을 직접 수정함.

4. `.env.local`의 `SEARCH_QUALITY_EXTENSION_ORIGIN`에 Chrome 확장 카드의 32자리 ID를 `chrome-extension://ID` 형식으로 입력.
5. 저장소 루트에서 서버 실행.

   ```sh
   ./scripts/run_local.sh
   ```

6. [로컬 서버 상태](http://127.0.0.1:8000/health)에서 `mode: mock`, `analysis_ready: true` 확인.
7. 네이버 블로그 검색 또는 Google 웹 검색 페이지를 새로고침하고 확장 아이콘에서 분석 실행. Mock 모드의 표시 정책은 원본 유지.

Windows PowerShell에서는 가상환경의 Python으로 서버를 직접 실행할 수 있음.

```powershell
.\.venv\Scripts\python.exe -m src.api.run
```

## Real Models

호환되는 답변 충분성 모델과 주제 이탈 모델 패키지 확보 후 `requirements_real_models.txt` 설치, `.env.local`의 `SEARCH_QUALITY_MODE=real`로 변경. 관련성 모델은 최초 실행 시 고정 버전 다운로드. [KURE-Reranker-nano](https://huggingface.co/nlpai-lab/KURE-Reranker-nano)

- `SEARCH_QUALITY_SUFFICIENCY_DIR`에 답변 충분성 패키지를 압축 해제한 폴더 경로 입력. 패키지 루트의 `inference_config.json`과 `model/` 사용.
- `SEARCH_QUALITY_TOPIC_SHIFT_DIR`에 주제 이탈 패키지를 압축 해제한 폴더 경로 입력. 패키지 루트의 `predict.py`와 `topic_shift_model/` 사용.
- `SEARCH_QUALITY_TOPIC_PROFILE`은 주제 이탈 패키지에 맞춰 `final` 또는 `round3` 선택. 서버 시작 시 가중치 체크섬과 설정 확인.
- `/health`에서 `mode: real`, `analysis_ready: true` 확인 후 팝업에서 실행. 팝업의 테스트 페이지는 실제 모델로 합성 문서 3개를 분석함.

## Search Results

- 본문 분석을 켜면 관련성 기준을 통과한 결과의 본문을 Chrome에서 확보함. Google의 외부 페이지는 사이트별 권한이 필요함.
- 확보한 본문은 실행 중 로컬 서버에서 처리함. 본문 추출 실패 시 관련성 결과와 실행 상태를 확인할 수 있음.
- 사용자가 남긴 피드백은 Chrome 로컬 저장소에 남으며 팝업에서 JSON으로 내보낼 수 있음.

## Tests

가중치 없이 API와 통합 정책 검증.

```sh
.venv/bin/python -m pytest -q
```

브라우저 테스트는 Node.js와 Playwright로 네이버, Google 검색을 모사한 합성 페이지를 사용함.

```sh
npm install --no-save --package-lock=false playwright
npx playwright install chromium
node tests/test_extension.cjs
node tests/test_google_extension.cjs
```
