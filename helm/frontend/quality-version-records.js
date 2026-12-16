(() => {
  "use strict";
  const Q=Quality;
  const {arr,asTime,badge,box,button,details,el,facts,id,jump,label,mono,note,pair,pct,row,short,small,stack,table}=Q;
  const resourceNames={workflow:"业务工作流",api:"API 接口",knowledge:"共享知识库",mcp:"MCP 工具",python:"Python 函数",
    agent:"Agent 配置",model:"大模型",node:"工作流节点",edge:"流程连线",function:"Python 函数",tool:"工具",
    prompt:"提示词",ruleEdge:"规则边",intentEdge:"意图边",persona:"人设"};
  const fieldNames={instruction:"系统提示词",config:"节点配置",template:"提示模板",inputOrder:"输入顺序",
    outputOrder:"输出顺序",edge:"连线",opening:"开场白",libraries:"知识库",persona:"人设",personaModules:"人设模块"};
  const kind=code=>resourceNames[code]||label(code);
  const known=v=>v??"未知";
  const applied=e=>e.activeBps==null?"流量未知":e.activeBps===0?"当前流量 0%":"已生效 "+pct(e.activeBps);
  const state=(key,fallback)=>key?badge(key):badge("unknown",fallback||"状态未知");
  const owning=(ctx,experiment)=>experiment?.experimentId&&ctx.detail.occupying?.experimentId===experiment.experimentId;
  function more(view,count,current,filter){
    if(!(count>current))return null;
    const target={};
    for(const key of ["candidateId","candidateReleaseId","baselineReleaseId","releaseId"]){
      if(filter?.[key])target[key]=filter[key];
    }
    return row(small("最近 "+current+" 条，共 "+count+" 条"),jump("查看全部",view,target));
  }
  function verdict(gate){
    if(!gate)return badge("pending","未出报告");
    if(gate.stale)return badge("stale","报告已失效");
    if(gate.eligible===true&&gate.decision==="pass")return badge("pass","可申请实验");
    if(gate.decision==="pass")return badge("review","通过 · 不可提审");
    return state(gate.decision);
  }
  function scoreEvidence(ctx,b){
    const gate=b.gate;
    const target=stack(),section=details("逐项评测结果",target);
    let loading=false,loaded=false;
    async function read(){
      if(loading||loaded||!section.open||ctx.generation!==Q.state.generation)return;
      loading=true;target.replaceChildren(small("读取评测项…"));
      try{
        const data=Q.scopeCheck(await ctx.api.get("/gates/"+id(gate.gateId)));
        if(ctx.generation!==Q.state.generation)return;
        const version=ctx.detail.version;
        const mismatch=b.impactId?data.impactId!==b.impactId||data.releaseId!==version.releaseId:
          data.candidateId&&data.candidateId!==version.candidateId;
        if(data.gateId!==gate.gateId||data.batchId!==b.batchId||mismatch)
          throw Error("报告与当前版本不匹配，请刷新后重试。");
        target.replaceChildren(table(["评测项","通过 / 适用","失败","未验证","判定"],arr(data.checks).map(c=>[
          pair(c.title||c.itemId||"未记录",({must:"必过项",observe:"仅观察",threshold:"阈值"})[c.mode]),
          known(c.passed)+" / "+known(c.applicable),known(c.failed),known(c.unknown),state(c.status)
        ]),"该报告没有逐项评测记录"));
        loaded=true;
      }catch(e){
        if(e.name!=="AbortError")target.replaceChildren(note(e.status===403?"没有查看该报告的权限。":e.message,"warn"),
          button("重新读取",read,"ws-link"));
      }finally{loading=false;}
    }
    section.ontoggle=read;
    return section;
  }
  function batches(ctx){
    const d=ctx.detail,items=arr(d.batches);
    if(!items.length)return note("还没有回归批次。创建回归后，可在这里检查样本、变更覆盖和逐项评测结果。");
    return stack(more("replay",d.batchCount,items.length,d.batchFilter),...items.map((b,index)=>{
      const g=b.gate;
      const body=box("vr-record",box("vr-spread",row(el("h3","",index?"回归批次":"最新回归"),state(b.status),g?verdict(g):null),
        jump("查看样本","replay",{batchId:b.batchId})),
        small(asTime(b.createdAt)+" · "+known(b.acceptedCount)+" 条样本 · 评测标准 v"+known(b.targetStandardVersion)),
        row(small("批次"),mono(b.batchId)));
      body.dataset.versionBatch=b.batchId;
      if(b.impactId)body.append(note("该批次验证共享知识变更对本版的影响，知识须统一发布。"));
      if(g){
        body.append(row(jump("准入报告 "+short(g.gateId),"gates",{gateId:g.gateId,batchId:b.batchId}),
          small("覆盖 "+known(g.coverageCount)+" / "+known(g.changeCount)+" 项变更")));
        if(g.staleReason||g.reason)body.append(note(g.staleReason||g.reason,g.eligible?"":"warn"));
        const changes=arr(g.changeCoverage||b.changeCoverage);
        if(changes.length){
          body.append(table(["变更项","节点 / 连线","回归证据"],changes.map(c=>[
            pair(kind(c.objectKind),fieldNames[c.fieldPath]||c.fieldPath),mono(c.edgeId||c.nodeId||"—"),
            c.configurationOnly?badge("draft","仅配置核验"):c.covered===true?badge("pass","已覆盖"):
              c.covered===false?badge("blocked","缺少覆盖"):badge("unknown","未知")
          ])));
          if(g.changeCount>changes.length)body.append(small("仅展示前 "+changes.length+" 项，其余请查看准入报告。"));
        }
        if(g.gateId)body.append(scoreEvidence(ctx,b));
        if(g.reportDigest)body.append(details("报告摘要",mono(g.reportDigest)));
      }
      return body;
    }));
  }
  function approval(e,a){
    const checked=a.reportVerified===true;
    const report=a.reportSummary;
    const status=a.status==="approved"&&e.pendingApproval?.approvalId===a.approvalId?"pending_effect":
      a.status==="pending"?"waiting_approval":a.status;
    const block=box("vr-approval",box("vr-spread",row(state(status),el("strong","",pct(a.fromBps)+" → "+pct(a.targetBps))),
      jump("查看审批","experiments",{experimentId:e.experimentId,approvalId:a.approvalId})),
      small(asTime(a.createdAt)+" · 审批 "+short(a.approvalId)),
      row(el("strong","","审批时冻结的报告"),checked?badge("pass","摘要已核实"):
        badge("unknown",a.reportVerified===false?"无法核实":"未知")));
    block.dataset.versionApproval=a.approvalId;
    if(checked&&report){
      const gate=report.kind==="gate";
      block.append(row(small(gate?"准入报告":"阶段报告"),state(report.decision),
        small(known(report.checkCount)+" 项检查"),small(asTime(report.createdAt))));
    }
    block.append(facts([["报告 ID",mono(known(a.reportId))],["冻结摘要",mono(known(a.reportDigest))]]));
    return block;
  }
  function traffic(ctx){
    const d=ctx.detail,items=arr(d.experiments);
    if(!items.length)return note("该版本还没有实验和审批记录。");
    return stack(more("experiments",d.experimentCount,items.length,d.experimentFilter),...items.map(e=>{
      const live=owning(ctx,e);
      const current=live?d.occupying:e;
      const history=arr(e.approvals).slice();
      if(current.pendingApproval&&!history.some(a=>a.approvalId===current.pendingApproval.approvalId))
        history.unshift(current.pendingApproval);
      const card=box("vr-record",box("vr-spread",row(el("h3","","实验 "+short(e.experimentId)),
        state(Q.experimentStatus(current))),jump("打开实验","experiments",{experimentId:e.experimentId})),
        row(small(asTime(e.createdAt)),small(e.baselineReleaseId===d.version.releaseId?"本版为稳定基线":"本版为实验候选")),
        live?row(badge("active","当前实验"),applied(current),
          current.pendingApproval?small((current.pendingApproval.status==="approved"?"待生效 ":"待审批 ")+pct(current.pendingApproval.targetBps)):null):
          small("历史实验"+(e.lastAppliedBps==null?"":" · 最后生效 "+pct(e.lastAppliedBps))),
        e.gateId?row(jump("首次提审报告 "+short(e.gateId),"gates",{gateId:e.gateId})):null,
        ...history.map(a=>approval(e,a)));
      card.dataset.versionExperiment=e.experimentId;
      if(!history.length)card.append(small("尚无审批记录"));
      return card;
    }));
  }
  function dependencies(ctx){
    const data=ctx.detail,m=data.manifest||{};
    const resources=arr(data.dependencies||m.dependencies);
    return stack(row(el("h3","","关联资源"),badge("draft",resources.length+" 项")),
      resources.some(x=>x.objectKind==="knowledge")?note("共享知识库使用当前已发布内容。恢复历史配置也会使用最新知识。"):null,
      table(["资源","标识","修订"],resources.map(r=>[kind(r.objectKind),mono(known(r.resourceId)),
        r.objectKind==="knowledge"?"共享最新":known(r.revision)]),"该版本没有记录独立资源"),
      details("版本指纹",facts([["版本摘要",mono(known(data.version.manifestDigest))],
        ["主图摘要",mono(known(m.graphDigest))],["配置摘要",mono(known(m.configDigest))],
        ["模型配置摘要",mono(known(m.profileDigest))]])));
  }
  Q.versionRecords={batches,traffic,dependencies,verdict,kind,applied};
})();
