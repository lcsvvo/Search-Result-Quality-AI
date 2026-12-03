/* Real backend only: no mocked scores, no public page dependency. */
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const extension = path.resolve(__dirname, '../src/extension');
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'sqai-real-demo-'));
(async () => {
  const context = await chromium.launchPersistentContext(profile, {headless: true, channel: 'chromium',
    args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`]});
  try {
    const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker');
    const id = new URL(worker.url()).host;
    const page = await context.newPage(); await page.setViewportSize({width: 1000, height: 1100});
    await page.goto(`chrome-extension://${id}/demo.html`);
    // Observe the actual response delivered to the demo; network events from a worker can race UI updates.
    await page.evaluate(() => {
      const send = chrome.runtime.sendMessage.bind(chrome.runtime);
      chrome.runtime.sendMessage = async (...args) => {
        const reply = await send(...args);
        if (args[0]?.type === 'demo_analyze') globalThis.__testActualResponse = reply?.data;
        return reply;
      };
    });
    await page.locator('#analyze').click();
    await page.waitForFunction(() => document.getElementById('status').textContent.includes('실제 모델 분석 완료'), null, {timeout: 100000});
    const data = await page.evaluate(() => globalThis.__testActualResponse); assert(data); assert.equal(data.mode, 'real');
    assert(data.results.every(r => !r.relevance.is_mock && !r.sufficiency.is_mock && !r.topic_drift.is_mock));
    assert.deepEqual(data.results.find(r => r.result_id === 'demo_coffee').display_reasons, ['low_relevance']);
    assert.deepEqual(data.results.find(r => r.result_id === 'demo_diary').display_reasons, ['insufficient_answer']);
    assert.equal(await page.locator('.sqai-blurred').count(), 2);
    assert.equal(await page.locator('#demo_coffee .document-content').evaluate(n => getComputedStyle(n).filter), 'blur(4px)');
    assert((await page.locator('#demo_diary .sqai-panel').textContent()).includes('답변 충분성 부족'));
    assert((await page.locator('#demo_guide .sqai-panel').textContent()).includes('주제 이탈 경고'));
    if (process.env.SQAI_SCREENSHOT) await page.screenshot({path: process.env.SQAI_SCREENSHOT, fullPage: true});
    console.log('PASS actual models: low relevance blur, insufficient answer blur, topic warning; real DOM filter applied');
    await page.locator('#demo_coffee button').click(); assert.equal(await page.locator('.sqai-blurred').count(), 1);
    await page.locator('#restore').click(); assert.equal(await page.locator('.sqai-blurred').count(), 0);
    console.log('PASS individual reveal and restore all using actual model results');
  } finally {await context.close(); fs.rmSync(profile, {recursive: true, force: true});}
})().catch(e => {console.error(e); process.exitCode = 1;});
