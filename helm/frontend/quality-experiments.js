(() => {
  "use strict";
  const Q=Quality;
  const {arr,items,summary,panel,row,grid,stack,small,mono,badge,pair,note,facts,table,evidence,button,jump,tools,el,
    control,select,edit,decision,id,asTime,short,pct,label,details}=Q;
  const modes={user_hash:"用户 ID 哈希",upstream:"上游传入分组标识"};
  const awaiting=a=>["pending","waiting_approval","pending_approval","requested"].includes(a?.status);
  const approvalStatus=a=>awaiting(a)?"waiting_approval":a.status;
  // 提审后实验本身仍为 created 或 active，待审状态由当前审批记录决定。
  function experimentStatus(e){
    if(e.rollback)return "rolled_back";
    if(!["created","active"].includes(e.status))return e.status;
    if(e.pendingApproval?.status==="approved")return "pending_effect";
    return awaiting(e.pendingApproval)||arr(e.approvals).some(awaiting)?"waiting_approval":e.status;
  }
  Q.experimentStatus=experimentStatus;
  Q.approvalStatus=approvalStatus;
  async function create(ctx) {
    const {api,query,settings}=ctx;
    const overview=await Q.releaseOverview(ctx);
    const occupied=overview.occupying;
    if(occupied&&(occupied.status==="active"||!occupied.gate?.stale)){
      edit("已有实验占用",[
        note("当前 Agent 有运行中或尚未撤销的实验。驳回申请不会撤销实验。请先核对原实验与流量。","warn"),
        facts([["原候选",occupied.candidateId],["已生效",pct(occupied.activeBps)],["待批目标",occupied.pendingApproval?pct(occupied.pendingApproval.targetBps):"无"]]),
        Q.external("查看原实验 ↗",Q.url("experiments",{experimentId:occupied.experimentId}),"ws-secondary")]);
      return;
    }
    const gate=select("首次提审报告","gateId","",[]);
    if(query.gateId)gate.input.add(new Option("准入报告 "+short(query.gateId),query.gateId));
    const picker=await QualityApi.picker(ctx,"/replays","检索报告或候选",entries=>{
      const current=gate.input.value,keep=gate.input.selectedOptions[0];
      gate.input.replaceChildren();
      for(const x of entries)gate.input.add(new Option("回归 "+short(x.batchId)+" · 候选 "+short(x.candidateId)+" · "+asTime(x.createdAt),x.gateId));
      if(current){
        if(!entries.some(x=>x.gateId===current))gate.input.add(keep,0);
        gate.input.value=current;
      }
    });
    if(!gate.input.value){edit("创建实验",[note("尚无已完成的准入报告，请先完成回归。")]);return;}
    const route=select("分流方式","routingMode","user_hash",modes);
    const upstream=grid(control("上游 A 组标识","groupA","A"),control("上游 B 组标识","groupB","B"),
      control("上游提供独立用户去重依据","hasUser",false,{type:"checkbox"}));
    const plan=ctx.plan;
    if(plan)route.input.value=plan.routingMode;
    const stages=Q.stageEditor(ctx,plan?.stages),preview=stack(),view=stack();
    function settingsChanged(){preview.replaceChildren();}
    route.input.onchange=()=>{upstream.hidden=route.input.value!=="upstream";settingsChanged();};route.input.onchange();
    let report,loaded;
    async function checkGate(){
      const selected=gate.input.value;
      report=null;view.replaceChildren(small("正在核对首次提审资格…"));
      const g=Q.scopeCheck(await api.get("/gates/"+id(selected)));
      if(gate.input.value!==selected)return;
      if(g.gateId!==selected||selected===query.gateId&&(
        query.candidateId&&g.candidateId!==query.candidateId||
        query.baselineReleaseId&&g.baselineReleaseId!==query.baselineReleaseId)){
        view.replaceChildren(note("报告与链接中的候选或稳定基线不匹配，请重新选择报告。","bad"));
        return;
      }
      report=g;
      view.replaceChildren(row(badge(g.decision),mono(short(g.reportDigest))),g.decision==="pass"&&!g.stale&&!g.impactId?note("首次提审使用离线回归报告，实验创建后流量为零。","good"):note("此报告尚未达到首次提审要求。","bad"));
    }
    gate.input.onchange=()=>{loaded=checkGate();loaded.catch(Q.alertError);};
    await checkGate();
    const data=()=>{
      const values=Q.values(upstream);
      const stagesList=stages.read();
      if(!stagesList.length||stagesList.some((r,i)=>r.targetBps<=(stagesList[i-1]?.targetBps||0)))throw Error("请按从小到大的顺序填写目标流量。");
      const obj={routingMode:route.input.value,stages:stagesList,policyRevision:settings.revision};
      if(!upstream.hidden){
        if(!values.groupA||!values.groupB||values.groupA===values.groupB)throw Error("请填写两个不同的上游标识。");
        obj.groupMapping={[values.groupA]:"A",[values.groupB]:"B"};
        obj.upstreamCapabilities={userId:values.hasUser};
      }
      return obj;
    };
    const inspect=async obj=>{
      const result=await api.write(api.agent+"/stage-checks",obj);
      const errors=arr(result.errors);
      preview.replaceChildren(note(errors.length?"阶段配置需修正":"阶段设置可用",errors.length?"bad":"good"),
        ...[...errors,...new Set(arr(result.warnings))].map(x=>small(typeof x==="string"?x:x.message||JSON.stringify(x))),
        ...arr(result.effectiveStages).map(s=>details("目标 "+pct(s.targetBps),Q.metricConditions(s.metrics))));
      return !errors.length;
    };
    const verify=button("检查阶段条件",async()=>{await inspect(data());});
    stages.oninput=settingsChanged;
    edit("创建 A/B 实验",[plan?note("从实验 "+short(plan.experimentId)+" 复制阶段目标和指标。请重新核对报告和分流。审批、实际流量和上游映射不会复制。","warn"):null,
      picker,gate,view,route,upstream,note("首轮缺少分流标识的会话全程走现网，单列为未入组。"),
      details("默认指标",Q.metricConditions(Q.stageDefaults(ctx))),note(Q.stageCaution),stages,row(verify),preview],
      async()=>{
        if(loaded)await loaded;
        if(!report||report.decision!=="pass"||report.stale||report.impactId)throw Error("请先选择已通过准入的有效报告。");
        const obj=data();if(!await inspect(obj))throw Error("请核对阶段条件。");
        const [fresh,overview]=await Promise.all([api.get("/gates/"+id(gate.input.value)).then(Q.scopeCheck),Q.releaseOverview(ctx)]);
        if(overview.occupying&&(overview.occupying.status==="active"||!overview.occupying.gate?.stale))
          throw Error("已有实验 "+short(overview.occupying.experimentId)+" 占用。请关闭前核对当前输入，另开发布管理查看。");
        if(fresh.stale||fresh.decision!=="pass"||fresh.reportDigest!==report.reportDigest||fresh.baselineReleaseId!==overview.stableReleaseId)
          throw Error("报告或基线已变化，不能提交。已保留本次输入，请重新核对。");
        const candidateId=report.candidateId||query.candidateId;
        const candidate=Q.scopeCheck(await api.get("/candidates/"+id(candidateId)));
        const created=await api.write(api.agent+"/experiments",{...obj,gateId:gate.input.value,candidateId,reportDigest:fresh.reportDigest,
          baselineReleaseId:candidate.baseReleaseId||report.baselineReleaseId||ctx.release});
        return ()=>Q.go("experiments",{experimentId:created.experimentId});
      },"创建零流量实验");
  }
  function approval(ctx,e,a){
    const {api}=ctx;
    const actions=row();
    const reviewers=e.reviewers?.approvalId===a.approvalId?e.reviewers:null;
    const handover=reviewers?.canTransfer?Q.external("交接申请","./team.html?view=tasks&approval="+id(a.approvalId)):null;
    const guidance=reviewers?row(note(reviewers.reason||"当前成员可审批本次申请。",reviewers.blocked?"warn":""),
      reviewers.items.length?small("可审批成员 · "+reviewers.items.map(m=>m.name).join("、")):null,handover):null;
    if(awaiting(a)&&(!e.reviewers||reviewers?.canDecide)&&!e.rollback&&e.status!=="rolled_back"){
      let interrupted=null;
      const decide=agree=>decision(agree?"批准本次流量调整":"驳回申请",
        stack(note("仅适用于本实验的本次目标比例。"),facts([["实验",e.experimentId],["候选",a.candidateId||e.candidateId],["基线",a.baselineReleaseId||e.baselineReleaseId],
          ["准入报告",e.gateId],["目标标准",e.gate?.targetStandardVersion],["回归样本数",e.gate?.sampleCount],["改动",Q.changeSummary(e.gate)],
          ["分流",modes[e.routingMode]],["当前比例",pct(e.activeBps)],["申请时间",asTime(a.createdAt)],
          ["审批范围",pct(a.fromBps)+" → "+pct(a.targetBps)],["报告",mono(a.reportDigest)]])),
        async reason=>{
          const current=Q.scopeCheck(await api.get("/experiments/"+id(e.experimentId)));
          const pending=current.pendingApproval;
          const path="/approvals/"+id(a.approvalId)+"/decisions";
          const body={expectedRevision:a.revision,experimentRevision:e.revision,decision:agree?"approve":"reject",reason,
            experimentId:e.experimentId,stageId:a.stageId,reportDigest:a.reportDigest,fromBps:a.fromBps,targetBps:a.targetBps};
          // 提交后丢失回执时，该申请可能已离开待审列表。仅按原决定及原说明找回同一回执。
          if(interrupted?.decision===body.decision&&interrupted.reason===reason&&
             arr(current.approvals).some(record=>record.approvalId===a.approvalId&&record.decision===body.decision&&
                ["approved","applied","rejected"].includes(record.status)&&record.reportDigest===a.reportDigest&&
                record.stageId===a.stageId&&record.fromBps===a.fromBps&&record.targetBps===a.targetBps))
            return api.write(path,body);
          if(current.revision!==e.revision||pending?.approvalId!==a.approvalId||pending.revision!==a.revision||
             current.candidateId!==e.candidateId||pending.reportDigest!==a.reportDigest||current.activeBps!==a.fromBps||
             pending.stageId!==a.stageId||pending.fromBps!==a.fromBps||pending.targetBps!==a.targetBps)
            throw Error("申请已变化。请关闭并重新读取后再决定。");
          if(agree){
            const gate=Q.scopeCheck(await api.get("/gates/"+id(e.gateId)));
            if(gate.stale||gate.decision!=="pass"||gate.candidateId!==current.candidateId)
              throw Error("报告已变化，无法批准。请重新读取最新准入结果。");
          }
          try{return await api.write(path,body);}
          catch(error){
            if(!error.rejected)interrupted=body;
            throw error;
          }
        },agree?"批准本次":"确认驳回");
      actions.append(button("驳回",()=>decide(false)));
      if(e.metricError||e.gate?.stale||a.fromBps>0&&(e.recommendation?.decision!=="recommend"||e.recommendation.reportDigest!==a.reportDigest))
        actions.append(note("当前报告不再支持原申请，请驳回并核对阶段证据。","warn"));
      else actions.append(button("批准本次",()=>decide(true),"ws-primary"));
    }
    const report=evidence("审批记录与报告 "+short(a.approvalId),a);
    if(ctx.query.approvalId&&ctx.query.approvalId===a.approvalId){
      report.open=true;
      report.querySelector("summary").dataset.qTarget="approval";
    }
    return stack(row(badge(approvalStatus(a)),el("strong","",pct(a.fromBps)+" → "+pct(a.targetBps)),small(asTime(a.createdAt)),actions),guidance,report);
  }
  function planActions(ctx,e,path,actions){
    if(e.canAppendStages){
      actions.push(button("追加阶段",()=>{
        const editor=Q.stageEditor(ctx,[null]);
        edit("追加放量阶段",[
          note("当前比例 "+pct(e.activeBps)+"。仅登记后续计划，每档仍需独立提审。"),
          editor,control("追加原因","reason","",{type:"textarea",required:true,maxLength:512})
        ],v=>{
          const stages=editor.read();
          if(!stages.length||stages.some((x,i)=>!(x.targetBps>(stages[i-1]?.targetBps??e.activeBps))))
            throw Error("请填写比当前流量更高、严格递增的阶段。");
          if(!v.reason)throw Error("请填写追加原因。");
          return ctx.api.write(path+"/stages",{expectedRevision:e.revision,policyRevision:ctx.settings.revision,reason:v.reason,stages});
        },"保存阶段计划");
      }));
    }
    if(e.canStop){
      const live=e.activeBps>0;
      const title=live?"人工停流":"撤销实验";
      const prompt=live?"候选流量将降至 0%，已有会话下一轮恢复稳定版。在途写入仍需核对结果。":"将关闭本实验，保留历史记录，可重新拟定阶段计划。";
      actions.push(button(title,()=>decision(title,stack(
        facts([["实验",e.experimentId],["当前流量",pct(e.activeBps)],["稳定版",e.baselineReleaseId]]),
        note(prompt+" 未完成的审批和迟到的生效回执将失效。","warn")),
        reason=>ctx.api.write(path+"/stop",{expectedRevision:e.revision,reason}),"确认"+title),"ws-secondary q-danger"));
    }
  }
  function exposures(ctx,path,e){
    const records=[...arr(e.exposures)], list=stack(), count=small("");
    let next=e.nextExposureId;
    const more=button("继续查看曝光",async()=>{
      const page=Q.scopeCheck(await ctx.api.get(path,{beforeExposureId:next}));
      records.push(...arr(page.exposures));
      next=page.nextExposureId;render();
    });
    function render(){
      count.textContent="已显示 "+records.length+" / "+(e.exposureTotal??records.length)+" 条 · 含未入组及全量后监测";
      more.hidden=!next;
      list.replaceChildren(table(["请求","分组","使用版本","执行时间","原因"],records.map(x=>[
        x.runId?jump(short(x.runId),"traffic",{runId:x.runId}):"—",badge(x.arm),mono(short(x.releaseId)),asTime(x.executedAt),
        x.monitoringOnly?"全量后监测 · 不计入 A/B":x.overrideReason||x.reason||"—"]),"暂未产生线上曝光"));
    }
    render();
    return panel("实际曝光",count,list,row(more),evidence("分流统计",e.assignmentStats));
  }
  async function detail(ctx){
    const {api,query}=ctx;
    const path="/experiments/"+id(query.experimentId);
    const [e,overview]=await Promise.all([api.get(path).then(Q.scopeCheck),Q.releaseOverview(ctx)]);
    const stopped=["rolled_back","cancelled","stopped","invalidated"].includes(e.status)||!!e.rollback;
    const stages=arr(e.stages),current=stages.find(s=>s.stageId===e.currentStageId),next=stages.find(s=>s.stageId===e.nextStageId);
    const approvals=arr(e.approvals);
    const status=experimentStatus(e),pending=status==="waiting_approval";
    const recommendation=current&&!stopped?e.recommendation||await api.get(path+"/stages/"+id(current.stageId)+"/recommendation"):null;
    const actions=[jump("阶段指标","stages",{experimentId:e.experimentId},"ws-secondary")];
    const disabled=e.metricError||e.gate?.stale||e.canApply===false||stopped||pending||!next||!["created","active"].includes(status)||recommendation&&recommendation.decision!=="recommend";
    if(!disabled){
      const request=button("申请放量至 "+pct(next.targetBps),()=>{
        const digest=recommendation?.reportDigest||e.reportDigest;
        edit("申请放量",[facts([["当前流量",pct(e.activeBps)],["申请目标",pct(next.targetBps)],["候选版本",mono(e.candidateId)],["报告摘要",mono(digest)]]),
          note("提交后等待人工批准。后续扩大流量需要另行申请。")],
          ()=>api.write(path+"/approvals",{expectedRevision:e.revision,stageId:next.stageId,fromBps:e.activeBps,targetBps:next.targetBps,reportDigest:digest}),"提交本次申请");
      },"ws-primary");actions.push(request);
    }
    if(stopped&&stages.length&&e.canApply!==false)actions.push(button("沿用阶段计划新建",()=>create({...ctx,plan:e,query:{}})));
    planActions(ctx,e,path,actions);
    Q.detailTitle("实验详情",actions);
    const a=e.assignmentStats||{};
    const missing=query.approvalId&&!approvals.some(a=>a.approvalId===query.approvalId);
    return stack(missing?note("未找到指定审批记录，或当前无权查看。请返回实验列表核对申请编号。","warn"):null,
      e.metricError?note(e.metricError,"bad"):null,
      e.gate?.sourceNotice?note(e.gate.sourceNotice,"warn"):null,
      e.trafficPurpose==="acceptance"?note("隔离验收实例仅用验收流量模拟分组与判定。","warn"):null,
      e.closure?panel(e.status==="stopped"?"已人工停流":"实验已撤销",
      facts([["操作时间",asTime(e.closure.at)],["原比例",pct(e.closure.previousBps)],["说明",e.closure.reason]]),
      evidence("在途写入",e.pendingWrites)):null,
      e.rollback?panel("已自动回滚",note("候选流量已归零。新会话和原候选会话的下一轮都使用稳定版本。","bad"),
      facts([["切换时间",asTime(e.rollback?.effectiveAt)],["稳定版本",e.rollback?.stableReleaseId||e.baselineReleaseId],
        ["新增候选曝光",e.postRollbackExposures??e.rollback?.newCandidateExposures??"待核验"]]),evidence("触发依据",e.rollback),evidence("在途写入",e.pendingWrites)):null,
      Q.releaseSummary(overview.occupying?.experimentId===e.experimentId?overview:null),
      summary([["已生效流量",pct(e.activeBps)],["A 组",a.A??a.a??0],["B 组",a.B??a.b??0],["未入组",a.excluded??e.excludedCount??0]]),
      panel("实验 "+short(e.experimentId),row(badge(status),modes[e.routingMode],e.gateId?jump("准入报告","gates",{gateId:e.gateId}):null,
        jump("实际请求","traffic",{experimentId:e.experimentId})),facts([["基线",mono(e.baselineReleaseId)],["候选",mono(e.candidateId)]]),
        row(...stages.map(s=>jump(pct(s.targetBps),"stages",{experimentId:e.experimentId,stageId:s.stageId},s===current?"ws-primary":"ws-secondary"))),
        !current&&next?.targetBps===10000?note("首档即全量，无法观察同期 A/B 对照。批准前请核实风险和回滚条件。","warn"):null,
        !current&&next?.hasDecisionThreshold===false?note("首档未配置有效决策门槛，生效后仅供观察。可在批准前撤销实验，核对门槛后重新创建。","warn"):null,
        recommendation?row(badge(recommendation.decision),recommendation.reason?note(Q.stageReason(recommendation),recommendation.hasDecisionThreshold?"":"warn"):small("阶段建议 · "+label(recommendation.decision))):null,
        pending?note("本次调整已提交，等待人工批准。"):null,
        status==="pending_effect"||status==="applying"?note("审批通过，等待上游生效回执。","warn"):null),
      arr(e.planChanges).length?evidence("阶段追加记录",e.planChanges):null,
      panel("逐次审批",...(approvals.length?[...approvals].reverse().map(r=>approval(ctx,e,r)):[small("暂未提交放量申请。")]),
        evidence("生效记录",e.effects)),
      exposures(ctx,path,e));
  }
  Q.views.experiments=async ctx=>{
    const {api,query}=ctx;
    if(query.experimentId)return detail(ctx);
    tools(jump("阶段指标","stages",{},"ws-secondary"),button("创建实验",()=>create(ctx),"ws-primary","plus"));
    const filter=query.new?{}:{candidateId:query.candidateId,candidateReleaseId:query.candidateReleaseId};
    const [list,approvals]=await Promise.all([Q.ledger("/experiments",filter,["实验 / 创建时间","分流方式","状态","生效比例","阶段报告"],e=>[
      pair(jump(short(e.experimentId),"experiments",{experimentId:e.experimentId}),asTime(e.createdAt)),
      modes[e.routingMode]||e.routingMode,badge(experimentStatus(e)),pct(e.activeBps),jump("查看对照","stages",{experimentId:e.experimentId})],"暂未创建实验"),api.list("/approvals")]);
    if(query.new&&!history.state?.opened&&ctx.generation===Q.state.generation){
      history.replaceState({...history.state,opened:true},"");await create(ctx);
    }
    if(filter.candidateId||filter.candidateReleaseId)return stack(row(small("限定版本 "+short(filter.candidateReleaseId||filter.candidateId)),
      jump("显示全部实验","experiments")),panel("实验列表",list));
    return stack(Q.releaseSummary(await Q.releaseOverview(ctx)),panel("实验列表",list),panel("放量审批",table(["申请编号","调整范围","状态","申请时间"],items(approvals).map(a=>[
      jump(short(a.approvalId),"experiments",{experimentId:a.experimentId||a.parentId,approvalId:a.approvalId}),
      pct(a.fromBps)+" → "+pct(a.targetBps),badge(approvalStatus(a)),asTime(a.createdAt)]),"暂无审批记录")));
  };
})();
