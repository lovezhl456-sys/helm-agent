(function(){
  "use strict";
  const api=ModelWorkspace,{el,action}=WorkspaceUI,$=s=>document.querySelector(s);
  const access=ResourceForms.permissions("mcp");
  let items=[],selected=null,busy=false,dirty=false,toolsDirty=false,working,listError=null;
  let submissionId;
  const standard={type:"object",properties:{}};
  function message(text,error=false){$("#server-status").textContent=text;$("#server-status").dataset.error=error;}
  function focusField(control,block="nearest"){
    control.focus({preventScroll:true});
    control.scrollIntoView({block});
  }
  function toolForm(t={},open=true){
    const d=el("details"),sum=el("summary","",t.name||"新工具");d.open=open;d.append(sum);
    // 只读声明属于服务端返回的工具。更改端点或改名后需要重新发现，不能挪给另一项操作。
    if(t.annotations?.readOnlyHint===true&&[undefined,false].includes(t.annotations.destructiveHint)){
      d.dataset.readOnlyName=t.name;
      d.dataset.readOnlyEndpoint=$("#server-url").value.trim();
    }
    for(const [key,title,value] of [["name","工具名称",t.name||""],["description","用途说明",t.description||""],["schema","输入参数 · JSON Schema",JSON.stringify(t.inputSchema||standard,null,2)]]){
      const label=el("label","",title),input=el(key==="name"?"input":"textarea");input.dataset.key=key;input.value=value;
      if(key==="name")input.required=true;
      else input.rows=key==="schema"?5:2;
      if(key==="schema")input.className="schema-editor";
      label.append(input);d.append(label);
    }
    function describe(){
      const name=d.querySelector("[data-key=name]").value.trim()||"新工具";
      const desc=d.querySelector("[data-key=description]").value.trim();
      let count;
      try{
        const schema=JSON.parse(d.querySelector("[data-key=schema]").value);
        if(schema?.type==="object")count=Object.keys(schema.properties||{}).length;
      }catch{}
      sum.replaceChildren(name,el("small","ws-muted"," · "+(count==null?"请核对参数":count+" 个参数")+(desc?" · 已填用途":"")+
        (readOnly(d,name)?" · 服务声明只读":"")));
    }
    describe();d.addEventListener("input",describe);
    d.append(action("移除此工具定义","ws-link",()=>{
      const adjacent=d.nextElementSibling||d.previousElementSibling;
      d.remove();markToolsChanged();
      focusField(adjacent?.querySelector("summary")||$("#add-tool"));
    }));return d;
  }
  function readOnly(form,name){
    return form.dataset.readOnlyName===name&&form.dataset.readOnlyEndpoint===$("#server-url").value.trim();
  }
  function payload(withTools=true){
    const v={name:$("#server-name").value.trim(),endpoint:$("#server-url").value.trim(),tools:[]};
    if(!v.name)throw ResourceForms.invalid($("#server-name"),"请输入服务名称。");
    if(!v.endpoint)throw ResourceForms.invalid($("#server-url"),"请输入服务端点。");
    if(selected){v.id=selected.id;v.revision=selected.revision;}
    if($("#clear-token").checked||$("#server-token").value)v.token=$("#server-token").value;
    const names=new Set();
    if(withTools)for(const d of $("#definitions").children){
      const control=k=>d.querySelector('[data-key="'+k+'"]');
      const tool=control("name").value.trim();
      if(!/^[A-Za-z0-9_.-]{1,128}$/.test(tool))throw ResourceForms.invalid(control("name"),"工具名称限 1 至 128 位英文、数字、下划线、点或短横线。");
      if(names.has(tool))throw ResourceForms.invalid(control("name"),"工具名称重复，请更换。");
      names.add(tool);
      let schema;
      try{schema=ModelUIParse(control("schema").value);}catch(e){
        throw ResourceForms.invalid(control("schema"),e.code==="UNSAFE_INTEGER"?e.message:"请检查 "+tool+" 的 JSON Schema。");
      }
      if(schema?.type!=="object"||("properties" in schema&&(!schema.properties||typeof schema.properties!=="object"||Array.isArray(schema.properties)))||
         ("required" in schema&&(!Array.isArray(schema.required)||schema.required.some(k=>typeof k!=="string"))))
        throw ResourceForms.invalid(control("schema"),tool+" 的输入定义须为 object 类型，properties 为对象，required 为字段名数组。");
      const definition={name:tool,description:control("description").value,inputSchema:schema};
      if(readOnly(d,tool))definition.annotations={readOnlyHint:true};
      v.tools.push(definition);
    }
    return v;
  }
  function renderList(){
    const list=$("#servers"), term=$("#server-search").value.trim().toLowerCase();
    if(list.hasAttribute("aria-busy"))return;
    list.replaceChildren();
    if(listError){
      $("#server-count").textContent="读取失败";
      const issue=el("p","ws-muted",listError.message);
      issue.setAttribute("role","alert");
      list.append(issue,action("重试读取服务","ws-link",()=>{$("#server-search").focus();loadServers();}));
      return;
    }
    const groups=items.map(s=>{
      const isCurrent=selected?.id===s.id;
      const serviceName=isCurrent?$("#server-name").value:s.name;
      const endpoint=isCurrent?$("#server-url").value:s.endpoint;
      const tools=isCurrent ? [...$("#definitions").children].map(d=>({
        name:d.querySelector('[data-key=name]').value,
        description:d.querySelector('[data-key=description]').value,
        form:d
      })) : s.tools;
      const serviceMatches=[serviceName,endpoint].some(text=>text.toLowerCase().includes(term));
      const matches=[];
      if(term)for(const tool of tools){
        const name=tool.name.toLowerCase(), desc=(tool.description||"").toLowerCase();
        let rank;
        if(name===term)rank=0;
        else if(name.includes(term))rank=1;
        else if(desc.includes(term))rank=2;
        else if(serviceMatches)rank=3;
        else continue;
        matches.push({tool,rank});
      }
      matches.sort((a,b)=>a.rank-b.rank);
      const rank=Math.min(serviceMatches?1:Infinity,matches[0]?.rank??Infinity);
      return {s,serviceName,endpoint,tools,matches,rank};
    }).filter(group=>Number.isFinite(group.rank)).sort((a,b)=>a.rank-b.rank);
    const count=groups.length;
    $("#server-detached").hidden=!selected||groups.some(g=>g.s.id===selected.id);
    for(const {s,serviceName,endpoint,tools,matches} of groups){
      const b=action("","server-item",()=>choose(s));b.append(el("strong","",serviceName),el("small","",tools.length+" 个工具 · "+endpoint));
      if(selected?.id===s.id)b.setAttribute("aria-current","true");list.append(b);
      for (const {tool} of matches) {
        const jump=action(tool.name || "新工具","mcp-tool-result",()=>choose(s,tool));
        jump.setAttribute("aria-label",serviceName+" / "+(tool.name || "新工具"));
        if (tool.description) jump.title=tool.description;
        list.append(jump);
      }
    }
    $("#server-count").textContent=term ? count+" / "+items.length+" 个" : items.length+" 个";
    if(!count)list.append(el("p","ws-muted",term?"没有匹配的服务或工具。":"尚未接入服务。"));
    list.querySelector("[aria-current]")?.scrollIntoView({block:"nearest"});
  }
  function markChanged(tools=false){
    dirty=true;
    if(tools)toolsDirty=true;
    $("#server-draft").hidden=false;
    // 保存回执只属于上一次提交，不能与新的未保存草稿同时显示。
    message("");
  }
  function markToolsChanged(){markChanged(true);renderList();}
  function edit(s,tool){
    submissionId=s?null:crypto.randomUUID();
    ResourceImpact.mount($("#server-heading"),"mcp",s?.id,"试调与引用");
    if(!s||s.id!==selected?.id)$("#server-form").scrollTop=0;
    selected=s;dirty=toolsDirty=false;$("#server-heading").textContent=s?"编辑服务":"添加服务";
    access.describe(s?.id);
    $("#server-draft").hidden=true;
    $("#server-name").value=s?.name||"";$("#server-url").value=s?.endpoint||"";$("#server-token").value="";
    $("#server-token").placeholder=s?.authenticated?"已有凭据，留空沿用同一端点的凭据":"此服务需要认证时填写";
    $("#clear-token").checked=false;$("#clear-token-wrap").hidden=!s?.authenticated;$("#delete-server").hidden=!s;
    $("#definitions").replaceChildren(...(s?.tools||[]).map(t=>toolForm(t,t.name===tool)));message("");renderList();
  }
  function choose(s,tool){
    if(busy)return;
    if(!s || s.id!==selected?.id){
      if(dirty && !confirm("放弃当前尚未保存的修改？"))return;
      edit(s,tool?.name);
      buttons();
    }
    if(tool){
      const form=tool.form || [...$("#definitions").children].find(d=>d.querySelector('[data-key=name]').value===tool.name);
      if(!form)return;
      form.open=true;
      const heading=form.querySelector("summary");
      focusField(heading,"center");
    }else if(access.can("edit",s?.id))focusField($("#server-name"));
    else $("#servers [aria-current]")?.focus();
  }
  function buttons(){
    $("#server-fields").disabled=busy||!!listError||!access.can("edit",selected?.id);
    $("#new-server").disabled=busy||!!listError||!access.can("edit");
    $("#discover").disabled=!access.can("debug");
  }
  async function work(fn){
    if(busy)return;
    const before=document.activeElement;
    let invalid;
    busy=true;buttons();
    working = fn().catch(e => {
      access.denied(e);
      message(e.message, true);
      invalid=e.control;
    });
    try { await working; } finally {
      busy=false;buttons();
      if(invalid)ResourceForms.mark(invalid,$("#server-status"));
      if(before?.isConnected&&document.activeElement===document.body)before.focus({preventScroll:true});
    }
  }
  if(window.parent===window){
    window.addEventListener("beforeunload",event=>{
      if(dirty){event.preventDefault();event.returnValue=true;}
    });
  }else{
    window.modelUIResourceBeforeClose = async () => {
      if (busy) await working;
      return !dirty || confirm("MCP 工具有未保存的修改，放弃修改并返回 Agent？");
    };
  }
  $("#new-server").onclick=()=>choose(null);
  $("#server-search").oninput=renderList;
  $("#server-show-all").onclick=()=>{$("#server-search").value="";renderList();$("#server-search").focus();};
  $("#add-tool").onclick=()=>{
    const form=toolForm();
    $("#definitions").append(form);markToolsChanged();
    focusField(form.querySelector('[data-key="name"]'),"center");
  };
  $("#server-form").oninput=e=>{
    markChanged(!!e.target.closest("#definitions"));
    if(e.target.id==="server-url")
      for(const item of $("#definitions").querySelectorAll("[data-read-only-name]"))item.dispatchEvent(new Event("input"));
    if($("#server-search").value.trim()||e.target.matches("#server-name,#server-url"))renderList();
  };
  $("#discover").onclick=()=>work(async()=>{
    const data=payload(false);
    if(toolsDirty && !confirm("使用服务返回的工具定义替换当前未保存的定义？"))return;
    message("正在连接并读取工具…");const {tools}=await api.discover(data);
    $("#definitions").replaceChildren(...tools.map(t=>toolForm(t,false)));markToolsChanged();message("已读取 "+tools.length+" 个工具，保存后可在节点选择。");
  });
  $("#server-form").onsubmit=e=>{e.preventDefault();if(!access.can("edit",selected?.id))return;work(async()=>{
    const data=payload();
    const openNames=[...$("#definitions").querySelectorAll("details[open]")].map(d=>d.querySelector('[data-key=name]').value.trim());
    message("正在保存服务…");
    if(selected&&!await ResourceImpact.change("mcp",selected.id,$("#server-url").value.trim()!==selected.endpoint?"更换端点":"更新工具定义")){
      message("已取消保存。");return;
    }
    if(!selected)data.submissionId=submissionId;
    const result=await api.saveServer(data,selected?.id);
    // 保存回执已足够更新当前表单，不让后续列表读取失败变成一次新的创建操作。
    items=[...items.filter(s=>s.id!==result.id),result].sort((a,b)=>a.name.localeCompare(b.name)||a.id.localeCompare(b.id));
    edit(result);
    for(const d of $("#definitions").children)d.open=openNames.includes(d.querySelector('[data-key=name]').value);
    message("服务已保存。");
  });};
  $("#delete-server").onclick=()=>{if(selected)work(async()=>{
    if(!await ResourceImpact.change("mcp",selected.id,"删除服务"))return;
    await api.removeServer(selected.id,selected.revision);
    items=items.filter(s=>s.id!==selected.id);edit(items[0]||null);message("服务已删除。");
  });};
  function loadServers(){return work(async()=>{
    $("#server-count").textContent="读取中…";
    $("#servers").setAttribute("aria-busy","true");
    $("#servers").replaceChildren();
    $("#server-load-error").hidden=true;
    try{items=(await api.servers()).items;listError=null;message("");}
    catch(error){
      access.denied(error);
      listError=error;$("#servers").removeAttribute("aria-busy");renderList();
      // 在 Agent 弹窗中，服务列表不可见，重试留在表单一侧。
      if(window.parent!==window){
        $("#server-load-error").replaceChildren(error.message," ",action("重试读取服务","ws-link",loadServers));
        $("#server-load-error").hidden=false;
      }
      return;
    }
    $("#servers").removeAttribute("aria-busy");
    const params=new URLSearchParams(location.search),server=params.get("server"),tool=params.get("tool");
    const target=server?items.find(s=>s.id===server):items[0];
    edit(target||null,tool);
    if(server&&!target)message("这个 MCP 服务已不存在。",true);
    else if(tool&&!target?.tools.some(t=>t.name===tool))message("此服务中已找不到指定工具。",true);
    else if(tool)$("#definitions details[open]")?.scrollIntoView({block:"nearest"});
  });}
  buttons();
  access.load().then(loadServers);
})();
