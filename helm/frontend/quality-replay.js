(() => {
  "use strict";
  const Q=Quality;
  const {arr,items,summary,panel,row,grid,stack,box,small,mono,badge,pair,note,facts,table,evidence,button,jump,el,
    control,select,number,edit,decision,id,asTime,short,str,label,details}=Q;
  const sources={history:"历史复用",executed:"重新执行",sandbox:"隔离服务",simulated:"大模型模拟"};
  const {graphMap,compareControls}=Q;
  // 与 HttpAssetsCall.exampleOrder 对齐，只依据已成功的请求回执判断，不能用订单号推断。
  function exampleOrder(result){
    if(result?.ok!==true||result.method!=="GET"||typeof result.request?.url!=="string")return false;
    const url=result.request.url;
    const match=/^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(\/[^?#]*)/.exec(url);
    if(!match)return false;
    try{return decodeURIComponent(match[1])==="/practice/model-ui/examples/orders/A1024.json";}
    catch{return false;}
  }
  const receiptText=value=>typeof value==="string"&&value.trim()?value:"未知";
  function provenance(call){
    const {type,resultSource:source,result}=call;
    const simulated=source==="simulated";
    const usable=call.status==="succeeded"&&["executed","history","sandbox"].includes(source)&&result!=null;
    const receipt=usable&&type==="llm"?result.receipt:null;
    let origin=label(type);
    if(simulated)origin="模拟返回";
    else if(!usable)origin="来源未知";
    else if(type==="api")origin=exampleOrder(result)?"内置样例订单":"API 数据来源未知";
    else if(type==="llm")origin="回执模型 · "+receiptText(receipt?.returnedModel);
    const hint=small(origin);
    hint.classList.add("q-call-origin");
    const model=type==="llm"&&!simulated?facts([
      ["请求模型",receiptText(call.input?.model)],["回执模型",receiptText(receipt?.returnedModel)],
      ["回执编号",receiptText(receipt?.completionId)],["服务请求编号",receiptText(receipt?.providerRequestId)]
    ]):null;
    return {hint,model,receipt};
  }
  function targets(ctx){
    const editor=Q.collection("回放资源",arr(ctx.policy.replayTargets),t=>grid(
      control("资源 ID","resourceId",t.resourceId,{required:true}),number("修订","revision",t.revision,1),
      select("操作性质","access",t.access||"unknown",{read:"只读",write:"写入",unknown:"未知"}),
      control("隔离目标 ID","sandboxId",t.sandboxId),number("隔离目标修订","sandboxRevision",t.sandboxRevision,1)),
      (v,t)=>({...t,...v}));
    edit("回放隔离设置",[note("写入或性质未知的调用仅使用隔离服务或模拟返回。"),editor],()=>Q.saving({replayTargets:editor.read()}));
  }
  async function create(ctx){
    const {api,query,settings}=ctx;
    Q.detailTitle("新建回归");
    const chosen=select("候选版本","candidateId","",[]);
    if(query.candidateId)chosen.input.add(new Option("候选 "+short(query.candidateId),query.candidateId));
    const candidates=await QualityApi.picker(ctx,"/repairs","检索候选或修复任务",entries=>{
      const current=chosen.input.value,keep=chosen.input.selectedOptions[0];
      chosen.input.replaceChildren();
      for(const t of entries)chosen.input.add(new Option((["draft","restore"].includes(t.sourceKind)?
        (t.sourceKind==="restore"?"恢复":"草稿")+" r"+t.workflowRevision+" · ":"")+short(t.candidateId)+" · "+asTime(t.createdAt),t.candidateId));
      if(current){
        if(!entries.some(t=>t.candidateId===current))chosen.input.add(keep,0);
        chosen.input.value=current;
      }
    });
    if(!chosen.input.value)return panel("选择候选版本",candidates,note("先从巡检问题或待升级资源生成候选。"),row(jump("查看修复任务","repairs")));
    const baseline=select("稳定基线","baselineReleaseId","",[]);
    baseline.input.disabled=true;
    const standard=select("目标评测标准","targetStandardVersion",settings.activeVersion,arr(settings.versions).map(v=>[v.standardVersion,"版本 "+v.standardVersion]));
    const cases=new Map(),nodes=stack(),selected=small(""),checks=stack(),marked=stack();
    let sequence=0,graph,workflow,pairInfo;
    const signature=n=>JSON.stringify([n.type,n.config?.origin?.workflowId,n.config?.origin?.nodeId]);
    const count=()=>{
      selected.textContent="已选 "+cases.size+" 条"+(cases.size>1000?" · 单批最多 1,000 条，请分批提交":"");
      const rows=[...cases.values()];
      marked.replaceChildren();
      if(!rows.length||!pairInfo)return;
      const visits=rows.filter(x=>Array.isArray(x.visitedNodes));
      const reached=new Map();
      for(const r of visits)for(const key of new Set(r.visitedNodes))reached.set(key,(reached.get(key)||0)+1);
      const lost=[...reached.keys()].filter(k=>!pairInfo.types.has(k));
      marked.append(details("样本与两侧节点 · "+visits.length+" / "+rows.length+" 条有历史路径",
        table(["节点","两侧匹配","历史到达"],[...pairInfo.types].map(([key,match])=>
          [key,match,visits.length?(reached.get(key)||0)+" / "+visits.length:"缺少证据"])),
        lost.length?small("仅历史中存在 · "+lost.join("、")):null,
        note("历史未到达不代表回归一定不会经过。以本次两侧实际执行路径为准。")));
    };
    async function read(){
      const ticket=++sequence;
      graph=null;pairInfo=null;
      nodes.replaceChildren(note("正在核对候选和稳定基线…"));
      baseline.input.replaceChildren();count();
      const candidate=Q.scopeCheck(await api.get("/candidates/"+id(chosen.input.value)));
      if(ticket!==sequence)return;
      const base=candidate.baseReleaseId;
      if(!base||!candidate.releaseId)throw Error("无法确认候选对应的基线，请核对修复任务。");
      if(candidate.candidateId!==chosen.input.value||query.candidateId===chosen.input.value&&
          query.baselineReleaseId&&base!==query.baselineReleaseId)
        throw Error("候选或稳定基线与所选版本不匹配，请从版本中心重新进入。");
      const [a,b]=await Promise.all([base,candidate.releaseId].map(async key=>items(Q.scopeCheck(await api.releases(key)))[0]));
      if(ticket!==sequence)return;
      if(!a?.graph||!b?.graph)throw Error("缺少发布快照，无法确定实验变量。");
      baseline.input.add(new Option(short(base)+" · "+(base===ctx.release?"当前稳定版":"候选原基线"),base));
      workflow=a.workflowId;
      const left=new Map(a.graph.nodes.map(n=>[n.id,n]));
      const right=new Map(b.graph.nodes.map(n=>[n.id,n]));
      const types=new Map();
      const all=[...new Set([...left.keys(),...right.keys()])].map(key=>{
        const x=left.get(key),y=right.get(key);
        const match=!x?"仅候选":!y?"仅基线":signature(x)===signature(y)?"两侧都有":"来源不同";
        types.set(key,match);
        return {...(y||x),name:(x&&y&&match==="两侧都有"?"":match+" · ")+(y||x).name};
      });
      pairInfo={types};
      graph=graphMap({nodes:all,edges:b.graph.edges},true);
      const changed=new Set(["draft","restore"].includes(candidate.sourceKind)?arr(candidate.changes).map(c=>c.nodeId).filter(Boolean):[]);
      for(const box of graph.querySelectorAll(".q-node")){
        if(types.get(box.dataset.nodeId)==="来源不同")box.querySelector("input").disabled=true;
        if(changed.has(box.dataset.nodeId)){
          const input=box.querySelector("input");
          input.checked=true;input.disabled=true;box.title="候选改动涉及此节点，回归时强制重跑";
        }
      }
      const summary=small("");
      graph.onchange=()=>{
        const names=graph.read().map(n=>n.name||n.id);
        summary.textContent=names.length?"强制重跑 · "+names.join("、"):"未选节点时按入参 MD5 和历史结果自动判断。";
      };
      graph.onchange();
      nodes.replaceChildren(small("基线 "+short(base)+" / 候选 "+short(candidate.releaseId)+
        (changed.size?" · "+(candidate.sourceKind==="restore"?"恢复":"草稿")+"变更节点已锁定重跑，可追加其他变量。":" · 勾选后强制重跑该节点及所用工具。")),graph,summary);
      count();
    }
    chosen.input.onchange=()=>read().catch(Q.alertError);
    const render=entries=>{
      checks.replaceChildren();
      for(const r of entries){
        const f=control(short(r.runId)+" · "+str(r.inputPreview??r.input??r.message).slice(0,55)+" · "+asTime(r.occurredAt||r.createdAt),"case",cases.has(r.runId),{type:"checkbox"});
        f.title=r.runId;
        if(f.input.checked)cases.set(r.runId,r);
        f.input.onchange=()=>{if(f.input.checked)cases.set(r.runId,r);else cases.delete(r.runId);count();};
        checks.append(f);
      }
    };
    if(query.runId){
      const detail=Q.scopeCheck(await api.get("/requests/"+id(query.runId)));
      const r=detail.request;
      if(r.trafficSource==="online"&&["succeeded","cancelled","failed"].includes(r.status)){
        cases.set(r.runId,{...r,visitedNodes:detail.nextCursor?undefined:arr(detail.steps).filter(n=>!["pending","unreached","skipped"].includes(n.status)).map(n=>n.nodeId)});
      }
    }
    checks.classList.add("q-samples");
    const [pager]=await Promise.all([QualityApi.picker(ctx,"/requests","检索历史请求",render,{trafficSource:"online"}),read()]);
    const selectAll=button("选中本页",()=>{for(const box of checks.querySelectorAll("input:not(:checked)"))box.click();});
    const clear=button("清空选择",()=>{cases.clear();for(const box of checks.querySelectorAll("input"))box.checked=false;count();},"ws-link");
    const start=button("开始回归",async()=>{
      if(!standard.input.value)throw Error("请先审核发布目标评测标准。");
      if(!cases.size||!graph)throw Error("请选择历史请求，等待运行图载入。");
      if(cases.size>1000)throw Error("单批最多 1,000 条，请分批提交。已保留全部选择。");
      const selectedNodes=graph.read().map(n=>({workflowId:workflow,nodePath:[n.id]}));
      const data=await api.write(api.agent+"/replays",{candidateId:chosen.input.value,baselineReleaseId:baseline.input.value,
        targetStandardVersion:standard.input.value,cases:[...cases.keys()].map(runId=>({runId})),selectedNodes,...(query.impactId?{impactId:query.impactId}:{})});
      await Q.go("replay",{batchId:data.batchId});
    },"ws-primary","play");
    return stack(panel("回归条件",candidates,grid(chosen,baseline,standard),!standard.input.value?jump("先发布标准","inspection",{standards:1}):null),
      panel("历史样本",pager,row(selectAll,clear,selected),checks),panel("选择实验变量",nodes,marked,
        note("写操作只走隔离服务或模拟。模拟成功后，同参查询仍复用可用历史返回。"),row(start)));
  }
  function scores(values,hasSession){
    return table(["评测项","结果","依据"],arr(values).map(x=>[x.title||x.itemId,badge(x.status||x.decision),stack(x.reason||x.evidence||x.description,
        x.requiresSession===true?small("原轮会话起始变量 · "+(hasSession===true?"有副本":hasSession===false?"缺少副本":"副本状态未记录")):null,
        x.outcomeAction?small("核对动作 · "+x.outcomeAction):null,
        arr(x.evidenceRefs).length?evidence("核对原始回执",x.evidenceRefs):null,
        arr(x.simulatedCallIds).length?evidence("引用模拟调用",x.simulatedCallIds):null)]),"暂无可用评分");
  }
  const sampleCount=batch=>batch.acceptedCount??batch.caseCount??arr(batch.cases).length;
  function sampleVerdict(sample){
    const values=Object.values(sample.items||{});
    if(values.includes("fail"))return badge("fail");
    if(values.includes("unknown"))return badge("unknown");
    return values.includes("pass")?badge("pass"):"—";
  }
  async function sampleList(ctx,path,batch){
    const rows=[...arr(batch.cases)];
    const container=box(""),count=small("");
    count.setAttribute("aria-live","polite");
    let cursor=batch.nextCursor;
    async function nextPage(){
      const page=Q.scopeCheck(await ctx.api.get(path,{cursor}));
      if(ctx.generation!==Q.state.generation)return false;
      rows.push(...arr(page.cases));
      cursor=page.nextCursor;
      return true;
    }
    const more=button("加载更多",async()=>{
      if(!cursor||!await nextPage())return;
      history.replaceState({...history.state,replayRows:rows.length},"");
      draw();
    });
    function draw(){
      count.textContent="已显示 "+rows.length+" 条";
      more.hidden=!cursor;
      container.replaceChildren(table(["样本","历史请求","处理状态","候选评测","结果"],rows.map(c=>{
        const target={batchId:batch.batchId,caseId:c.caseId};
        return [jump(short(c.caseId),"replay",target),
          c.originalRunId?jump(short(c.originalRunId),"traffic",{runId:c.originalRunId}):"知识预览",
          badge(c.status),sampleVerdict(c),jump("对照两版","replay",target)];
      })));
    }
    // 从样本详情返回或轮询刷新时，恢复已展开的页数和原来的访问位置。
    const previous=history.state?.replayRows||0;
    while(cursor&&rows.length<previous){
      if(!await nextPage())break;
    }
    draw();
    return panel("回归样本",container,row(count,more),evidence("批次汇总",batch.summary));
  }
  async function report(ctx){
    const {query,api}=ctx;
    const path="/replays/"+id(query.batchId),b=Q.scopeCheck(await api.get(path));
    if(!query.caseId)Q.watch(b.status);
    const actions=[];
    if(["queued","running"].includes(b.status))actions.push(button("取消回归",()=>decision("取消回归",
      note("已执行的记录会保留。取消的批次无法用于提审。"),reason=>api.write(path+"/cancel",{expectedRevision:b.revision,reason}))));
    if(b.gateId)actions.push(jump("查看准入","gates",{gateId:b.gateId,batchId:b.batchId},"ws-primary"));
    Q.detailTitle("回归报告",actions);
    const result=stack(summary([["回归批次",short(b.batchId)],["当前进度",badge(b.status)],["目标标准",b.targetStandardVersion],
      ["样本数",sampleCount(b),b.completedCount!=null?"已完成 "+b.completedCount+" 条":null]]),
      arr(b.gaps).length?evidence("证据缺口",b.gaps):null,b.error?note(str(b.error),"bad"):null);
    if(!query.caseId){
      result.append(await sampleList(ctx,path,b));
      return result;
    }
    const d=Q.scopeCheck(await api.get(path+"/cases/"+id(query.caseId)));
    const candidate=b.candidateId?await api.get("/candidates/"+id(b.candidateId)):null;
    const pick=select("按结果来源筛选","resultSource","",{"":"全部调用",...sources});
    const maps=[];
    const sides=await Promise.all(["baseline","candidate"].map(async (key,i)=>{
      const side=d[key]||{};
      const calls=arr(side.decisions||d.decisions?.filter?.(x=>x.side===key));
      const release=side.releaseId||(key==="baseline"?b.baselineReleaseId||candidate?.baseReleaseId:candidate?.releaseId);
      const graph=side.graph||(release?items(await api.releases(release))[0]?.graph:null);
      const list=stack();list.className+=" q-calls";
      for(const call of calls){
        const {hint,model,receipt}=provenance(call);
        // 仅改展示副本，完整判定和调用返回都不暴露端点及查询参数。
        const c=call.type==="api"&&call.result?.request?.url
          ?{...call,result:{...call.result,request:{...call.result.request,url:"[地址已隐藏]"}}}:call;
        const name=arr(graph?.nodes).find(n=>n.id===c.nodeId)?.name||c.nodeId||c.nodePath?.join(" / ")||c.targetId||short(c.callId);
        const card=details(row(badge(c.resultSource),name,hint,small(label(c.reason)),c.status==="failed"?badge("failed"):null),
          c.error?note(c.error.code+" · "+c.error.message,"bad"):null,
          facts([["历史 MD5",mono(c.historicalInputMd5)],["本次 MD5",mono(c.inputMd5)],["历史调用",mono(c.historicalCallId)],
            ["尝试",c.attempt??c.historicalAttempt??c.occurrence],["判定",c.selected?"实验节点强制重跑":label(c.reason)]]),
          c.resultSource==="simulated"?note("模拟结果只能验证后续流程，无法证明真实业务写入成功。","warn"):null,
          c.type==="mcp"&&c.toolEvidence?facts([["目标工具",c.targetId],["候选定义修订",c.toolEvidence.revision],
            ["实际服务",c.toolEvidence.actualServerId||"未调用"],["实际修订",c.toolEvidence.actualRevision??"—"],
            ["对应模型调用",mono(c.toolEvidence.modelCallId)],["工具请求号",mono(c.toolEvidence.requestId)]]):null,
          c.toolEvidence?.offered?.length?evidence("本轮提供的工具与修订",c.toolEvidence.offered):null,
          model,model?ModelEvidence.summary(c.input,receipt):null,
          grid(evidence("历史入参",c.historicalInput),evidence("本次入参",c.input)),evidence("调用返回",c.result),evidence("下游与完整判定",c));
        card.dataset.source=c.resultSource;list.append(card);
      }
      maps[i]=graphMap(graph,false,calls,side);
      const variables=arr(graph?.nodes).filter(n=>calls.some(c=>c.selected&&c.nodeId===n.id)).map(n=>n.name||n.id);
      const reasons=arr(side.steps).filter(n=>n.output?.degradation?.nodeId===n.nodeId)
          .map(n=>n.output.degradation);
      const end=reasons.some(d=>d.mode==="reply");
      return panel(key==="baseline"?"稳定基线":"候选版本",end?row(badge("warning","已回复 · 降级结束"),badge("unknown","业务待核实")):null,
        ...reasons.map(d=>details((arr(graph?.nodes).find(n=>n.id===d.nodeId)?.name||d.nodeId)+" · "+d.code,
          note(d.message,"warn"),evidence("采用的替代值",d.value))),
        maps[i],variables.length?row(badge("selected"),variables.join("、")):null,
        small("最终答复"),side.error?note(str(side.error),"bad"):Q.answer(side.outputs??side.output),
        arr(side.scoreIssues).length?evidence("评分核查与原判",side.scoreIssues):null,
        scores(side.scores||d.scores?.filter?.(x=>x.side===key),side.sessionSnapshotAvailable),list);
    }));
    pick.input.onchange=()=>{for(const el of result.querySelectorAll("[data-source]"))el.hidden=!!pick.input.value&&el.dataset.source!==pick.input.value;};
    result.append(row(pick,jump("原始请求","traffic",{runId:d.originalRunId}),compareControls(maps)),grid(...sides));
    return result;
  }
  Q.views.replay=async ctx=>{
    if(ctx.query.new)return create(ctx);
    if(ctx.query.batchId)return report(ctx);
    Q.tools(button("隔离设置",()=>targets(ctx),"ws-secondary","tool"),jump("新建回归","replay",{new:1},"ws-primary"));
    const f=Q.filter("replay",[["status","批次状态",{options:[["","全部状态"],"queued","running","completed","cancelled","failed"]}],
      ["from","开始时间",{type:"datetime-local"}],["to","截止时间",{type:"datetime-local"}]]);
    const {releaseId,candidateId}=ctx.query;
    const list=await Q.ledger("/replays",{...Q.filters("replay"),releaseId,candidateId},["回归批次 / 时间","候选","目标标准","状态","样本","准入"],
      b=>[pair(jump(short(b.batchId),"replay",{batchId:b.batchId}),asTime(b.createdAt)),mono(short(b.candidateId)),b.targetStandardVersion,badge(b.status),
        sampleCount(b),b.gateId?jump("准入报告","gates",{gateId:b.gateId,batchId:b.batchId}):"—"],"尚无匹配的回归批次");
    return stack(releaseId||candidateId?row(small("限定版本 "+short(releaseId||candidateId)),jump("显示全部批次","replay")):null,
      panel("",f),panel("回归批次",list));
  };
})();
