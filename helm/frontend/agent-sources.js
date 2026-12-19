(() => {
  "use strict";
  const {el,action}=WorkspaceUI;
  const panel=el("details","ag-sources");
  panel.id="agent-sources";panel.hidden=true;
  document.getElementById("preprocessor-section").before(panel);
  const summary=el("summary"),body=el("div","ag-source-items"),selected=new Map();
  panel.append(summary,body);
  // 旧主图可能缺少同一修订的工具设置，只有显式勾选后才随主图预览提交。
  const policyOnly=s=>s.policyUpdateAvailable===true&&s.revision===s.latestRevision;
  const canUpdate=s=>s.latestRevision&&(s.revision!==s.latestRevision||policyOnly(s));
  function render(agent,changed,readBack=false){
    if(!Array.isArray(agent.sources)){panel.hidden=true;return;}
    if(!readBack)selected.clear();
    const updates=agent.sources.filter(canUpdate);
    const missing=agent.sources.filter(s=>!s.latestRevision);
    panel.hidden=agent.sources.length===0;
    summary.textContent="来源版本 · "+agent.sources.length+" 项"+(updates.length?" · "+updates.length+" 项可更新":"")+(missing.length?" · "+missing.length+" 项来源已失效":"");
    if(!readBack)panel.open=!!updates.length||!!missing.length;
    body.replaceChildren(el("p","ag-preprocessor-help","勾选要更新的来源，点击「保存并生成」预览差异。未勾选的来源保留原设置。"));
    if(updates.some(policyOnly))body.append(el("p","ag-preprocessor-help","部分来源版本未变，但主图尚未采用其中的工具调用设置。可单独勾选补入。"));
    for(const s of agent.sources){
      const line=el("div","ag-source-line");
      const label=(s.general?"前置":"业务")+" · "+(s.latestName||s.name||s.id);
      line.title=s.id;
      const version=s.revision?"v"+s.revision:"原版缺失";
      if(updates.includes(s)){
        const check=el("input"),choice=el("label","ag-preprocessor-choice");
        check.type="checkbox";check.checked=selected.get(s.id)===s.latestRevision;
        if(!check.checked)selected.delete(s.id);
        check.onchange=()=>{if(check.checked)selected.set(s.id,s.latestRevision);else selected.delete(s.id);changed();};
        const change=policyOnly(s)?" · 补入工具调用设置":" → v"+s.latestRevision;
        choice.append(check,el("span","",label+"　"+version+change));line.append(choice);
      }else{
        selected.delete(s.id);
        line.append(el("span","",label+"　"+version+(s.latestRevision?"":" · 来源不可用，请先换绑或解除绑定")));
      }
      body.append(line);
    }
  }
  function changes(agent,config){
    const prior=agent.config,diffs=[];
    for(const [key,name] of [["name","名称"],["opening","开场白"],["persona","人设"],["personaModules","人设模块"]]){
      if(key in config&&JSON.stringify(prior[key])!==JSON.stringify(config[key]))diffs.push("更新"+name);
    }
    for(const [key,name] of [["tools","工具"],["libraries","知识库"],["flows","业务流程"],["preprocessors","前置工作流"]]){
      const keys=o=>new Set((o[key]||[]).map(x=>x.workflowId||x));
      const old=keys(prior),next=keys(config);
      for(const id of old)if(!next.has(id))diffs.push("解除"+name+"绑定 · "+(agent.sources.find(s=>s.id===id)?.name||id));
      for(const id of next)if(!old.has(id))diffs.push("绑定"+name+" · "+id);
    }
    return diffs;
  }
  function prepare(agent,payload){
    const bound=new Set([...(payload.config.preprocessors||[]),...payload.config.flows.map(x=>x.workflowId)]);
    const entries=agent.sources.filter(s=>bound.has(s.id)&&canUpdate(s)&&selected.get(s.id)===s.latestRevision)
      .map(s=>[s.id,s.latestRevision]);
    if(entries.length)payload.adoptSources=Object.fromEntries(entries);
    return entries.length>0||agent.sources.some(s=>!bound.has(s.id));
  }
  async function confirmPreview(agent,payload,preview,sync){
    const box=el("dialog","ws-dialog ag-preview");
    box.setAttribute("aria-labelledby","ag-preview-title");
    const title=el("h2","",sync?"同步公共模板":"确认主图变更");title.id="ag-preview-title";
    const summary=el("p","","主图 v"+preview.workflowRevision+" · 模板 v"+preview.templateRevision+" · "+preview.nodes+" 个节点 · "+preview.edges+" 条连线");
    const list=el("ul","ag-change-list"),actions=el("div","dialog-actions");
    const texts=changes(agent,payload.config);
    const adopted=agent.sources.filter(s=>payload.adoptSources?.[s.id]);
    for(const s of adopted){
      const name=s.latestName||s.name||s.id;
      texts.push(policyOnly(s)?"补入工具调用设置 · "+name+"　v"+s.revision
        :"采用 "+name+"　v"+s.revision+" → v"+s.latestRevision);
    }
    if(adopted.some(policyOnly))texts.push("保留来源修订号，补入来源中已配置的工具调用模式、备用模型或工具执行要求。启用备用模型时，原始请求可能发给它，请核对授权和费用。");
    if(sync&&agent.templateRevision!==preview.templateRevision)texts.push("模板 v"+agent.templateRevision+" → v"+preview.templateRevision);
    if(agent.workflowRevision!==agent.appliedRevision)texts.push(preview.replace?"将覆盖主图的独立编辑":"主图有独立编辑，请核对合并后的差异");
    for(const line of [...texts,...preview.changes])list.append(el("li","",line));
    if(!list.children.length)list.append(el("li","","主图没有变化"));
    const cancel=action("取消","ws-secondary",()=>box.close("cancel"));
    const ok=action("确认并生成","ws-primary",()=>box.close("confirm"));
    actions.append(cancel,ok);
    box.append(title,summary,list,el("p","ws-muted","只更新当前 Agent 的调试配置，不更新其他 Agent、历史请求或线上发布版本。"),actions);
    document.body.append(box);
    return new Promise(resolve=>{
      box.onclose=()=>{box.remove();resolve(box.returnValue==="confirm");};
      box.showModal();cancel.focus();
    });
  }
  window.AgentSourcePanel={render,prepare,confirmPreview};
})();
