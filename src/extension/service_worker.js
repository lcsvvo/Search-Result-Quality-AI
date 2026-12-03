const API = 'http://127.0.0.1:8000';
const jobs = new Map();
function blogKey(raw) {
  try {
    const u = new URL(raw);
    if (u.protocol !== 'https:' || u.hostname !== 'blog.naver.com' || u.username || u.password || u.port) return null;
    const parts = u.pathname.split('/').filter(Boolean);
    const id = u.searchParams.get('blogId') || parts[0];
    const post = u.searchParams.get('logNo') || parts[1];
    return /^[A-Za-z0-9_-]{1,64}$/.test(id || '') && /^\d{1,20}$/.test(post || '') ? `${id}/${post}` : null;
  } catch { return null; }
}
function articleURL(raw) {
  try {
    const u = new URL(raw), h = u.hostname.toLowerCase().replace(/\.$/, '');
    // Browser acquisition only; disallow local/private-looking targets and downloads.
    if (u.protocol !== 'https:' || u.username || u.password || u.port || !h.includes('.') ||
        h.includes(':') || /^[0-9.]+$/.test(h) || /(^|\.)(localhost|local|internal|test|invalid)$/.test(h) ||
        /\.(pdf|zip|exe|dmg|jpg|png|mp4)$/i.test(u.pathname)) return null;
    u.hash = ''; return u;
  } catch {return null;}
}
function searchURL(raw) {
  try {const u = new URL(raw); return u.protocol === 'https:' &&
    (u.hostname === 'search.naver.com' || /^(www\.)?google\.(com|co\.kr)$/.test(u.hostname) && u.pathname === '/search');}
  catch {return false;}
}
async function api(path, payload, signal) {
  const response = await fetch(API + path, {method: payload ? 'POST' : 'GET', credentials: 'omit', cache: 'no-store',
    headers: payload ? {'Content-Type': 'application/json'} : {}, body: payload ? JSON.stringify(payload) : undefined,
    signal: signal || AbortSignal.timeout(10000)});
  if (!response.ok) throw Error(`server_${response.status}`);
  return response.json();
}
function pause(ms, signal) {
  return new Promise((resolve, reject) => {
    const stop = () => {clearTimeout(timer); reject(Error('cancelled'));};
    const timer = setTimeout(() => {signal.removeEventListener('abort', stop); resolve();}, ms);
    if (signal.aborted) stop();
    else signal.addEventListener('abort', stop, {once: true});
  });
}
async function bounded(task, ms, signal) {
  let timer, stop;
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(Error('page_timeout')), ms);
    stop = () => reject(Error('cancelled'));
    if (signal.aborted) stop();
    else signal.addEventListener('abort', stop, {once: true});
  });
  try {return await Promise.race([task, deadline]);}
  finally {clearTimeout(timer); signal.removeEventListener('abort', stop);}
}
async function readBody(tabId, key) {
  // Naver's main article iframe is same-origin; ignore unrelated ad frames.
  await chrome.scripting.executeScript({target: {tabId}, files: ['body.js']});
  const frames = await chrome.scripting.executeScript({target: {tabId}, func: () => {
    const out = [];
    function visit(doc, href, depth) {
      out.push({...extractBlogBody(doc), source_url: href});
      if (depth >= 2) return;
      for (const frame of doc.querySelectorAll('iframe')) {
        try {if (frame.contentDocument) visit(frame.contentDocument, frame.contentWindow.location.href, depth + 1);} catch {}
      }
    }
    visit(document, location.href, 0);
    return out;
  }});
  const candidates = frames.flatMap(f => f.result || []).filter(r => blogKey(r.source_url) === key)
    .map(({source_url, ...body}) => body);
  return candidates.find(r => r.body_status === 'complete') || candidates.find(r => r.body) ||
    candidates[0] || {body: null, body_status: 'failed', reason: 'article_not_found'};
}
async function acquireArticle(raw, signal, originHint) {
  const target = articleURL(raw);
  if (!target) return {body: null, body_status: 'not_requested', reason: 'unsupported_url'};
  const opaqueGoogle = /^(www\.)?google\.(com|co\.kr)$/.test(target.hostname) && target.pathname === '/goto';
  const expected = opaqueGoogle ? articleURL(originHint) : target;
  if (!expected) return {body: null, body_status: 'not_requested', reason: 'unsupported_url'};
  if (!await chrome.permissions.contains({origins: [expected.origin + '/*']}))
    return {body: null, body_status: 'not_requested', reason: 'permission_required'};
  let tab;
  try {
    tab = await chrome.tabs.create({url: 'about:blank', active: false});
    await pause(100, signal);
    await chrome.tabs.update(tab.id, {url: target.href});
    const deadline = Date.now() + 12000;
    let last = {body: null, body_status: 'failed', reason: 'page_timeout'};
    while (Date.now() < deadline) {
      if (signal.aborted) throw Error('cancelled');
      const current = await chrome.tabs.get(tab.id);
      if (current.url && current.url !== 'about:blank') {
        const final = articleURL(current.url);
        if ((!final || final.origin !== expected.origin) && current.status === 'complete' &&
            !(opaqueGoogle && final?.origin === target.origin))
          return {body: null, body_status: 'failed', reason: 'navigation_changed'};
        if (final?.origin === expected.origin && current.status === 'complete') {
          try {
            last = await bounded((async () => {
              await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ['body.js']});
              const result = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: () => extractArticleBody(document)});
              return result[0]?.result || last;
            })(), Math.max(1, deadline - Date.now()), signal);
            if (last.body) return last;
          } catch {last = {body: null, body_status: 'failed', reason: 'page_access_failed'};}
        }
      }
      await pause(300, signal);
    }
    return last;
  } catch (e) {
    if (signal.aborted) throw e;
    return {body: null, body_status: 'failed', reason: 'page_closed_or_unavailable'};
  } finally {
    if (tab?.id) try {
      const current = await chrome.tabs.get(tab.id);
      if (!current.active) await chrome.tabs.remove(tab.id);
    } catch {}
  }
}
async function acquireBody(url, signal, originHint) {
  const key = blogKey(url);
  if (!key) return acquireArticle(url, signal, originHint);
  const tabs = await chrome.tabs.query({url: 'https://blog.naver.com/*'});
  let tab = tabs.find(t => blogKey(t.url) === key), owned = false;
  try {
    if (!tab) {
      tab = await chrome.tabs.create({url: 'about:blank', active: false});
      owned = true;
      await pause(100, signal);
      await chrome.tabs.update(tab.id, {url: `https://blog.naver.com/${key}`});
    }
    const deadline = Date.now() + 12000;
    let last = {body: null, body_status: 'failed', reason: 'page_timeout'};
    while (Date.now() < deadline) {
      if (signal.aborted) throw Error('cancelled');
      const current = await chrome.tabs.get(tab.id);
      if (current.status === 'complete' && current.url && current.url !== 'about:blank' &&
          blogKey(current.url) !== key && blogKey(current.pendingUrl) !== key) {
        return {body: null, body_status: 'failed', reason: 'navigation_changed'};
      }
      if (blogKey(current.url) === key) {
        try {
          last = await bounded(readBody(tab.id, key), Math.max(1, deadline - Date.now()), signal);
          if (last.body) return last;
        } catch (e) {last = {body: null, body_status: 'failed', reason: e.message === 'page_timeout' ? 'page_timeout' : 'page_access_failed'};}
      }
      await pause(300, signal);
    }
    return {...last, reason: last.reason === 'article_not_found' ? 'article_not_found' : 'page_timeout'};
  } catch (e) {
    if (signal.aborted) throw e;
    return {body: null, body_status: 'failed', reason: 'page_closed_or_unavailable'};
  } finally {
    if (owned && tab?.id) {
      try {
        const current = await chrome.tabs.get(tab.id);
        // Never close an existing tab or one the user has started using.
        if (!current.active && (blogKey(current.url) === key || blogKey(current.pendingUrl) === key || current.url === 'about:blank')) await chrome.tabs.remove(tab.id);
      } catch {}
    }
  }
}
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  const isSearch = sender.tab && searchURL(sender.url);
  const isPopup = sender.url === chrome.runtime.getURL('popup.html');
  const isDemo = sender.url === chrome.runtime.getURL('demo.html');
  if (!isSearch && !isPopup && !isDemo) return;
  if (msg.type === 'cancel' && isSearch) { jobs.get(sender.tab.id)?.abort(); reply({ok: true}); return; }
  if (msg.type === 'health' && (isPopup || isDemo)) {
    api('/models').then(data => reply({ok: true, data})).catch(() => reply({ok: false, error: 'server_unavailable'}));
    return true;
  }
  if (msg.type === 'demo_analyze' && isDemo) {
    api('/analyze', msg.payload, AbortSignal.timeout(90000))
      .then(data => reply({ok: true, data})).catch(() => reply({ok: false, error: 'analysis_failed'}));
    return true;
  }
  if (msg.type !== 'analyze' || !isSearch) return;
  (async () => {
    const cfg = await chrome.storage.local.get(['enabled','includeBody','bodyLimit']);
    if (cfg.enabled === false) throw Error('disabled');
    jobs.get(sender.tab.id)?.abort();
    const control = new AbortController();
    jobs.set(sender.tab.id, control);
    const publish = async (data, extraction, progress) => {
      if (control.signal.aborted) throw Error('cancelled');
      await chrome.tabs.sendMessage(sender.tab.id, {type:'sqai_update', request_id:msg.request_id, data, extraction, progress}).catch(()=>{});
    };
    const rows = msg.results.map(r=>({result_id:r.result_id,title:r.title,snippet:r.snippet,url:r.url,body:null,body_status:'not_requested'}));
    const byId = new Map(msg.results.map(r=>[r.result_id,r]));
    const extraction = {}, eligible = [], completed = new Map();
    let mode = null, policy_version = null;
    const limit = cfg.includeBody === false ? 0 : cfg.bodyLimit === 'all' ? Infinity : [3,5,10].includes(Number(cfg.bodyLimit)) ? Number(cfg.bodyLimit) : 3;
    const errorRow = id => ({result_id:id,display_action:'keep',display_reasons:['analysis_failed'],warnings:[],relevance:{status:'error'},sufficiency:{status:'skipped'},topic_drift:{status:'skipped'}});
    async function request(batch) {
      if (control.signal.aborted) throw Error('cancelled');
      const data = await api('/analyze',{query:msg.query,results:batch},control.signal);
      if (!['real','mock'].includes(data.mode) || (mode && data.mode !== mode) || !Array.isArray(data.results) || data.results.length !== batch.length || new Set(data.results.map(r=>r.result_id)).size !== batch.length || data.results.some(r=>!batch.some(b=>b.result_id===r.result_id))) throw Error('invalid_response');
      mode=data.mode; policy_version=data.policy_version;
      for(const r of data.results) completed.set(r.result_id,r);
      return data;
    }
    try {
      // Requests stay under API result and text caps. A single job owns the inference queue.
      let batch=[], chars=msg.query.length, checked=0;
      async function relevanceBatch(items) {
        let data;
        try {data=await request(items);} catch(e) {if(control.signal.aborted) throw e; data={mode:mode||'unknown',results:items.map(r=>errorRow(r.result_id))};}
        for(const row of data.results) {
          const r=items.find(x=>x.result_id===row.result_id);
          const passed=data.mode==='real' && row.relevance.status==='ok' && row.relevance.action==='keep';
          const reason=data.mode==='mock'?'mock_mode':!passed?'relevance_not_passed':!limit?'body_disabled':'body_pending';
          extraction[row.result_id]={status:'not_requested',reason};
          if(passed&&limit) eligible.push(r);
          completed.set(row.result_id,row);
        }
        checked+=items.length;
        await publish(data,Object.fromEntries(items.map(r=>[r.result_id,extraction[r.result_id]])),`관련성 ${checked}/${rows.length}`);
      }
      for(const r of rows){
        const size=r.title.length+r.snippet.length+r.url.length+r.result_id.length;
        if(batch.length && (batch.length>=10 || chars+size>350000)){await relevanceBatch(batch);batch=[];chars=msg.query.length;}
        batch.push(r);chars+=size;
      }
      if(batch.length) await relevanceBatch(batch);
      if(!mode) throw Error('analysis_failed');
      const selected=[];
      for(const r of eligible){
        let reason;
        if(!articleURL(r.url)) reason='unsupported_url';
        else if(selected.length>=limit) reason='body_limit';
        if(reason){extraction[r.result_id]={status:'not_requested',reason};await publish({mode,results:[completed.get(r.result_id)]},{[r.result_id]:extraction[r.result_id]},'본문 분석 준비');}
        else selected.push(r);
      }
      // Open at most two temporary tabs concurrently; never parallelize API inference.
      let done=0;
      for(let i=0;i<selected.length;i+=2){
        const group=selected.slice(i,i+2);
        const bodies=await Promise.all(group.map(r=>acquireBody(r.url,control.signal,byId.get(r.result_id)?.body_origin)));
        for(let j=0;j<group.length;j++){
          const r=group[j], b=bodies[j];
          if(control.signal.aborted) throw Error('cancelled');
          extraction[r.result_id]={status:b.body_status,reason:b.reason};
          let data={mode,results:[completed.get(r.result_id)]};
          if(b.body_status==='complete'){
            try {data=await request([{...r,body:b.body,body_status:'complete'}]);}
            catch(e){if(control.signal.aborted) throw e; extraction[r.result_id]={status:'complete',reason:'analysis_failed'};}
          }
          done++;
          await publish(data,{[r.result_id]:extraction[r.result_id]},`본문 ${done}/${selected.length}`);
        }
      }
      return {analysis:{mode,policy_version,results:rows.map(r=>completed.get(r.result_id))},extraction};
    } finally {
      if(jobs.get(sender.tab.id)===control) jobs.delete(sender.tab.id);
    }
  })().then(result=>reply({ok:true,data:result.analysis,extraction:result.extraction})).catch(e=>reply({ok:false,error:/^server_\d+$/.test(e.message)?e.message:'analysis_failed'}));
  return true;
});
chrome.tabs.onRemoved.addListener(id => {jobs.get(id)?.abort(); jobs.delete(id);});
if (typeof module !== 'undefined') module.exports = {blogKey, articleURL, searchURL};
