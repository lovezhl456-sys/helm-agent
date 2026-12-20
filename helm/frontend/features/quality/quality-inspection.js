(() => {
  "use strict";
  const Q=Quality;
  const {arr,el,panel,stack,row,grid,mono,small,badge,pair,summary,facts,table,details,evidence,
    button,control,select,number,collection,edit,decision,tools,detailTitle,jump,id,short,pct,bps,note,asTime,label,str}=Q;
  const words=value=>value.split(/[\n,，、]/).map(s=>s.trim()).filter(Boolean);
  const title=x=>x.title||x.name||x.itemId;
  function configure({policy,settings,api}){
    const inspection=policy.inspection||{},styles=Q.optionsForRules();
    const rules=collection("风险处置",arr(policy.riskRules),r=>{
      const condition=r.condition;
      const term=typeof condition==="string"?condition:condition?.keyword||"";
      const kind=select("触发依据","evidenceType",r.evidenceType||"rule",{rule:"规则命中",model:"模型判断",metric:"指标阈值"});
      const keyword=control("触发关键词","keyword",term);
      const minimum=number("最少命中次数","minCount",condition?.minCount,1,1000000);
      const field=control("指标字段","field",condition?.field);
      const operator=select("比较方式","operator",condition?.operator||"gte",{gte:"大于等于",gt:"大于",lte:"小于等于",lt:"小于",eq:"等于",contains:"包含"});
      const value=control("比较值","value",condition?.value);
      const windowSec=number("观察窗口（秒）","windowSec",condition?.windowSec,1,31536000);
      const help=small("");
      function adapt(){
        const metric=kind.input.value==="metric",model=kind.input.value==="model";
        keyword.hidden=keyword.input.disabled=metric;
        windowSec.hidden=windowSec.input.disabled=!metric;
        minimum.querySelector("span").textContent=metric?"B 组最少有效样本":"关键词最少命中次数";
        field.querySelector("span").textContent=metric?"指标标识":model?"模型证据字段（可选）":"请求字段（可选）";
        field.input.required=value.input.required=metric;
        help.textContent=metric?"例如 successRate。按 B 组有效样本数判断。":
          (model?"仅在模型判定失败且证据齐全时检查。":"")+"关键词按本轮提问与最终答复合计，多个条件须同时满足。";
      }
      kind.input.onchange=adapt;adapt();
      return stack(grid(select("评测项","itemId",r.itemId,styles),kind,
        select("触发动作","action",r.action||"alert",{alert:"告警",review:"人工复核",rollback:"自动回滚全部流量"})),
        grid(keyword,minimum,windowSec,field,operator,value),help);
    },(v,item)=>{
      if(!v.itemId)throw Error("请为风险规则选择已发布的评测项。");
      const {keyword,minCount,field,operator,windowSec}=v;
      const metric=v.evidenceType==="metric";
      if(!metric&&minCount!=null&&!keyword)throw Error("请先填写触发关键词，再设置次数。");
      if(v.evidenceType==="rule"&&!keyword&&!field)throw Error("请设置关键词或请求字段条件。");
      if(v.evidenceType==="model"&&keyword&&settings.riskConditionVersion!==2)
        throw Error("当前服务未支持模型关键词条件，升级后再保存。");
      if(!!field!==!!v.value)throw Error("请同时填写比较字段与比较值。");
      const condition={minCount,windowSec};
      if(keyword)condition.keyword=keyword;
      if(field){
        const numeric=metric||!["eq","contains"].includes(operator);
        const value=numeric?Number(v.value):v.value;
        if(numeric&&!Number.isFinite(value))throw Error("该条件需要数值。");
        Object.assign(condition,{field,operator,value});
      }
      return {...item,itemId:v.itemId,evidenceType:v.evidenceType,action:v.action,condition};
    },"添加风险规则");
    edit("巡检设置",[grid(number("静默超时（秒）","idleSec",inspection.idleSec??900,1),
      number("其余会话抽样比例（%）","sample",inspection.sampleBps/100||0,0,100,.01)),
      control("风险关键词（逗号分隔）","keywords",arr(inspection.riskKeywords).join("，")),
      note("每轮执行规则检查。上游通知结束或静默超时后，入选会话统一进行深检。"),
      styles.length===1?note("发布评测标准后可绑定风险处置规则。","warn"):null,rules],
      v=>api.save(settings.revision,{inspection:{...inspection,idleSec:v.idleSec,sampleBps:bps(v.sample),riskKeywords:words(v.keywords)},riskRules:rules.read()}));
  }
  function standardItems(rows){
    return table(["名称 / 标识","适用条件","证据要求","判断方法"],rows.map(x=>[
      pair(title(x),x.itemId),x.condition||x.description,
      stack(str(x.evidence),x.outcomeAction?small("真实业务动作 · "+x.outcomeAction):null,
        x.requiresSession===true?small("依赖原轮会话起始变量"):null),x.judge]),"此版本暂未设置评测项");
  }
  function draftDialog(ctx,d,sessionScoring){
    const editor=collection("评测项",arr(d.items),item=>stack(
      grid(control("名称","title",item.title,{required:true}),control("标识","itemId",item.itemId||crypto.randomUUID(),{required:true})),
      control("适用条件","condition",item.condition,{required:true}),
      select("实际办结核验","outcomeAction",item.outcomeAction,[
        ["","评估内容与调用行为"],
        ...[...new Set([...arr(ctx.policy.outcomeMappings).map(x=>x.actionType),item.outcomeAction].filter(Boolean))]
          .map(k=>[k,"须有真实回执 · "+k])]),
      small("可在业务结果中配置动作。仅同一操作的真实终态回执可以证明办结。"),
      sessionScoring?stack(
        control("依赖原轮会话起始变量","requiresSession",item.requiresSession===true,{type:"checkbox"}),
        small("例如核对用户是否已在上一轮确认。回归时若缺少起始变量副本，此项记为「无法验证」，其他项独立判断。")
      ):null,
      control("说明","description",item.description,{type:"textarea",rows:2}),
      grid(control("核验依据","evidence",item.evidence,{type:"textarea",rows:2,required:true}),
        control("判断方式","judge",item.judge,{type:"textarea",rows:2,required:true}))),
      (v,old)=>({...old,...v,...(Array.isArray(old.evidence)&&v.evidence===String(old.evidence)?{evidence:old.evidence}:{})}));
    edit("编辑草稿",[editor],async()=>{
      const all=editor.read();
      if(!all.length||new Set(all.map(v=>v.itemId)).size!==all.length)throw Error("请至少添加一项，标识须唯一。");
      await ctx.api.write(ctx.api.agent+"/standards/drafts/"+id(d.draftId),{expectedRevision:d.revision,items:all,sourceRefs:d.sourceRefs||[]},"PUT");
    },"保存草稿");
  }
  function generate(ctx){
    const {settings,api}=ctx;
    edit("新建评测标准",[
      select("起草方式","generationMode","model",{model:"由已配置的大模型起草",manual:"手动起草"}),
      control("业务规程（SOP）","sop","",{type:"textarea",rows:6,placeholder:"例如用户只查询进度时，不得发起新的退款。"}),
      note("模型起草使用当前人设、主图、已绑定工具及符合主图内容标签的知识。每库最多采样 12 条有效内容。"+
        (settings.activeVersion?"同时参考评测标准 v"+settings.activeVersion+"。":"")+"人工审核后生效。")],async v=>{
        await api.write(api.agent+"/standards/drafts",{...v,baseVersion:settings.activeVersion||null,sourceRefs:[],...(v.generationMode==="manual"?{items:Q.rules()}: {})});
        return ()=>Q.go("inspection",{standards:1},true);
      },"创建草稿");
  }
  function draftSources(d){
    const s=d?.sourceSnapshot;
    if(!s)return arr(d?.sourceRefs).length?evidence("来源",d.sourceRefs):null;
    if(s.restricted)return note("当前成员无权核对本次起草的全部来源。","warn");
    const libs=arr(s.libraries),tools=arr(s.tools),tags=arr(s.contentTags);
    return details("模型起草来源 · "+libs.length+" 个库 · "+tools.length+" 个工具",
      small("Agent 修订 "+s.agentRevision+" · 主图修订 "+s.workflowRevision+" · "+(s.hasSop?"含业务规程":"未提供业务规程")),
      d.baseVersion?small("参考评测标准 v"+d.baseVersion):null,
      small("内容标签 · "+(tags.length?tags.join("、"):"不限")),
      ...libs.map(lib=>small(lib.name+" · 修订 "+lib.revision+" · "+arr(lib.chunks).length+" 条有效内容")),
      ...tools.map(tool=>small(tool.name+" · 修订 "+tool.revision)),
      evidence("核对材料编号及修订",s),arr(d.sourceRefs).length?evidence("补充来源",d.sourceRefs):null);
  }
  function reviewDraft(ctx,d,approve){
    const {api}=ctx;
    // 使用服务端的实际生效时刻，回执中断后原样提交才能复用同一幂等键。
    decision(approve?"审核并发布标准":"驳回草稿",stack(note("草稿 "+d.draftId+" · 修订 "+d.revision),standardItems(arr(d.items)),draftSources(d)),
      reason=>api.write(api.agent+"/standards/drafts/"+id(d.draftId)+"/decisions",{expectedRevision:d.revision,
        decision:approve?"approve":"reject",reason}),approve?"确认发布":"确认驳回");
  }
  async function standards(ctx){
    const {query,settings,api}=ctx;
    detailTitle("评测标准",[button("新建草稿",()=>generate(ctx),"ws-primary","plus")]);
    const sessionScoring=await ModelUIRequest("/health").then(h=>h.capabilities?.catalog===true,()=>false);
    const chosen=query.standardVersion?(await api.policy({standardVersion:query.standardVersion})).selectedStandard:settings.selectedStandard;
    const creating=arr(settings.drafts).find(d=>["queued","generating"].includes(d.status));
    if(creating)Q.watch(creating.status);
    const drafts=arr(settings.drafts).map(d=>{
      const controls=[];
      if(["queued","generating"].includes(d.status))
        return row("草稿 "+short(d.draftId),badge(d.status),small("生成结束后可核对来源并编辑。"));
      if(["draft","failed","rejected"].includes(d.status)&&!d.sourceSnapshot?.restricted){
        controls.push(button("编辑草稿",()=>draftDialog(ctx,d,sessionScoring)));
        if(d.status==="draft")controls.push(button("驳回",()=>reviewDraft(ctx,d,false)),button("审核发布",()=>reviewDraft(ctx,d,true),"ws-primary"));
      }
      return details(row("草稿 "+short(d.draftId),badge(d.status||"draft"),small(asTime(d.createdAt))),
        standardItems(arr(d.items)),draftSources(d),evidence("起草错误",d.error),row(...controls));
    });
    if(drafts[0]&&!creating)drafts[0].open=true;
    return stack(panel("草稿与审核",...(drafts.length?drafts:[small("还没有待审核草稿，可用 SOP 起草评测标准。")])),
      panel("标准版本",row(...arr(settings.versions).map(x=>{
        const version=x.version||x.standardVersion||x;
        return jump("版本 "+version,"inspection",{standards:1,standardVersion:version},String(version)===String(query.standardVersion??settings.activeVersion)?"ws-primary":"ws-secondary");
      })),chosen?small("生效时间 "+asTime(chosen.effectiveAt)):null,standardItems(arr(chosen?.items)),draftSources(chosen),
      query.standardVersion&&String(query.standardVersion)!==String(settings.activeVersion)?details("与当前版本对照",standardItems(Q.rules())):null));
  }
  async function inspection(ctx){
    const {api,query,release}=ctx;
    const d=Q.scopeCheck(await api.get("/inspections/"+id(query.inspectionId)));
    Q.watch(d.status);
    detailTitle("会话巡检详情",[jump("业务结果","outcomes",{runId:d.runIds?.at(-1)},"ws-secondary")]);
    const findings=arr(d.findings).map(f=>{
      const run=f.runId||d.runIds?.at(-1);
      const actions=row(run?jump("查看请求","traffic",{runId:run,nodeId:f.nodeId}):null);
      if(f.findingId){
        if(!["confirm","reject"].includes(f.reviewStatus))actions.append(button("人工复核",()=>edit("人工复核",[note(f.description||f.reason||f.title||f.itemId),
          select("复核结论","decision","confirm",{confirm:"确认问题",reject:"驳回判定",supplement:"补充证据"}),
          control("复核意见","reason","",{type:"textarea",required:true})],
          v=>api.write("/inspections/"+id(d.inspectionId)+"/reviews",{...v,expectedRevision:d.revision,findingId:f.findingId,evidenceRefs:f.evidenceRefs||[]}),"提交复核")));
        if(f.repairId)actions.append(jump("查看修复任务","repairs",{repairId:f.repairId},"ws-secondary"));
        else if(["unknown","needs_evidence"].includes(f.status))actions.append(note("缺少有效结论，请先核实证据并完成复核。","warn"));
        else if(f.reviewStatus!=="reject")actions.append(button("创建修复任务",()=>decision("创建修复任务",note("使用该问题对应的原发布版本进行归因。"),async reason=>{
            const created=await api.write(api.agent+"/repairs",{findingIds:[f.findingId],baseReleaseId:f.releaseId||d.releaseId||release,evidenceRefs:f.evidenceRefs||[],reason});
            return ()=>Q.go("repairs",{repairId:created.repairId});
          })));
      }
      return stack(row(badge(f.severity||f.status),el("strong","",Q.rules().find(rule=>rule.itemId===f.itemId)?.title||title(f)||f.findingId)),el("p","",f.reason||f.description||f.message||f.summary),
        ...arr(f.reviews).map(r=>row(small(asTime(r.at)),small(({reject:"驳回判定",confirm:"确认问题",supplement:"补充证据"})[r.decision]),r.reason)),
        evidence("原始判定与证据",f),actions);
    });
    return stack(panel("会话 "+d.sessionId,row(badge(d.status),...arr(d.reasons).map(v=>badge(v)),small("深检 "+(d.deepCount||0)+" 次"),small(d.endReason==="signal"?"上游结束":d.endReason==="timeout"?"静默超时":"进行中")),
      facts([["结束时间",asTime(d.endedAt)],["事发标准",d.standardVersions?.filter(Boolean).length?d.standardVersions.join("、"):"缺少适用版本，请核实原始标准。"]]),
      row(...arr(d.runIds).map((v,i)=>jump("第 "+(i+1)+" 轮","traffic",{runId:v},"ws-secondary")))),
      panel("问题与复核",...(findings.length?findings:[small(d.endedAt?"暂未发现问题。":"等待会话结束。")])),
      panel("证据与处置",table(["请求","会话内容","命中信号","当时标准"],arr(d.evidence).map((r,i)=>[
          jump("请求 "+(i+1),"traffic",{runId:r.runId}),r.input||r.message,arr(r.check?.riskSignals).join("、")||"—",r.check?.standardVersion||"待核实"])),
        row(...arr(d.outcomes).map(o=>jump("业务结果 "+short(o.outcomeId),"outcomes",{outcomeId:o.outcomeId}))),
        evidence("对话与命中依据",d.evidence),evidence("处置记录",d.actionRecords),evidence("业务回执",d.outcomes),
        row(...arr(d.repairIds).map(v=>jump("修复任务 "+short(v),"repairs",{repairId:v})))));
  }
  Q.views.inspection=async ctx=>{
    const {query,settings}=ctx;
    if(query.standards)return standards(ctx);
    if(query.inspectionId)return inspection(ctx);
    tools(button("巡检设置",()=>configure(ctx),"ws-secondary","tool"),jump("评测标准","inspection",{standards:1},"ws-primary"));
    const f=Q.filter("inspection",[["sessionId","会话编号",{type:"search",placeholder:"输入会话编号"}],
      ["itemId","评测项",{options:[["","全部评测项"],...Q.optionsForRules().slice(1)]}],
      ["reason","入选原因",{options:[["","全部原因"],"risk","random"]}],
      ["status","状态",{options:[["","全部状态"],"open","queued","checking","completed","failed","skipped"]}],
      ["reviewStatus","复核状态",{options:{"":"全部复核状态",confirm:"已确认",reject:"已驳回",supplement:"待补证"}}],
      ["from","起始时间",{type:"datetime-local"}]]);
    const list=await Q.ledger("/inspections",{...Q.filters("inspection"),runId:query.runId},["会话 / 结束时间","入选原因","评测状态","发现问题","操作"],r=>{
      const name=r.sessionId||r.sessionKey||r.inspectionId;
      const open=r.inspectionId?jump(name,"inspection",{inspectionId:r.inspectionId}):mono(name);
      const purpose=({business:"业务",acceptance:"验收",shadow:"影子"})[r.trafficPurpose]||"未标注";
      return [pair(open,asTime(r.endedAt)+" · "+purpose+(r.excluded?"（不计入统计）":"")),row(...arr(r.reasons).map(v=>badge(v))),badge(r.status),
        r.findingCount??arr(r.findings).length,r.inspectionId?jump("查看详情","inspection",{inspectionId:r.inspectionId}):small("等待会话结束")];
    },"暂无匹配的会话");
    const stats=list.data.summary||list.data.stats||{};
    const p=ctx.policy.inspection||{};
    return stack(summary([["生效标准",settings.activeVersion||"未发布"],["风险会话",stats.risk??stats.riskCount??"—"],
      ["随机抽样",stats.random??stats.randomCount??"—","抽样比例 "+pct(p.sampleBps)],["深检会话",stats.completed??stats.inspected??stats.inspectedCount??"—"]]),
      !settings.activeVersion?row(note("尚未发布业务标准。请核对草稿，发布后即可按标准评测。"),jump("起草标准","inspection",{standards:1})):null,
      panel("",f),panel("会话记录",
        small((list.data.decisionPurpose==="acceptance"?"隔离验收":"业务巡检")+" · 纳入统计 "+(stats.sessions??"—")+" 场 · 其他来源 "+(list.data.excluded??"—")+" 场"),
        list,evidence("抽样统计与分母",Object.keys(stats).length?stats:null)));
  };
})();
