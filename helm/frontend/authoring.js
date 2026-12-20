(function(){
  "use strict";
  const $=s=>document.querySelector(s),api=ModelWorkspace;
  function el(tag,text){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;}
  function choices(box,servers,refs,change,statusTool){
    box.replaceChildren();
    const entries=servers.flatMap(s=>s.tools.map(t=>({key:s.id+"/"+t.name,title:s.name+" / "+t.name,description:t.description,
      readOnly:t.annotations?.readOnlyHint===true})));
    for(const key of refs)if(!entries.some(t=>t.key===key))entries.push({key,title:"已移除 · "+key,description:"取消勾选可解除引用。"});
    if(!entries.length)box.append(el("p","尚无可用工具。"));
    for(const t of entries){
      const l=el("label"),input=el("input");l.className="tool-check";l.title=t.description||"";
      input.type="checkbox";input.value=t.key;input.checked=refs.includes(t.key);
      input.onchange=()=>{
        const value=checked(box);
        if(value.length>16){input.checked=false;input.setCustomValidity("最多选择 16 个工具。");input.reportValidity();input.setCustomValidity("");return;}
        // 绑定与执行要求冲突时，保持勾选状态与画布一致。
        if(change(value)===false)input.checked=refs.includes(input.value);
      };
      const onlyCheck=t.key===statusTool;
      if(onlyCheck){
        input.disabled=true;
        l.title="在执行规则中解除专用查询绑定。";
      }
      l.append(input,document.createTextNode(t.title+(onlyCheck?" · 仅查状态":t.readOnly?" · 只读声明":"")));box.append(l);
    }
  }
  const checked=box=>[...box.querySelectorAll("input:checked")].map(i=>i.value);
  async function nodeTools(box,refs,change,statusTool){
    const title=el("h3","MCP 工具"),list=el("div"),manage=el("a","配置工具服务 ↗");
    manage.href="./mcp.html";manage.target="_blank";manage.rel="noopener";box.append(title,list,manage);
    try{
      const servers=(await api.servers()).items;
      choices(list,servers,refs,change,statusTool);
      return servers;
    }catch(e){list.textContent=e.message;return [];}
  }
  function receipt(config,apply){
    const dialog=$("#receipt-dialog"),form=dialog.querySelector("form"),inputs=form.elements;
    const error=form.querySelector(".receipt-error"),note=form.querySelector('[role="status"]');
    const status=form.querySelector("fieldset"),saved=config.toolPolicy;
    inputs.valuePath.value=saved?.valuePath??"/content/0/text";
    inputs.checkStatus.checked=!!saved?.statusPath;
    inputs.statusPath.value=saved?.statusPath??"";
    inputs.expectedStatus.value=saved?.expectedStatus??"";
    const toggle=()=>{status.hidden=status.disabled=!inputs.checkStatus.checked;};
    toggle();
    inputs.checkStatus.onchange=toggle;
    error.textContent="";
    note.textContent=saved?.mode==="receipt"?"":"尚未保存";
    form.oninput=()=>{error.textContent="";note.textContent="尚未保存";};
    for(const close of dialog.querySelectorAll("[data-close]"))close.onclick=()=>dialog.close();
    form.onsubmit=event=>{
      event.preventDefault();
      const draft={mode:"receipt",valuePath:inputs.valuePath.value};
      for(const key of ["match","authorization","operation","lockReply"])
        if(saved?.[key])draft[key]=saved[key];
      if(inputs.checkStatus.checked){
        draft.statusPath=inputs.statusPath.value;
        draft.expectedStatus=inputs.expectedStatus.value;
      }
      try{
        FlowKit.normalizeToolPolicy(draft,config);
      }catch(e){
        error.textContent=e.message;
        inputs[e.field]?.focus();
        return;
      }
      dialog.close();
      apply(draft);
    };
    dialog.onclose=()=>{if(!dialog.open){form.reset();form.onsubmit=null;}};
    dialog.showModal();
  }
  function generator(apply,readOnly){
    const dlg=$("#generate-dialog"),form=$("#generate-form"),status=$("#generate-status"),result=$("#generate-result");
    let generation=0,dialogVersion=0,ready=false,candidate=null;
    function note(text,error=false){status.textContent=text;status.dataset.error=error;}
    function clear(){candidate=null;result.hidden=true;$("#preview-host").replaceChildren();}
    function invalidate(){generation++;clear();note("");$("#generate-submit").disabled=!ready;}
    form.oninput=invalidate;
    $("#open-generate").onclick=async()=>{
      if(readOnly())return;
      clear();ready=false;const version=++dialogVersion;generation++;dlg.showModal();note("正在加载模型与工具…");$("#generate-submit").disabled=true;
      try{
        const [health,servers]=await Promise.all([ModelUIRequest("/health"),api.servers()]);
        if(version!==dialogVersion||!dlg.open)return;
        const select=$("#generate-model");select.replaceChildren(...health.models.filter(m=>m.configured).map(m=>new Option(m.id,m.id)));
        if([...select.options].some(o=>o.value===health.defaultModel))select.value=health.defaultModel;
        choices($("#generate-choices"),servers.items,[],invalidate);
        if(!select.options.length)throw Error("请先在服务端 model.json 配置生成模型。");
        ready=true;note("");$("#generate-submit").disabled=false;
      }catch(e){if(version===dialogVersion)note(e.message,true);}
    };
    $("#generate-close").onclick=()=>dlg.close();
    dlg.addEventListener("close",()=>{generation++;dialogVersion++;ready=false;form.inert=false;clear();});
    form.onsubmit=async e=>{
      e.preventDefault();if(!ready||$("#generate-submit").disabled)return;const turn=++generation;clear();note("模型正在生成工作流…");$("#generate-submit").disabled=true;form.inert=true;
      try{
        const response=await api.generate({prompt:$("#generate-prompt").value,modelId:$("#generate-model").value,mcpTools:checked($("#generate-choices"))});
        if(turn!==generation||!dlg.open)return;
        candidate=FlowKit.validateGraph(response.graph);result.hidden=false;
        const preview=el("workflow-canvas");preview.readOnly=true;$("#preview-host").append(preview);preview.setGraph(candidate);
        requestAnimationFrame(()=>preview.fit());$("#generated-name").textContent=candidate.name;
        $("#generated-count").textContent=candidate.nodes.length+" 个节点 · "+candidate.edges.length+" 条连线";
        note("预览已就绪。");result.scrollIntoView({block:"nearest"});
      }catch(e){if(turn===generation){clear();note(e.message,true);}}
      finally{if(turn===generation){form.inert=false;$("#generate-submit").disabled=false;}}
    };
    $("#generate-apply").onclick=()=>{if(candidate&&!readOnly()&&apply(candidate))dlg.close();};
  }
  window.ModelAuthoring={nodeTools,receipt,generator};
})();
