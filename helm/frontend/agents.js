(() => {
  "use strict";
  const $=id=>document.getElementById(id), query=new URLSearchParams(location.search), aid=query.get("agent");
  const endpoint="/agents", agentPath=endpoint+"/"+encodeURIComponent(aid||"");
  const access=AgentPicker.access;
  const mayEdit=()=>access.can("edit",aid),mayDebug=()=>access.can("debug",aid);
  const request=async(path,method="GET",data)=>{
    try{return await ModelUIRequest(path,{method,...(data?{headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{})});}
    catch(error){
      if((method!=="GET"||error.status===401)&&access.denied(error))applyPermissions();
      throw error;
    }
  };
  const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const error=(id,msg)=>{const n=$(id);n.hidden=false;n.textContent=msg;};
  let agent,chosenLibraries=new Set(),chosenTools=new Set(),chosenFlows=new Set(),chosenPreprocessors=new Set();
  let dirty=false,busy=false,session=null,sessionTicket=0,poll=null,lastState="",createId=null,pendingSessionId=null;
  let preprocessorError="";
  const chatDrafts=new Map(),sending=new Set();
  let turnRunning=false;
  function updateSend(){
    const input=$("chat-input");
    $("chat-save-hint").hidden=!dirty||input.disabled;
    $("send-shortcut").hidden=dirty||input.disabled;
    $("send-turn").disabled=!mayDebug()||!session||input.disabled||!$("chat-load").hidden||dirty||busy||turnRunning||sending.has(session);
  }
  const flag=()=>{dirty=true;updateSend();$("config-status").textContent="尚未保存。保存后更新当前主图和后续调试，线上版本不变。";};
  const persona=createAgentPersona(flag);
  function applyPermissions(){
    access.describe(aid);
    $("new-agent").disabled=!access.can("edit");
    $("open-template").disabled=!access.template();
    if(!aid)return;
    const edit=mayEdit(), debug=mayDebug();
    $("save-agent").disabled=$("sync-agent").disabled=busy||!edit;
    $("template-canvas").hidden=!access.template();
    $("ag-name").readOnly=$("ag-opening").readOnly=!edit;
    for(const input of document.querySelectorAll("#persona-sections textarea"))input.readOnly=!edit;
    for(const button of document.querySelectorAll("#persona-chips button,#persona-templates,#persona-template-apply,#agent-sources input"))button.disabled=!edit;
    if(!edit){
      $("persona-expand").lastElementChild.textContent="全屏查看";
      for(const control of document.querySelectorAll(".ag-remove,.ag-bindings select[aria-label^='选择'],.ag-preprocessor-choice input"))control.disabled=true;
    }
    if(!debug){
      $("new-session").disabled=$("chat-input").disabled=$("send-turn").disabled=true;
      $("message-form").hidden=true;
    }
    updateSend();
  }
  $("persona-fullscreen").addEventListener("close",()=>{
    if(!mayEdit())$("persona-expand").lastElementChild.textContent="全屏查看";
  });
  const localLink=id=>"./?workflow="+encodeURIComponent(id);
  function link(text,href,cls){const a=el("a",text,cls);a.href=href;return a;}
  function evidenceLink(text,href){
    const a=link(text+" ↗",href);
    a.target="_blank";a.rel="noopener";
    a.setAttribute("aria-label",text+"（新标签页）");
    return a;
  }
  function loadNotice(id,message="",retry){
    const host=$(id);
    host.hidden=!message;
    host.replaceChildren(el("span",message));
    if(retry){
      const button=el("button","重新读取","ws-link");
      button.type="button";
      button.onclick=async()=>{
        button.disabled=true;
        await retry();
        if(document.activeElement===document.body)
          (host.querySelector("button")||$(id==="config-load"?"ag-name":"session-picker")).focus({preventScroll:true});
      };
      host.append(button);
    }
  }
  const catalogs = {};
  let pagedCatalog=false;
  async function loadCatalog(container) {
    if (container === "lib-choices") return (await request("/knowledge-bases")).items;
    if (container === "tool-choices") {
      const {items} = await request("/mcp/servers");
      return items.flatMap(s => s.tools.map(t => ({id:s.id+"/"+t.name, name:s.name+" / "+t.name})));
    }
    let cursor;
    const flows = [];
    do {
      const data = await ModelWorkspace.list({kind:container==="preprocessor-choices"?"general":null,limit:100,cursor});
      flows.push(...data.items);
      cursor = data.nextCursor;
    } while (cursor);
    return flows;
  }
  function resourcePicker(container, name, selected, editURL){
    if(pagedCatalog&&container!=="tool-choices")return AgentPicker.mount({area:$(container),name,selected,editURL,agent,flag});
    const options = () => container === "flow-choices"
      ? catalogs[container].filter(f => f.kind!=="general" && f.id!==agent.workflowId && f.id!==agent.templateId)
      : catalogs[container];
    const area=$(container), select=el("select"), list=el("ul",null,"ag-selected");
    select.setAttribute("aria-label","选择"+name);
    list.setAttribute("aria-label","已选"+name);
    function refresh(){
      const byId = new Map(options().map(item => [item.id, item.name]));
      select.replaceChildren(new Option("选择"+name+"…",""));
      for(const [id,label] of byId)if(!selected.has(id))select.add(new Option(label,id));
      select.disabled=!mayEdit()||select.options.length===1;
      if(!mayEdit())select.options[0].text="仅查看已绑定"+name;
      else if(select.disabled)select.options[0].text=byId.size?"已选择全部"+name:"暂无可选"+name;
      list.replaceChildren();
      for(const id of selected){
        const label=byId.get(id)||("已失效的"+name+" · "+id);
        const item=el("li"), actions=el("div",null,"ag-row-actions"), remove=el("button","删除","ag-remove");
        item.dataset.resourceId = id;
        if(byId.has(id)){
          const kind=container==="lib-choices"?"knowledge":container==="tool-choices"?"mcp":"workflows";
          const verb=access.can("edit",id.split("/")[0],kind)?"编辑":"查看";
          const edit = el("button", verb, "ag-edit");
          edit.type = "button";
          edit.setAttribute("aria-haspopup", "dialog");
          edit.setAttribute("aria-label", verb+label);
          edit.onclick = () => openAgentResourceEditor(edit, name, label, editURL(id), async () => {
            catalogs[container] = await loadCatalog(container);
            refresh();
            return list.querySelector('[data-resource-id="'+CSS.escape(id)+'"] button') || select;
          });
          actions.append(edit);
        }
        remove.type="button";remove.title="从当前 Agent 移除"+label;remove.setAttribute("aria-label","删除"+label+"绑定");
        remove.onclick=()=>{selected.delete(id);refresh();flag();select.focus();};
        if(mayEdit())actions.append(remove);
        item.append(el("span",label),actions);list.append(item);
      }
    }
    select.onchange=()=>{if(mayEdit()&&select.value){selected.add(select.value);refresh();flag();}};
    refresh();area.replaceChildren(select,list);
  }
  function renderPreprocessors(){
    if(pagedCatalog)return AgentPicker.mount({area:$("preprocessor-choices"),name:"前置工作流",selected:chosenPreprocessors,editURL:localLink,agent,flag});
    const area=$("preprocessor-choices"),rows=catalogs["preprocessor-choices"];
    if(!rows){
      const message=el("p",preprocessorError||"正在读取通用工作流…","ag-preprocessor-help");
      message.setAttribute("role","status");
      area.replaceChildren(message);
      if(preprocessorError){
        const retry=el("button","重新读取","ws-secondary");retry.type="button";
        retry.onclick=refreshPreprocessors;area.append(retry);
      }
      return;
    }
    const list=el("ul",null,"ag-selected");
    list.setAttribute("aria-label","可启用的前置工作流");
    const byId=new Set(rows.map(row=>row.id));
    const choices=[...rows,...[...chosenPreprocessors].filter(id=>!byId.has(id)).map(id=>({id,name:"已失效的前置工作流 · "+id}))];
    for(const row of choices){
      const item=el("li"),label=el("label",null,"ag-preprocessor-choice"),toggle=el("input"),text=el("span",row.name);
      item.dataset.resourceId=row.id;toggle.type="checkbox";toggle.checked=chosenPreprocessors.has(row.id);toggle.disabled=!mayEdit();
      toggle.setAttribute("aria-label",row.name);
      toggle.onchange=()=>{if(toggle.checked)chosenPreprocessors.add(row.id);else chosenPreprocessors.delete(row.id);flag();};
      if(row.outputKey)text.append(el("small","system."+row.outputKey));
      const fallback=FlowKit.builtInRecovery(row.id);
      if(fallback)text.append(el("small",fallback));
      label.append(toggle,text);item.append(label);
      if(byId.has(row.id)){
        const verb=access.can("edit",row.id,"workflows")?"编辑":"查看";
        const edit=el("button",verb,"ag-edit");edit.type="button";edit.setAttribute("aria-haspopup","dialog");
        edit.setAttribute("aria-label",verb+row.name);
        edit.onclick=()=>openAgentResourceEditor(edit,"通用工作流",row.name,localLink(row.id),async()=>{
          await refreshPreprocessors();
          return area.querySelector('[data-resource-id="'+CSS.escape(row.id)+'"] button')||$("preprocessor-section").querySelector("summary");
        });
        item.append(edit);
      }
      list.append(item);
    }
    area.replaceChildren(choices.length?list:el("p","还没有可启用的通用工作流。","ag-preprocessor-help"));
  }
  async function refreshPreprocessors(){
    preprocessorError="";
    renderPreprocessors();
    try{catalogs["preprocessor-choices"]=await loadCatalog("preprocessor-choices");}
    catch(e){delete catalogs["preprocessor-choices"];preprocessorError="无法读取通用工作流。"+e.message;}
    renderPreprocessors();
  }
  let revisionTicket=0;
  async function refreshSources(){
    if(!agent?.sources||busy)return;
    const n=++revisionTicket;
    try{
      const fresh=await request(agentPath);
      if(n!==revisionTicket||busy)return;
      if(fresh.revision!==agent.revision){
        error("config-status","其他位置已保存新配置，请先核对版本。当前草稿仍在。");return;
      }
      agent.sources=fresh.sources;
      AgentSourcePanel.render(agent,flag,true);
      applyPermissions();
    }catch(e){error("config-status","无法检查最新来源。"+e.message);}
  }
  window.addEventListener("focus",refreshSources);
  $("ag-resource-dialog").addEventListener("close",refreshSources);
  function renderConfig(a){
    revisionTicket++;AgentSourcePanel.render(a,flag);
    agent=a;dirty=false;const c=a.config;
    $("agent-quality").href="./quality.html?agent="+encodeURIComponent(a.id)+"&view=inspection";
    $("agent-versions").href="./quality.html?agent="+encodeURIComponent(a.id)+"&view=versions";
    $("agent-title").textContent=c.name;$("ag-name").value=c.name;persona.load(c);$("ag-opening").value=c.opening;
    chosenLibraries=new Set(c.libraries);chosenTools=new Set(c.tools);chosenFlows=new Set(c.flows.map(f=>f.workflowId));
    chosenPreprocessors=new Set(c.preprocessors||[]);
    $("agent-canvas").href=localLink(a.workflowId);$("template-canvas").href=localLink(a.templateId);
    $("config-version").textContent="配置 v"+a.revision+" · 主图 v"+a.workflowRevision+" · 模板 v"+a.templateRevision+(a.latestTemplateRevision!==a.templateRevision?"（可同步 v"+a.latestTemplateRevision+"）":"");
    resourcePicker("lib-choices","知识库",chosenLibraries,id=>"./knowledge.html?library="+encodeURIComponent(id));
    resourcePicker("tool-choices","MCP 工具",chosenTools,id=>{
      const split=id.indexOf("/");
      return "./mcp.html?"+new URLSearchParams({server:id.slice(0,split),tool:id.slice(split+1)});
    });
    resourcePicker("flow-choices","业务流程",chosenFlows,localLink);
    renderPreprocessors();
    if(a.appliedRevision!==a.workflowRevision)$("config-status").textContent="会话调试使用已保存的主图 v"+a.workflowRevision+"。";
  }
  function config(){
    const config={...agent.config};delete config.persona;delete config.personaModules;
    if(config.preprocessors||chosenPreprocessors.size)config.preprocessors=[...chosenPreprocessors];
    return {...config,...persona.payload(),name:$("ag-name").value,opening:$("ag-opening").value,
      libraries:[...chosenLibraries],tools:[...chosenTools],flows:[...chosenFlows].map(workflowId=>({workflowId}))};
  }
  async function save(sync){
    if(!mayEdit()||busy||!agent)return;
    const name=$("ag-name"),trigger=$(sync?"sync-agent":"save-agent");
    if(!name.value.trim()){
      error("config-status","请填写 Agent 名称。");
      name.setAttribute("aria-invalid","true");
      name.focus();
      return;
    }
    if($("persona-error").textContent){
      error("config-status",$("persona-error").textContent);
      $("persona-heading").focus();
      return;
    }
    busy=true;updateSend();$("config-side").inert=true;$("save-agent").disabled=$("sync-agent").disabled=true;
    try{
      const payload={revision:agent.revision,config:config()};
      if(sync){
        const fresh=await request(agentPath);
        if(fresh.revision!==agent.revision)throw Error("Agent 配置已有新修订，请重新载入后合并。");
        if(fresh.workflowRevision!==fresh.appliedRevision){
          if(!confirm("主画布有独立编辑。确认用当前配置和公共模板重新生成，替换主图修订 "+fresh.workflowRevision+"？"))return;
          payload.replaceWorkflowRevision=fresh.workflowRevision;
        }
      }
      async function review(){
        if(!agent.sources)return true;
        const preview=await request(agentPath+"/preview","POST",{...payload,sync});
        if(!await AgentSourcePanel.confirmPreview(agent,payload,preview,sync))return false;
        payload.previewKey=preview.previewKey;return true;
      }
      if(agent.sources&&(AgentSourcePanel.prepare(agent,payload)||sync||agent.workflowRevision!==agent.appliedRevision)&&!await review())return;
      let updated;
      try{updated=await request(agentPath+(sync?"/sync":""),sync?"POST":"PUT",payload);}
      catch(err){
        if(!sync || payload.replaceWorkflowRevision || err.code!=="AGENT_CANVAS_MERGE_CONFLICT")throw err;
        const head=await request(agentPath);
        if(head.revision!==agent.revision)throw err;
        if(!confirm(err.message+" 确认用公共模板替换主图修订 "+head.workflowRevision+"？"))throw err;
        payload.replaceWorkflowRevision=head.workflowRevision;
        if(!await review())return;
        updated=await request(agentPath+"/sync","POST",payload);
      }
      renderConfig(updated);if(session)await refreshChat();$("config-status").textContent=sync?"已同步公共模板。":"已保存配置并生成主工作流。";
    }catch(e){error("config-status",e.message);}finally{
      busy=false;applyPermissions();$("config-side").inert=false;
      if(document.activeElement===document.body)trigger.focus({preventScroll:true});
    }
  }
  function mobile(view){
    $("agent-editor").dataset.view=view;
    for(const choice of ["config","chat"])$("tab-"+choice).setAttribute("aria-selected",String(view===choice));
  }
  const traceCache=new Map();
  function traceData(id){
    if(!traceCache.has(id)){
      if(traceCache.size>=24)traceCache.delete(traceCache.keys().next().value);
      traceCache.set(id,(async()=>{
        const s=await request("/runs/"+id);
        const graph=new Map(s.graph.nodes.map(n=>[n.id,n]));
        const routed=new Set(s.graph.edges.filter(e=>e.route).map(e=>e.from));
        const selected=s.nodes.filter(record=>{
          const n=graph.get(record.nodeId);
          return n&&["succeeded","failed"].includes(record.state)&&(record.degraded===true||
            record.degraded==null&&ModelEvidence.isRecoveryNote(record.note)||
            n.config.agentRole||n.type==="flowReturn"||n.type==="api"||
            n.type==="variable"&&["session","message"].includes(n.config.scope)||!n.config.origin&&routed.has(n.id));
        }).map(record=>graph.get(record.nodeId));
        const entries=await Promise.all(selected.map(async n=>({node:n,detail:await request("/runs/"+id+"/nodes/"+encodeURIComponent(n.id))})));
        const flows=new Map();
        for(const edge of s.graph.edges){
          const target=graph.get(edge.to);
          if(edge.route?.kind==="intent"&&target?.type==="flowInput"&&!graph.get(edge.from)?.config.origin){
            flows.set(edge.route.intent,target);
          }
        }
        return {entries,flows,graph};
      })().catch(e=>{traceCache.delete(id);throw e;}));
    }
    return traceCache.get(id);
  }
  function flowName(name){return name?.replace(/^进入\s*·\s*/u,"");}
  function intentName(intent,flows){
    if(!intent)return "未取得结果";
    if(intent==="other")return "其他诉求或待澄清";
    return flowName(flows.get(intent)?.name)||"未匹配到已绑定的子流程";
  }
  function priorResult(output,plan,flows,graph){
    if(!plan.priorOutcome)return "本轮从当前信息开始判断";
    const records=output.session?.sceneHistory;
    const previous=Array.isArray(records)?records.at(-1):null;
    if(!previous||typeof previous.outcome!=="string"||previous.outcome!==plan.priorOutcome)return "";
    const flow=flows.get(previous.route),name=flowName(flow?.name);
    // 优先读上轮实际保存的返回文案，同名出口需按当时所走的子流程区分。
    const recorded=typeof previous.detail==="string"&&previous.detail.match(/(?:^|\n)\s*(?:决策结果|处理结论)\s*[：:]\s*([^\n]+)/u)?.[1]?.trim();
    if(recorded)return [name,recorded].filter(Boolean).join(" · ");
    if(!flow)return "";
    const ends=previous.outcome.split("+");
    const labels=[...graph.values()].filter(n=>n.type==="flowOutput"
      && n.config.origin?.workflowId===flow.config.origin?.workflowId
      && ends.includes(n.config.origin?.nodeId)).map(n=>n.name);
    return [name,...labels].join(" · ");
  }
  function routeSummary(entries,flows,graph){
    const choices=entries.filter(({node,detail})=>!node.config.origin&&detail.routing&&detail.output?.routeDecision);
    const choice=choices.find(({node})=>node.config.scope==="message"&&node.config.key==="routePlan")||choices[0];
    if(!choice)return null;
    const out=choice.detail.output,decision=out.routeDecision;
    const picked=decision.kind==="default"?"兜底答复":flowName(decision.targetName)||"进入下一步";
    const section=el("section",null,"ag-trace-line");
    section.setAttribute("aria-label","本轮分流");
    section.append(el("strong","实际分流 · "+picked));
    const intent=entries.find(({node})=>!node.config.origin&&node.config.agentRole==="intent")?.detail.output?.structured?.intent;
    if(out.system?.rewrite)section.append(el("div","多轮改写 · "+out.system.rewrite));
    if(intent)section.append(el("div","识别的诉求 · "+intentName(intent,flows)));
    const emotion=out.system?.emotion;
    if(emotion?.label){
      const labels={neutral:"平静",positive:"积极",anxious:"焦急",frustrated:"受挫",angry:"生气",sad:"难过",unknown:"未能判断"};
      const strengths={low:"低",medium:"中",high:"高"};
      const strength=strengths[emotion.intensity];
      section.append(el("div","本轮情绪 · "+(labels[emotion.label]||"未能判断")+(strength?"（强度"+strength+"）":"")));
    }
    const plan=out.message?.routePlan;
    if(plan){
      const previous=priorResult(out,plan,flows,graph);
      if(previous)section.append(el("div","前序处理 · "+previous));
    }
    const reason=decision.missingInput?.message||plan?.reason;
    if(reason)section.append(el("div","分流依据 · "+reason));
    return section;
  }
  async function traceDetails(turn,target){
    if(target.dataset.loaded)return;
    target.dataset.loaded="1";target.textContent="正在读取节点回执…";
    try{
      const {entries,flows,graph}=await traceData(turn.runId);
      target.replaceChildren();
      for(const {node,detail} of entries){
        const card=ModelEvidence.recovery(node.id,detail.output,node.name);
        if(card){
          card.append(evidenceLink("查看降级节点日志","./logs.html?runId="+turn.runId+"&nodeId="+encodeURIComponent(node.id)));
          target.append(card);
        }
      }
      const route=routeSummary(entries,flows,graph);
      if(route)target.append(route);
      for(const {node:n,detail:d} of entries){
        const out=d.output || {},line=el("div",null,"ag-trace-line");
        if(n.config.agentRole==="resources"){
          line.append(el("strong","知识召回 · "+(out.hits?.length||0)+" 条"));
          for(const h of out.hits||[]){
            const hit=el("div",h.title+" · "+(h.tags?.join("、")||"无内容标签")+" · "+h.score+" ");
            if(h.libraryId&&h.id){
              const source=link("查看来源 ↗","./knowledge.html"+ModelWorkspace.params({library:h.libraryId,chunk:h.id,chunkRevision:h.revision}),"ws-link");
              source.target="_blank";source.rel="noopener";source.dataset.chunkId=h.id;hit.append(source);
            }
            line.append(hit);
          }
        }else if(n.config.agentRole==="intent")line.append(el("strong","识别意图 · "+intentName(out.structured?.intent,flows)));
        else if(n.type==="flowReturn"&&n.config.systemKey){
          const key=n.config.systemKey;
          line.append(el("strong","前置工作流 · "+n.name));
          if(Object.hasOwn(out.system||{},key)){
            const variable=el("details");variable.append(el("summary","系统变量 · system."+key),el("pre",ModelEvidence.stringify(out.system[key])));line.append(variable);
          }
        }else if(n.type==="flowReturn")line.append(el("strong","业务流程 · "+n.name+" · 修订 "+(d.origin?.revision||"")));
        else if(n.type==="variable"){
          const {scope,key}=n.config,title=scope==="session"?"会话变量":"消息变量";
          const variable=el("details");variable.append(el("summary",title+" · "+scope+"."+key));
          if(scope==="session"){
            const writes=turn.sessionWrites?.[key],winner=Array.isArray(writes)&&writes.at(-1);
            const source=winner&&graph.get(winner);
            const label=turn.status!=="succeeded"||turn.outputs?.some(o=>o.terminal)?"未提交":
              !winner?"没有提交记录":winner===n.id?"已提交 · "+n.name:"已被覆盖 · 采用 "+(source?.name||winner);
            variable.append(el("div",label));
          }
          if(Object.hasOwn(out[scope]||{},key))variable.append(el("pre",ModelEvidence.stringify(out[scope][key])));
          line.append(variable);
        }
        else if(n.type==="api")line.append(el("strong",n.name+" · HTTP "+(out.apiCall?.status||d.node.error?.apiCall?.status||"未返回")));
        else if(!d.toolEvents?.length && !d.node.error&&!d.modelCall)continue;
        if(d.modelCall)line.append(ModelEvidence.summary(d.modelCall.request,d.modelCall));
        if(d.toolEvents?.length){
          const tools=el("details");tools.append(el("summary","MCP 调用参数与返回值"),el("pre",ModelEvidence.stringify(d.toolEvents)));line.append(tools);
        }
        if(d.node.error)line.append(el("div",d.node.error.message,"ag-error"));
        line.append(evidenceLink("节点详情","./logs.html?runId="+turn.runId+"&nodeId="+encodeURIComponent(n.id)));target.append(line);
      }
    }catch(e){target.textContent=e.message;delete target.dataset.loaded;}
  }
  function renderChat(s){
    turnRunning=s.turns.some(t=>!["succeeded","failed","cancelled"].includes(t.status));
    $("history-gap").hidden=!s.readOnly;
    $("message-form").hidden=!mayDebug()||Boolean(s.readOnly);
    $("chat-input").disabled=!mayDebug()||Boolean(s.readOnly);
    updateSend();
    const option=$("session-picker").selectedOptions[0];
    if(option&&option.value===s.id&&s.createdAt)option.textContent=sessionLabel(s);
    const list=$("chat-messages"),near=list.scrollHeight-list.scrollTop-list.clientHeight<60;
    const key=JSON.stringify(s);if(key===lastState)return turnRunning;lastState=key;
    const opened=new Set([...list.querySelectorAll("details[open]")].map(d=>d.dataset.id));list.replaceChildren();
    if(s.opening)list.append(el("div",s.opening,"ag-bubble"));
    for(const turn of s.turns){
      list.append(el("div",turn.question,"ag-bubble user"));
      const trace=el("details",null,"ag-trace");trace.dataset.id=turn.runId;trace.open=opened.has(turn.runId);
      const statuses={queued:"等待执行",running:"执行中",waiting_approval:"等待人工确认",succeeded:"生成完成",failed:"执行失败",cancelled:"已取消"};
      const degraded=turn.degradedCount>0?" · "+turn.degradedCount+" 处降级":turn.outputs?.some(o=>o.degradation)?" · 已降级":"";
      trace.append(el("summary",(statuses[turn.status]||turn.status)+degraded+" · 主图 v"+turn.workflowRevision));
      if(["succeeded","failed","cancelled"].includes(turn.status)){
        const body=el("div",null,"ag-trace-body");trace.append(body);
        trace.ontoggle=()=>{if(trace.open)void traceDetails(turn,body);};if(trace.open)void traceDetails(turn,body);
      }
      trace.append(evidenceLink("查看请求 · 运行日志","./logs.html?runId="+turn.runId));
      list.append(trace);
      if(turn.degradedCount||turn.error){
        const next=link(turn.degradedCount?"核对降级和业务回执 ↗":"查看失败节点 ↗","./logs.html?runId="+turn.runId,"ws-link");
        next.target="_blank";next.rel="noopener";list.append(next);
      }
      if(turn.outputs?.length){
        const text=turn.outputs.map(o=>o.text).join("\n"),bubble=el("div",text,"ag-bubble");
        list.append(bubble);
        if(text.length>240){
          bubble.classList.add("short-answer");
          const expand=el("button","展开完整答复","ws-link");
          expand.type="button";expand.onclick=()=>{expand.textContent=bubble.classList.toggle("short-answer")?"展开完整答复":"收起答复";};
          list.append(expand);
        }
      }
      else if(turn.error)list.append(el("div",turn.error.message||turn.error.code,"ag-error"));
      else if(!["succeeded","cancelled","failed"].includes(turn.status))list.append(el("p",turn.activeNodes?.length?turn.activeNodes.map(n=>n.name).join("、")+" · "+statuses[turn.status]:statuses[turn.status]||turn.status,"ws-muted"));
    }
    if(near||!s.turns.length)list.scrollTop=list.scrollHeight;
    return turnRunning;
  }
  async function refreshChat(){
    clearTimeout(poll);const ticket=++sessionTicket,id=session;if(!id)return;
    try{
      const s=await request(agentPath+"/sessions/"+id);if(ticket!==sessionTicket)return;
      loadNotice("chat-load");
      if(renderChat(s))poll=setTimeout(refreshChat,650);
    }catch(e){
      if(ticket!==sessionTicket)return;
      $("send-turn").disabled=true;
      loadNotice("chat-load","会话读取失败。"+e.message,refreshChat);
      poll=setTimeout(refreshChat,2000);
    }
  }
  async function selectSession(id){
    $("chat-input").disabled=$("send-turn").disabled=true;
    loadNotice("chat-load","正在读取会话…");
    updateSend();
    clearTimeout(poll);sessionTicket++;session=id;lastState="";
    $("chat-messages").replaceChildren();$("history-gap").hidden=true;
    $("message-form").hidden=!mayDebug();
    $("chat-input").removeAttribute("aria-invalid");
    $("chat-input").value=chatDrafts.get(id)?.text||"";$("chat-status").textContent="";
    const nav=new URL(location.href);
    nav.searchParams.set("agent",aid);nav.searchParams.set("session",id);
    history.replaceState(history.state,"",nav);$("session-picker").value=id;await refreshChat();
  }
  function sessionLabel(s){
    const stamp=s.createdAt?new Date(s.createdAt).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"}):"历史会话";
    return (s.readOnly?"只读 · ":"")+stamp+" · "+s.id.slice(0,4);
  }
  async function sessionList(preferred){
    const pick=$("session-picker");
    pick.disabled=$("new-session").disabled=true;
    loadNotice("chat-load","正在读取调试会话…");
    let data;
    try{data=await request(agentPath+"/sessions");}
    catch(e){
      loadNotice("chat-load","会话列表读取失败。"+e.message,()=>sessionList(preferred));
      return;
    }
    // 旧链接可能不在最近 50 项中。仅打开指定的会话，避免在另一会话误发。
    if(preferred&&!data.items.some(s=>s.id===preferred)){
      try{
        const older=await request(agentPath+"/sessions/"+encodeURIComponent(preferred));
        data.items.push(older);preferred=older.id;
      }catch(e){
        pick.disabled=false;$("new-session").disabled=!mayDebug();
        loadNotice("chat-load","未能读取指定会话。"+e.message,()=>sessionList(preferred));
        $("session-picker").replaceChildren(new Option("未找到指定会话",""));
        for(const s of data.items)$("session-picker").add(new Option(sessionLabel(s),s.id));
        $("session-picker").firstElementChild.disabled=true;
        return;
      }
    }
    loadNotice("chat-load");
    pick.disabled=!data.items.length;$("new-session").disabled=!mayDebug();
    pick.replaceChildren();
    for(const s of data.items)pick.add(new Option(sessionLabel(s),s.id));
    if(data.items.length)await selectSession(preferred||data.items[0].id);
    else if(mayDebug())await newSession();
    else loadNotice("chat-load","暂无可查看的会话。新建会话需要调试权限。");
  }
  async function newSession(){
    if(!mayDebug()||!agent||$("new-session").disabled)return;
    const fromButton=document.activeElement===$("new-session");
    clearTimeout(poll);sessionTicket++;
    $("session-picker").disabled=$("new-session").disabled=$("chat-input").disabled=$("send-turn").disabled=true;
    // 回执丢失时后端可能已建好会话，重试沿用原编号，明确成功后才开始下一笔。
    pendingSessionId??=crypto.randomUUID();
    try{
      const s=await request(agentPath+"/sessions","POST",{id:pendingSessionId});
      pendingSessionId=null;
      $("new-session").textContent="新会话";
      await sessionList(s.id);
    }catch(e){
      $("session-picker").disabled=!session;$("new-session").disabled=!mayDebug();
      $("new-session").textContent="重试新会话";
      error("chat-status",e.message+" 请点击「重试新会话」继续。");lastState="";await refreshChat();
    }finally{
      if(fromButton&&document.activeElement===document.body){
        const target=pendingSessionId?$("new-session"):$("chat-input");
        if(!target.disabled)target.focus({preventScroll:true});
      }
    }
  }
  async function send(e){
    e.preventDefault();if(!mayDebug()||!session||busy||$("send-turn").disabled)return;
    if(dirty){error("chat-status","请先保存配置，再调试新消息。");return;}
    const input=$("chat-input"),message=input.value.trim();
    if(!message){
      error("chat-status","请输入调试消息。");
      input.setAttribute("aria-invalid","true");
      input.focus();
      return;
    }
    if(sending.has(session))return;
    const current=session;
    let draft=chatDrafts.get(current);
    if(!draft||draft.text!==input.value){
      draft={text:input.value};
      chatDrafts.set(current,draft);
    }
    draft.pending??={id:crypto.randomUUID(),message};
    sending.add(current);
    $("send-turn").disabled=true;
    try{
      await request(agentPath+"/sessions/"+current+"/turns","POST",draft.pending);
      if(session===current)turnRunning=true;
    }catch(ex){
      if(session===current){
        if(ex.code==="SESSION_HISTORY_INCOMPLETE"){
          $("chat-input").disabled=true;
          $("chat-status").textContent="";
          await refreshChat();
        }else{
          error("chat-status",ex.message);
        }
      }
      return;
    }finally{
      sending.delete(current);
      if(session===current)updateSend();
    }
    // 一次回执只清理提交时的草稿。即使后来输入了相同文字，也属于新草稿。
    if(chatDrafts.get(current)===draft){
      chatDrafts.delete(current);
      if(session===current&&input.value===draft.text)input.value="";
    }
    if(session===current){$("chat-status").textContent="";await refreshChat();}
  }
  let ticket=0;
  let directory,creation;
  async function list(){
    const t=++ticket;
    try{
      const data=await request(endpoint+"?q="+encodeURIComponent($("agent-q").value));
      if(t===ticket)renderAgents(data);
    }catch(e){if(t===ticket)error("list-status",e.message);}
  }
  async function releaseCards(list){
    const cards=[...list.querySelectorAll(".ag-card[data-catalog-id]")];
    if(!cards.length||!pagedCatalog)return;
    const refs=new Map(cards.map(c=>[c.dataset.catalogId,c]));
    const short=v=>v?.slice(0,8);
    const response=await request("/overview/agents?ids="+encodeURIComponent([...refs.keys()].join(","))).catch(()=>null);
    const results=new Map((response?.items||[]).map(r=>[r.agentId,r]));
    for(const [id,card] of refs){
        if(!card.isConnected)continue;
        const r=results.get(id),state=card.querySelector(".ag-summary"),slot=card.parentNode.querySelector(".ag-summary-slot");
        if(!r){
          state.textContent="发布状态暂不可查";
          slot.textContent="请在配置详情重试";slot.removeAttribute("aria-hidden");continue;
        }
        const lines=[r.workflowId?"主图 v"+r.workflowRevision:"主图不可用",
          r.stableReleaseId?"稳定版 "+short(r.stableReleaseId):"未登记稳定版"];
        state.textContent=state.title=lines.join(" · ");
        const labels=[];
        if(r.candidateId)labels.push("生效 "+r.activeBps/100+"% · 曝光 "+r.exposureTotal+" 次");
        if(r.candidateId)labels.push((r.approvalId?r.approvalState==="approved"?"待生效 ":"待批 ":"实验 ")+short(r.candidateId)+
          (r.approvalId?" · 申请 "+r.targetBps/100+"%":""));
        if(r.latestPassed)labels.push("最近通过 "+short(r.latestPassed.candidateId)+(r.latestPassed.stale?"（已失效）":""));
        const info=el("details",null,"ag-card-info");
        const caption=el("summary","核对发布版本");
        if(r.candidateId)caption.append(el("span"," · 生效 "+r.activeBps/100+"%"+
          (r.approvalId?" · "+(r.approvalState==="approved"?"待生效 ":"待批 ")+r.targetBps/100+"%":"")));
        else if(r.latestPassed)caption.append(el("span",r.latestPassed.stale?" · 报告失效":" · 最近通过"));
        caption.title=labels.join(" · ");
        info.append(caption);
        for(const label of labels)info.append(el("small",label));
        for(const [label,ref] of [["Agent",r.agentId],["主图",r.workflowId],["稳定版",r.stableReleaseId],
          ["实验候选",r.candidateId],["当前申请",r.approvalId],["最近离线通过",r.latestPassed?.candidateId]])
          if(ref)info.append(el("small",label+" · "+ref));
        const url="./quality.html?"+new URLSearchParams({agent:r.agentId,view:"experiments",...(r.experimentId?{experimentId:r.experimentId}:{})});
        info.append(link("查看报告与候选差异",url,"ws-link"));
        slot.replaceWith(info);
    }
  }
  function renderAgents(data){
      $("list-status").hidden=true;
      const list=$("agents");list.replaceChildren();
      for(const a of data.items){
        const target="./agents.html?agent="+a.id;
        const card=link("",directory?directory.detail(target):target,"ag-card");
        card.dataset.catalogId=a.id;card.title=a.id;
        card.append(el("strong",a.name),el("small","配置 v"+a.revision+" · 模板 v"+a.templateRevision));const item=el("div",null,"ag-card-pair");
        if(directory)card.querySelector("strong").prepend(WorkspaceUI.glyph("llm"));
        if(a.path)card.append(el("small",a.path+" · "+a.id.slice(-8),"dir-meta"));
        const quality=link("巡检 ↗","./quality.html?agent="+encodeURIComponent(a.id)+"&view=inspection","ws-link");
        quality.target="_blank";quality.rel="noopener";quality.setAttribute("aria-label","巡检 "+a.name+"（新标签页）");
        item.append(card,quality);
        // 摘要异步到达或失败，不能把已经可点击的下一行向下推。
        if(pagedCatalog){
          card.append(el("small","正在读取发布状态…","ag-summary"));
          const reserved=el("div",null,"ag-summary-slot");
          reserved.setAttribute("aria-hidden","true");item.append(reserved);
        }
        list.append(item);
      }
      void releaseCards(list);
      if(!data.items.length)list.append(el("p",$("agent-q").value?"没有匹配的 Agent。":"还没有 Agent。新建后即可配置和调试。","ws-muted"));
  }
  async function loadEditor(){
    $("config-side").hidden=document.querySelector(".ag-section-nav").hidden=true;
    for(const id of ["agent-quality","agent-versions","agent-canvas","template-canvas"])$(id).hidden=true;
    $("save-agent").disabled=$("sync-agent").disabled=$("new-session").disabled=true;
    $("session-picker").disabled=$("chat-input").disabled=$("send-turn").disabled=true;
    updateSend();
    loadNotice("config-load","正在读取 Agent 配置…");
    loadNotice("chat-load","等待配置加载…");
    try{
      pagedCatalog=await AgentPicker.health;
      const resources=pagedCatalog?["tool-choices"]:["lib-choices","tool-choices","flow-choices"];
      const [a]=await Promise.all([request(agentPath),...resources.map(async key=>{
        catalogs[key]=await loadCatalog(key);
      })]);
      renderConfig(a);
      if(!pagedCatalog)void refreshPreprocessors();
    }catch(e){
      loadNotice("config-load","配置读取失败。"+e.message,loadEditor);
      loadNotice("chat-load","请先重新读取左侧配置。");
      return;
    }
    loadNotice("config-load");
    $("config-side").hidden=document.querySelector(".ag-section-nav").hidden=false;
    for(const id of ["agent-quality","agent-versions","agent-canvas","template-canvas"])$(id).hidden=false;
    applyPermissions();
    await sessionList(query.get("session"));
  }
  async function init(){
    if(!aid){
      pagedCatalog=await AgentPicker.health;
      applyPermissions();
      if(!pagedCatalog){list();return;}
      directory=DirectoryUI.management({kind:"agents",host:$("agents"),input:$("agent-q"),render:renderAgents});
      await directory.initial();return;
    }
    if(query.has("listPage"))document.querySelector('.ag-title-group a').href=DirectoryUI.back("agents",query,aid);
    $("agent-list-page").hidden=true;$("agent-editor").hidden=false;mobile("config");
    await loadEditor();
  }
  $("agent-q").oninput=()=>list();$("open-template").onclick=async()=>{try{const t=await request(endpoint+"/template","POST",{});location.href=localLink(t.id);}catch(e){error("list-status",e.message);}};
  const createDialog=$("agent-create"),createName=$("create-name");
  function creating(active){
    $("commit-create").disabled=active||!access.can("edit");
    $("commit-create").textContent=active?"创建中…":"创建并配置";
    createName.readOnly=active;
    if(creation)creation.box.inert=active;
    $("create-form").setAttribute("aria-busy",String(active));
    $("create-pending").hidden=!active;
  }
  $("new-agent").onclick=()=>{
    creation?.box.remove();
    creation=directory?DirectoryUI.creation("agents",directory.category):null;
    if(creation)createName.closest("label").after(creation.box);
    createId=crypto.randomUUID();creating(false);$("create-error").textContent="";
    createName.value="";createName.removeAttribute("aria-invalid");createDialog.showModal();createName.focus();
  };
  createName.oninput=()=>{createName.removeAttribute("aria-invalid");$("create-error").textContent="";};
  $("dismiss-create").onclick=()=>createDialog.close();
  $("create-form").onsubmit=async e=>{
    e.preventDefault();
    if(!access.can("edit")||$("commit-create").disabled||!createDialog.open)return;
    const id=createId,name=createName.value;
    if(!name.trim()){
      error("create-error","请填写 Agent 名称。");createName.setAttribute("aria-invalid","true");createName.focus();return;
    }
    const current=()=>createDialog.open&&createId===id;
    $("create-error").textContent="";creating(true);
    try{
      const a=await request(endpoint,"POST",{id,...creation?.read(),config:{name,persona:"你是一位服务助手。请结合本轮资料回答用户。",opening:"你好，有什么可以帮你？"}});
      // 已关闭或重开表单时只刷新目录，旧回执不能夺走另一份草稿。
      if(!current()){
        WorkspaceUI.toast("已创建 "+a.config.name);
        if(directory)void directory.refresh();else void list();
        return;
      }
      const url="./agents.html?agent="+a.id;location.href=directory?directory.detail(url):url;
    }catch(ex){
      if(!current()){WorkspaceUI.toast("请核对上一次创建结果。"+ex.message);return;}
      error("create-error",ex.message);createName.focus();
    }finally{if(current())creating(false);}
  };
  $("ag-name").oninput=()=>{$("ag-name").removeAttribute("aria-invalid");flag();};
  $("ag-opening").oninput=flag;
  $("chat-input").oninput=e=>{
    if(!session)return;
    if(e.target.hasAttribute("aria-invalid")){
      e.target.removeAttribute("aria-invalid");
      $("chat-status").textContent="";
    }
    if(e.target.value.trim())chatDrafts.set(session,{text:e.target.value});
    else chatDrafts.delete(session);
  };
  $("save-agent").onclick=()=>save(false);$("sync-agent").onclick=()=>save(true);
  $("message-form").onsubmit=send;$("new-session").onclick=newSession;$("session-picker").onchange=e=>selectSession(e.target.value);
  $("tab-config").onclick=()=>mobile("config");$("tab-chat").onclick=()=>mobile("chat");
  window.addEventListener("pagehide",()=>{sessionTicket++;clearTimeout(poll);});
  window.addEventListener("beforeunload",event=>{
    if(!dirty&&!chatDrafts.size)return;
    event.preventDefault();
    event.returnValue=true;
  });
  init().catch(e=>error("list-status",e.message));
})();
