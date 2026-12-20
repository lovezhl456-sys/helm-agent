(function () {
  "use strict";
  const initial = new URLSearchParams(location.search);
  if (initial.has("runId")) return;
  if(initial.get("view")==="sessions"){
    document.title="会话记录 · Helm";
    import("./log-sessions.js?v=9e8140ac9a").catch(()=>{
      const message=document.createElement("p");message.className="ws-error";
      message.textContent="会话记录加载失败，请刷新重试。";
      const back=WorkspaceUI.link("返回请求日志","./logs.html","ws-link");
      document.getElementById("content").append(message,back);
    });
    return;
  }
  const modern=ModelUIRequest("/health").then(h=>h.capabilities?.catalog===true,()=>false);
  const api = ModelWorkspace, {el,link,badge,labels,time,duration,empty} = WorkspaceUI;
  const $ = selector => document.querySelector(selector);
  const form = $("#log-filters"), rows = $("#log-rows"), more = $("#more-logs");
  let generation = 0, filters = {}, next = null;
  $("#request-index").hidden = false;
  for (const status of ["queued","running","waiting_approval","succeeded","failed","cancelled"]) {
    form.elements.status.add(new Option(labels[status],status));
  }
  function localDay(ms) {
    const d = new Date(ms);
    return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
  }
  function boundary(value,end) {
    if (!value) return "";
    const [y,m,d] = value.split("-").map(Number);
    return new Date(y,m-1,d+(end?1:0)).getTime();
  }
  form.elements.status.add(new Option("回归已完成","completed"));
  for (const name of ["q","status","source","workflowRevision"]) form.elements[name].value = initial.get(name)||"";
  for (const name of ["from","to"]) {
    const value = initial.get(name);
    if (value && Number.isFinite(Number(value))) form.elements[name].value = localDay(Number(value)-(name==="to"?1:0));
  }
  const dropdown = form.elements.workflowId, wanted = initial.get("workflowId");
  if (wanted) { dropdown.add(new Option("工作流 "+wanted.slice(0,8),wanted)); dropdown.value = wanted; }
  const finder=$("#find-flow"), agent=form.elements.agentId, hint=$("#lookup-hint");
  const aid=initial.get("agentId");
  if(aid){agent.add(new Option("Agent "+aid.slice(0,8),aid));agent.value=aid;$("#log-more").open=true;}
  let catalogTicket=0,delay,nextFlow;
  const moreFlows=$("#more-flows");
  async function loadWorkflows(append=false){
    const ticket=++catalogTicket;
    try{
      const result=await api.list({limit:50,q:finder.value.trim(),cursor:append?nextFlow:null});
      if(ticket!==catalogTicket)return;
      const current=dropdown.selectedOptions[0], value=dropdown.value;
      const options=result.items.map(w=>new Option(w.name+" · "+w.id.slice(0,8),w.id));
      if(append){
        const keys=new Set([...dropdown.options].map(o=>o.value));
        dropdown.append(...options.filter(o=>!keys.has(o.value)));
      }else{
        if(value&&current&&!options.some(o=>o.value===value))options.unshift(current);
        dropdown.replaceChildren(new Option("全部工作流",""),...options);
      }
      dropdown.value=value;nextFlow=result.nextCursor;
      moreFlows.hidden=!nextFlow;
      hint.textContent=nextFlow?"已列出 "+(dropdown.options.length-1)+" 个工作流，可继续加载或搜索。":finder.value?"在上方工作流中选择搜索结果。":"";
    }catch(error){if(ticket===catalogTicket)hint.textContent=error.message;}
  }
  moreFlows.onclick=()=>loadWorkflows(true);
  const library=form.elements.libraryId,libFinder=$("#find-library"),libraryId=initial.get("libraryId");
  if(libraryId){library.add(new Option("知识库 "+libraryId.slice(0,8),libraryId));library.value=libraryId;$("#log-more").open=true;}
  let libTicket=0,libTimer;
  async function loadLibraries(){
    const t=++libTicket;
    if(!await modern)return;
    $("#library-lookup").hidden=$("#library-field").hidden=false;
    try{
      const result=await ModelUIRequest("/catalog/knowledge/items"+api.params({q:libFinder.value.trim(),size:50}));
      if(t!==libTicket)return;
      const choice=library.selectedOptions[0],previous=library.value;
      const options=result.items.map(v=>new Option(v.name+" · "+v.id.slice(0,8),v.id));
      if(previous&&choice&&!options.some(o=>o.value===previous))options.unshift(choice);
      library.replaceChildren(new Option(result.pages>1?"全部知识库 · 搜索可缩小范围":"全部知识库",""),...options);
      library.value=previous;
    }catch(e){if(t===libTicket)hint.textContent=e.message;}
  }
  libFinder.oninput=()=>{clearTimeout(libTimer);libTicket++;libTimer=setTimeout(loadLibraries,180);};
  $("#log-more").ontoggle=()=>{if($("#log-more").open&&!libTicket)loadLibraries();};
  if($("#log-more").open)loadLibraries();
  finder.oninput=()=>{clearTimeout(delay);catalogTicket++;delay=setTimeout(loadWorkflows,180);};
  const agentFinder=$("#find-agent");
  let agentTicket=0,agentDelay;
  agentFinder.oninput=()=>{
    clearTimeout(agentDelay);agentTicket++;agentDelay=setTimeout(loadAgents,180);
  };
  async function loadAgents(){
    const ticket=++agentTicket;
    try{
      if(!await modern)return;
      $("#agent-lookup").hidden=false;
      const result=await ModelUIRequest("/catalog/agents/items"+api.params({q:agentFinder.value.trim(),size:50}));
      if(ticket!==agentTicket)return;
      const current=agent.value;
      const options=result.items.map(a=>new Option(a.name+" · "+a.id.slice(0,8),a.id));
      if(current&&!options.some(o=>o.value===current))options.unshift(new Option("已选 "+current.slice(0,8),current));
      const text=result.pages>1?"前 50 项 · 搜索可缩小范围":result.total?"全部 Agent":"没有匹配的 Agent";
      agent.replaceChildren(new Option(text,""),...options);
      agent.value=current;
    }catch(error){if(ticket===agentTicket)agent.title=error.message;}
  }
  const scroller=$(".request-ledger .ledger-scroll");
  const previous=history.state?.logPosition;
  const restoreLimit=500;
  let restoring=previous?.id||initial.get("focusRun")||"",segment=previous?.segment||initial.get("segment")||"";
  if(previous?.expanded)$("#log-more").open=true;
  // 深页从选中记录所在批次恢复，避免逐页重读历史。仅保存定位信息，按当前权限重新获取正文。
  function remember(tr,cursor,start){
    const deep=tr.sectionRowIndex>=restoreLimit&&cursor;
    const count=deep?Math.min(100,rows.children.length-start):Math.min(restoreLimit,rows.children.length);
    const logPosition={id:tr.dataset.runId,count,segment:deep?cursor:segment,
      top:tr.getBoundingClientRect().top-scroller.getBoundingClientRect().top,expanded:$("#log-more").open};
    history.replaceState({...history.state,logPosition},"");
  }
  function locate(tr,top){
    tr.querySelector("a").focus({preventScroll:true});
    const inset=$("#log-table thead").offsetHeight+4;
    const offset=Math.max(inset,Math.min(top??inset,scroller.clientHeight-tr.offsetHeight));
    scroller.scrollTop+=tr.getBoundingClientRect().top-scroller.getBoundingClientRect().top-offset;
  }
  const unavailable=new Set();
  const sources={online:"线上",debug:"调试",replay:"回归"};
  function row(r,cursor,start) {
    const tr = el("tr"), input = el("td"), flow = el("td"), state = el("td");
    tr.dataset.runId = r.runId;
    const href=r.batchId||r.archived
      ?"./quality.html"+api.params({agent:r.agentId,view:r.batchId?"replay":"traffic",batchId:r.batchId,caseId:r.batchId?r.runId:null,runId:r.archived?r.runId:null})
      :api.logURL({...filters,runId:r.runId,focusRun:r.runId,segment:cursor});
    input.append(link(r.runId,href,"request-id"));
    input.append(el("small","cell-sub",[sources[r.trafficSource]||"运行",r.archived?"已归档":"",r.matchedAt?"匹配"+r.matchedAt:""].filter(Boolean).join(" · ")));
    if (r.inputPreview) input.append(el("span","request-preview",r.inputPreview));
    flow.append(el("strong","request-workflow",r.name),el("small","cell-sub",
      (r.workflowRevision?"修订 "+r.workflowRevision:r.workflowId?"历史修订未知":"历史独立运行")+(r.workflowDeleted?" · 已删除":"")));
    if(r.releaseId){
      const release=el("small","cell-sub","发布 "+r.releaseId.slice(0,8));
      release.title=r.releaseId;flow.append(release);
    }
    state.append(badge(r.status==="completed"?"回归已完成":r.status));
    const note=WorkspaceUI.resultSummary(r);
    if(note)state.append(el("small","cell-sub",note));
    tr.append(input,flow,state,el("td","",r.visitedCount==null?"—":r.visitedCount+" 个节点"),el("td","",time(r.createdAt)),el("td","",duration(r.durationMs)));
    tr.onclick = e => {
      if (e.metaKey||e.ctrlKey||e.altKey||e.shiftKey)return;
      const anchor=e.target.closest("a");
      if (!anchor && getSelection()?.toString())return;
      remember(tr,cursor,start);
      if (!anchor)location.assign(href);
    };
    return tr;
  }
  async function search(append=false) {
    const ticket = ++generation;
    if (!append) {
      filters = Object.fromEntries(new FormData(form));
      filters.q = filters.q.trim(); filters.from = boundary(filters.from,false); filters.to = boundary(filters.to,true);
      if(!restoring)segment="";
      history.replaceState(restoring?history.state:null,"",api.logURL({...filters,focusRun:restoring,segment}));
      $("#open-sessions").href=api.logURL({view:"sessions",agentId:filters.agentId});
      document.dispatchEvent(new Event("helm-context"));
      unavailable.clear();$("#log-partial").hidden=true;
      rows.replaceChildren(); next = null; more.hidden = true; $("#log-table").hidden=true;
      $("#log-status").replaceChildren(); $("#log-count").textContent="正在检索…";
    }
    more.disabled = true;
    try {
      const start=rows.children.length;
      const restoreCount=restoring&&previous?Math.min(previous.count,restoreLimit):0;
      const limit=restoreCount>start?Math.min(100,restoreCount-start):25;
      const query={...filters,limit,cursor:append?next:segment||null};
      if(!await modern){
        for(const k of ["workflowRevision","source","agentId","libraryId"]) {
          form.elements[k].closest("label").hidden=true;
          delete query[k];
        }
        form.elements.status.querySelector('[value="completed"]').disabled=true;
        if(filters.agentId||filters.source||filters.libraryId||filters.workflowRevision||filters.status==="completed")
          throw new Error("当前服务尚不支持这些筛选，请重置条件。");
      }
      const result = await api.requests(query);
      if (ticket !== generation) return;
      rows.append(...result.items.map(r=>row(r,query.cursor,start)));
      for(const src of result.unavailableSources||[])unavailable.add(src);
      next = result.nextCursor;
      more.hidden = !next;
      const count = rows.children.length;
      const known=unavailable.size||next||segment;
      $("#log-count").textContent=(known?"已显示 ":"共 ")+count+" 条请求";
      const partial=$("#log-partial");
      if(unavailable.size||segment){
        partial.hidden=false;
        partial.replaceChildren(unavailable.size?"未覆盖"+[...unavailable].map(x=>sources[x]||x).join("、")+"，仅显示已读取的结果。":"已返回此前查看的页段。");
        const again=el("button","ws-link",unavailable.size?"重试全部来源":"从第一页查看");
        again.type="button";again.onclick=()=>{restoring="";search();};partial.append(again);
      }
      $("#log-table").hidden = !count;
      $("#log-status").replaceChildren();
      if(restoring){
        if(next&&count<restoreCount&&count>start)return await search(true);
        const target=Array.from(rows.children).find(n=>n.dataset.runId===restoring);
        if(target){restoring="";locate(target,previous?.top);}
        else if(next&&count<(segment?100:restoreLimit)&&count>start){return await search(true);}
        else {restoring="";$("#log-status").textContent="上次请求未在已加载记录中找到。";}
      }else if(append&&rows.children[start]){
        locate(rows.children[start]);
      }
      if (!count&&!unavailable.size) $("#log-status").append(empty("没有匹配的请求","可以调整关键词、请求状态或受理日期。"));
    } catch (error) {
      if (ticket !== generation) return;
      if([401,403].includes(error.status)){
        rows.replaceChildren();next=null;more.hidden=true;$("#log-table").hidden=true;
        unavailable.clear();$("#log-partial").hidden=true;
      }
      const retryAppend=append&&Boolean(next);
      $("#log-count").textContent=retryAppend?"已显示 "+rows.children.length+" 条请求":"检索失败";
      $("#log-status").replaceChildren(el("span","ws-error",error.message),
        WorkspaceUI.action(retryAppend?"重试加载":"重试检索","ws-link",()=>search(retryAppend)));
    } finally { if (ticket===generation) more.disabled=false; }
  }
  form.onsubmit = e=>{e.preventDefault();restoring="";search();};
  form.onreset = e=>{
    e.preventDefault();
    for (const key of ["q","workflowId","status","source","workflowRevision","agentId","libraryId","from","to"]) form.elements[key].value="";
    finder.value=agentFinder.value=libFinder.value="";restoring="";loadWorkflows();loadAgents();if(libTicket)loadLibraries();search();
  };
  $("#refresh-logs").onclick = ()=>search();
  more.onclick = ()=>search(true);
  loadWorkflows(); loadAgents(); search();
  addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
})();
