/* Isolated Google-shaped fixtures. A narrow fixture origin is pregranted only in the temporary test copy. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {chromium} = require('playwright');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sqai-google-'));
const extension = path.join(root, 'extension');
fs.cpSync(path.resolve(__dirname, '../src/extension'), extension, {recursive: true});
const manifestPath = path.join(extension, 'manifest.json');
const manifest = JSON.parse(fs.readFileSync(manifestPath));
manifest.host_permissions.push('https://example.org/*');
fs.writeFileSync(manifestPath, JSON.stringify(manifest));
const searchURL = 'https://www.google.com/search?q=여권+재발급';
const fixture = `<!doctype html><meta charset="utf-8"><div id="tads"><div class="MjjYud"><a href="https://example.org/ad"><h3>광고</h3></a></div></div><div id="search">
<div class="MjjYud" id="one"><a href="https://www.google.com/goto?url=opaque_test"><h3>여권 신청 안내</h3><cite>https://example.org › guide</cite></a><div class="VwiC3b">신청 요약문</div></div>
<div class="g" id="two"><a style="filter:grayscale(0.2)" href="https://www.google.com/url?q=https%3A%2F%2Fexample.org%2Fcoffee"><h3>커피 추천</h3></a><div class="IsZvec">커피 요약문</div></div>
<div class="MjjYud" id="three"><a href="https://example.org/diary"><h3>여권 재발급 후기</h3></a><div data-sncf>여행 후기 요약문</div></div>
<div class="MjjYud" id="four"><a href="https://denied.example.com/post"><h3>권한 없는 글</h3></a><div class="VwiC3b">요약문</div></div>
<div data-text-ad><div class="g"><a href="https://example.org/ad2"><h3>광고 2</h3></a></div></div></div>`;
let context;
(async () => {
  context = await chromium.launchPersistentContext(path.join(root, 'profile'), {headless: true, channel: 'chromium',
    args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`]});
  const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker');
  const id = new URL(worker.url()).host;
  let calls = [], scenario = 'real', deniedNavigations = 0;
  await context.route('https://www.google.com/**', r => new URL(r.request().url()).pathname === '/goto' ? r.fulfill({contentType:'text/html',body:'<meta http-equiv="refresh" content="0;url=https://example.org/guide">'}) : r.fulfill({contentType: 'text/html', body: fixture}));
  await context.route('https://example.org/**', r => r.fulfill({contentType: 'text/html', body:
    '<article><h1>실제 글 제목</h1><p>' + '본문에서 신청 절차와 준비물을 구체적으로 설명합니다. '.repeat(12) + '</p><aside>MENU_SECRET</aside><div class="comments">COMMENT_SECRET</div></article>'}));
  await context.route('https://denied.example.com/**', r => {deniedNavigations++; return r.abort();});
  await context.route('http://127.0.0.1:8000/**', r => {
    const headers = {'access-control-allow-origin': `chrome-extension://${id}`, 'access-control-allow-headers': 'Content-Type', 'access-control-allow-methods': 'POST,GET'};
    if (r.request().method() === 'OPTIONS') return r.fulfill({headers});
    if (r.request().url().endsWith('/models')) return r.fulfill({headers, json: {mode:'real', analysis_ready:true, models:{}}});
    const data = r.request().postDataJSON(); calls.push(data);
    if (scenario === 'error') return r.fulfill({status:503, headers, json:{}});
    return r.fulfill({headers, json:{mode:scenario, results:data.results.map(x=>{
      const lowRelevance = x.url.endsWith('/coffee');
      const offTopic = x.url.endsWith('/diary') && x.body_status === 'complete';
      return {result_id:x.result_id,
      relevance:{status:'ok', action:lowRelevance?'low_relevance':'keep'},
      sufficiency:{status:x.body_status==='complete'?'ok':'skipped'}, topic_drift:{status:x.body_status==='complete'?'ok':'skipped',sentences:[]},
      display_action:lowRelevance || offTopic?'blur_candidate':'keep',
      display_reasons:[lowRelevance?'low_relevance':offTopic?'insufficient_answer':'sufficient_answer'],
      warnings:offTopic?['topic_drift_detected']:[]};
    })}});
  });
  const page = await context.newPage(); await page.goto(searchURL); await page.waitForTimeout(500);
  const popup = await context.newPage(); await popup.goto(`chrome-extension://${id}/popup.html`);
  const send = type => popup.evaluate(async type => {
    const [search] = await chrome.tabs.query({url:'https://www.google.com/search*'});
    return chrome.tabs.sendMessage(search.id,{type});
  },type);
  await popup.evaluate(async () => {[tab] = await chrome.tabs.query({url:'https://www.google.com/search*'});});
  let preview = await send('status');
  assert.deepEqual(preview.bodyOrigins,['https://example.org/*','https://denied.example.com/*']);
  await popup.evaluate(() => status());
  // Exercise the analysis with only the fixture origin already granted.
  await send('start');
  const done = async () => {
    for(let i=0;i<100;i++) {const s=await send('status'); if(!s.busy && (s.count || s.phase.includes('실패'))) return s; await page.waitForTimeout(200);}
    throw Error('Google fixture timed out: ' + JSON.stringify(await send('status')));
  };
  let state = await done();
  assert.equal(state.count,4); assert.equal(state.blurred,2); assert.equal(state.bodyCount,2,JSON.stringify(state.items.map(x=>({body:x.bodyDetail,reason:x.reason}))));
  assert.equal(calls[0].query,'여권 재발급'); assert.equal(calls[0].results[0].snippet,'신청 요약문');
  assert(calls[0].results.every(x=>x.body===null && x.body_status==='not_requested'));
  assert.equal(calls[0].results[1].url,'https://example.org/coffee');
  assert.equal(calls[1].results[0].body_status,'complete');
  assert(!calls[1].results[0].body.includes('SECRET')); assert(!calls[1].results[0].body.includes('신청 요약문'));
  assert.equal(state.items[3].bodyDetail,'사이트 접근 권한 필요'); assert.equal(deniedNavigations,0);
  assert.equal(await page.locator('#two.sqai-blurred,#three.sqai-blurred').count(),2);
  assert.equal(await page.locator('#tads .sqai-blurred,[data-text-ad] .sqai-blurred').count(),0);
  assert((await page.locator('#three .sqai-panel').textContent()).includes('주제 이탈'));
  console.log('PASS Google query, organic IDs, snippets, redirect links, ad exclusion, native policy rendering');
  console.log('PASS permitted semantic article extraction, denied origin skipped, menu/comments excluded, body/snippet separated');
  // Search sites may replace a card without changing its actual query/title/snippet/URL.
  await page.evaluate(() => {
    const old = document.getElementById('two'), next = old.cloneNode(true);
    next.classList.remove('sqai-blurred'); next.querySelectorAll('.sqai-panel').forEach(n => n.remove());
    old.replaceWith(next);
  });
  await page.waitForTimeout(1300);
  assert.equal((await send('status')).blurred,2,'identical card replacement must retain the existing decision');
  await page.addStyleTag({content: '#two > a {filter: none !important}'});
  assert.equal(await page.locator('#two > a').evaluate(n => getComputedStyle(n).filter),'blur(4px)','site CSS must not cancel the extension blur');
  await page.locator('#two button').click(); assert.equal((await send('status')).blurred,1);
  assert.equal(await page.locator('#two > a').evaluate(n => n.style.getPropertyValue('filter')),'grayscale(0.2)');
  assert.equal(await page.locator('#two > a').evaluate(n => n.style.getPropertyPriority('filter')),'');
  await page.evaluate(() => {
    const old=document.getElementById('two'); old.replaceWith(old.cloneNode(true));
  });
  await page.waitForTimeout(1300);
  assert.equal((await send('status')).blurred,1,'individual reveal must survive an identical card replacement');
  console.log('PASS identical DOM replacement preserves decisions, site CSS cannot cancel blur, reveal remains restored');
  await page.evaluate(() => {const card=document.createElement('div'); card.className='g'; card.id='appended'; card.innerHTML='<a href="https://example.org/new"><h3>새로 추가된 결과</h3></a>'; document.querySelector('#search').append(card);});
  await page.waitForTimeout(1300);
  assert.equal((await send('status')).blurred,1,'appending a result must not erase previous decisions');
  assert.equal(await page.locator('#appended.sqai-blurred').count(),0);
  await send('restore'); assert.equal(await page.locator('.sqai-blurred,.sqai-panel,[data-sqai-original-filter]').count(),0);
  await page.locator('#appended').evaluate(n=>n.remove());
  assert.equal((await popup.evaluate(()=>chrome.tabs.query({url:'https://example.org/*'}))).length,0);
  console.log('PASS individual/all restore and temporary article tab cleanup');
  scenario='mock'; await send('start'); state=await done(); assert.equal(state.mode,'mock'); assert.equal(state.blurred,0);
  scenario='error'; await send('start'); state=await done(); assert(state.phase.includes('실패')); assert.equal(await page.locator('.sqai-panel').count(),0);
  await popup.evaluate(()=>chrome.storage.local.set({enabled:false})); await page.waitForTimeout(100); await send('start'); assert.equal((await send('status')).enabled,false);
  assert.equal(await worker.evaluate(()=>articleURL('https://127.0.0.1/private')),null);
  assert.equal(await worker.evaluate(()=>articleURL('https://[::1]/private')),null);
  assert.equal(await worker.evaluate(()=>articleURL('https://office.local/private')),null);
  assert.equal(await worker.evaluate(()=>articleURL('https://user:secret@example.org/')),null);
  assert.equal(await worker.evaluate(()=>searchURL('https://www.google.com.evil/search')),false);
  await page.addScriptTag({path:path.join(extension,'body.js')});
  assert.equal((await page.evaluate(()=>extractArticleBody())).body_status,'failed');
  console.log('PASS Google Mock/error/OFF preserves originals, safe URLs and missing article status');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{if(context)await context.close();fs.rmSync(root,{recursive:true,force:true});});
