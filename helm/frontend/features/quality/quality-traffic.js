(() => {
  "use strict";
  const Q=Quality;
  const {arr,items,panel,stack,row,grid,mono,badge,small,asTime,pair,details,evidence,button,
    jump,external,facts,note,tools,detailTitle,decision,id,short,str,label}=Q;
  function releasesView({api,releases:r,release,agent}){
    detailTitle("稳定版本");
    const fields=facts([["Agent 修订",r.agentRevision],["主图修订",r.workflowRevision],["依赖指纹",mono(r.dependencyDigest)]]);
    const assign=button("登记首次稳定版",()=>decision("确认首次稳定版本",
      stack(note("将保存当前主图、子流程和独立资源的修订。之后更新版本需要审批。"),fields),
      reason=>api.write(api.agent+"/releases",{agentRevision:r.agentRevision,workflowRevision:r.workflowRevision,
        dependencyDigest:r.dependencyDigest,reason}),"确认登记"),"ws-primary");
    assign.disabled=!r.dependencyDigest;
    const changes=arr(r.draftChanges);
    const labels={name:"名称",opening:"开场白",libraries:"知识库",persona:"人设",personaModules:"人设模块",
      tools:"MCP 工具",flows:"业务流程",contentTags:"内容标签",preprocessors:"预处理流程"};
    const preview=()=>stack(...changes.map(c=>row(small(c.operation),labels[c.fieldPath]||c.label,
      c.nodeId?mono(c.nodeId):null,c.edgeId?mono(c.edgeId):null)));
    const freeze=button("从草稿创建候选",()=>decision("确认创建草稿候选",stack(
      note("冻结当前保存的人设、主图、业务流程与资源绑定。创建后需回归和审批，线上流量保持不变。"),
      facts([["稳定基线",short(release)],["主图修订",r.workflowRevision]]),preview()),
      async reason=>{
        const result=await api.write(api.agent+"/draft-candidates",{baseReleaseId:release,agentRevision:r.agentRevision,
          workflowRevision:r.workflowRevision,dependencyDigest:r.dependencyDigest,reason});
        return ()=>Q.go("repairs",{candidateId:result.candidateId});
      },"创建候选"),"ws-primary");
    freeze.disabled=!changes.length||!r.dependencyDigest;
    const error=r.draftError;
    return stack(panel("当前已保存配置",error?stack(note((error.nodeId?"节点 "+error.nodeId+" · ":"")+error.message,"bad"),
      external("检查 Agent 绑定 ↗","./agents.html"+ModelWorkspace.params({agent}))):fields,
      !release?row(assign):stack(note("稳定版 "+release+" · 后续版本通过实验审批发布。"),
        error?null:changes.length?details("草稿差异 · "+changes.length+" 项",preview()):small("当前草稿与稳定版相同。"),row(freeze))),
      panel("发布清单",...items(r).map(v=>details(row(mono(v.releaseId),v.releaseId===release?badge("stable"):badge(v.status||"candidate"),small(asTime(v.createdAt))),
        facts([["主图修订",v.workflowRevision],["Agent 修订",v.agentRevision],["清单指纹",mono(v.manifestDigest)],["登记原因",v.reason]]),
        evidence("资源和版本",v.manifest||v.dependencies),row(jump("查看对应请求","traffic",{releaseId:v.releaseId}),
          v.candidateId?jump("查看候选","repairs",{candidateId:v.candidateId}):null))),
        evidence("可升级的独立资源",r.availableUpgrades)));
  }
  function callDetail(c){
    const elapsed=new Date(c.endedAt)-new Date(c.startedAt);
    return details(row(badge(c.status),label(c.type||c.kind),mono(c.targetId||c.nodeId),
      small("第 "+(c.round||1)+" 轮 · 尝试 "+(c.attempt||1)),Number.isFinite(elapsed)?small(elapsed+" ms"):null,c.selectedAttempt?badge("succeeded","已采用"):null,badge(c.resultSource||"executed")),
      facts([["调用 ID",mono(c.callId)],["分支 / 路径",c.branchId||c.nodePath||c.instancePath],["入参 MD5",mono(c.inputMd5)],
        ["发起时间",asTime(c.startedAt)],["来源字段",c.sourceRef||c.fieldPath]]),
      c.type==="llm"?ModelEvidence.summary(c.input,c.result?.receipt):null,
      grid(evidence("实际入参",c.input??c.inputRef),evidence("实际返回",c.result??c.response??c.responseRef)),evidence("调用错误",c.error));
  }
  async function detail({query,api}){
    const data=Q.scopeCheck(await api.get("/requests/"+id(query.runId)));
    const {request:r,assignment:a,exposure:x}=data,graph=data.graph||{},workflowId=r.workflowId||data.graphRef?.workflowId||graph.id;
    Q.watch(r.status);
    const nodes=arr(data.steps||data.nodes),calls=[...arr(data.calls)];
    let cursor=data.nextCursor;
    const paths=[...arr(data.takenEdges||data.edges)];
    const current=data.currentWorkflowRevision??r.currentWorkflowRevision;
    const revision=r.workflowRevision??data.workflowRevision;
    const removed=data.workflowDeleted||r.workflowDeleted;
    const version=removed?"当前画布已删除":current==null?"当前修订未知":"当前修订 "+current+(current===revision?" · 与运行时一致":" · 与运行时不同");
    const hasLog=!r.archived&&!data.archived&&data.graphRef?.available!==false&&r.runAvailable!==false;
    const open=hasLog?external("请求日志 ↗",ModelWorkspace.logURL({runId:r.runId}),"ws-secondary"):null;
    detailTitle("请求证据",[open,!r.contentExpired&&jump("创建回归","replay",{new:"1",runId:r.runId},"ws-primary")].filter(Boolean));
    const purpose=r.trafficPurpose==="acceptance"?"隔离验收":r.trafficPurpose==="business"?"业务来源":r.trafficPurpose==="shadow"?"影子流量":"未标注";
    const identity=panel("请求 "+r.runId,
      row(badge(r.trafficSource||"online"),badge("purpose",purpose),badge(r.status),small(asTime(r.occurredAt||r.createdAt)),small(r.channel||"")),
      facts([["用户输入",str(r.input??r.message)],["最终输出",Q.answer(r.outputs??r.output)],["实际版本",mono(x?.releaseId||r.releaseId)],
        ["画布版本","运行时修订 "+(revision??"未知")+" · "+version],
        ["会话",r.sessionId||r.sessionKey],["分组",a?.monitoringOnly?"全量后监测 · 不计入 A/B":a?.arm?label(a.arm)+" · "+(x?.overrideReason||a.reason||label(a.routingMode)):"—"]]),
      r.exampleOrder?note("查询使用本机样例订单。模型调用和订单数据来源分别记录，不能据此认定真实退款已办结。","warn"):null,
      evidence("执行异常",r.error),evidence("分组和曝光",a||x?{assignment:a,exposure:x}:null),
      row(jump("会话巡检","inspection",{runId:r.runId}),jump("业务结果","outcomes",{runId:r.runId}),
        a?.experimentId?jump("所属实验","experiments",{experimentId:a.experimentId}):null));
    const evidenceBlock=stack(),route=stack();
    const openNode=nodeId=>{
      const target=[...evidenceBlock.children].find(v=>v.dataset.nodeId===nodeId);
      if(!target)return;
      target.open=true;target.querySelector("summary").focus({preventScroll:true});
      target.scrollIntoView({block:"center"});
    };
    function draw(){
      const expanded=new Set([...evidenceBlock.children].filter(v=>v.open).map(v=>v.dataset.nodeId));
      evidenceBlock.replaceChildren();
      const seen=new Set();
      for(const n of nodes){
        const perNode=calls.filter(c=>c.nodeId===n.nodeId||(!c.nodeId&&c.nodePath?.at(-1)===n.nodeId));
        perNode.forEach(c=>seen.add(c));
        const node=arr(graph.nodes).find(v=>v.id===n.nodeId);
        const links=row(hasLog?external("当时运行 ↗",ModelWorkspace.runURL(r.runId,n.nodeId)):null,
          workflowId&&!removed?external("当前画布 ↗",ModelWorkspace.workflowURL(workflowId,n.nodeId)):null,
          n.origin?.workflowId?external("来源子流程 ↗",ModelWorkspace.workflowURL(n.origin.workflowId,n.origin.nodeId)):null);
        const step=details(row(badge(n.status||n.state),n.name||node?.name||n.nodeId,
          small(n.nodeId),small(perNode.length+" 次调用")),links,
          grid(evidence("节点输入",n.input),evidence("节点输出",n.output)),evidence("来源与修订",n.origin),
          ...perNode.map(callDetail));
        step.dataset.nodeId=n.nodeId;
        if(expanded.has(n.nodeId)||query.nodeId===n.nodeId)step.open=true;
        evidenceBlock.append(step);
      }
      for(const c of calls)if(!seen.has(c))evidenceBlock.append(callDetail(c));
      if(!evidenceBlock.children.length)evidenceBlock.append(note("当前没有可用的逐节点记录。"));
      const ids=paths.length?paths:nodes.filter(n=>n.status!=="skipped").flatMap(n=>arr(n.edgeIds));
      const edges=[...new Set(ids.map(e=>typeof e==="string"?e:e.edgeId||e.id).filter(Boolean))];
      const map=Q.graphMap(graph,false,[],{steps:nodes,edgeIds:edges,openNode});
      const visited=nodes.filter(n=>!["skipped","pending","queued"].includes(n.status||n.state));
      const names=new Map(arr(graph.nodes).map(n=>[n.id,n.name||n.id]));
      route.replaceChildren(row(small("已执行 "+visited.length+" 步 · 实线为实际路径，点击节点查看证据"),Q.compareControls([map])),map);
      if(edges.length)route.append(details("命中的连线 · "+edges.length,...edges.map(edge=>{
        const e=arr(graph.edges).find(x=>x.id===edge);
        const title=e?names.get(e.from)+" → "+names.get(e.to):edge;
        return row(workflowId&&!removed?external(title+" ↗","./"+ModelWorkspace.params({workflow:workflowId,edge})):mono(title),
          small(e?.route?.kind||e?.port||edge),evidence("运行时连线",e));
      })));
    }
    draw();
    const more=button("加载后续证据",async()=>{
      const d=Q.scopeCheck(await api.get("/requests/"+id(r.runId),{cursor}));
      const known=new Set(nodes.map(n=>n.stepId||n.id||n.nodeId));
      nodes.push(...arr(d.steps||d.nodes).filter(n=>!known.has(n.stepId||n.id||n.nodeId)));
      paths.push(...arr(d.takenEdges||d.edges));calls.push(...arr(d.calls));cursor=d.nextCursor;more.hidden=!cursor;draw();
    });more.hidden=!cursor;
    return stack(identity,arr(data.gaps).length?note("证据缺口 · "+arr(data.gaps).map(str).join("，"),"warn"):null,
      !hasLog?note("原运行快照已过期，以下为留存的只读证据。"):null,
      panel("执行路径",route,evidenceBlock,more));
  }
  Q.views.traffic=async ctx=>{
    const {query,release}=ctx;
    if(query.releases)return releasesView(ctx);
    if(query.runId)return detail(ctx);
    const all=external("统一检索", "", "ws-secondary");
    const update=(sendText=false)=>{
      const args=new URLSearchParams({agentId:ctx.agent,scope:"all"});
      const v=Object.fromEntries(new FormData(f));
      const keyword=(v.q||v.runId||v.operationId||"").trim();
      if(sendText&&keyword)args.set("q",keyword);
      if(v.trafficSource)args.set("source",v.trafficSource);
      if(v.status)args.set("status",v.status);
      if(v.from)args.set("from",new Date(v.from).getTime());
      if(v.to)args.set("to",new Date(v.to).getTime());
      all.href="./logs.html?"+args;
    };
    tools(all,jump("稳定版本","traffic",{releases:"1"},"ws-secondary"),jump("创建回归","replay",{new:"1"},"ws-primary"));
    const f=Q.filter("traffic",[
      ["q","请求关键词",{type:"search",placeholder:"请求、节点、输入输出"}],["runId","请求 ID",{placeholder:"精确定位"}],
      ["operationId","业务操作号",{}],["trafficSource","来源",{options:[["","全部来源"],["online","线上"],["debug","调试"],["replay","回归"]]}],
      ["status","状态",{options:[["","全部状态"],"succeeded","failed","running","queued","cancelled","waiting_approval","completed"]}],
      ["from","起始时间",{type:"datetime-local"}],["to","截止时间",{type:"datetime-local"}],
      ["sessionId","会话编号",{}],["releaseId","实际版本",{options:[["","全部版本"],...items(ctx.releases).map(v=>[v.releaseId,short(v.releaseId)+(v.releaseId===release?" · 稳定":"")])]}]]);
    if(query.releaseId)f.elements.releaseId.value=query.releaseId;
    // 仅在主动跳转时传递输入，复制页面或链接时不带手输的检索词。
    update();
    f.addEventListener("input",()=>update());
    all.addEventListener("click",()=>{update(true);setTimeout(update,0);});
    const filters={...Q.filters("traffic"),sessionKey:query.sessionKey,outcomeId:query.outcomeId,
      releaseId:query.releaseId||Q.filters("traffic").releaseId,experimentId:query.experimentId};
    const onlineOnly=["sessionId","sessionKey","releaseId","experimentId","operationId","outcomeId"].some(k=>filters[k]);
    if(onlineOnly&&filters.trafficSource&&filters.trafficSource!=="online"){
      return stack(panel("",f),panel("请求列表",note("业务操作、会话、实际版本和实验条件仅用于线上证据。请选择线上来源，或清除这些条件。","warn")));
    }
    // 完整请求编号直接在服务端定位。旧服务及早期非 UUID 编号仍按原筛选条件核对。
    async function unified({q,runId,trafficSource,status,from,to,cursor}){
      const args={agentId:ctx.agent,scope:"all",q:q||runId,source:trafficSource,status,
        from:from&&Date.parse(from),to:to&&Date.parse(to)};
      if(!runId)return ModelWorkspace.requests({...args,cursor});
      if(/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(runId)){
        const key=runId.toLowerCase();
        try{
          const page=await ModelWorkspace.requests({...args,runId:key,q,cursor});
          if(ctx.generation!==Q.state.generation)return {items:[]};
          return {...page,items:items(Q.scopeCheck(page)).filter(item=>item.runId===key)};
        }catch(error){
          if(error.status!==400)throw error;
        }
      }
      const seen=new Set(),unavailable=new Set();
      do{
        if(seen.has(cursor))throw Error("请求列表分页异常，请重新查询。");
        seen.add(cursor);
        const page=await ModelWorkspace.requests({...args,cursor,limit:100});
        if(ctx.generation!==Q.state.generation)return {items:[]};
        for(const source of page.unavailableSources||[])unavailable.add(source);
        const match=items(Q.scopeCheck(page)).find(item=>item.runId===runId);
        if(match)return {items:[match],unavailableSources:[...unavailable]};
        cursor=page.nextCursor;
      }while(cursor);
      return {items:[],unavailableSources:[...unavailable]};
    }
    const detailLink=(item,text)=>{
      if(item.batchId)return jump(text,"replay",{batchId:item.batchId,caseId:item.runId});
      if(item.trafficSource==="debug")return external(text,ModelWorkspace.logURL({runId:item.runId}));
      return jump(text,"traffic",{runId:item.runId});
    };
    const list=await Q.ledger(onlineOnly?"/requests":unified,filters,
      ["请求 / 输入","来源","实际版本","结果","受理时间","证据"],r=>[
        pair(detailLink(r,r.runId),str(r.inputPreview??r.input??r.message??"").slice(0,64)),badge(r.trafficSource||"online"),
        mono(short(r.releaseId)),badge(r.status),asTime(r.createdAt||r.occurredAt),
        row(detailLink(r,"查看"),r.contentExpired?small("原文已过期"):(!r.trafficSource||r.trafficSource==="online")?jump("回归","replay",{new:"1",runId:r.runId}):null)],"暂无匹配的请求");
    return stack(!release?row(note("尚未登记首次稳定版本。"),jump("查看当前配置","traffic",{releases:"1"})):null,
      panel("",f),panel("请求列表",onlineOnly?small("业务操作、会话、实际版本和实验关联条件使用线上证据。"):small("请求 ID 可精确定位调试、线上及回归记录。回归按样本计数，正文按权限展示。"),list));
  };
})();
