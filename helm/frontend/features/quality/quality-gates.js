(() => {
  "use strict";
  const Q=Quality;
  const {arr,items,panel,row,grid,stack,small,mono,badge,pair,note,facts,table,evidence,button,jump,tools,
    select,number,edit,decision,id,asTime,short,pct,bps,external,label}=Q;
  const modes={must:"必过项",threshold:"阈值",observe:"仅观察"};
  const selections={direct_hit:"曾命中该内容",zero_hit:"历史无召回",similar:"相近问法",tag_boundary:"标签变更",changed_entry:"变更条目校验"};
  Q.coverageDetails=g=>table(["变更位置","覆盖情况","证据与缺口"],arr(g.changeCoverage).map(c=>{
    const tool=c.objectKind==="mcp";
    const legacy=tool&&!(c.evidenceVersion>=2);
    const title=tool?[c.resourceId,c.toolName].filter(Boolean).join("/"):[c.nodeId,c.edgeId].filter(Boolean).join(" · ");
    const stages=tool&&c.evidenceVersion>=2?[["模型收到定义",c.definitionOffered],["参数匹配",c.argumentsMatched],
      ["实际调用",c.toolInvoked],["成功返回",c.toolSucceeded]].map(([name,ok])=>name+(ok?" ✓":" —")).join(" · "):"";
    const covered=!legacy&&c.covered;
    return [pair(mono(title),tool?"目标修订 "+(c.targetRevision??"未记录"):c.fieldPath),
      badge(covered?"pass":"blocked",covered?"已覆盖":"缺证"),stack(stages?small(stages):null,
        small(legacy?"旧报告只记录节点，缺少目标工具、修订与入参依据。":c.reason),evidence("查看依据",c))];
  }),"没有变更位置记录");
  function knowledgeText(item){
    return item?.answer??item?.text??item?.content?.text??item?.title??item?.searchText??"无有效内容";
  }
  function previewRows(check,agentName){
    const byCase=new Map();
    for(const p of arr(check.previews)){
      const key=p.caseId+"/"+p.nodeId;
      const data=byCase.get(key)||{caseId:p.caseId,nodeId:p.nodeId};
      data[p.side]=p;byCase.set(key,data);
    }
    const side=record=>!record?small("缺少调用证据"):arr(record.hits).length?
      stack(...arr(record.hits).map(hit=>pair(knowledgeText(hit),[hit.source,hit.line?"第 "+hit.line+" 行":null,
        "切片 "+short(hit.id),"修订 "+hit.revision,hit.score!=null?"得分 "+Number(hit.score).toFixed(3):null].filter(Boolean).join(" · ")))):
      small(record.retrievedCount?"未入选最终结果":"未命中");
    return [...byCase.values()].map(p=>[
      pair(agentName(check.agentId)+" · "+short(check.releaseId),p.nodeId),p.candidate?.input?.query??p.baseline?.input?.query,
      side(p.baseline),side(p.candidate),
      external("对照两版 ↗",Q.url("replay",{batchId:check.batchId,caseId:p.caseId},check.agentId))]);
  }
  function configure(ctx){
    const choices=Q.optionsForRules();
    const editor=Q.collection("准入条件",arr(ctx.policy.gates),g=>{
      const rule=select("准入方式","mode",g.mode||"must",modes);
      const minima=grid(number("最低通过率（%）","pass",g.minPassBps==null?"":g.minPassBps/100,0,100,.01),
        number("最低验证覆盖率（%）","coverage",g.minCoverageBps==null?"":g.minCoverageBps/100,0,100,.01));
      rule.input.onchange=()=>minima.hidden=rule.input.value!=="threshold";rule.input.onchange();
      return stack(grid(select("评测项","itemId",g.itemId,choices),rule),minima);
    },v=>{
      if(!v.itemId)throw Error("请选择已发布的评测项。");
      if(v.mode==="threshold"&&v.pass==null&&v.coverage==null)throw Error("请填写通过率或覆盖率下限。");
      return {itemId:v.itemId,mode:v.mode,...(v.mode==="threshold"?{minPassBps:bps(v.pass),minCoverageBps:bps(v.coverage)}:{})};
    },"新增条件");
    edit("首次提审条件",[choices.length===1?note("请先发布评测标准。","warn"):null,
      note("通过率以有证据的样本为分母，验证覆盖率以全部适用样本为分母。"),editor],
      ()=>Q.saving({gates:editor.read()}),"保存条件");
  }
  async function impact(ctx){
    const {query,api,agents}=ctx;
    const path="/knowledge-changes/"+id(query.knowledgeChangeId);
    const d=await api.get(path+"/impact");
    const refs=arr(d.references),results=arr(d.results),allBatches=d.batchIds||results.map(r=>r.batchId).filter(Boolean);
    if(ctx.agent!==d.agentId&&!refs.some(r=>r.agentId===ctx.agent))throw Error("所选 Agent 未引用此项变更。");
    const changed=arr(d.changedRows);
    const experiments=refs.filter((r,i)=>r.experimentId&&refs.findIndex(s=>s.experimentId===r.experimentId)===i);
    const rowSummary=changed.length?"共 "+changed.length+" 处表格行变更。":"";
    const rowContent=item=>item?pair(item.searchText||"无检索词",[item.text,arr(item.tags).join("、")||"无标签"].join(" · ")):"无";
    const publish=button("统一发布",()=>decision("统一发布共享知识",stack(
      note(rowSummary+"本次变更覆盖 "+refs.length+" 个引用版本。单个 Agent 回滚后仍读取已发布内容。","warn"),
      experiments.length?note("涉及 "+experiments.length+" 个实验。发布后原准入报告失效，扩量前须重新回归和提审。","warn"):null,
      facts([["核验批次",allBatches],["影响摘要",d.impactDigest]])),async reason=>{
      await api.write(path+"/publish",{expectedRevision:d.revision,impactId:d.impactId,impactDigest:d.impactDigest,batchIds:allBatches,reason});
      WorkspaceUI.toast("已统一发布知识变更");
    }),"ws-primary");
    publish.disabled=!!d.publishedAt||d.status==="published"||!allBatches.length||!refs.length||d.canPublish===false||d.stale||results.some(x=>x.status!=="passed"&&x.status!=="pass"&&x.status!=="completed");
    Q.detailTitle("共享知识影响",[publish]);
    const agentName=a=>agents.find(x=>x.id===a)?.name||a;
    const owners=[...new Set(refs.map(x=>x.agentId))];
    const pick=select("查看引用方","agentId","",[["","全部引用方"],...owners.map(a=>[a,agentName(a)])]);
    const shown=stack();
    function sync(){
      const matches=x=>!pick.input.value||pick.input.value===x.agentId;
      const checks=results.filter(matches);
      const links=checks.map(r=>r.batchId?external(agentName(r.agentId)+" · "+short(r.releaseId)+" 回归报告 ↗",Q.url("replay",{batchId:r.batchId},r.agentId||ctx.agent)):null);
      shown.replaceChildren(table(["引用方 / 版本","引用路径","回归情况","检索条件"],refs.filter(matches).map(r=>[
        pair(agentName(r.agentId),short(r.releaseId)),arr(r.paths).map(p=>p.direct?"直接绑定":"经子流程引用").join("、")||r.kind||r.workflowId,badge(r.status||checks.find(c=>c.releaseId===r.releaseId)?.status),evidence("检索条件",r)])),
        row(...links),
        ...checks.filter(c=>arr(c.missingCases).length).map(c=>note(agentName(c.agentId)+" · "+short(c.releaseId)+" · "+
          c.missingCases.length+" 处缺证。"+(c.missingCases[0]?.reason||"请补齐受影响样本并重新回归。"),"warn")),
        ...checks.flatMap(c=>arr(c.missingPaths).map(x=>note(agentName(c.agentId)+" · "+short(c.releaseId)+" · "+x.nodeId+" · "+x.reason,"warn"))),
        Q.details("各路径覆盖情况",table(["引用方 / 版本","检索节点","两侧对照样本","判定依据"],
          checks.flatMap(c=>arr(c.pathCoverage).map(x=>[pair(agentName(c.agentId),short(c.releaseId)),x.nodeId,arr(x.caseIds).length,x.reason])),
          "尚无逐路径证据，请重新回归后再发布。"),
          table(["节点 / 切片","基线","候选","核验结果"],checks.flatMap(c=>arr(c.pathCoverage).flatMap(p=>arr(p.entries).map(e=>[
            pair(p.nodeId,short(e.chunkId)),e.baselineExpected?"修订 "+e.beforeRevision:"应排除",
            e.candidateExpected?"修订 "+e.afterRevision:"应排除",pair(badge(e.covered?"pass":"blocked",e.covered?"已核对":"缺证"),e.reason)]))),
          "尚无切片证据")),
        Q.el("h3","","检索前后差异"),
        table(["引用方 / 节点","问题","发布前","隔离预览","样本"],checks.flatMap(r=>previewRows(r,agentName)),"等待各引用方的隔离预览"),
        Q.details("选例依据",table(["引用方","入选原因","历史请求"],arr(d.affectedCases).filter(matches).map(c=>[
          agentName(c.agentId),selections[c.reason]||c.reason,c.runId?external(short(c.runId)+" ↗",Q.url("traffic",{runId:c.runId},c.agentId)):"合成样本"]))),
        evidence("完整回归结果",checks));
    }
    pick.input.onchange=sync;sync();
    return stack(note("共享知识统一生效。筛选仅改变下面展示的证据，发布范围始终覆盖全部引用方。"),
      panel("影响分析",row(badge(d.status),small(owners.length+" 个 Agent · "+refs.length+" 个引用版本"),d.libraryId?external("查看知识库 ↗","./knowledge.html?library="+id(d.libraryId)):null),
        grid(pair("已发布内容",knowledgeText(d.before)),pair("候选内容",knowledgeText(d.after))),
        experiments.length?stack(note("共享知识切换会使旧准入报告失效。受影响的实验按切换时间分段查看。","warn"),
          row(...experiments.map(r=>external(agentName(r.agentId)+" · 实验 "+short(r.experimentId)+" ↗",
            Q.url("experiments",{experimentId:r.experimentId},r.agentId))))):null,
        changed.length?Q.details("逐行变更 · "+changed.length,table(["处理","切片编号","发布前","候选"],changed.map(ch=>[
          pair(({delete:"删除",add:"新增",update:"更新"})[ch.action]+(ch.reactivate?" · 恢复启用":""),(ch.previousLine||"无")+" → "+(ch.line||"无")),
          ch.id,rowContent(ch.before),rowContent(ch.after)]))):null,
        d.stale?note("引用关系、知识内容或评测标准已变化，请重新生成候选并回归。","warn"):null,
        d.publishedAt?note("已发布于 "+asTime(d.publishedAt),"good"):null,publish.disabled&&!d.publishedAt?note("待全部引用方完成回归或重新核对变更范围。","warn"):null,
        row(pick),shown,evidence("证据缺口",d.missingEvidence)));
  }
  const kinds={persona:"人设",prompt:"系统提示词",intentEdge:"意图边",ruleEdge:"规则边",knowledge:"知识",workflow:"工作流",api:"API",mcp:"MCP",python:"函数"};
  Q.changeSummary=g=>arr(g?.changes).map(c=>[kinds[c.objectKind]||c.objectKind,c.nodeId||c.edgeId||short(c.resourceId),c.fieldPath].filter(Boolean).join(" · ")).join("，")||"请查看候选差异";
  Q.releaseOverview=async ctx=>Q.scopeCheck(await ctx.api.list("/experiments",{overview:1}));
  Q.releaseSummary=d=>{
    if(!d?.occupying&&!d?.latestPassed)return null;
    const e=d.occupying,p=e?.pendingApproval,last=d.latestPassed;
    const other=e&&last&&e.candidateId!==last.candidateId;
    const report=(title,g,pending=false)=>!g?null:stack(row(elTitle(title),jump("候选 "+short(g.candidateId),"repairs",{candidateId:g.candidateId}),
        jump("报告 "+short(g.gateId),"gates",{gateId:g.gateId}),g.stale?badge("stale"):null,
        pending&&g.gateId&&Q.compareVersions?Q.compareVersions(d,g,"核对待批改动"):null),
      small(Q.changeSummary(g)),small("目标标准 "+g.targetStandardVersion+" · "+g.sampleCount+" 条样本 · "+asTime(g.createdAt)));
    function elTitle(s){return Q.el("strong","",s);}
    return panel("发布核对",Q.compareVersions?Q.compareVersions(d):null,e?row(jump("实验 "+short(e.experimentId),"experiments",{experimentId:e.experimentId}),
      small("已生效 "+pct(e.activeBps)+" · 候选曝光 "+e.exposureTotal+" 次"),
      p?small((p.status==="approved"?"待上游生效 ":"申请 ")+pct(p.targetBps)+" · "+asTime(p.createdAt)):null):null,
      grid(report(p?.status==="pending"?"待批候选":"实验绑定候选",e?.gate,p?.status==="pending"),report("最近离线通过",last)),
      other?note("最近离线通过的候选尚未替换当前实验或审批对象。","warn"):null);
  };
  async function gate(ctx){
    const {query,api}=ctx;
    const [g,overview]=await Promise.all([api.get("/gates/"+id(query.gateId)).then(Q.scopeCheck),Q.releaseOverview(ctx)]);
    const batch=g.batchId||query.batchId;
    const report=batch?Q.scopeCheck(await api.get("/replays/"+id(batch))):{};
    const candidateId=g.candidateId||report.candidateId;
    const candidate=candidateId&&!g.impactId?Q.scopeCheck(await api.get("/candidates/"+id(candidateId))):null;
    const ready=g.decision==="pass"&&report.status!=="cancelled"&&g.valid!==false&&!g.stale;
    const k=g.knowledgeChangeId||candidate?.knowledgeChangeId||report.knowledgePreview?.knowledgeChangeId,only=g.impactId||k&&arr(candidate?.changes).every(c=>c.objectKind==="knowledge"&&c.chunkId);
    const actions=[];
    if(Q.compareVersions&&!g.impactId)actions.push(Q.compareVersions(overview,g));
    if(k)actions.push(jump("知识影响与发布","gates",{knowledgeChangeId:k},"ws-secondary"));
    if(ready&&!only&&!g.impactId&&candidateId)actions.push(jump("创建实验","experiments",{new:"1",gateId:g.gateId,candidateId,baselineReleaseId:candidate?.baseReleaseId||ctx.release},"ws-primary"));
    Q.detailTitle("准入报告",actions);
    const title=x=>Q.rules().find(t=>t.itemId===x.itemId)?.title||x.itemId;
    const samples=Number(g.sampleCount??report.sampleCount??report.cases?.length);
    const ratios=arr(g.checks).map(c=>title(c)+" "+c.passed+"/"+c.applicable);
    return stack(Q.releaseSummary(overview),panel("首次提审",row(badge(ready?"pass":"blocked",ready?"符合离线条件":"暂不可提审"),
      batch?jump("回归批次 "+short(batch),"replay",{batchId:batch}):null,
      candidate?jump("候选 "+short(candidateId),"repairs",{candidateId}):null,small("目标标准 "+(report.targetStandardVersion||g.targetStandardVersion||"—"))),
      g.sourceNotice?note(g.sourceNotice,"warn"):null,
      g.sourceCounts?small((g.decisionPurpose==="acceptance"?"隔离模拟":"业务准入")+" · 业务 "+g.sourceCounts.business+
        " · 验收 "+g.sourceCounts.acceptance+" · 影子 "+g.sourceCounts.shadow+" · 未标注 "+g.sourceCounts.unspecified+
        " · 补充题 "+g.sourceCounts.supplemental):null,
      ready?note(only?"当前引用版本已通过，请在知识影响页核对全部引用方的结果。":"通过离线准入。首次开放流量仍需单独审批。","good"):
        note(g.reason||(g.stale?"标准、知识或准入规则已变化。请重新回归。":"请核对未通过的评测项及证据缺口，补充回归后重新评估。"),"bad"),
      ratios.length?note("通过 / 适用　"+ratios.join("　·　")+(samples===1?"。仅 1 条样本，不能据此推断线上表现。":""),samples===1?"warn":""):null,
      table(["评测项","条件","适用","通过","失败","无法验证","通过率","覆盖率","判定"],arr(g.checks).map(c=>[
        title(c),modes[c.mode]||c.mode,c.applicable,c.passed,c.failed,c.unknown,
        pair(c.passBps==null?"无法计算":pct(c.passBps),c.thresholds?.minPassBps!=null?"下限 "+pct(c.thresholds.minPassBps):null),
        pair(c.coverageBps==null?"无法计算":pct(c.coverageBps),c.thresholds?.minCoverageBps!=null?"下限 "+pct(c.thresholds.minCoverageBps):null),
        pair(badge(c.status,c.mode==="observe"?"仅观察":label(c.status)),arr(c.reasons).join("、"))]),"没有适用的评测项"),
      evidence("分母、阈值与证据",g.checks),Q.details("变更覆盖与未执行原因",Q.coverageDetails(g))),
      panel("阻断样本",table(["评测项","原因","样本详情"],arr(g.blockingCases).map(c=>{
        const caseId=typeof c==="string"?c:c.caseId;
        return [title(c),c.reason||c.status,batch&&caseId?jump("对照两版","replay",{batchId:batch,caseId}):evidence("查看证据",c)];
      }),"没有阻断样本")));
  }
  Q.views.gates=async ctx=>{
    if(ctx.query.knowledgeChangeId)return impact(ctx);
    if(ctx.query.gateId)return gate(ctx);
    tools(external("知识管理 ↗","./knowledge.html","ws-secondary"),button("配置准入条件",()=>configure(ctx),"ws-primary","tool"));
    const [tasks,runs]=await Promise.all([ctx.api.list("/repairs"),ctx.api.list("/replays")]);
    const changes=items(tasks).filter(t=>t.knowledgeChangeId);
    return stack(panel("回归准入",table(["批次 / 目标版本","状态","候选","报告"],items(runs).map(r=>[
      pair(jump(short(r.batchId),"replay",{batchId:r.batchId}),"标准 "+(r.targetStandardVersion||"—")),badge(r.status),mono(short(r.candidateId)),
      r.gateId?jump("查看准入","gates",{gateId:r.gateId,batchId:r.batchId}):small("待回归完成")]),"回归完成后可查看准入结果")),
      panel("共享知识变更",table(["修复任务","创建时间","处理状态","引用范围"],changes.map(t=>[
        jump(short(t.repairId),"repairs",{repairId:t.repairId}),asTime(t.createdAt),badge(t.status),jump("影响分析","gates",{knowledgeChangeId:t.knowledgeChangeId})]),"当前没有共享知识变更")));
  };
})();
