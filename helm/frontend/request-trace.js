(function () {
  "use strict";
  const params = new URLSearchParams(location.search);
  if (!params.has("runId")) return;
  const api=ModelWorkspace, {el,glyph,action,link,badge,labels,time,duration}=WorkspaceUI;
  const $=s=>document.querySelector(s), runId=params.get("runId");
  const nodeForm=$("#node-filters"), nodeQ=$("#node-q"), nodeType=$("#node-type"), nodeState=$("#node-state");
  const results=$("#node-results"), group=$("#other-nodes"), record=$("#record-panel");
  const feedback=$("#node-feedback"), notice=$("#record-notice");
  const activeStates=new Set(["queued","running","waiting_approval"]);
  const listFilters={};
  for (const key of ["q","workflowId","status","source","workflowRevision","agentId","libraryId","from","to","focusRun","segment"]) if (params.has(key)) listFilters[key]=params.get(key);
  for (const [id,t] of Object.entries(FlowKit.types)) nodeType.add(new Option(t.title,id));
  for (const [id,label] of Object.entries(labels)) if (id!=="queued") nodeState.add(new Option(label,id));
  let filter, selected, shownFilter, unfiltered={open:false,top:0};
  history.scrollRestoration="manual";
  readRoute(params);
  let data=null, generation=0, watchTimer, searchTimer, recordGeneration=0, recordKey="", renderedNode=null;
  let eventGeneration=0, eventKey="", eventAfter=0, eventMore=null, eventBusy=false;
  const eventNames={"route.decided":"选中路由","mcp.started":"开始 MCP 调用","mcp.succeeded":"MCP 工具返回","mcp.failed":"MCP 工具失败","model.continued":"继续调用模型","run.queued":"请求入队","run.started":"开始执行","run.waiting_approval":"请求等待审批","run.succeeded":"请求成功","run.failed":"请求失败","run.cancelled":"请求已取消","node.started":"节点开始","node.succeeded":"节点成功","node.skipped":"分支跳过","node.failed":"节点失败","node.cancelled":"节点取消","edge.taken":"连线已激活","edge.breakpoint_hit":"命中连线断点","edge.breakpoint_released":"断点已放行","approval.requested":"发起人工审批","approval.resolved":"审批已处理","model.intent_recorded":"记录模型调用"};
  eventNames["node.degraded"]="节点已降级";
  $("#request-trace").hidden=false;
  $("#back-requests").href=api.logURL(listFilters);
  $("#trace-canvas").href=api.runURL(runId);
  const replay = createRequestReplay({
    runId, initialNode:selected,
    stepToNode:node=>openNode(node,{scroll:false,fromReplay:true}),
    inspectNode:node=>openNode(node,{scroll:false})
  });

  function readFilter() {return {q:nodeQ.value.trim(),nodeType:nodeType.value,state:nodeState.value};}
  function readRoute(query) {
    nodeQ.value=query.get("nodeQ")||"";
    nodeType.value=query.get("nodeType")||"";
    nodeState.value=query.get("nodeState")||query.get("state")||"";
    filter=readFilter();
    selected=query.get("nodeId")||query.get("node")||"";
  }
  function filtered(f) {return Boolean(f.q||f.nodeType||f.state);}
  function url(node) {
    return api.logURL({...listFilters,runId,nodeId:node,nodeQ:filter.q,nodeType:filter.nodeType,nodeState:filter.state});
  }
  // 筛选与节点以地址栏为准，历史记录只保留回到这一页所需的阅读位置。
  function position(row) {
    return {top:results.scrollTop,open:group.open,unfiltered,row:row?.dataset.nodeId,
      y:scrollY,offset:record.getBoundingClientRect().top};
  }
  function restorePosition(state) {
    unfiltered=state.unfiltered;
    group.open=state.open;
    results.scrollTop=state.top;
    // 旧历史可能记了下一次点击的目标行。当前地址中的节点优先，筛掉它时仍回到原阅读处。
    const current=results.querySelector("[aria-current]");
    const row=current||[...results.querySelectorAll(".node-choice")].find(a=>a.dataset.nodeId===state.row);
    if (row && (group.open || !group.contains(row))) {
      if (current) revealRow(row);
      row.focus({preventScroll:true});
    }
    window.scrollTo(0,row ? scrollY+record.getBoundingClientRect().top-state.offset : state.y);
  }
  function revealRow(row) {
    if (!row) return;
    if (group.contains(row)) group.open=true;
    const box=row.getBoundingClientRect(), pane=results.getBoundingClientRect();
    if (box.top<pane.top+4) results.scrollTop+=box.top-pane.top-4;
    else if (box.bottom>pane.bottom-4) results.scrollTop+=box.bottom-pane.bottom+4;
  }
  function openNode(node,{scroll=true,fromReplay=false,row=null}={}) {
    const push=!fromReplay && node!==selected;
    if (push) {
      const previous=results.querySelector("[aria-current]");
      const state=position(previous||row);
      // 鼠标可先把列表滚到底再选择。保留当前节点上次可见时的位置。
      if (previous && history.state?.row===selected && history.state.open===group.open)
        state.top=history.state.top;
      history.replaceState(state,"");
    }
    if (!fromReplay) replay.select(node);
    if (node!==selected) {
      selected=node;
      $("#event-scope").value=selected?"node":"all";
      markSelection();
      renderRecord();
    }
    const current=results.querySelector("[aria-current]");
    revealRow(current);
    if (scroll) {
      record.focus({preventScroll:true});
      const title=$("#record-title").getBoundingClientRect();
      const headerBottom=$(".ws-header").getBoundingClientRect().bottom;
      if(title.top<headerBottom || title.bottom>innerHeight-100 || current?.getBoundingClientRect().bottom>innerHeight)
        record.scrollIntoView({block:"start"});
    }
    if (push) history.pushState(position(current),"",url(node));
    else history.replaceState(position(current),"",url(node));
  }
  function nodeLink(label,node,cls) {
    const a=link(label,url(node),cls);
    a.addEventListener("click",e=>{
      if (e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey) return;
      e.preventDefault(); openNode(node,{row:a.closest(".node-choice")});
    });
    return a;
  }
  function nodeChoice(n) {
    const a=nodeLink("",n.nodeId,"node-choice");
    a.dataset.nodeId=n.nodeId;
    const icon=el("span","node-glyph"), description=el("span");
    icon.dataset.type=n.type; icon.append(glyph(n.type));
    description.append(el("strong","",n.name),el("small","",n.nodeId));
    a.append(icon,description,nodeBadge(n)); return a;
  }
  function nodeBadge(n) {
    const b=badge(n.state);
    if(n.degraded===true){
      b.dataset.state="degraded";
      b.textContent="已降级";
    }
    return b;
  }
  function selectionNotice() {
    const node=data?.nodes.find(n=>n.nodeId===selected);
    notice.hidden=true;
    if (!node || !feedback.hidden) return;
    if (!node.matches) {
      notice.replaceChildren(el("span","","当前节点不在筛选结果中，仍显示原节点详情。"),
        action("显示全部节点","ws-link",()=>{nodeQ.focus({preventScroll:true});nodeForm.reset();}));
    } else if (!node.visited && !group.open) {
      notice.replaceChildren(el("span","","当前节点所在的「未经过节点」已收起。"),
        action("定位节点","ws-link",focusSelection));
    } else return;
    notice.hidden=false;
  }
  function markSelection() {
    for(const a of document.querySelectorAll(".path-step,.node-choice")){
      if (a.dataset.nodeId===selected) a.setAttribute("aria-current",a.classList.contains("path-step")?"step":"true");
      else a.removeAttribute("aria-current");
    }
    selectionNotice();
  }
  function focusSelection() {
    const row=results.querySelector("[aria-current]");
    revealRow(row);
    row?.focus({preventScroll:true});
  }
  function renderNodes(state) {
    const path=$("#request-path"), visited=data.nodes.filter(n=>n.visited);
    path.replaceChildren(...visited.map((n,index)=>{
      const li=el("li"), a=nodeLink("",n.nodeId,"path-step");
      a.dataset.nodeId=n.nodeId;
      const degraded=n.degraded===true;
      a.title=n.name+" · "+(degraded?"已降级":labels[n.state]);
      a.append(el("b","",String(index+1)),glyph(n.type),el("span","",n.name));
      if (n.state!=="succeeded"||degraded) a.append(nodeBadge(n));
      li.append(a);return li;
    }));
    const count=visited.filter(n=>n.degraded===true).length;
    $("#path-count").textContent="实际经过 "+visited.length+" 个节点"+(count?" · "+count+" 处降级":"");
    $("#path-empty").hidden=visited.length>0;
    $("#path-empty").textContent=activeStates.has(data.request.status)?"等待首个节点开始执行。":"本次请求未进入节点。";
    const matches=data.nodes.filter(n=>n.matches), other=matches.filter(n=>!n.visited);
    $("#matching-nodes").replaceChildren(...matches.filter(n=>n.visited).map(nodeChoice));
    $("#other-choices").replaceChildren(...other.map(nodeChoice));
    group.hidden=!other.length;
    $("#jump-other").hidden=!other.length||matches.length===other.length;
    $("#jump-other").textContent="未经过 "+other.length+" ↓";
    $("#other-title").textContent="未经过节点（"+other.length+"）";
    $("#node-count").textContent=filtered(filter)?"匹配 "+matches.length+" / "+data.nodes.length:"共 "+data.nodes.length+" 个";
    $("#node-empty").hidden=matches.length>0;
    $("#node-empty").textContent=filtered(filter)?"没有匹配的节点。请调整或清空条件。":"本次请求没有节点记录。";
    $("#request-overview").href=url("");
    if (!state && shownFilter!==filter) {
      group.open=filtered(filter) ? other.length>0 : unfiltered.open;
      results.scrollTop=filtered(filter) ? 0 : unfiltered.top;
      if (!shownFilter && other.some(n=>n.nodeId===selected)) group.open=true;
    }
    markSelection();
    if (!state && shownFilter!==filter) {
      const row=results.querySelector("[aria-current]");
      if (row && (group.open || !group.contains(row))) revealRow(row);
    }
    shownFilter=filter;
  }

  function block(title,value,open=false) {
    const d=el("details","record-block"); d.open=open;
    d.append(el("summary","",title),el("pre","",ModelEvidence.stringify(value)));
    return d;
  }
  function toolRecord(events, fallback, policy) {
    const record=block(fallback?"模型切换与工具记录":"MCP 工具调用记录",events,!policy);
    const latest=new Map();
    for (const event of events) {
      if (event.kind.startsWith("mcp.") && event.data?.tool) {
        latest.set(event.data.callId ?? event.seq,event);
      }
    }
    const raw=record.querySelector("pre");
    for (const {kind,data} of latest.values()) {
      const result=data.result;
      const text=result?.content?.filter(part=>part.type==="text").map(part=>part.text).join("\n");
      const outcome=data.error ?? (text || result?.structuredContent || result);
      const call=el("section","mcp-call-summary"), heading=el("div","mcp-call-heading");
      heading.append(el("strong","",data.tool),el("span","ws-muted",data.server));
      const state=kind==="mcp.succeeded"?"succeeded":kind==="mcp.failed"?"failed":"running";
      const tag=badge(state);
      if(policy&&state==="succeeded")tag.textContent="工具已返回";
      if(policy&&state==="failed"&&data.result==null)
        tag.textContent=data.error?.beforeTool===true?"请求未派发":"结果待核对";
      heading.append(tag);
      const values=el("div","mcp-call-values");
      for (const [label,value] of [["调用参数",data.arguments], [data.error?"调用错误":"返回值",outcome]]) {
        const field=el("div");
        field.append(el("strong","",label),el("code","",ModelEvidence.stringify(value,0)??"尚无记录"));
        values.append(field);
      }
      call.append(heading,values);
      raw.before(call);
    }
    if (latest.size)raw.before(el("p","mcp-raw-label","原始事件"));
    return record;
  }
  function facts(entries) {
    const dl=el("dl","detail-facts");
    for (const [name,value] of entries) dl.append(el("dt","",name),el("dd","",value??"—"));
    return dl;
  }
  let previewCheck;
  function renderStatus(r,unknown) {
    const status=$("#trace-status"), run=badge(r.status);
    if (r.status==="succeeded"||r.status==="failed"||r.status==="cancelled") run.prepend("运行");
    status.replaceChildren(run);
    const outcome=el("span","trace-outcome","业务结果待核实");
    outcome.setAttribute("role","status");
    if (unknown||r.terminalNodeId&&!r.outcomes?.length) {
      status.append(outcome);
      return;
    }
    if (r.outcomes?.length) {
      const states=new Set(r.outcomes.map(o=>o.status));
      if (states.size>1) outcome.textContent=r.outcomes.length+" 条业务回执，详见下方";
      else if (states.has("succeeded")) outcome.textContent="业务回执 · 已完成";
      else if (states.has("failed")) outcome.textContent="业务回执 · 失败";
      status.append(outcome);
      return;
    }
    // 名称只用于定位候选出口。预览结论必须来自本轮实际执行的结构化输出，不能从模型答复推断。
    const steps=data.nodes.filter(n=>n.visited);
    const index=steps.findLastIndex(n=>n.type==="flowOutput"), node=steps[index];
    if (!node?.name?.includes("预览")) return;
    status.append(outcome);
    if (r.trafficSource!=="debug"||r.status!=="succeeded"||r.degradedCount||node.state!=="succeeded"||
        steps.some(n=>n.type==="api"||n.type==="tool")) return;
    const evidence=nodeLink("查看第 "+(index+1)+" 步",node.nodeId,"ws-link");
    evidence.title=node.name;
    status.append(evidence);
    if (previewCheck?.nodeId!==node.nodeId) {
      const verified=api.detail(runId,node.nodeId).then(({output})=>
        output?.message?.routePlan?.route==="passenger_cancel"&&output.result?.stage==="preview"&&
        typeof output.result.previewSlip==="string"&&output.result.previewSlip.startsWith("演示")
      ).catch(()=>{previewCheck=null;return false;});
      previewCheck={nodeId:node.nodeId,verified};
    }
    previewCheck.verified.then(ok=>{if(ok)outcome.textContent="演示预览 · 未提交取消";});
  }

  // 筛选时复用答复和按钮，避免重绘时按钮短暂消失、下方阅读位置跳动。
  const answer=el("p","trace-answer"), expand=action("","ws-link",()=>{
    $("#trace-result").classList.toggle("expanded");
    syncExpanded();
  });
  answer.id="trace-answer";
  expand.setAttribute("aria-controls",answer.id);
  expand.hidden=true;
  const answerSize=new ResizeObserver(()=>{
    if (!answer.isConnected) return;
    const style=getComputedStyle(answer);
    const limit=Number(style.getPropertyValue("--answer-lines"))*parseFloat(style.lineHeight);
    expand.hidden=answer.scrollHeight<=Math.ceil(limit);
  });
  function syncExpanded() {
    const expanded=$("#trace-result").classList.contains("expanded");
    expand.textContent=expanded?"收起":"展开全文";
    expand.setAttribute("aria-expanded",String(expanded));
  }
  function renderAnswer(result,text) {
    answerSize.disconnect();
    if (!text) return;
    answer.textContent=text;
    syncExpanded();
    result.append(answer,expand);
    answerSize.observe(answer);
  }
  function renderHeader() {
    const r=data.request;
    $("#trace-name").textContent=r.name;
    document.title=r.name+" · 请求日志 · Helm";
    const unknown=r.outcomes?.some(o=>["pending","unknown","conflict"].includes(o.status))||
      ["DELIVERY_UNKNOWN","API_OUTCOME_UNKNOWN","TOOL_OUTCOME_UNKNOWN"].includes(data.error?.code);
    renderStatus(r,unknown);
    const result=$("#trace-result"), note=WorkspaceUI.resultSummary(r);
    const text=data.outputs?.map(o=>o.text).filter(Boolean).join("\n")||data.error?.message;
    result.hidden=!text&&!note;
    result.replaceChildren();
    if(note)result.append(el("strong","",note));
    if(r.agentId&&r.inspection?.id)result.append(link("核对评测标准与原因","./quality.html"+api.params({agent:r.agentId,view:"inspection",inspectionId:r.inspection.id}),"ws-link"));
    const seen=data.nodes.filter(n=>n.visited&&n.state==="succeeded");
    const labels=[];
    if(seen.some(n=>n.type==="llm"&&!n.degraded))labels.push("后端模型调用 · 以模型回执为准");
    if(seen.some(n=>n.type==="tool"))labels.push("内置工具样例 · 不代表真实业务结果");
    if(r.exampleOrder)labels.push("样例订单 · 查询未连接真实订单系统");
    if(seen.some(n=>n.type==="api"))labels.push("HTTP 接口 · 业务状态以回执为准");
    if(seen.some(n=>n.type==="function"))labels.push("隔离 Python 函数");
    if(labels.length)result.append(el("small","cell-sub",labels.join("  /  ")));
    if(r.pendingBreakpoint){
      const at=r.pendingBreakpoint;
      const label=id=>data.nodes.find(n=>n.nodeId===id)?.name||id;
      result.append(link("在运行画布查看断点 · "+label(at.from)+" → "+label(at.to),api.runURL(runId,at.from),"ws-link"));
    }
    const issue=data.nodes.find(n=>n.state==="failed"||n.state==="waiting_approval")||data.nodes.find(n=>n.degraded||n.state==="cancelled");
    if(issue&&!r.terminalNodeId)result.append(nodeLink(issue.degraded?"查看降级及采用值":issue.state==="failed"?"查看失败节点":issue.state==="cancelled"?"查看取消位置":"进入待确认节点",issue.nodeId,"ws-link"));
    renderAnswer(result,text);
    if(r.terminalNodeId)result.append(nodeLink("定位降级节点",r.terminalNodeId,"ws-link"),el("small","cell-sub","采用安全结束语，未提交本轮暂存状态。"));
    if(unknown){
      result.append(el("p","ws-muted","结果待核实，请先查原操作回执，避免重复提交。"));
      if(r.agentId)result.append(link("核对业务回执","./quality.html"+api.params({agent:r.agentId,view:"outcomes",runId:r.runId}),"ws-link"));
    }
    const meta=$("#trace-meta");meta.className="trace-meta-line";
    meta.replaceChildren(el("span","request-id","请求 ID "+r.runId),el("span","","受理 "+time(r.createdAt)),
      el("span","","耗时 "+duration(r.durationMs)),el("span","",(r.workflowRevision?"修订 "+r.workflowRevision:r.workflowId?"历史修订未知":"历史独立运行")+(r.workflowDeleted?" · 已删除":"")));
    const live=r.currentWorkflow;
    if(live&&(live.revision!==r.workflowRevision||live.name!==r.name)){
      meta.append(link("当前画布 · "+live.name+" · 修订 "+live.revision,api.workflowURL(r.workflowId),"ws-link"));
    }
    const quality=$("#trace-quality");
    const online=r.trafficSource==="online",debug=r.trafficSource==="debug";
    quality.hidden=!r.agentId||(!online&&!debug);
    if(quality.hidden)quality.removeAttribute("href");
    else{
      // 调试运行只保留在原请求日志，只有线上请求有逐次巡检证据。
      quality.textContent=online?"查看巡检证据 ↗":"查看该 Agent 的巡检首页 ↗";
      quality.href="./quality.html"+api.params({agent:r.agentId,view:online?"traffic":"inspection",runId:online?r.runId:null});
    }
    $("#trace-canvas").hidden=false;
    $("#trace-content").hidden=false;
  }
  async function renderRecord() {
    const node=data.nodes.find(n=>n.nodeId===selected), r=data.request;
    const key=JSON.stringify([selected,r.lastSeq]);
    $("#request-overview").hidden=!selected;
    const scope=$("#event-scope");
    scope.options[1].disabled=!node;
    if (!node) scope.value="all";
    if ($("#trace-events").open) loadEvents("sync");
    if (key===recordKey) return;
    const body=$("#record-body"), id=++recordGeneration;
    const previous=renderedNode===selected?new Map([...body.querySelectorAll("details")].map(d=>[d.querySelector("summary").textContent,d.open])):null;
    if (renderedNode!==selected) {
      $("#record-scroll").scrollTop=0;
      body.replaceChildren();
    }
    renderedNode=selected; recordKey=key;
    function fill(...elements) {
      body.replaceChildren(...elements);
      if (previous) for (const d of body.querySelectorAll("details")) {
        const label=d.querySelector("summary").textContent;
        if (previous.has(label)) d.open=previous.get(label);
      }
    }
    if (!selected) {
      $("#record-title").textContent="请求数据";
      const fields=[block("请求输入",data.input,true)];
      const spans=data.nodes.filter(n=>n.startedAt&&n.endedAt&&n.visited);
      const parallel=[];
      for(const [i,a] of spans.entries())for(const b of spans.slice(i+1))
        if(Date.parse(a.startedAt)<Date.parse(b.endedAt)&&Date.parse(b.startedAt)<Date.parse(a.endedAt))
          parallel.push([a.name+" 与 "+b.name,"实际执行时间重叠"]);
      if(parallel.length)fields.push(facts(parallel));
      if (data.error) fields.push(block("请求错误",data.error,true));
      if (data.outputs!=null) fields.push(block("最终输出",data.outputs,true));
      fill(...fields);return;
    }
    if (!node) {
      $("#record-title").textContent="未找到节点";
      fill(el("p","ws-error","本次请求中没有编号为 "+selected+" 的节点。可从上方执行路径选择。"));return;
    }
    $("#record-title").textContent=node.name;
    if (!body.children.length) body.append(el("p","ws-muted","正在读取节点记录…"));
    try {
      const result=await api.detail(runId,selected);
      if (id!==recordGeneration) return;
      const links=el("div","record-links");
      links.append(link("定位运行画布",api.runURL(runId,selected),"ws-primary"));
      if (r.workflowId&&!r.workflowDeleted) links.append(link("定位当前画布",api.workflowURL(r.workflowId,selected),"ws-link"));
      const items=[links];
      const recovery=ModelEvidence.recovery(selected,result.output,node.name);
      if(recovery)items.push(recovery);
      if(["knowledge","recall"].includes(node.type)&&Array.isArray(result.output?.hits)){
        for(const hit of result.output.hits){
          const library=hit.libraryId||result.output.knowledge?.libraryId;
          if(!library||!hit.id)continue;
          const source=link("打开知识来源 · "+(hit.title||hit.source||hit.id.slice(0,8)),
            "./knowledge.html"+api.params({library,chunk:hit.id,chunkRevision:hit.revision}),"ws-link");
          source.target="_blank";source.rel="noopener";items.push(source);
        }
      }
      const fallback=ModelEvidence.guardFallback(result.toolEvents);
      if (fallback)items.push(fallback);
      const policy=ModelEvidence.toolPolicy(result);
      if (policy)items.push(policy);
      if (result.toolEvents?.length)items.push(toolRecord(result.toolEvents,fallback,policy));
      items.push(facts([["节点编号",selected],["类型",FlowKit.types[node.type]?.title||node.type],
        ["节点状态",recovery?"已降级":labels[node.state]],["开始",time(node.startedAt,true)],["结束",time(node.endedAt,true)],["耗时",duration(node.durationMs)]]));
      if (result.node.error&&!recovery) items.push(block("节点错误",result.node.error,true));
      if (result.node.note&&!recovery) items.push(el("p","ws-muted",result.node.note));
      items.push(block("节点输入",result.input??"尚无输入"),block("节点输出",result.output??"尚无输出",result.output!=null));
      if(result.routing){
        const route=result.routing;
        const decisions=el("ul","trace-decisions");
        const type={default:"兜底",intent:"意图",rule:"规则"};
        for(const entry of route.checked||[]){
          const c=entry.condition||{},reason=entry.missingInput?"缺少 "+entry.missingInput.field:entry.matched?"已选中":entry.fieldPresent===false?"字段缺失":"未匹配";
          decisions.append(el("li","",[type[c.kind],c.priority!=null?"优先级 "+c.priority:"",c.intent||c.field,reason,entry.edgeId].filter(Boolean).join(" · ")));
        }
        for(const e of route.unchecked||[])decisions.append(el("li","ws-muted",[type[e.kind],e.priority!=null?"优先级 "+e.priority:"","未检查（前序已命中）",e.edgeId].filter(Boolean).join(" · ")));
        if(!route.unchecked)decisions.append(el("li","ws-muted","历史记录未保存后续边的检查情况。"));
        items.push(decisions,block("连线路由决策",route));
      }
      if(result.origin)items.push(block("业务流程来源",result.origin));
      if (result.modelCall) {
        const {request,...receipt}=ModelEvidence.visibleCall(result);
        items.push(ModelEvidence.summary(request,receipt,!!fallback),block(fallback?"首轮模型请求":"实际模型请求",request),
          block(fallback?"模型调用记录（含末次回执）":"模型回执",receipt));
      }
      if (result.approval) items.push(block("人工审批",result.approval));
      fill(...items);
    } catch (error) {
      if (id!==recordGeneration) return;
      recordKey="";fill(el("p","ws-error",error.message),action("重试节点详情","ws-secondary",renderRecord));
    }
  }

  function eventRow(event) {
    const fallback=ModelEvidence.guardLabel(event);
    const operation=ModelEvidence.operationLabel(event);
    const li=el("li"), title=el("strong","",fallback?"尝试切换备用模型":operation?"业务操作核对":eventNames[event.kind]||event.kind);
    if (selected && [event.nodeId,event.fromNode,event.toNode].includes(selected)) li.className="focus-event";
    const node=event.nodeId||event.toNode;
    if (node) title.append(document.createTextNode(" · "),nodeLink(data.nodes.find(n=>n.nodeId===node)?.name||node,node));
    li.append(title,el("small","","#"+event.seq+" · "+time(event.at,true)));
    const note=[fallback,operation,event.edgeId?event.fromNode+" → "+event.toNode+" · "+event.port:"",event.data?.note,event.data?.degradation?.message,event.data?.error?.message,event.data?.approvalStatus,event.data?.attemptId].filter(Boolean);
    if (note.length) li.append(el("small","",note.join(" · ")));
    return li;
  }
  async function loadEvents(mode) {
    const scope=$("#event-scope").value==="node"?selected:"";
    const key=JSON.stringify([selected,scope]);
    const list=$("#event-list"),more=$("#more-events"),msg=$("#event-message");
    if (eventKey!==key || mode==="reset") {
      eventGeneration++; eventKey=key; eventAfter=0; eventMore=null; eventBusy=false;
      list.replaceChildren(); more.hidden=true;
    }
    if (eventBusy || (mode==="sync" && (eventMore!=null || eventAfter>=data.request.lastSeq))) return;
    const id=++eventGeneration;eventBusy=true;more.disabled=true;
    try {
      const page=await api.timeline(runId,{nodeId:scope,after:eventAfter,limit:50});
      if (id!==eventGeneration) return;
      list.append(...page.items.map(eventRow));
      eventMore=page.nextAfter;
      eventAfter=eventMore??page.lastSeq;
      more.hidden=eventMore==null; msg.textContent=list.children.length?"":"尚无对应事件。";
    } catch(error) {
      if (id!==eventGeneration) return;
      msg.textContent=error.message; more.hidden=false;
    } finally {if (id===eventGeneration) {eventBusy=false;more.disabled=false;}}
  }

  function poll(ticket) {
    if (ticket!==generation||!activeStates.has(data.request.status)) return;
    watchTimer=setTimeout(async()=>{
      if (ticket!==generation) return;
      try {
        const {lastSeq}=await api.timeline(runId,{after:data.request.lastSeq,limit:1});
        if (ticket!==generation) return;
        if (lastSeq!==data.request.lastSeq) {load();return;}
        $("#trace-message").replaceChildren();
      } catch(error) {
        if (ticket!==generation) return;
        $("#trace-message").replaceChildren(el("p","ws-muted",error.message));
      }
      poll(ticket);
    },2000);
  }
  async function load(state) {
    clearTimeout(watchTimer);
    const ticket=++generation;
    if (!data) $("#trace-message").replaceChildren(el("p","ws-muted","正在读取请求…"));
    else if (shownFilter!==filter) $("#node-count").textContent="检索中…";
    results.setAttribute("aria-busy","true");
    feedback.hidden=true;
    try {
      const result=await api.trace(runId,filter);
      if (ticket!==generation) return;
      data=result; $("#trace-message").replaceChildren();
      renderHeader();renderNodes(state);renderRecord();replay.update(result);
      if (state) {
        restorePosition(state);
        selectionNotice();
      }
      poll(ticket);
    } catch(error) {
      if (ticket!==generation) return;
      if (data && ![401,403,404].includes(error.status)) {
        $("#node-count").textContent="上次结果";
        feedback.replaceChildren(el("span","","节点检索失败，仍显示上次结果。"),
          action("重试检索","ws-link",()=>{nodeQ.focus({preventScroll:true});apply();}));
        feedback.hidden=false;
        notice.hidden=true;
        return;
      }
      $("#trace-message").replaceChildren(el("p","ws-error",error.message),action("重新读取请求","ws-secondary",()=>load()));
      if ([401,403,404].includes(error.status)){
        if(data){location.reload();return;}
        ++recordGeneration;++eventGeneration;data=null;
        $("#trace-content").hidden=true;$("#trace-meta").replaceChildren();$("#trace-name").textContent="请求详情";
        $("#trace-status").replaceChildren();$("#trace-result").replaceChildren();
        $("#trace-canvas").hidden=true;$("#trace-quality").hidden=true;
      }
    } finally {
      if (ticket===generation) results.removeAttribute("aria-busy");
    }
  }
  function apply() {
    clearTimeout(searchTimer);
    if (shownFilter && !filtered(shownFilter)) unfiltered={open:group.open,top:results.scrollTop};
    filter=readFilter();
    history.replaceState(null,"",url(selected));
    load();
  }
  group.ontoggle=selectionNotice;
  $("#jump-other").onclick=()=>{
    group.open=true;
    const title=$("#other-title");
    results.scrollTop+=title.getBoundingClientRect().top-results.getBoundingClientRect().top;
    title.focus({preventScroll:true});
  };
  record.onkeydown=e=>{
    if (e.target!==record||!e.shiftKey||e.key!=="Tab") return;
    if (!results.querySelector("[aria-current]")) return;
    e.preventDefault();
    focusSelection();
  };
  nodeForm.onsubmit=e=>{e.preventDefault();apply();};
  nodeForm.onreset=e=>{
    e.preventDefault();
    nodeQ.value=""; nodeType.value=""; nodeState.value="";
    apply();
  };
  nodeQ.oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(apply,250);};
  nodeType.onchange=apply; nodeState.onchange=apply;
  $("#request-overview").onclick=e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey){e.preventDefault();openNode("");}};
  $("#back-to-path").onclick=()=>{const panel=$("#path-panel");panel.focus({preventScroll:true});panel.scrollIntoView({block:"start"});};
  $("#event-scope").value=selected?"node":"all";
  $("#event-scope").onchange=()=>loadEvents("reset");
  $("#more-events").onclick=()=>loadEvents("more");
  $("#trace-events").ontoggle=()=>{if ($("#trace-events").open && data) loadEvents("sync");};
  window.addEventListener("popstate",e=>{
    clearTimeout(searchTimer);
    readRoute(new URLSearchParams(location.search));
    $("#event-scope").value=selected?"node":"all";
    replay.select(selected);
    load(e.state);
  });
  load(history.state);
  addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
})();
