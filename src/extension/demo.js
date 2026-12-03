const query = '여권 재발급 방법';
const fixtures = [
  {result_id: 'demo_coffee', title: '커피 원두 추천', snippet: '커피 원두와 카페 디저트 추천',
    body: null, body_status: 'not_requested'},
  {result_id: 'demo_diary', title: '여권 재발급 방법 알아보기', snippet: '여권 재발급 준비물과 신청 방법 안내',
    body: '여권 재발급을 알아보려고 했지만 신청 방법과 준비물은 아직 확인하지 못했습니다. 오늘은 친구와 카페에 가서 커피와 케이크를 먹었습니다. 주말에는 영화를 보러 가려고 합니다.', body_status: 'complete'},
  {result_id: 'demo_guide', title: '여권 재발급 안내', snippet: '여권 재발급 준비물과 신청 방법 안내',
    body: '여권 재발급은 신분증, 여권 사진과 기존 여권을 준비한 뒤 가까운 여권 민원실을 방문하여 신청합니다. 수수료는 여권 종류에 따라 다릅니다. 최근 반도체 주식이 크게 올랐습니다.', body_status: 'complete'}
];
const $ = id => document.getElementById(id);
const labels = {low_relevance: '검색어 관련성 낮음', insufficient_answer: '답변 충분성 부족', sufficient_answer: '기존 정책에 따라 원본 유지'};
function buildDocuments() {
  $('documents').replaceChildren(...fixtures.map((row, index) => {
    const card = document.createElement('article'); card.className = 'document'; card.id = row.result_id;
    const content = document.createElement('div'); content.className = 'document-content';
    const tag = document.createElement('span'); tag.className = 'tag'; tag.textContent = `직접 작성한 합성 문서 ${index + 1} · 검색어: ${query}`;
    const title = document.createElement('h2'); title.textContent = row.title;
    const snippet = document.createElement('p'); snippet.className = 'snippet'; snippet.textContent = `검색 요약: ${row.snippet}`;
    const body = document.createElement('p'); body.className = 'body'; body.textContent = row.body || '본문 미요청 예시 · 관련성 판단 후 후속 실행 여부 결정';
    content.append(tag, title, snippet, body); card.append(content); return card;
  }));
}
function showResult(row) {
  const card = $(row.result_id);
  const candidate = row.display_action === 'blur_candidate';
  if (candidate) card.classList.add('sqai-blurred');
  const panel = document.createElement('div'); panel.className = 'sqai-panel'; panel.dataset.candidate = String(candidate);
  const label = document.createElement('span');
  label.textContent = (row.display_reasons || []).map(x => labels[x] || x).join(', ') +
    (row.warnings?.includes('topic_drift_detected') ? ' · 주제 이탈 경고' : '');
  panel.append(label);
  if (candidate) {
    const button = document.createElement('button'); button.textContent = '원본 보기';
    button.onclick = () => {card.classList.remove('sqai-blurred'); button.remove(); updateCount();}; panel.append(button);
  }
  const evidence = document.createElement('span'); evidence.className = 'evidence';
  evidence.textContent = [['관련성', row.relevance], ['충분성', row.sufficiency]].map(([name, value]) =>
    `${name}: ${value.status === 'skipped' ? '미실행' : value.status === 'error' ? '오류' : value.status !== 'ok' ? '보류' : value.action === 'keep' ? '통과' : '흐림 후보'}${Number.isFinite(value.score) ? ` · 점수 ${value.score.toFixed(4)} / 기준 ${value.threshold}` : ''}`).join(' | ');
  panel.append(evidence); card.append(panel);
}
function updateCount() {
  const blurred = document.querySelectorAll('.sqai-blurred').length;
  $('status').textContent = `실제 모델 분석 완료 · 흐림 ${blurred}개 / 원본 표시 ${fixtures.length - blurred}개`;
}
$('restore').onclick = () => {
  document.querySelectorAll('.sqai-blurred').forEach(n => n.classList.remove('sqai-blurred'));
  document.querySelectorAll('.sqai-panel button').forEach(n => n.remove()); updateCount();
};
$('analyze').onclick = async () => {
  $('analyze').disabled = true; $('restore').disabled = true; buildDocuments();
  $('status').textContent = '실제 모델 추론 중…';
  try {
    const response = await chrome.runtime.sendMessage({type: 'demo_analyze', payload: {query, results: fixtures}});
    if (!response?.ok || response.data?.mode !== 'real') throw Error('real_model_required');
    const rows = response.data.results;
    if (rows.length !== fixtures.length || new Set(rows.map(r => r.result_id)).size !== fixtures.length ||
        rows.some(r => !fixtures.some(x => x.result_id === r.result_id) ||
          r.relevance.is_mock || r.sufficiency.is_mock || r.topic_drift.is_mock)) throw Error('invalid_result');
    rows.forEach(showResult); updateCount(); $('restore').disabled = false;
  } catch {
    buildDocuments(); $('status').textContent = '실제 모델 분석 실패 · 서버 상태를 확인하세요. 원본을 유지했습니다.';
  } finally {$('analyze').disabled = false;}
};
buildDocuments();
(async () => {
  try {
    const response = await chrome.runtime.sendMessage({type: 'health'});
    const state = response?.data;
    if (!response?.ok || state?.mode !== 'real' || !state.analysis_ready) throw Error('not_ready');
    $('server').textContent = '실제 모델 3종 연결됨'; $('analyze').disabled = false;
    $('status').textContent = '분석 버튼을 누르면 실제 서버의 판정으로 표시합니다.';
  } catch {$('server').textContent = '실제 모델 서버 미준비'; $('status').textContent = 'Mock 모드에서는 이 화면의 실제 모델 동작 확인을 실행하지 않습니다.';}
})();
