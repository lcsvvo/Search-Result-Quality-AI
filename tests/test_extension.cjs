/* Chrome for Testing, isolated synthetic pages. Never filters a live search page. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {chromium} = require('playwright');
const extension = path.resolve(__dirname, '../src/extension');
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'sqai-browser-'));
const queryURL = 'https://search.naver.com/search.naver?where=blog&query=여권%20재발급';
const fixture = `<!doctype html><meta charset="utf-8"><main>
<div class="content_item" id="a"><div class="dsc_area"><a class="title" href="https://blog.naver.com/sqai_fixture/1001">여권 재발급 안내</a></div><p class="dsc_txt">여권 신청 준비물과 신청 방법 안내</p></div>
<div data-template-id="ugcItem" class="_fe_view_power_content random-layout" id="b">
<a data-heatmap-target="articleSourceJSX_title" href="https://blog.naver.com/sqai_fixture">블로그 작성자</a>
<a class="random-title" data-heatmap-target=".nblg" href="https://blog.naver.com/sqai_fixture/1002"><span class="sds-comps-text sds-comps-text-type-headline1">커피 원두 추천</span></a>
<a class="fds-ugc-ellipsis2" data-heatmap-target=".nblg" href="https://blog.naver.com/sqai_fixture/1002"><span>맛있는 커피 원두를 추천합니다</span></a>
<a href="https://blog.naver.com/sqai_fixture/1002"><img alt="thumbnail"></a></div>
<div class="view_wrap" id="c"><a class="title_link" href="https://blog.naver.com/sqai_fixture/1003">여권 재발급 후기</a><p class="dsc_txt">여권 재발급 신청을 알아보았습니다</p></div>
<div class="ad_area"><div class="view_wrap" id="ad"><a class="title_link" href="https://blog.naver.com/ad/1004">광고</a></div></div><div data-template-id="ugcItem" id="sds-ad"><span class="ad_badge">광고</span><a href="https://blog.naver.com/ad/1005"><span class="sds-comps-text-type-headline1">광고 제목</span></a></div></main>`;
const article = `<!doctype html><meta charset="utf-8"><div id="post_footer_contents"><a class="link_ccl" href="https://creativecommons.org/licenses/by/4.0/">CCL</a></div><div class="se-main-container"><p>여권 재발급은 신분증과 여권 사진을 준비한 뒤 가까운 여권 민원실에 방문하여 신청합니다. 기존 여권을 지참하며 여권 종류에 따라 수수료가 다릅니다.</p><aside>MENU_SECRET</aside><div class="comment_area">COMMENT_SECRET</div></div>`;
let context;
(async () => {
  context = await chromium.launchPersistentContext(profile, {headless: true, channel: 'chromium',
    args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`]});
  let worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker');
  const id = new URL(worker.url()).host;
  console.log('PASS MV3 extension loaded:', id);
  let scenario = 'real', calls = [], delay = 0;
  const liveResponses = [];
  context.on('response', async response => {
    if (response.url() === 'http://127.0.0.1:8000/analyze' && response.ok()) {
      try {liveResponses.push(await response.json());} catch {}
    }
  });
  await context.route('https://search.naver.com/**', route => route.fulfill({contentType: 'text/html', body: fixture}));
  await context.route('https://blog.naver.com/**', route => route.fulfill({contentType: 'text/html',
    body: new URL(route.request().url()).pathname.endsWith('/1003') ? '<iframe src="/PostView.naver?blogId=sqai_fixture&logNo=1003"></iframe>' : article}));
  const live = process.env.SQAI_LIVE === '1';
  if (!live) await context.route('http://127.0.0.1:8000/**', async route => {
    const request = route.request();
    const headers = {'access-control-allow-origin': `chrome-extension://${id}`, 'content-type': 'application/json'};
    if (request.method() === 'OPTIONS') return route.fulfill({status: 200, headers: {...headers,
      'access-control-allow-methods': 'GET, POST', 'access-control-allow-headers': 'Content-Type'}});
    if (scenario === 'offline') return route.fulfill({status: 503, headers, body: '{}'});
    if (request.url().endsWith('/models')) return route.fulfill({headers, body: JSON.stringify({mode: scenario === 'mock' ? 'mock' : 'real', model_profile: 'synthetic-test', analysis_ready: true, models: {
      relevance: {model_name: 'KURE-Reranker-nano', model_version: 'kure/test', inference_ready: true},
      sufficiency: {model_name: 'KLUE sufficiency', model_version: 'klue_mrc_07/test', inference_ready: true},
      topic_drift: {model_name: 'Topic shift', model_version: 'topic_shift/test', inference_ready: true}
    }})});
    const data = request.postDataJSON(); calls.push(data);
    if (delay) await new Promise(r => setTimeout(r, delay));
    if (scenario === 'error') return route.fulfill({status: 503, headers, body: '{}'});
    const mode = scenario === 'mock' ? 'mock' : 'real';
    return route.fulfill({headers, body: JSON.stringify({mode, policy_version: 'synthetic-test', results: data.results.map(r => {
      const lowRelevance = r.url.endsWith("/1002");
      const offTopic = r.url.endsWith("/1003") && r.body_status === "complete";
      return {
      result_id: r.result_id, relevance: {status: 'ok', action: lowRelevance ? 'low_relevance' : 'keep'},
      sufficiency: {status: r.body_status === 'complete' ? 'ok' : 'skipped'},
      topic_drift: {status: r.body_status === 'complete' ? 'ok' : 'skipped'},
      display_action: lowRelevance || offTopic ? 'blur_candidate' : 'keep',
      display_reasons: [lowRelevance ? 'low_relevance' : offTopic ? 'insufficient_answer' : 'sufficient_answer'],
      warnings: offTopic ? ['topic_drift_detected'] : []
      };
    })})});
  });
  if (live) {
    fs.writeFileSync(process.env.SQAI_ID_FILE || path.join(os.tmpdir(), 'sqai-extension-id'), id);
    // Caller starts its real backend after the extension id becomes available.
    await new Promise(r => setTimeout(r, 12000));
  }
  const blog1 = await context.newPage(); await blog1.goto('https://blog.naver.com/sqai_fixture/1001');
  const blog3 = await context.newPage(); await blog3.goto('https://blog.naver.com/sqai_fixture/1003'); await blog3.close();
  const page = await context.newPage(); await page.goto(queryURL);
  await page.waitForTimeout(750);
  const popup = await context.newPage(); await popup.goto(`chrome-extension://${id}/popup.html`);
  const send = type => popup.evaluate(async ({type, searchURL}) => {
    const tabs = await chrome.tabs.query({url: 'https://search.naver.com/*'});
    const tab = tabs.find(t => t.url === searchURL);
    return chrome.tabs.sendMessage(tab.id, {type});
  }, {type, searchURL: new URL(queryURL).href});
  // An extension popup opened as a test tab needs the real search tab selected explicitly.
  await popup.evaluate(async () => {[tab] = await chrome.tabs.query({url: 'https://search.naver.com/*'});});
  await popup.locator('#mode').click();
  assert.equal(await popup.locator('#model-list li').count(), 3);
  assert((await popup.locator('#mode').textContent()).includes('실제 모델 3/3'));
  assert((await popup.locator('#model-list').textContent()).includes(live ? 'kure_rr_nano' : 'kure/test'));
  assert((await popup.locator('#model-list').textContent()).includes('klue_mrc_07'));
  assert((await popup.locator('#model-list').textContent()).includes('주제 이탈'));
  await popup.locator('#mode').click();
  console.log('PASS all three model identities and readiness displayed');
  await popup.locator('#start').click();
  const done = async () => {
    for (let i = 0; i < 180; i++) {
      const s = await send('status');
      if (!s.busy && (s.phase.includes('완료') || s.phase.includes('실패'))) return s;
      await page.waitForTimeout(500);
    } throw Error('analysis did not complete');
  };
  let state = await done();
  if (live) {
    assert.equal(state.mode, 'real'); assert.equal(state.count, 3);
    assert(liveResponses.length >= 2, 'body analysis must reach the real backend');
    const final = liveResponses.at(-1);
    assert(final.results.some(r => r.sufficiency.status === 'ok' && r.topic_drift.status === 'ok'));
    assert(final.results.every(r => !r.relevance.is_mock && !r.sufficiency.is_mock && !r.topic_drift.is_mock));
    console.log('Real model response states:', final.results.map(r => ({id:r.result_id, relevance:r.relevance.status,
      sufficiency:r.sufficiency.status, topic:r.topic_drift.status, display:r.display_action, warnings:r.warnings})));
    console.log('PASS real FastAPI -> 3 real models -> installed extension:', state);
    return;
  }
  assert.equal(state.count, 3); assert.equal(state.mode, 'real');
  assert.equal(state.blurred, 2, JSON.stringify(state.items.map(x => ({body:x.bodyDetail, candidate:x.candidate})))); assert.equal(state.kept, 1); assert.equal(state.sufficiencyCount, 2);
  await popup.evaluate(() => status());
  assert.equal(await popup.locator('#blurred').textContent(), '2');
  assert.equal(await popup.locator('#kept').textContent(), '1');
  assert.equal(await popup.locator('#count').textContent(), '3/3개');
  assert.equal(await popup.locator('#result-list li').count(), 3);
  assert.equal(await popup.locator('#focus').isVisible(), true);
  assert((await popup.locator('#coverage').textContent()).includes('답변 충분성 2건'));
  if (process.env.SQAI_SCREENSHOT) {
    await popup.setViewportSize({width: 380, height: 760});
    await popup.locator('.app').screenshot({path: process.env.SQAI_SCREENSHOT});
    assert((await popup.locator('.app').boundingBox()).height <= 600, 'collapsed popup fits Chrome action height');
  }
  console.log('PASS popup counts, coverage and result explanations match actual DOM');
  assert.equal(calls[0].query, '여권 재발급'); assert.equal(calls[0].results.length, 3);
  assert.equal(calls[0].results[1].title, '커피 원두 추천');
  assert.equal(calls[0].results[1].snippet, '맛있는 커피 원두를 추천합니다');
  assert(calls[0].results.every(r => r.body_status === 'not_requested' && r.body === null));
  assert(calls[1].results[0].body_status === 'complete');
  assert(!calls[1].results[0].body.includes('COMMENT_SECRET')); assert(!calls[1].results[0].body.includes('MENU_SECRET'));
  assert.equal(calls[2].results[0].body_status, 'complete');
  assert(calls.slice(1).every(call => call.results.length === 1 && !call.results[0].url.endsWith('/1002')));
  assert.equal(state.bodyCount, 2);
  assert.equal((await popup.evaluate(() => chrome.tabs.query({url: 'https://blog.naver.com/*'}))).length, 1,
    'owned background article is closed, existing article stays open');
  console.log('PASS automatic body tab creation and cleanup, existing tab preserved');
  assert.equal(await page.locator('#b.sqai-blurred').count(), 1);
  assert.equal(await page.locator('#c.sqai-blurred').count(), 1);
  assert.equal(await page.locator('#ad.sqai-blurred,#sds-ad.sqai-blurred').count(), 0);
  assert((await page.locator('#c .sqai-panel').textContent()).includes('주제 이탈'));
  console.log('PASS query, IDs, organic cards, selective body extraction, reasons, drift warning');
  await page.bringToFront();
  await page.locator('#b .sqai-panel button').click();
  await page.locator('#b.sqai-blurred').waitFor({state: 'detached'});
  await popup.bringToFront();
  assert.equal((await send('status')).blurred, 1);
  await popup.evaluate(() => status()); assert.equal(await popup.locator('#blurred').textContent(), '1');
  await popup.locator('#restore').click();
  await page.locator('.sqai-blurred,.sqai-panel').first().waitFor({state: 'detached'});
  assert.equal((await send('status')).count, 0);
  console.log('PASS individual reveal and restore all');
  await popup.locator('#body-limit').selectOption('0');
  await popup.waitForFunction(async () => (await chrome.storage.local.get('includeBody')).includeBody === false);
  calls = [];
  await popup.locator('#start').click(); state = await done();
  assert.equal(calls.length, 1); assert.equal(state.bodyCount, 0);
  assert.equal((await popup.evaluate(() => chrome.tabs.query({url: 'https://blog.naver.com/*'}))).length, 1);
  assert.equal(state.items.filter(item => item.bodyDetail === '본문 분석 끔').length, 2);
  await popup.locator('#body-limit').selectOption('3');
  console.log('PASS body opt-out uses relevance only and opens no tabs');
  scenario = 'mock'; calls = []; await send('start'); state = await done();
  assert.equal(state.mode, 'mock'); assert.equal(calls.length, 1); assert.equal(await page.locator('.sqai-panel,.sqai-blurred').count(), 0);
  await popup.evaluate(() => status()); assert.equal(await popup.locator('#blurred').textContent(), '0');
  assert((await popup.locator('#notice').textContent()).includes('Mock'));
  console.log('PASS Mock never changes results');
  await popup.locator('#enabled').uncheck();
  await page.waitForTimeout(100); await send('start'); assert.equal((await send('status')).enabled, false);
  assert.equal(await page.locator('.sqai-blurred').count(), 0);
  await popup.locator('#enabled').check(); await page.waitForTimeout(100);
  console.log('PASS ON/OFF');
  scenario = 'error'; await send('start'); state = await done(); assert(state.phase.includes('실패'));
  assert.equal(await page.locator('.sqai-blurred').count(), 0); console.log('PASS server error preserves originals');
  scenario = 'offline'; await popup.evaluate(() => checkServer());
  await popup.waitForFunction(() => document.querySelector('#server-label').textContent === '연결 안 됨');
  assert.equal(await popup.locator('#server-label').textContent(), '연결 안 됨');
  assert((await popup.locator('#status').textContent()).includes('로컬 서버 연결 필요'));
  assert.equal(await popup.locator('#start').isDisabled(), true);
  assert.equal(await page.locator('.sqai-blurred').count(), 0);
  scenario = 'real'; await popup.evaluate(() => checkServer());
  console.log('PASS server offline message disables analysis and preserves originals');
  scenario = 'real'; delay = 1500; calls = []; await send('start'); await send('start');
  await page.waitForTimeout(200); assert.equal(calls.length, 1);
  await page.evaluate(() => {history.pushState({}, '', '/search.naver?where=blog&query=변경'); document.querySelector('#a a.title').textContent = '변경된 제목';});
  await page.waitForTimeout(2200); assert.equal(await page.locator('.sqai-blurred,.sqai-panel').count(), 0);
  console.log('PASS duplicate suppression and stale query/DOM response rejection');
  await page.addScriptTag({path: path.join(extension, 'body.js')});
  assert.equal((await page.evaluate(() => extractBlogBody())).body_status, 'failed');
  await blog1.addScriptTag({path: path.join(extension, 'body.js')});
  await blog1.evaluate(() => document.querySelector('.se-main-container').innerHTML = '<p>짧은 본문</p>');
  assert.equal((await blog1.evaluate(() => extractBlogBody())).body_status, 'partial');
  await blog1.evaluate(() => document.querySelector('#post_footer_contents').remove());
  assert.equal((await blog1.evaluate(() => extractBlogBody())).body_status, 'partial');
  await blog1.evaluate(() => document.querySelector('.se-main-container').innerHTML = '<p>' + '사용자가 열람 가능한 실제 본문입니다. '.repeat(8) + '</p>');
  assert.equal((await blog1.evaluate(() => extractBlogBody())).body_status, 'complete');
  assert.equal(await worker.evaluate(() => blogKey('http://127.0.0.1/private')), null);
  assert.equal(await worker.evaluate(() => blogKey('https://blog.naver.com.evil/author/123')), null);
  console.log('PASS failed/partial extraction, CCL-independent runtime reading and allowed-host handling');
})().catch(e => {console.error(e); process.exitCode = 1;}).finally(async () => {
  if (context) await context.close(); fs.rmSync(profile, {recursive: true, force: true});
});
