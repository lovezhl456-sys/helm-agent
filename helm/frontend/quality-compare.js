(()=>{
  "use strict";
  const Q=Quality;
  const {arr,items,id,label,el,asTime,short,row,grid,stack,panel,small,note,mono,pair,
    table,details,button,select,scopeCheck}=Q;
  const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  function fields(release){
    const rows=new Map();
    for(const n of arr(release?.graph?.nodes)){
      const title=n.name+" · "+n.id;
      const key="node/"+n.id;
      const cfg=n.config||{};
      const {instruction,origin,...other}=cfg;
      rows.set(key,["节点",title,{name:n.name,type:n.type,...other}]);
      if(instruction!==undefined)rows.set(key+"/instruction",["系统提示词",title,instruction]);
      if(origin)rows.set(key+"/origin",["子流程",title,origin]);
    }
    for(const e of arr(release?.graph?.edges)){
      const {points,...rest}=e;
      rows.set("edge/"+e.id,["连线",e.from+" → "+e.to,rest]);
    }
    for(const d of arr(release?.manifest?.dependencies)){
      const key=d.objectKind+"/"+(d.resourceId||d.id);
      rows.set("dependency/"+key,[d.objectKind==="workflow"?"子流程修订":"资源",key,d]);
    }
    return rows;
  }
  function diff(left,right){
    const a=fields(left),b=fields(right),rows=[];
    for(const k of new Set([...a.keys(),...b.keys()])){
      const prior=a.get(k),next=b.get(k);
      if(equal(prior?.[2],next?.[2]))continue;
      const [type,title]=next||prior;
      const value=entry=>entry?el("pre","q-evidence",Q.str(entry[2])):small("无此项");
      rows.push([pair(type,title),value(prior),value(next)]);
    }
    return table(["变更位置","左侧内容","右侧内容"],rows,"两版留存的节点、连线、子流程和资源定义一致。");
  }
  function card(info){
    const {title,gate,release,side,candidate}=info;
    const evidence=gate.callSources?.[side];
    const contributions=evidence?Object.entries(evidence).map(([k,n])=>label(k)+" "+n+" 次").join(" · "):"无逐次调用来源";
    const checks=arr(side==="baseline"?gate.baseline:gate.checks);
    const author=candidate?.requestedBy||release.actor;
    const actor=author==="inspection"?"会话巡检自动发起":author==="local"?"本地操作者":author||"未记录";
    return panel(title,small((side==="baseline"?"登记人":"发起人")+" · "+actor+" · "+asTime(candidate?.requestedAt||release.createdAt)),
      row("发布版本",mono(release.releaseId)),
      candidate?row("候选编号",mono(candidate.candidateId)):null,
      row("准入报告",mono(gate.gateId)),
      small("目标标准 v"+gate.targetStandardVersion+" · 样本 "+(gate.sampleCount??"未知")+" 条 · "+contributions),
      table(["评测项","通过 / 适用","失败","无法验证"],checks.map(c=>[c.itemId,c.passed+" / "+c.applicable,c.failed,c.unknown])),
      details("覆盖范围与缺口",Q.coverageDetails(gate),Q.evidence("阻断样本",gate.blockingCases),
        Q.evidence("实际修订和依赖",release.manifest)),
      Q.external("打开本次回归 ↗",Q.url("replay",{batchId:gate.batchId})));
  }
  async function compare(ctx,overview,current){
    const currentGate=current?.gateId,last=overview.latestPassed,previous=overview.occupying?.gate;
    const choices=new Map();
    function add(item,prefix){
      if(item?.gateId&&!choices.has(item.gateId))
        choices.set(item.gateId,prefix+" "+short(item.candidateId)+" · 报告 "+short(item.gateId));
    }
    add(previous,"实验候选");add(last,"最近通过");add(current,"所选候选");
    const left=select("左侧版本","compareLeft","",[]),right=select("右侧版本","compareRight","",[]);
    const target=currentGate||last?.gateId||previous?.gateId;
    const host=stack();
    const read=async(gateId,baseline)=>{
      const gate=scopeCheck(await ctx.api.get("/gates/"+id(gateId)));
      const releaseId=baseline?gate.baselineReleaseId:gate.releaseId;
      const release=items(scopeCheck(await ctx.api.releases(releaseId))).find(g=>g.releaseId===releaseId);
      if(!release?.graph)throw Error("缺少对应的历史画布，无法核对变更。");
      const candidate=baseline?null:scopeCheck(await ctx.api.get("/candidates/"+id(gate.candidateId)));
      return {title:baseline?"本次稳定基线":choices.get(gateId),gate,release,candidate,side:baseline?"baseline":"candidate"};
    };
    let generation=0;
    async function render(){
      const t=++generation;
      const a=left.input.value,b=right.input.value;
      if(!b||a===b){host.replaceChildren(note("请选择两个不同的版本。"));return;}
      host.replaceChildren(small("正在核对历史发布物与完整批次…"));
      const [x,y]=await Promise.all([read(a||b,!a),read(b,false)]);
      if(t!==generation||ctx.generation!==Q.state.generation)return;
      const reasons=[];
      if(x.gate.targetStandardVersion!==y.gate.targetStandardVersion)reasons.push("采用的评测标准版本不同");
      if(x.gate.baselineReleaseId!==y.gate.baselineReleaseId)reasons.push("稳定基线不同");
      if(a&&(!x.gate.sampleDigest||!y.gate.sampleDigest))reasons.push("历史样本标识不完整");
      else if(a&&x.gate.sampleDigest!==y.gate.sampleDigest)reasons.push("两批样本不同");
      if(x.gate.knowledgeDigest!==y.gate.knowledgeDigest)reasons.push("知识快照不同");
      if([x,y].some(v=>v.gate.sampleCount===1))reasons.push("仅 1 条样本，不能推断总体效果");
      if([x,y].some(v=>v.gate.callSources?.[v.side]?.simulated>0))reasons.push("包含模拟调用，业务效果须核实真实回执");
      host.replaceChildren(note(reasons.length?"不能直接比较线上效果。"+reasons.join("。")+"。":"标准、稳定基线与样本均一致，可按评测项核对离线结果。",reasons.length?"warn":""),
        grid(card(x),card(y)),panel("逐项差异",diff(x.release,y.release)));
    }
    function refresh(){render().catch(Q.alertError);}
    const picker=await QualityApi.picker(ctx,"/replays","查找其他报告或候选",rows=>{
      const a=left.input.value,b=right.input.value||target;
      // 仅保留两个选择、常用版本及本页结果。
      for(const key of choices.keys())if(![a,b,currentGate,last?.gateId,previous?.gateId].includes(key))choices.delete(key);
      rows.forEach(r=>add(r,"候选"));
      const options=()=>[...choices].map(([value,name])=>new Option(name,value));
      left.input.replaceChildren(new Option("右侧报告使用的稳定基线",""),...options());left.input.value=a;
      right.input.replaceChildren(...options());right.input.value=b;
    });
    if(ctx.generation!==Q.state.generation)return;
    left.input.onchange=right.input.onchange=refresh;
    Q.edit("版本与准入对照",[picker,grid(left,right),host]);
    Q.fullScreen(true);
    await render();
  }
  Q.compareVersions=(overview,current,title)=>{
    if(!current?.gateId&&!overview?.latestPassed&&!overview?.occupying?.gate)return null;
    const ctx={...Q.state};
    return button(title||(current?"对比此报告":"对比候选版本"),()=>compare(ctx,overview,current));
  };
})();
