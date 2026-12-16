(()=>{
  "use strict";
  const $=id=>document.getElementById(id);
  const request=window.ModelUIRequest;
  const {el,action}=WorkspaceUI;
  const access=ResourceForms.permissions("functions");
  const standard={type:"object",properties:{},required:[]};
  const baseDraft={name:"",code:"def main(inputs):\n    return {}",inputSchema:standard,outputSchema:standard};
  let selected=null, newId=crypto.randomUUID(), items=[], preview=null, dirty=false, busy=false;
  let loadFailed=false,runtimeReady=false;
  let sampleEdited=false,appliedPrompt="";
  const parts=[["fn-name","函数名称"],["fn-code","Python 源码"],["input-schema","输入定义"],["output-schema","输出定义"]];
  let undo=null;
  function clearPreview(){
    preview=null;$("preview").hidden=true;$("preview-value").replaceChildren();$("preview-note").textContent="";
  }
  function clearUndo(){undo=null;$("undo-preview").hidden=true;}
  let paged=false,summary=null,directory,creation,creationScope,denied=false;
  function pendingDraft(){
    return dirty||!!preview||$("fn-prompt").value.trim()!==appliedPrompt;
  }
  addEventListener("beforeunload",event=>{
    if(pendingDraft()){event.preventDefault();event.returnValue=true;}
  });
  // 保留从工作流或其他页打开的函数；筛选时不把范围外的草稿当成本页选项。
  function showScope(){
    const outside=paged&&selected&&!items.some(item=>item.id===selected.id);
    $("fn-detached").hidden=!outside;
    if(outside)$("fn-detached").textContent=pendingDraft()
      ?"正在编辑的函数不在当前列表中。未保存的草稿已保留。"
      :"当前函数不在这一页的筛选结果中。";
  }
  function showCategory(){
    creation?.box.remove();
    creationScope=directory?.category;
    creation=paged&&!denied&&!selected?DirectoryUI.creation("functions",creationScope):null;
    if(creation){
      creation.box.querySelector("select").addEventListener("change",changed);
      $("fn-name").closest("label").after(creation.box);
    }
  }
  function position(){
    const url=new URL(location.href);
    if(selected)url.searchParams.set("function",selected.id);else url.searchParams.delete("function");
    history.replaceState({...history.state,dirFocus:selected?.id||null},"",url);
  }
  const testWindow=connectAssetDebugDialog($("fn-test-dialog"),$("open-function-test"),$("fn-form"),$("sample"),()=>{
    const name=$("fn-name").value.trim()||"新建函数";
    $("fn-test-context").textContent=name+" · "+(dirty||!selected?"当前未保存草稿":"草稿修订 "+selected.revision);
    $("fn-test-hint").textContent=runtimeReady
      ?"将用当前草稿和输入样例执行本地 Python 试算。不会写入外部系统或发布新版本。"
      :"Python 运行环境未就绪。可以查看和准备样例，恢复后请刷新页面再试算。";
    if(!sampleEdited){
      try{$("sample").value=pretty(example(jsonField("input-schema","输入定义")));}catch{$("sample").value="{}";}
    }
  });
  function example(schema){
    if(schema?.default!==undefined)return schema.default;
    if(schema?.examples?.length)return schema.examples[0];
    if(schema?.enum?.length)return schema.enum[0];
    if(schema?.type==="object")return Object.fromEntries(Object.entries(schema.properties||{}).map(([key,child])=>[key,example(child)]));
    if(schema?.type==="array")return schema.items?[example(schema.items)]:[];
    return {string:"",integer:0,number:0,boolean:false}[schema?.type]??null;
  }
  function clearTest(){
    $("test-result").hidden=true;$("test-result").textContent="";$("fn-test-status").textContent="";
  }
  function changed(){
    dirty=true;clearTest();status("");showScope();$("revision").textContent="草稿有未保存修改";
  }
  function status(text,error=false){$("status").textContent=text;$("status").dataset.error=String(error);}
  function pretty(value){return JSON.stringify(value,null,2);}
  function jsonField(id,label){
    try{return window.ModelUIParse($(id).value);}
    catch(error){throw ResourceForms.invalid($(id),error.code==="UNSAFE_INTEGER"?error.message:label+"需要有效 JSON。");}
  }
  function draft(){return {name:$("fn-name").value.trim(),code:$("fn-code").value,inputSchema:jsonField("input-schema","输入定义"),outputSchema:jsonField("output-schema","输出定义")};}
  function fill(d){
    $("fn-name").value=d.name;$("fn-code").value=d.code;$("input-schema").value=pretty(d.inputSchema);$("output-schema").value=pretty(d.outputSchema);
  }
  async function send(path,method,data){return request("/functions"+path,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});}
  function syncDisabled(){
    const locked=busy||denied||loadFailed;
    const canTest=access.can("debug",selected?.id);
    $("fn-fields").disabled=locked||!access.can("edit",selected?.id);
    $("new-function").disabled=locked||!access.can("edit");
    $("generate").disabled=!access.can("debug");
    for(const id of ["sample","open-function-test"])$(id).disabled=locked||!canTest;
    $("test-function").disabled=locked||!canTest||!runtimeReady;
  }
  async function work(fn,onError=e=>status(e.message,true)){
    if(busy||denied)return;
    const before=document.activeElement;
    let invalid;
    busy=true;syncDisabled();
    try{await fn();}catch(e){
      access.denied(e);
      onError(e);
      if(e.control){
        const test=$("fn-test-dialog").open;
        if(test&&e.control!==$("sample")){
          $("fn-test-dialog").close();
          status(e.message,true);
        }
        invalid=e.control;
      }
    }finally{
      busy=false;syncDisabled();
      if(invalid)ResourceForms.mark(invalid,invalid===$("sample")?$("fn-test-status"):$("status"));
      if(before?.isConnected&&document.activeElement===document.body)before.focus({preventScroll:true});
    }
  }
  function discard(){return !pendingDraft()||confirm("放弃当前还未保存的草稿修改？");}
  function list(){
    const value=$("search").value.trim().toLowerCase(), rows=paged?items:items.filter(s=>s.name.toLowerCase().includes(value));
    $("count").textContent=(summary?.total??rows.length)+" 个";$("fn-list").replaceChildren();
    if(!rows.length)$("fn-list").append(el("p","ws-muted",value||directory?.category?"没有匹配的函数。":"还没有函数。"));
    for(const row of rows){
      const button=action("","server-item",()=>work(async()=>{
        if(row.id===selected?.id){position();directory?.focus(row.id);return;}
        if(!discard()){position();return;}
        const record=await request("/functions/"+row.id);
        if(paged&&!items.some(item=>item.id===row.id))return;
        edit(record);position();
        directory?.focus(row.id);
      }));
      button.append(WorkspaceUI.glyph("function"),el("strong","",row.name),
        el("small","fn-version",row.latestVersion?"最新发布 v"+row.latestVersion:"草稿"));
      button.dataset.catalogId=row.id;button.title=[row.name,row.path,row.id].filter(Boolean).join("\n");
      if(row.path)button.append(el("small","dir-meta",row.path+" · "+row.id.slice(-8)));
      if(selected?.id===row.id)button.setAttribute("aria-current","true");
      $("fn-list").append(button);
    }
  }
  function renderVersions(){
    $("version-list").replaceChildren();
    if(!selected?.versions.length){$("version-list").append(el("span","ws-muted","还没有发布版本。"));return;}
    for(const v of selected.versions){
      $("version-list").append(action("v"+v.version,"ws-secondary",()=>work(async()=>{
        const history=await request("/functions/"+selected.id+"/versions/"+v.version);
        $("version-detail").hidden=false;$("version-detail").textContent=history.publishedAt+" · v"+v.version+"\n\n"+history.definition.code+"\n\n输入定义\n"+pretty(history.definition.inputSchema)+"\n\n输出定义\n"+pretty(history.definition.outputSchema);
      })));
    }
  }
  function updateHeader(){
    access.describe(selected?.id);
    $("editor-title").textContent=selected?.name||"新建函数";
    $("revision").textContent=selected?"草稿修订 "+selected.revision:"";
    $("publish").disabled=!selected||!runtimeReady;
    renderVersions();list();showScope();
  }
  function edit(record){
    ResourceImpact.mount($("editor-title"),"functions",record?.id);
    selected=record;newId=record?.id||crypto.randomUUID();dirty=false;
    fill(record?.draft||baseDraft);sampleEdited=false;$("sample").value="{}";clearTest();testWindow.resetFocus();$("fn-prompt").value="";
    clearPreview();clearUndo();appliedPrompt="";$("test-result").hidden=true;$("version-detail").hidden=true;
    updateHeader();showCategory();status("");$("fn-form").scrollTop=0;
  }
  async function remember(record){
    if(denied)throw Error("操作完成后，当前账号已无法查看函数，请重新核对权限。");
    ResourceImpact.mount($("editor-title"),"functions",record?.id);
    selected=record;dirty=false;clearUndo();
    if(!paged)items=[record,...items.filter(x=>x.id!==record.id)];
    updateHeader();showCategory();position();
    if(paged)await directory.refresh();
  }
  async function save(){
    const d=draft();
    if(!d.name)throw ResourceForms.invalid($("fn-name"),"请输入函数名称。");
    const result=selected?await send("/"+selected.id,"PUT",{revision:selected.revision,draft:d}):await send("","POST",{id:newId,draft:d,...creation?.read()});
    await remember(result);return result;
  }
  $("search").oninput=list;
  $("new-function").onclick=()=>{if(!busy&&discard()){edit(null);position();$("fn-name").focus();}};
  for(const [id] of parts)$(id).oninput=()=>{
    changed();
    const part=preview?.rows.find(p=>p.id===id);
    if(part){
      part.box.checked=false;part.current.textContent=$(id).value;
      part.hint.textContent="已手改，默认保留";
      $("preview-note").textContent="已取消勾选手改的部分。重新勾选才会替换。";
    }
  };
  $("sample").oninput=()=>{sampleEdited=true;clearTest();};
  $("fn-form").onsubmit=e=>{e.preventDefault();if(access.can("edit",selected?.id))work(async()=>{await save();status("草稿已保存。");});};
  $("publish").onclick=()=>work(async()=>{
    if(selected&&!await ResourceImpact.change("functions",selected.id,"发布函数版本"))return;
    const current=await save();await remember(await send("/"+current.id+"/publish","POST",{revision:current.revision}));
    status("可在画布选择 v"+selected.latestVersion+"。");
  });
  $("test-function").onclick=()=>work(async()=>{
    clearTest();$("fn-test-status").dataset.error="false";$("fn-test-status").textContent="正在试算…";
    const x=await send("/test","POST",{...(selected?{functionId:selected.id}:{}),draft:draft(),input:jsonField("sample","输入样例")});
    $("test-result").textContent=pretty(x.result);$("test-result").hidden=false;$("fn-test-status").textContent="试算完成。";
  },e=>{$("fn-test-status").dataset.error="true";$("fn-test-status").textContent=e.message;});
  $("generate").onclick=()=>work(async()=>{
    const prompt=$("fn-prompt").value.trim(),modelId=$("fn-model").value;
    if(!prompt||!modelId)throw Error("请选择可用模型并填写函数需求。");
    clearPreview();status("模型正在生成函数…");
    const x=await send("/generate","POST",{prompt,modelId});
    if(denied)return;
    const d=x.draft,values=[d.name,d.code,pretty(d.inputSchema),pretty(d.outputSchema)];
    const rows=parts.map(([id,title],i)=>{
      const value=values[i],wrap=el("div","fn-diff"),label=el("label"),box=el("input"),hint=el("small","ws-muted");
      const current=el("pre","",$(id).value),details=el("details");
      box.type="checkbox";box.dataset.preview=id;box.checked=value!==$(id).value;
      if(!box.checked)hint.textContent="与草稿相同";
      label.append(box,title,hint);details.append(el("summary","","查看当前草稿"),current);
      wrap.append(label,details,el("pre","",value));$("preview-value").append(wrap);
      return {id,box,current,hint,value};
    });
    preview={rows,prompt,modelId};$("preview").hidden=false;status("可选择要应用的部分。");
  });
  $("dismiss-preview").onclick=()=>{clearPreview();$("generate").focus();status("已放弃预览，保留当前草稿。");};
  $("apply-preview").onclick=()=>{
    if(!preview||busy||denied)return;
    if($("fn-prompt").value.trim()!==preview.prompt||$("fn-model").value!==preview.modelId){
      $("preview-note").textContent="函数需求或模型已改变，请重新生成或恢复原选择。";return;
    }
    const picked=preview.rows.filter(p=>p.box.checked&&p.value!==$(p.id).value);
    if(!picked.length){$("preview-note").textContent="请勾选要应用的变更，或放弃预览。";return;}
    undo={prompt:appliedPrompt,edits:picked.map(p=>({id:p.id,before:$(p.id).value,after:p.value}))};
    for(const e of undo.edits)$(e.id).value=e.after;
    appliedPrompt=preview.prompt;clearPreview();changed();
    $("undo-preview").hidden=false;$(picked[0].id).focus();status("已应用 "+picked.length+" 项变更，可修改或试算。");
  };
  $("undo-preview").onclick=()=>{
    if(!undo||busy||denied)return;
    const reversible=undo.edits.filter(e=>$(e.id).value===e.after);
    for(const e of reversible)$(e.id).value=e.before;
    appliedPrompt=undo.prompt;clearUndo();changed();
    for(const e of reversible)if(preview)$(e.id).oninput();
    $(reversible[0]?.id||"generate").focus();
    status("已撤销 "+reversible.length+" 项，应用后手改的内容已保留。");
  };
  edit(null);
  function initialize(){return work(async()=>{
    $("runtime").textContent="正在读取运行环境…";
    $("count").textContent="读取中…";
    $("search").disabled=true;
    $("fn-list").replaceChildren();
    let env,health;
    try{
      [env,health]=await Promise.all([request("/functions/runtime?describe=true"),access.load()]);
      if(!health)throw Error("暂时无法核对函数权限，请重试。");
      paged=!!health.capabilities?.catalog;
      if(!paged)items=(await request("/functions")).items;
    }catch(error){
      loadFailed=true;
      $("runtime").textContent="函数管理暂不可用。";
      $("count").textContent="读取失败";
      const issue=el("p","ws-muted",error.message);
      issue.setAttribute("role","alert");
      $("fn-list").append(issue,action("重试读取函数","ws-link",initialize));
      return;
    }
    $("search").disabled=false;
    if(loadFailed)$("search").focus();
    loadFailed=false;
    if(paged){
      directory=DirectoryUI.management({kind:"functions",host:$("fn-list"),input:$("search"),compact:true,
        render:data=>{
          if(denied){denied=false;syncDisabled();}
          summary=data;items=data.items;
          const absent=selected&&!items.some(item=>item.id===selected.id);
          if(!busy&&!pendingDraft()&&!$("fn-test-dialog").open&&absent){
            edit(null);position();
          }else{
            if(!busy&&!selected&&!pendingDraft()&&(!creation||creationScope!==directory.category))showCategory();
            list();showScope();
          }
          $("fn-list").scrollTop=0;
        },
        onError:error=>{
          if(error.status===401||error.status===403){
            access.denied(error);
            denied=true;summary=null;items=[];edit(null);position();syncDisabled();
            if($("fn-test-dialog").open)$("fn-test-dialog").close();
          }
        }});
      await directory.initial();
    }
    else list();
    runtimeReady=env.available===true;
    $("runtime").textContent=(runtimeReady?"":"运行环境未就绪，当前仅可维护草稿。恢复后请刷新页面。")+"Python "+env.python+" · pandas "+env.packages.pandas+" · NumPy "+env.packages.numpy+" · 限时 "+env.timeoutSeconds+" 秒";
    for(const m of (health.models||[]).filter(m=>m.configured))$("fn-model").append(new Option(m.id,m.id));
    if(health.defaultModel)$("fn-model").value=health.defaultModel;
    if(!$("fn-model").value&&$("fn-model").options.length)$("fn-model").selectedIndex=0;
    if(denied)return;
    const requested=new URLSearchParams(location.search).get("function");
    if(!items.length&&!requested){showCategory();return;}
    const record=await request("/functions/"+encodeURIComponent(requested||items[0].id));
    if(denied)return;
    if(!requested&&paged&&!items.some(item=>item.id===record.id)){showCategory();return;}
    edit(record);
    if(requested&&history.state?.dirFocus===requested)directory?.focus(requested);
  });}
  initialize();
})();
