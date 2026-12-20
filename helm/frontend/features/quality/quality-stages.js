(() => {
  "use strict";
  const Q=Quality;
  const {arr,summary,control,str,panel,row,grid,stack,small,mono,badge,pair,note,facts,table,evidence,button,jump,tools,el,
    select,number,collection,edit,id,asTime,short,pct,bps,label,details}=Q;
  const definitions=()=>Q.state.policy?.metricDefinitions||{};
  const definition=key=>Object.hasOwn(definitions(),key)?definitions()[key]:null;
  const units={user:"独立用户",session:"会话",request:"请求",operation:"业务操作"};
  const pctValue=x=>x==null?"":x/100;
  const options=()=>Object.fromEntries([
    ...Object.entries(definitions()).map(([key,d])=>[key,d.label]),
    ...Q.rules().filter(x=>!definition(x.itemId)).map(x=>[x.itemId,x.title||x.itemId])
  ]);
  const role=m=>({display:"仅展示",decision:"放量条件",must:"必过项"})[m.metricRole]||"";
  function stageReason(r){
    const match=arr(r?.metrics).find(m=>r.reason===m.metricId+" · "+m.reason);
    return match?(options()[match.metricId]||match.metricId)+" · "+match.reason:r?.reason;
  }
  const formatRate=n=>n==null?"—":Number(n.toFixed(2))+"%";
  const caution="仅填写样本、时长或覆盖率时，指标只供展示。至少设置一项有效的绝对门槛、相对改善或最大退化，才能建议扩量。必过项还会核对是否退化。";
  function metricEditor(rows,title="判定指标"){
    return collection(title,arr(rows),m=>{
      const choices=options();
      if(m.metricId&&!Object.hasOwn(choices,m.metricId))choices[m.metricId]=m.metricId;
      const metric=select("指标","metricId",m.metricId||"successRate",choices);
      const direction=select("改善方向","direction",m.direction||"higher",{higher:"越高越好",lower:"越低越好"});
      const unit=select("统计单位","sampleUnit",m.sampleUnit||"session",units);
      const hint=small("");
      unit.input.required=true;
      const limit=number("绝对门槛（%）","absoluteLimit",m.absoluteLimit,0,100,.01);
      const regression=number("最大退化（百分点）","regression",m.metricId==="latencyMs"?m.maxRegressionValue:(m.maxRegressionBps==null?m.maxRegressionValue:pctValue(m.maxRegressionBps)),0,1e9,.01);
      function adapt(initial=false){
        const key=metric.input.value,def=definition(key);
        const customAction=!def&&key===m.metricId&&m.actionType;
        const ms=def?.measure==="ms";
        const allowed=def?.units||Object.keys(units).filter(k=>customAction||k!=="operation");
        const selected=unit.input.value;
        unit.input.replaceChildren(...allowed.map(k=>new Option(units[k],k)));
        if(allowed.includes(selected))unit.input.value=selected;
        else{
          unit.input.add(new Option("请重新选择统计单位",""),0);
          unit.input.value="";
        }
        direction.input.value=def?.direction||(customAction?m.direction||"higher":"higher");
        direction.input.disabled=!customAction;
        hint.textContent=def?[def.aggregation,def.missing].join(" · "):"只统计有可核实证据的样本。";
        if(initial&&((m.actionType&&def&&def.source!=="OUTCOME")||(m.itemId&&def&&def.source!=="INSPECTION")
                 ||m.direction&&m.direction!==direction.input.value||!unit.input.value))
          hint.textContent="原条件与指标不兼容。请核对统计单位和方向，保存后将移除无效的动作或评测项。";
        limit.querySelector("span").textContent=ms?"绝对门槛（毫秒）":"绝对门槛（%）";
        limit.input.max=ms?1e9:100;
        regression.querySelector("span").textContent=ms?"最大退化（毫秒）":"最大退化（百分点）";
      }
      metric.input.onchange=()=>adapt();adapt(true);
      return stack(grid(metric,direction,unit),hint,
        grid(limit,number("最低相对改善（%）","improvement",pctValue(m.minImprovementBps),0,1e9,.01),regression),
        grid(number("每组最低有效样本","minSamplesPerArm",m.minSamplesPerArm??1,1),
          number("最短观察时间（秒）","minObservationSec",m.minObservationSec??0,0),
          number("每组最低证据覆盖率（%）","coverage",pctValue(m.minCoverageBps??10000),.01,100,.01)));
    },(v,original)=>{
      const {regression,improvement,coverage,...data}=v;
      const prior=original.metricId===data.metricId?original:{};
      const def=definition(data.metricId);
      if(!data.sampleUnit)throw Error("请为指标选择支持的统计单位。");
      const actionType=!def||def.source==="OUTCOME"?prior.actionType:undefined;
      const itemId=def?(def.source==="INSPECTION"?prior.itemId:undefined):actionType?undefined:prior.itemId||data.metricId;
      return {...data,direction:def?.direction||data.direction||"higher",itemId,actionType,minCoverageBps:bps(coverage)??10000,
        absoluteLimit:data.absoluteLimit??null,minImprovementBps:bps(improvement)??null,
        ...(v.metricId==="latencyMs"?{maxRegressionValue:regression??null}:{maxRegressionBps:bps(regression)??null})};
    },"添加指标");
  }
  const defaults=ctx=>arr(ctx.policy.stageDefaults?.metrics||ctx.policy.stageDefaults);
  function editDefaults(ctx){
    const editor=metricEditor(defaults(ctx),"Agent 默认指标");
    edit("放量指标设置",[note("用于新实验，可在创建实验时按阶段调整。已有实验保留创建时的规则。"),note(caution),editor],
      ()=>Q.saving({stageDefaults:editor.read()}),"保存默认值");
  }
  function conditions(rows){
    return table(["指标 / 方向","统计单位","绝对门槛","相对改善","最大退化","每组最少样本","每组最低覆盖率","观察时长"],
      arr(rows).map(m=>[pair(options()[m.metricId]||m.metricId,m.direction==="lower"?"越低越好":"越高越好"),
        units[m.sampleUnit]||m.sampleUnit,m.absoluteLimit==null?"—":m.absoluteLimit+(m.metricId==="latencyMs"?" ms":"%"),
        pct(m.minImprovementBps),m.maxRegressionBps!=null?m.maxRegressionBps/100+" 个百分点":m.maxRegressionValue!=null?m.maxRegressionValue+(m.metricId==="latencyMs"?" ms":" 个百分点"):"—",m.minSamplesPerArm,pct(m.minCoverageBps??10000),m.minObservationSec+" 秒"]),"此处尚未配置指标");
  }
  function stageEditor(ctx,targets=[500,2000,5000,10000]){
    const editor=collection("放量阶段",targets.map(targetBps=>targetBps&&typeof targetBps==="object"?targetBps:{targetBps}),step=>{
      const steps=metricEditor(step.metrics||defaults(ctx),"该阶段使用的条件");
      const override=control("单独设置本阶段指标","override",false,{type:"checkbox"});
      const amount=number("目标流量（%）","target",pctValue(step.targetBps),.01,100,.01);
      amount.input.required=true;
      override.input.checked=!!step.metrics?.length;steps.hidden=!override.input.checked;override.input.onchange=()=>steps.hidden=!override.input.checked;
      const node=stack(row(amount,override),steps);node.metrics=steps.read;
      return node;
    },(v,original,line)=>{
      const stage={targetBps:bps(v.target)};
      if(v.override){stage.metrics=line.firstChild.metrics();if(!stage.metrics.length)throw Error("请添加阶段指标，或取消单独设置。");}
      return stage;
    },"增加阶段");
    return editor;
  }
  async function detail(ctx){
    const {query,api}=ctx;
    const path="/experiments/"+id(query.experimentId);
    const e=Q.scopeCheck(await api.get(path));
    const stages=arr(e.stages);
    const selected=stages.find(s=>s.stageId===(query.stageId||e.currentStageId))||stages[0];
    Q.detailTitle("阶段指标",[jump("查看实验与审批","experiments",{experimentId:e.experimentId},"ws-secondary")]);
    const nav=row(...stages.map(s=>jump(pct(s.targetBps),"stages",{experimentId:e.experimentId,stageId:s.stageId},s===selected?"ws-primary":"ws-secondary")));
    if(!selected)return note("还没有放量阶段。");
    const current=selected.stageId===e.currentStageId;
    const view=stack(panel("阶段规则",nav,conditions(selected.metrics),
      arr(selected.requiredItemIds).length?small("必过项 · "+selected.requiredItemIds.map(id=>options()[id]||id).join("、")+"。通过率下降会暂缓放量。"):null));
    if(selected.metricError)view.append(note(selected.metricError,"bad"));
    const previous=arr(e.approvals).filter(a=>a.stageId===selected.stageId);
    const panelHistory=()=>panel("审批时的报告",...previous.map(a=>evidence(pct(a.fromBps)+" → "+pct(a.targetBps)+" · "+label(Q.approvalStatus(a)),a)));
    if(previous.length)view.append(panelHistory());
    if(["cancelled","stopped","invalidated"].includes(e.status)){
      view.append(note("实验已关闭，未生效的阶段不会切流。"));
      if(!selected.startedMs)return view;
    }
    if(!current&&!selected.startedMs&&!selected.appliedAt&&!selected.effectiveAt&&selected.targetBps>e.activeBps){
      view.append(note("本阶段尚未生效，等待人工批准和实际切流。"));return view;
    }
    const base=path+"/stages/"+id(selected.stageId);
    const r=current&&e.status==="active"?e.recommendation||await api.get(base+"/recommendation"):null;
    const report=r||await api.get(base+"/metrics");
    if(report.metricError){
      if(!selected.metricError)view.append(note(report.metricError,"bad"));
      return view;
    }
    const list=arr(report.metrics||report.items);
    const value=(v,x)=>v==null?"无法计算":Number(v.toFixed?.(2)??v)+(x.metricId==="latencyMs"?" ms":"%");
    if(arr(report.knowledgeSegments).length){
      view.append(panel("共享知识发布前后",note("按曝光时间分段。分段结果用于核对变化，无法单独证明请求命中了新知识。","warn"),
        ...report.knowledgeSegments.map((segment,i)=>{
          const change=arr(segment.switches).map(s=>"修订 "+s.fromRevision+" → "+s.toRevision).join("、");
          return stack(row(el("strong","","第 "+(i+1)+" 段"),small(asTime(segment.fromMs)+" 至 "+(segment.toMs?asTime(segment.toMs):"当前")),
            change?small(change):null,small("曝光 A / B · "+segment.actualGroups.A+" / "+segment.actualGroups.B)),
            table(["指标","A 组实绩","B 组实绩","有效样本 A / B","覆盖率 A / B","待确认 / 缺证"],arr(segment.metrics).map(m=>[
              options()[m.metricId]||m.metricId,value(m.a,m),value(m.b,m),m.aSamples+" / "+m.bSamples,
              formatRate(m.aCoverage)+" / "+formatRate(m.bCoverage),m.pending+" / "+m.unknown])));
        })));
    }
    view.append(summary([["实际比例",pct(e.activeBps)],["未入组",report.excludedCount],["A 组曝光",report.actualGroups?.A],["B 组曝光",report.actualGroups?.B]]),
      panel(report.trafficPurpose==="acceptance"?"隔离验收对照":"同期线上对照",small("统计时间 "+asTime(report.asOf)),
      report.monitoringCount?note("全量发布后的 "+report.monitoringCount+" 次请求仅用于风险监测，不计入 A/B 比较。"):null,
      table(["业务指标","A 组实绩","B 组实绩","差值 B − A","有效样本 A / B","覆盖率 A / B","待确认 / 缺证","结果"],list.map(x=>[
        pair(options()[x.metricId]||x.metricId,role(x)),value(x.a,x),value(x.b,x),x.a==null||x.b==null?"—":Number((x.b-x.a).toFixed(2))+(x.metricId==="latencyMs"?" ms":" 个百分点"),
        pair((x.aSamples??"—")+" / "+(x.bSamples??"—"),units[x.sampleUnit]),pair(formatRate(x.aCoverage)+" / "+formatRate(x.bCoverage),"每组至少 "+pct(x.effectiveCoverageBps)),
        pair((x.pending??0)+" / "+(x.unknown??0),x.pendingOperations?"其中 "+x.pendingOperations+" 笔操作待确认":null),badge(x.decision)])),
      evidence("实曝与证据覆盖",report.actualGroups||report.coverage)));
    if(r){
      const items=arr(r.checks);
      const why={observe:"请核实决策门槛、有效样本、观察时长和证据覆盖。",hold:"有指标未达本阶段要求。",recommend:"本阶段达到配置要求。每次放量仍需独立人工批准。"};
      view.append(panel("放量建议",row(badge(r.decision),stageReason(r)||why[r.decision]),facts([["样本缺口",r.missingSamples??0],["剩余时长",(r.remainingSec??0)+" 秒"],["报告摘要",mono(r.reportDigest)]]),
        ...items.map(c=>details(row(badge(c.decision||c.status),options()[c.metricId]||c.metricId||"条件",small(c.reasons?.join("、")||c.reason||c.message||"")),
          facts([["待确认 A / B",c.aPending+" / "+c.bPending],["缺少证据 A / B",c.aUnknown+" / "+c.bUnknown],
            ["随机深检有效样本 A / B",c.aRandomSamples+" / "+c.bRandomSamples]]),el("pre","q-evidence",str(c)))),
        r.decision==="recommend"&&r.nextStageId?row(jump(Q.experimentStatus(e)==="active"?"申请下一阶段":"查看审批","experiments",{experimentId:e.experimentId},"ws-primary")):null));
    }
    return view;
  }
  Q.stageReason=stageReason;Q.stageCaution=caution;Q.stageEditor=stageEditor;Q.metricConditions=conditions;Q.stageDefaults=defaults;
  Q.views.stages=async ctx=>{
    if(ctx.query.experimentId)return detail(ctx);
    tools(button("设置默认指标",()=>editDefaults(ctx),"ws-primary","tool"));
    const list=await Q.ledger("/experiments",{},["实验","分流","已生效流量","状态","阶段"],
      e=>[jump(short(e.experimentId),"stages",{experimentId:e.experimentId}),label(e.routingMode),pct(e.activeBps),badge(Q.experimentStatus(e)),
        jump("查看阶段","stages",{experimentId:e.experimentId})],"暂无实验");
    return stack(panel("Agent 默认条件",conditions(defaults(ctx))),panel("实验阶段",list));
  };
})();
