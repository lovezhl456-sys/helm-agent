(()=>{
  "use strict";
  const {el,action,link,toast}=WorkspaceUI,$=id=>document.getElementById("model-"+id);
  const brands={qwen:"Qwen（千问）",deepseek:"DeepSeek",openai:"OpenAI"};
  const editor=$("editor");
  let data,settings,current,selected;

  function draw(){
    if(!data)return;
    const q=$("search").value.trim().toLowerCase();
    const rows=(data.models||[]).filter(m=>m.model!=="your-"+m.provider+"-model" &&
      (m.id+" "+(brands[m.provider]||"")).toLowerCase().includes(q));
    $("rows").replaceChildren(...rows.map(m=>{
      const row=el("div","ri-model"),name=el("strong","",m.id);
      const key=el("span","ri-tag",(m.configured?"已配置":"缺少密钥")+(m.id===data.defaultModel?" · 默认":""));
      if(!m.configured)key.dataset.absent="";
      row.append(name,key,el("span","",m.reasoningEfforts?.length?"推理强度　"+m.reasoningEfforts.join(" / "):"推理强度使用模型默认值"),
        el("span","",m.fastSupported?"可用 Fast":"标准模式"),el("span","ri-model-action"));
      ResourceImpact.mount(row.lastElementChild,"models",m.id);
      return row;
    }));
    $("info").textContent=data.modelConfigError||(rows.length?"共 "+rows.length+" 个模型":q?"没有匹配的模型。":"暂无模型。");
    if(!rows.length&&q)$("info").append(action("清除筛选","ws-link",()=>{$("search").value="";draw();$("search").focus();}));
  }

  function providerRow(p){
    const box=el("div","model-provider"),head=el("header"),meta=el("div","model-meta");
    const name=brands[p.provider],locked=settings.readOnlyReason||p.readOnlyReason;
    const label=locked?"只读":p.models.length?"编辑":"接入";
    head.append(el("h2","",name));
    if(p.verifyTextTools===true)head.append(el("span","ri-tag model-verify-on","已启用工具复核"));
    if(locked)head.append(el("span","ri-tag",label));
    else{
      const button=action(label,"ws-link",()=>openEditor(p));
      button.dataset.provider=p.provider;
      button.setAttribute("aria-label",label+" "+name);
      button.setAttribute("aria-haspopup","dialog");
      head.append(button);
    }
    const key=el("span","",p.configured?(p.keySource==="environment"?"环境变量密钥":"已保存密钥"):"未配置密钥");
    key.dataset.ready=String(p.configured);
    meta.append(key,el("span","",p.models.length+" 个模型"),el("span","",p.streamTools?"工具请求使用 SSE":"工具请求不使用 SSE"));
    box.append(head,meta);
    if(!settings.readOnlyReason&&p.readOnlyReason)box.append(el("p","",p.readOnlyReason));
    return box;
  }

  function notice(message,error=false){
    $("notice").textContent=message;
    $("notice").hidden=!message;
    $("notice").toggleAttribute("data-error",error);
  }
  async function load(focusProvider){
    if($("refresh").disabled||editor.open)return;
    data=settings=null;$("refresh").disabled=true;
    $("providers").hidden=true;$("providers").replaceChildren();notice("");
    $("rows").replaceChildren();$("info").textContent="正在核对模型配置…";
    try{
      data=await ModelUIRequest("/health");
      draw();
      if(data.status==="protected"){
        notice("请先登录团队账号查看模型。");
        $("notice").append(link("前往登录","./team.html","ws-link"));
      }else if(data.capabilities?.modelSettings!==true){
        notice(data.capabilities?.modelSettings===false?"当前账号仅可查看有权访问的模型。":"当前服务未开放网页配置，请联系管理员维护服务端的 model.json。");
      }else if(!data.modelConfigError){
        settings=await ModelUIRequest("/model-settings");
        notice(settings.readOnlyReason||"");
        $("providers").replaceChildren(...settings.providers.map(providerRow));
        $("providers").hidden=false;
      }
    }catch(e){
      if(data)notice(e.status===403?"没有模型配置管理权限。":"无法读取服务商设置，请重新读取。",true);
      else $("info").replaceChildren(el("span","ws-error","模型读取失败。"+e.message),
        action("重新查询","ws-link",()=>{$("search").focus();load();}));
    }finally{
      $("refresh").disabled=false;
      if(focusProvider)($("providers").querySelector('[data-provider="'+focusProvider+'"]')||$("refresh")).focus();
    }
  }

  const names=()=>$("names").value.split("\n").map(x=>x.trim()).filter(Boolean);
  const valid=id=>/^[a-zA-Z0-9_.:-]{1,128}$/.test(id)&&id!=="."&&id!==".."&&
    id!=="your-"+current.provider+"-model"&&!(id.length>=16&&/^sk-/i.test(id));

  // 暂时删掉当前默认项时，要求用户明确选择，避免自动跳到另一个服务商。
  function updateDefaults(){
    const options=$("default"),ids=[];
    for(const p of settings.providers){
      const list=p===current?[...new Set(names().filter(valid))].slice(0,256):p.models;
      for(const name of list)ids.push(p.provider+"/"+name);
    }
    const keep=ids.includes(selected);
    options.replaceChildren(...ids.map(id=>new Option(id,id)));
    options.disabled=!ids.length;
    if(!keep){
      const title=!ids.length?"暂无可选模型":settings.defaultModel?"请选择替代模型":"自动选择第一个模型";
      options.prepend(new Option(title,""));
    }
    options.value=keep?selected:"";
  }
  function updateRisk(){
    const next=new Set(names()),removed=current.models.filter(x=>!next.has(x));
    const changes=[];
    if(removed.length)changes.push("移除 "+removed.length+" 个模型（"+removed.slice(0,3).join("、")+(removed.length>3?"…":"")+"）");
    if($("key-action").value==="clear")changes.push("清除该服务商全部模型共用的密钥");
    $("confirm").checked=false;
    $("risk").hidden=!changes.length;
    $("risk-text").textContent=changes.length?"将"+changes.join("，并")+"。依赖这些配置的节点可能无法运行。":"";
  }
  function keyFields(){
    const mode=$("key-action").value;
    $("key").value="";
    $("key").hidden=$("key").disabled=mode!=="set";
    $("key-hint").textContent=current.keySource==="environment"?"密钥由环境变量管理，请联系服务管理员更换。":
      mode==="set"?"密钥仅写入服务端，保存后不回显。":"同一服务商的所有模型共用密钥。";
    updateRisk();
  }
  function clearErrors(){
    const error=$("fields").querySelector("[aria-invalid]");
    error?.removeAttribute("aria-invalid");
    error?.removeAttribute("aria-errormessage");
    $("fields").querySelector(".ws-field-error")?.remove();
    $("error").textContent="";
  }
  function invalid(field,message){
    const hint=el("p","ws-field-error",message);
    hint.id="model-field-error";hint.setAttribute("role","alert");
    field.setAttribute("aria-invalid","true");
    field.setAttribute("aria-errormessage",hint.id);
    (field.closest("label")||field).after(hint);
    field.focus();
    hint.scrollIntoView({block:"nearest"});
  }
  function openEditor(p){
    if(editor.open||settings.readOnlyReason||p.readOnlyReason)return;
    current=p;selected=settings.defaultModel;
    clearErrors();
    $("title").textContent=brands[p.provider]+" 接入设置";
    $("host").textContent="服务地址　"+p.endpointHost;
    $("names-hint").textContent="每行一个，填写服务商提供的 ID，无需加 "+p.provider+"/ 前缀。";
    $("names").value=p.models.join("\n");
    $("stream").checked=p.streamTools;
    $("verify-option").hidden=typeof p.verifyTextTools!=="boolean";
    $("verify").checked=p.verifyTextTools===true;
    const env=p.keySource==="environment",modes=$("key-action");
    modes.disabled=env;
    modes.replaceChildren(new Option(env?"由环境变量提供":p.configured?"保留已保存的密钥":"暂不配置密钥","keep"));
    if(!env)modes.add(new Option(p.configured?"更换密钥":"填写密钥","set"));
    if(!env&&p.configured)modes.add(new Option("清除密钥","clear"));
    modes.value=!p.configured&&!env?"set":"keep";
    $("reload").hidden=true;$("save").hidden=false;$("fields").disabled=false;
    updateDefaults();keyFields();
    editor.showModal();$("fields").scrollTop=0;
  }

  function busy(value){
    editor.setAttribute("aria-busy",String(value));
    $("fields").disabled=$("save").disabled=$("cancel").disabled=value;
    $("save").textContent=value?"正在保存…":"保存配置";
  }

  async function save(event){
    event.preventDefault();
    if(!editor.open||$("save").hidden||$("save").disabled)return;
    clearErrors();
    const models=names(),strategy=$("key-action").value;
    if(models.length>256)return invalid($("names"),"每家最多配置 256 个模型。");
    if(models.some(id=>!valid(id)))return invalid($("names"),"请检查模型 ID。每行 1 到 128 个字符，仅使用英文字母、数字、点、下划线、冒号或连字符。请勿粘贴密钥或模板占位名。");
    if(new Set(models).size!==models.length)return invalid($("names"),"存在重复的模型 ID，请每个模型只保留一行。");
    if(settings.defaultModel&&!$("default").disabled&&!$("default").value)
      return invalid($("default"),"当前默认模型已移除，请选择替代模型。");
    if(strategy==="set"&&!/^[!-~]{1,4096}$/.test($("key").value.trim()))
      return invalid($("key"),"请填写有效密钥，不含空格，最长 4096 个可见 ASCII 字符。");
    if(!$("risk").hidden&&!$("confirm").checked)return invalid($("confirm"),"请先确认这项更改的影响。");
    const provider=current.provider;
    const payload={provider,revision:settings.revision,models,streamTools:$("stream").checked};
    if(!$("verify-option").hidden)payload.verifyTextTools=$("verify").checked;
    if($("default").value&&$("default").value!==settings.defaultModel)payload.defaultModel=$("default").value;
    if(strategy==="clear")payload.clearKey=true;
    if(strategy==="set")payload.apiKey=$("key").value.trim();
    let failure;
    busy(true);
    try{
      // 密钥仅用于本次请求。回执不明时须重新读取，不持久化或自动重发。
      const result=ModelUIRequest("/model-settings",{method:"PUT",redirect:"error",signal:AbortSignal.timeout(20000),
        headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      delete payload.apiKey;$("key").value="";
      await result;
    }catch(e){failure=e;}
    finally{
      $("key").value="";
      busy(false);
    }
    if(failure){
      const status=failure.status;
      if(status===400||status===422){
        $("error").textContent="服务端未接受配置，请核对模型 ID 和默认模型。"+(strategy==="set"?"密钥已从输入框清空，请重新填写。":"");
        (strategy==="set"?$("key"):$("names")).focus();
      }else{
        $("error").textContent=status===409?"配置已在其他地方更新，请重新读取后再修改。":
          [401,403].includes(status)?"当前身份不能修改配置，请重新读取并核对权限。":
          "未确认保存结果，请重新读取并核对服务端配置。";
        $("save").hidden=$("fields").disabled=true;
        $("reload").hidden=false;$("reload").focus();
      }
      return;
    }
    editor.close();toast(brands[provider]+" 配置已保存");
    await load(provider);
  }

  $("refresh").onclick=()=>load();
  $("search").oninput=draw;
  $("names").oninput=()=>{updateDefaults();updateRisk();};
  $("default").onchange=()=>{selected=$("default").value;};
  $("key-action").onchange=keyFields;
  $("fields").addEventListener("input",clearErrors);
  $("cancel").onclick=()=>{$("key").value="";editor.close();};
  $("reload").onclick=()=>{editor.close();load(current.provider);};
  $("form").onsubmit=save;
  editor.oncancel=e=>{if($("save").disabled)e.preventDefault();else $("key").value="";};
  window.addEventListener("pagehide",()=>{$("key").value="";});
  load();
})();
