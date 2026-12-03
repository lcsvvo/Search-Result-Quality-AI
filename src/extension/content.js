(() => {
  if (globalThis.__sqai) return; globalThis.__sqai=true;
  let enabled=true, displayMode='blur', resultLimit='10', busy=false, generation=0, sequence=0, timer, scope='', status={phase:'대기',count:0};
  const records=new Map(), decisions=new Map(), originals=new Map();
  const isGoogle=/(^|\.)google\.(com|co\.kr)$/.test(location.hostname);
  const query=()=>new URL(location.href).searchParams.get(isGoogle?'q':'query')?.trim()||'';
  const scopeNow=()=>JSON.stringify([location.href,query()]);
  const reasons={low_relevance:'검색어 관련성 낮음',insufficient_answer:'답변 충분성 부족',sufficient_answer:'답변 충분성 통과',body_extraction_not_confirmed:'본문 분석 미완료',analysis_failed:'모델 분석 실패',mock_mode:'Mock 모드'};
  const bodyReasons={body_extracted:'본문 확보',body_disabled:'본문 분석 끔',body_limit:'본문 분석 한도 초과',body_pending:'본문 분석 대기',relevance_not_passed:'관련성 미통과 또는 보류',unsupported_url:'지원하지 않는 글 주소',article_not_found:'본문 영역을 찾지 못함',empty_article:'본문이 비어 있음',body_too_short:'본문이 너무 짧음',body_truncated:'긴 본문 일부만 추출',page_timeout:'글 로딩 시간 초과',navigation_changed:'다른 페이지로 이동됨',page_access_failed:'글에 접근할 수 없음',page_closed_or_unavailable:'글 탭을 열 수 없음',mock_mode:'Mock 모드 본문 생략',permission_required:'사이트 접근 권한 필요',unsupported_article:'본문 영역을 확인할 수 없음',analysis_failed:'후속 모델 분석 실패'};
  function collect(){
    const out=[], seen=new Set();
    const links=isGoogle?[...document.querySelectorAll('#search a:has(h3)')]:document.querySelectorAll('a.title_link, a.link_tit, a.api_txt_lines.total_tit, .dsc_area > a.title, [data-template-id="ugcItem"] a:has(.sds-comps-text-type-headline1)');
    for(const a of links){
      let u;try{u=new URL(a.href);}catch{continue;}
      if(isGoogle&&/(^|\.)google\.(com|co\.kr)$/.test(u.hostname)&&u.pathname==='/url'){try{u=new URL(u.searchParams.get('q')||u.searchParams.get('url'));}catch{continue;}}
      if(u.protocol!=='https:'||u.username||u.password||(!isGoogle&&u.hostname!=='blog.naver.com')||(isGoogle&&/(^|\.)google\.(com|co\.kr)$/.test(u.hostname)&&u.pathname!=='/goto'))continue;
      const card=isGoogle?a.closest('.MjjYud, .g, .tF2Cxc, [data-sokoban-container]'):a.closest('.view_wrap, .total_wrap, .fds-web-doc-root, li.bx, .content_item, [data-template-id="ugcItem"]');
      if(!card||seen.has(card)||a.closest('#tads, #bottomads, [data-text-ad], [data-ad-client], [data-ad-slot], .commercial-unit-desktop-top')||card.closest('.ad_area, .ad, .ad_section, .ad_wrap, .power_content, .api_ad, .ad_view, .lst_power, [data-ad], .power_link, [data-cr-area="ad"]')||card.querySelector('.ad_mark, .ico_ad, .sp_ad, .ad_badge, .badge_ad, [data-ad]'))continue;
      seen.add(card);let body_origin;
      if(isGoogle&&u.pathname==='/goto'&&/(^|\.)google\.(com|co\.kr)$/.test(u.hostname)){const shown=a.querySelector('cite')?.textContent.match(/https:\/\/[^\s›]+/);try{if(shown)body_origin=new URL(shown[0]).origin;}catch{}}
      const title=(a.querySelector(isGoogle?'h3':'.sds-comps-text-type-headline1')||a).textContent.trim().slice(0,8192);if(!title)continue;
      const snippet=(card.querySelector(isGoogle?'.VwiC3b, .IsZvec, [data-sncf]':'.dsc_txt, .api_txt_lines.dsc_txt_wrap, .total_dsc, .fds-comps-right-image-text-content, .fds-ugc-ellipsis2')?.textContent.trim()||'').slice(0,32768);
      const same=r=>r&&r.url===u.href&&r.title===title&&r.snippet===snippet&&r.body_origin===body_origin;
      let rec=records.get(card);
      if(!same(rec)){if(rec)clearCard(card);const prev=[...records.values()].find(r=>!r.card.isConnected&&same(r));if(prev){records.delete(prev.card);rec={...prev,card};}else rec={result_id:`sq-${++sequence}`,title,snippet,url:u.href,body_origin,card};records.set(card,rec);}
      out.push(rec);
    }return out;
  }
  function restoreFilter(node){if(!node.hasAttribute('data-sqai-original-filter'))return;const v=node.getAttribute('data-sqai-original-filter'),p=node.getAttribute('data-sqai-original-priority')||'';if(v)node.style.setProperty('filter',v,p);else node.style.removeProperty('filter');node.removeAttribute('data-sqai-original-filter');node.removeAttribute('data-sqai-original-priority');}
  function clearCard(card){card.classList.remove('sqai-blurred','sqai-hidden','sqai-collapsed');for(const n of card.children)restoreFilter(n);card.querySelectorAll(':scope > .sqai-panel').forEach(n=>n.remove());originals.delete(card);}
  function restore(){for(const card of new Set([...records.keys(),...document.querySelectorAll('.sqai-blurred,.sqai-hidden,.sqai-collapsed')]))clearCard(card);document.querySelectorAll('[data-sqai-original-filter]').forEach(restoreFilter);decisions.clear();}
  function cancel(){generation++;busy=false;chrome.runtime.sendMessage({type:'cancel'}).catch(()=>{});restore();status={phase:enabled?'대기':'OFF',count:0};}
  function classify(d){if(!d||d.mode!=='real')return 'pending';if(d.row.display_action==='blur_candidate')return 'filtered';if(d.row.display_reasons?.includes('sufficient_answer')&&d.row.relevance?.status==='ok'&&d.row.sufficiency?.status==='ok'&&d.row.topic_drift?.status==='ok')return 'pass';return 'pending';}
  function render(rec){
    const card=rec.card,d=decisions.get(rec.result_id);if(!d){if(originals.has(card))clearCard(card);return;}
    const category=classify(d), active=enabled&&category==='filtered'&&!d.revealed, mode=active?displayMode:'none';
    const warning=d.mode==='real'&&d.row.warnings?.includes('topic_drift_detected');
    const key=JSON.stringify([mode,warning,d.row.display_reasons,d.revealed]);
    if(originals.get(card)!==key||((active&&mode!=='hide'||warning&&mode!=='hide')&&!card.querySelector(':scope > .sqai-panel'))){
      clearCard(card); originals.set(card,key);
      if(active)card.classList.add({blur:'sqai-blurred',hide:'sqai-hidden',collapse:'sqai-collapsed'}[mode]);
      if(mode!=='hide'&&(active||warning)){
        const panel=document.createElement('div');panel.className='sqai-panel';const label=document.createElement('span');
        label.textContent=[active?(mode==='collapse'?'접은 결과: ':'가린 결과: ')+(d.row.display_reasons||[]).map(x=>reasons[x]||x).join(', '):'',warning?'주제 이탈 경고':''].filter(Boolean).join(' / ');panel.append(label);
        if (active) {
          const button = document.createElement('button');
          button.type = 'button';
          button.textContent = '원본 보기';
          button.onclick = () => {
            const current = decisions.get(rec.result_id);
            if (!current) return;
            current.revealed = true;
            render(rec);
          };
          panel.append(button);
        }
        card.append(panel);
      }
    }
    for(const child of card.children){if(child.classList.contains('sqai-panel'))continue;if(mode!=='blur'){restoreFilter(child);continue;}if(!child.hasAttribute('data-sqai-original-filter')){child.setAttribute('data-sqai-original-filter',child.style.getPropertyValue('filter'));child.setAttribute('data-sqai-original-priority',child.style.getPropertyPriority('filter'));}if(child.style.getPropertyValue('filter')!=='blur(4px)'||child.style.getPropertyPriority('filter')!=='important')child.style.setProperty('filter','blur(4px)','important');}
  }
  function selected(rows){return resultLimit==='all'?rows:rows.slice(0,Number(resultLimit)||10);}
  function snapshot(){
    const rows=collect(), live=new Map(rows.map(r=>[r.result_id,r])); const items=[];
    for(const [id,d] of decisions){const rec=live.get(id);if(!rec)continue;const r=d.row, category=classify(d), filtered=enabled&&category==='filtered'&&!d.revealed;
      items.push({result_id:id,title:rec.title,category,blurred:filtered,revealed:!!d.revealed,candidate:category==='filtered',warning:!!r.warnings?.includes('topic_drift_detected'),reason:(r.display_reasons||[]).map(x=>reasons[x]||bodyReasons[d.extraction?.reason]||'판단 보류').join(', '),bodyDetail:bodyReasons[d.extraction?.reason]||'본문 상태 미확인',bodyStatus:d.extraction?.status,query:query(),evidence:['relevance','sufficiency','topic_drift'].map(kind=>({kind,status:r[kind]?.status,action:r[kind]?.action,score:r[kind]?.score,threshold:r[kind]?.threshold,model_version:r[kind]?.model_version}))});}
    const filtered=items.filter(r=>r.blurred).length, pass=items.filter(r=>r.category==='pass').length, pending=items.filter(r=>r.category==='pending').length;
    const origins=isGoogle?[...new Set(selected(rows).map(r=>{try{return (r.body_origin||new URL(r.url).origin)+'/*';}catch{return null;}}).filter(Boolean))]:[];
    return {...status,enabled,busy,items,displayMode,resultLimit,available:rows.length,blurred:filtered,kept:items.length-filtered,pass,pending,restored:items.filter(r=>r.revealed).length,bodyCount:items.filter(r=>r.bodyStatus==='complete').length,relevanceCount:items.filter(r=>r.evidence[0].status==='ok').length,sufficiencyCount:items.filter(r=>r.evidence[1].status==='ok').length,topicCount:items.filter(r=>r.evidence[2].status==='ok').length,warningCount:items.filter(r=>r.warning).length,bodyOrigins:origins};
  }
  function merge(data, extraction, ticket, progress){if(ticket!==generation||!busy||!enabled||scopeNow()!==scope)return;const live=new Map(collect().map(r=>[r.result_id,r]));for(const row of data?.results||[]){if(!live.has(row.result_id)||!status.ids.has(row.result_id))continue;const old=decisions.get(row.result_id);decisions.set(row.result_id,{row,mode:data.mode,extraction:extraction?.[row.result_id]||old?.extraction,revealed:old?.revealed||false});render(live.get(row.result_id));}status.progress=progress||status.progress;status.mode=data?.mode==='unknown'?status.mode:data?.mode;}
  async function analyze(){if(!enabled||busy)return;restore();const rows=selected(collect()),q=query();if(!q||!rows.length){status={phase:'지원하는 검색 결과 없음',count:0};return;}
    const ticket=++generation;busy=true;scope=scopeNow();status={phase:'분석 중',count:rows.length,ids:new Set(rows.map(r=>r.result_id)),mode:null};
    try{const reply=await chrome.runtime.sendMessage({type:'analyze',request_id:ticket,query:q,results:rows.map(({card,...r})=>r)});if(ticket!==generation||scope!==scopeNow())return;if(!reply?.ok)throw Error('failed');merge(reply.data,reply.extraction,ticket);status.phase='분석 완료';}
    catch{if(ticket===generation)status.phase=decisions.size?'일부 분석 실패 (완료된 결과 유지)':'분석 실패 (원본 유지)';}
    finally{if(ticket===generation){busy=false;status.progress='';delete status.ids;}}
  }
  chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
    if(sender.id!==chrome.runtime.id)return;
    if(msg.type==='sqai_update'){merge(msg.data,msg.extraction,msg.request_id,msg.progress);reply({ok:true});return;}
    if(msg.type==='status'){reply(snapshot());return;}
    if(msg.type==='restore'){cancel();status.phase='전체 복원';reply({ok:true});return;}
    if(msg.type==='restore_one'){const d=decisions.get(msg.result_id),rec=[...records.values()].find(x=>x.result_id===msg.result_id);if(d&&rec){d.revealed=true;render(rec);}reply({ok:!!d&&!!rec});return;}
    if(msg.type==='focus_blurred'){const c=document.querySelector('.sqai-blurred,.sqai-collapsed');c?.scrollIntoView({behavior:'smooth',block:'center'});reply({ok:!!c});return;}
    if(msg.type==='start'){analyze();reply({ok:true});return;}
  });
  chrome.storage.onChanged.addListener((c,a)=>{if(a!=='local')return;if(c.enabled){enabled=c.enabled.newValue!==false;cancel();}if(c.displayMode){displayMode=['blur','hide','collapse'].includes(c.displayMode.newValue)?c.displayMode.newValue:'blur';collect().forEach(render);}if(c.resultLimit)resultLimit=String(c.resultLimit.newValue||'10');});
  function changed(){if(scope&&scope!==scopeNow())cancel();scope=scopeNow();const rows=collect();for(const rec of rows)render(rec);for(const [card] of records)if(!card.isConnected){clearCard(card);records.delete(card);}}
  const observer=new MutationObserver(ms=>{if(ms.every(m=>m.target.closest?.('.sqai-panel')||[...m.addedNodes,...m.removedNodes].every(n=>n.nodeType===1&&n.classList?.contains('sqai-panel'))))return;clearTimeout(timer);timer=setTimeout(changed,250);});
  chrome.storage.local.get(['enabled','displayMode','resultLimit']).then(s=>{enabled=s.enabled!==false;displayMode=['blur','hide','collapse'].includes(s.displayMode)?s.displayMode:'blur';resultLimit=String(s.resultLimit||'10');changed();observer.observe(document.body,{subtree:true,childList:true,characterData:true});});
  window.addEventListener('popstate',changed);setInterval(changed,1000);
})();
