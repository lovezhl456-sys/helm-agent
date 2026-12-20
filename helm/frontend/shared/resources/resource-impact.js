(()=>{
  "use strict";
  if(!window.ModelUIRequest||!window.WorkspaceUI)return;
  const {el,action,link,time}=WorkspaceUI,request=ModelUIRequest;
  // 编辑器首次需要引用信息时才读取能力。失败后下一次可重试。
  let capability;
  function capabilities(){
    capability??=request("/health").then(x=>x.capabilities?.resourceImpact===true)
      .catch(error=>{capability=null;throw error;});
    return capability;
  }
  const get=(kind,id,page=1)=>request("/resource-impact/"+kind+"/"+id+"?page="+page);
  const stages={draft:"草稿",stable:"稳定版",experiment:"实验版",rollback:"回退基线"};
  const statuses={outdated:"待复验",unverified:"暂无验证记录",verified:"执行成功",failed:"最近一次未通过"};
  const canUse=()=>capabilities().catch(()=>false);
  function external(label,href){
    const a=link(label+" ↗",href,"ws-link");a.target="_blank";a.rel="noopener";return a;
  }
  function evidence(record,title="最近验证"){
    const box=el("div","ri-evidence"),e=record.latest;
    box.append(el("strong","",title+" · "+statuses[record.state]));
    if(e)box.append(el("p","",(record.state==="outdated"?"仅历史记录 · ":"")+e.method+" · "+time(e.at)+" · "+e.environment+" · "+(e.success?"成功":"未通过")),
      el("p","",e.result));
    if(record.state==="failed"&&record.lastSuccess)
      box.append(el("small","ws-muted","同修订上次成功 · "+time(record.lastSuccess.at)+" · "+record.lastSuccess.method));
    return box;
  }
  function mount(host,kind,id,label){
    if(!host)return;
    let slot=host.id==="kb-resource-impact"?host:host.parentElement.querySelector(".ri-mount");
    if(!slot){slot=el("span","ri-mount");host.after(slot);}
    slot.replaceChildren();slot.dataset.target=id||"";
    if(!id)return;
    canUse().then(enabled=>{
      if(!enabled||slot.dataset.target!==id)return;
      slot.append(action(label||"验证与引用","ws-link",()=>open(kind,id)));
    });
  }
  function overlay(title){
    const dialog=el("dialog","ws-dialog ri-dialog"),body=el("div","ri-body"),foot=el("footer","ri-footer");
    const close=action("关闭","ws-secondary",()=>dialog.close());
    const top=el("header","ri-header");
    top.append(el("h2","",title),close);dialog.setAttribute("aria-label",title);
    dialog.append(top,body,foot);document.body.append(dialog);
    dialog.addEventListener("close",()=>dialog.remove(),{once:true});
    dialog.showModal();
    return {dialog,body,foot,close};
  }
  function consequence(data,ref,operation){
    if(!data.available&&data.kind!=="functions")return "依赖不可用，修复后复验";
    if(data.kind==="knowledge")return "共享内容发布后同步生效";
    if(data.kind==="functions")return Number(ref.version)<data.version?"保持 v"+ref.version+"，可独立升级":"固定版本，发布新版不自动切换";
    if(operation==="删除服务")return "工具引用将失效，需先换绑";
    if(operation==="归档接口")return ref.lane==="draft"?"新运行将失效":"已固定修订，需核对回退可用性";
    if(data.kind==="models")return "端点或模型身份改变时须重新验证";
    if(data.kind==="mcp"&&operation==="更换端点")return "端点变动可能导致已固定的调用失效";
    if(ref.lane==="draft")return "新运行采用当前定义";
    if(ref.version&&String(ref.version)!==String(data.evidence.revision))return "保留原修订，等待独立升级";
    return "已固定修订，变更后需重新核对";
  }
  function reference(data,ref,operation){
    const row=el("div","ri-ref"),title=el("div","ri-ref-title"),meta=el("div","ri-ref-info"),actions=el("div","ri-ref-links");
    title.append(el("strong","",ref.agentName||ref.workflowName),el("span","ri-tag",stages[ref.lane]));
    if(ref.modelRole==="backup")title.append(el("span","ri-tag","备用模型"));
    meta.append(el("span","",ref.workflowName+" · r"+ref.workflowRevision+" / "+ref.nodeName+" · "+ref.nodeId),
      el("small","",(ref.indirect?"间接引用":"直接引用")+(ref.origin?" · 来源 r"+ref.origin.revision+" / "+ref.origin.nodeId:"")+
        (ref.version&&data.kind!=="models"?" · "+(data.kind==="functions"?"v":"r")+ref.version:"")+(ref.tool?" · "+ref.tool:"")),
      el("span","",consequence(data,ref,operation)));
    if(ref.agentId)actions.append(external("Agent","./agents.html?agent="+ref.agentId));
    actions.append(external(ref.lane==="draft"?"定位节点":"当前画布","./?"+new URLSearchParams({workflow:ref.workflowId,node:ref.nodeId})));
    if(ref.releaseId)actions.append(external("查看版本","./quality.html?"+new URLSearchParams({agent:ref.agentId,view:"traffic",releaseId:ref.releaseId,releases:"1"})));
    if(!operation&&data.kind==="functions"&&ref.lane==="stable"&&Number(ref.version)<data.version)
      actions.append(action("比较并升级","ws-link",()=>upgrade(data,ref)));
    row.append(title,meta,actions);return row;
  }
  async function upgrade(data,ref){
    const {body,foot}=overlay("为「"+ref.agentName+"」比较函数版本");
    const select=el("select"),comparison=el("div","ri-version"),status=el("p"),hint=el("p","",ref.workflowName+" / "+ref.nodeName+" · 仅为本 Agent 构建隔离候选。后续需回归并通过放量审批。");
    select.setAttribute("aria-label","目标函数版本");
    const run=el("input");run.type="text";run.placeholder="用于回归的历史请求 ID（可选）";run.setAttribute("aria-label","用于回归的历史请求 ID");
    let epoch=0,pending;
    const submit=action("创建升级任务","ws-primary",async()=>{
      const body={baseReleaseId:ref.releaseId,dependencySelection:{objectKind:"python",fieldPath:"functionVersion",nodeId:ref.nodeId,resourceId:data.id,after:Number(select.value)}};
      if(run.value.trim())body.cases=[{runId:run.value.trim()}];
      const payload=JSON.stringify(body);
      if(pending?.payload!==payload)pending={payload,key:crypto.randomUUID()};
      submit.disabled=select.disabled=run.disabled=true;status.textContent="正在创建隔离候选…";
      try{
        const result=await request("/quality/agents/"+ref.agentId+"/repairs",{method:"POST",headers:{"Content-Type":"application/json","Idempotency-Key":pending.key},body:payload});
        status.replaceChildren("升级任务已创建，现网版本保持不变。",external("查看回归与审批","./quality.html?"+new URLSearchParams({agent:ref.agentId,view:"repairs",repairId:result.repairId})));
      }catch(e){submit.disabled=select.disabled=run.disabled=false;status.textContent=e.message;}
    });
    async function compare(){
      const token=++epoch;submit.disabled=true;comparison.replaceChildren();status.textContent="正在读取版本…";
      try{
        const both=await Promise.all([ref.version,select.value].map(version=>request("/functions/"+data.id+"/versions/"+version)));
        if(epoch!==token)return;
        for(const f of both){
          const side=el("section");side.append(el("strong","","v"+f.version+" · "+time(f.publishedAt)),el("pre","",f.definition.code+
            "\n\n输入\n"+JSON.stringify(f.definition.inputSchema,null,2)+"\n\n输出\n"+JSON.stringify(f.definition.outputSchema,null,2)));
          comparison.append(side);
        }
        status.textContent="请核对输入输出字段和代码差异。";submit.disabled=false;
      }catch(e){if(token===epoch)status.textContent=e.message;}
    }
    body.append(hint,select,comparison,run,status);foot.append(submit);submit.disabled=true;
    try{
      const current=await request("/functions/"+data.id);
      for(const v of current.versions)if(v.version>Number(ref.version))select.add(new Option("目标 v"+v.version,v.version));
      if(!select.value)throw Error("当前没有可采用的新版。");
      select.onchange=compare;await compare();
    }catch(e){status.textContent=e.message;}
  }
  function toolPanel(data){
    const tools=el("div","ri-tools");
    for(const tool of data.tools){
      const item=el("details","ri-tool");
      item.append(el("summary","",tool.name+"　定义已登记 · 试调"+statuses[tool.trial.state]+" · 工作流"+statuses[tool.workflow.state]));
      item.append(evidence(tool.trial,"受控试调"),evidence(tool.workflow,"工作流实际调用"));
      if(tool.trialMode){
        const sandbox=tool.trialMode==="isolated",input=el("textarea"),notice=el("p"),confirm=el("input"),label=el("label");
        input.rows=4;input.value="{}";input.setAttribute("aria-label",tool.name+" 参数 JSON");
        confirm.type="checkbox";
        label.append(confirm,document.createTextNode("确认向"+(sandbox?"隔离服务":"已审核的只读工具")+"发送真实试调请求"+(sandbox?"，可能写入隔离数据":"")));
        const go=action("执行试调","ws-primary",async()=>{
          if(!confirm.checked)return;
          go.disabled=true;notice.textContent="正在试调…";
          try{
            const args=window.ModelUIParse(input.value);
            const result=await request("/resource-impact/mcp/"+data.id+"/trial",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
              revision:Number(data.evidence.revision),tool:tool.name,arguments:args,consent:true})});
            notice.textContent=(result.success?"试调成功":"工具返回错误")+" · "+result.summary+"\n"+result.blocks.map(b=>b.type+" · "+b.bytes+" B · "+b.digest).join("\n");
          }catch(e){notice.textContent=e.message;}
          finally{confirm.checked=false;go.disabled=true;}
        });
        go.disabled=true;confirm.onchange=()=>{go.disabled=!confirm.checked;};input.oninput=()=>{confirm.checked=false;go.disabled=true;};
        item.append(input,label,go,notice);
      }else item.append(el("p","","当前服务修订未获试调授权。仅允许已审核的只读工具或隔离环境。"));
      tools.append(item);
    }
    return tools;
  }
  function show(data,operation,body,pageTo){
    const refs=data.references,flags=el("div","ri-flags");
    body.replaceChildren();
    flags.append(el("strong","",data.name),el("span","ri-tag",data.available?"配置可用":"暂不可用"),el("span","",data.label+" · "+data.evidence.environment));
    body.append(flags,evidence(data.evidence));
    if(data.published)body.append(evidence(data.published,"最新发布版本的工作流调用"));
    if(data.tools&&!operation)body.append(toolPanel(data));
    const title=el("div","ri-ref-title ri-pages");
    title.append(el("h3","","可见引用 · "+refs.visibleTotal+" 处"));
    if(refs.pages>1){
      const prev=action("上一页","ws-link",()=>pageTo(refs.page-1,"prev")),next=action("下一页","ws-link",()=>pageTo(refs.page+1,"next"));
      prev.disabled=refs.page===1;next.disabled=refs.page===refs.pages;
      prev.dataset.page="prev";next.dataset.page="next";
      const page=el("span","",refs.page+" / "+refs.pages);
      page.setAttribute("role","status");
      title.append(prev,page,next);
    }
    body.append(title);
    if(refs.restricted||refs.incomplete)body.append(el("p","ri-warn","引用范围不完整。请有完整权限的管理员核对引用或先替换依赖，再重新预览。"));
    if(!refs.visibleTotal&&!refs.restricted&&!refs.incomplete)body.append(el("p","","当前草稿、稳定版、实验版及回退基线未发现引用。"));
    for(const ref of refs.items)body.append(reference(data,ref,operation));
  }
  async function open(kind,id,operation=""){
    const {dialog,body,foot,close}=overlay(operation?operation+" · 影响预览":"资源验证与引用");
    let epoch=0,reviewed;
    const confirm=action("继续"+operation,"ws-primary",async()=>{
      confirm.disabled=true;
      try{
        const current=await get(kind,id);
        if(current.references.fingerprint!==reviewed.references.fingerprint||current.evidence.revision!==reviewed.evidence.revision){
          await load(1);body.prepend(el("p","ri-warn","定义或引用已变化。请按最新范围重新确认。"));return;
        }
        dialog.close("confirmed");
      }catch(e){body.replaceChildren(el("p","ri-warn",e.message));}
    });
    async function load(page,focusPage){
      const token=++epoch;confirm.disabled=true;body.textContent="正在核对引用及使用版本…";
      try{
        const data=await get(kind,id,page);
        if(token!==epoch||!dialog.open)return;
        reviewed=data;show(data,operation,body,load);body.scrollTop=0;
        confirm.disabled=data.references.restricted||data.references.incomplete;
        if(focusPage){
          const pages=body.querySelector(".ri-pages");
          body.scrollTop=pages.getBoundingClientRect().top-body.getBoundingClientRect().top;
          const target=pages.querySelector('[data-page="'+focusPage+'"]:enabled')||pages.querySelector("button:enabled");
          (target||close).focus({preventScroll:true});
        }
      }catch(e){
        if(token!==epoch||!dialog.open)return;
        const retry=action("重新核对","ws-link",()=>load(page,focusPage));
        body.replaceChildren(el("p","ri-warn","未能确认引用范围。"+e.message),retry);
        if(focusPage)retry.focus();
      }
    }
    foot.append(action("刷新","ws-secondary",()=>load(1)));
    if(operation){close.textContent="取消";foot.append(confirm);}
    void load(1);
    return new Promise(resolve=>dialog.addEventListener("close",()=>resolve(dialog.returnValue==="confirmed"),{once:true}));
  }
  async function change(kind,id,operation){
    if(!id)return true;
    if(!await capabilities())return window.confirm("确认"+operation+"？当前服务无法核对引用范围，请先检查已有工作流。");
    if(!["删除服务","归档接口"].includes(operation)){
      const data=await get(kind,id),r=data.references;
      if(!r.visibleTotal&&!r.incomplete&&!r.restricted)return true;
    }
    return open(kind,id,operation);
  }
  document.addEventListener("knowledge-selected",e=>mount(document.getElementById("kb-resource-impact"),"knowledge",e.detail?.libraryId));
  window.ResourceImpact={mount,change,open,get,canUse};
})();
