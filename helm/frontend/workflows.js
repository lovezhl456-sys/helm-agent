(function(){
  "use strict";
  const api=ModelWorkspace,{el,action,link,toast,empty}=WorkspaceUI,$=s=>document.querySelector(s);
  const list=$("#workflow-list"),more=$("#more-workflows"),dialog=$("#workflow-dialog"),form=$("#workflow-form");
  let version=0,next=null,edit=null,delay=null,legacy=null;
  const seen=new Set(),search=$("#workflow-q"),kindFilter=$("#workflow-kind-filter"),kindInput=$("#workflow-kind"),outputKey=$("#workflow-output-key");
  const access=ResourceForms.permissions("workflows");
  const canEdit=id=>access.can("edit",id);
  function permissionButtons(){
    $("#new-workflow").disabled=!canEdit();
    $("#agent-template").disabled=!access.template();
    $("#import-legacy").disabled=!canEdit();
  }
  const capabilities=access.load().then(h=>{
    permissionButtons();
    if(h?.capabilities?.team===false&&canEdit())enableLocalDraft();
    return h?.capabilities?.catalog===true;
  });
  const route=new URLSearchParams(location.search), typeFilter=$("#workflow-type-filter");
  if(["agent","ordinary"].includes(route.get("type")))typeFilter.value=route.get("type");
  search.value=route.get("q")||"";
  if(["scenario","general","main","business","agentTemplate","sample"].includes(route.get("kind")))kindFilter.value=route.get("kind");
  let directory,creation;
  function editorURL(id){
    const target=api.workflowURL(id,null,search.value.trim(),kindFilter.value,typeFilter.value);
    return directory?directory.detail(target):target;
  }
  function rememberSearch(){
    const url=new URL(location.href),q=search.value.trim(),kind=kindFilter.value;
    if(typeFilter.value)url.searchParams.set("type",typeFilter.value);else url.searchParams.delete("type");
    if(q)url.searchParams.set("q",q);else url.searchParams.delete("q");
    if(kind)url.searchParams.set("kind",kind);else url.searchParams.delete("kind");
    if(url.href!==location.href)history.replaceState(null,"",url);
    $("#clear-workflow-q").hidden=!search.value;
  }
  function clearSearch(){
    clearTimeout(delay);search.value="";rememberSearch();void load();search.focus();
  }
  const templates=$("#workflow-template"),previewHost=$("#workflow-scene-preview");
  ModelScenarios.options(templates);
  const preview=new ModelScenarios.Preview(previewHost,()=>{
    if(edit?.mode==="create"&&!edit.submitting)$("#commit-workflow").disabled=kindInput.value!=="general"&&!preview.ready;
  });
  function chooseTemplate(){
    if(kindInput.value==="general"){
      previewHost.hidden=true;$("#commit-workflow").disabled=false;return;
    }
    const name=$("#workflow-name"),scene=FlowKit.scenes.find(s=>s.id===templates.value);
    const suggested=scene.id==="blank"?"":scene.name;
    if(!name.value.trim()||name.value===edit.suggested)name.value=suggested;
    edit.suggested=suggested;previewHost.hidden=scene.id==="blank";
    void preview.select(scene.id);
  }
  templates.onchange=chooseTemplate;
  function chooseKind(){
    const general=kindInput.value==="general";
    const name=$("#workflow-name");
    if(general&&name.value===edit.suggested)name.value="";
    $("#template-field").hidden=general;
    $("#output-key-field").hidden=!general;
    outputKey.required=general;outputKey.disabled=!general;
    chooseTemplate();
  }
  kindInput.onchange=chooseKind;
  $("#agent-template").onclick=async()=>{
    try{const t=await ModelUIRequest("/agents/template",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});location.href=editorURL(t.id);}
    catch(e){if(access.denied(e))permissionButtons();toast(e.message);}
  };
  const views=WorkflowViews.create({list,editorURL,openDialog,canEdit,refresh:()=>directory.refresh(),remember:id=>directory?.remember(id)});
  function renderPage(data,focusId,reordered){
    more.hidden=true;
    views.render(data.items,focusId,reordered);
    $("#clear-workflow-q").hidden=!search.value;
    if(!data.total){
      const filtered=Boolean(search.value.trim()||kindFilter.value||typeFilter.value||directory?.category);
      const blank=empty(filtered?"没有匹配的工作流":"创建第一张工作流画布",filtered?"请调整筛选范围，或从空白画布开始。":"从 IT 工单分派开始，无需模型即可核对三组样例的执行路径。");
      if(filtered)blank.append(action("清除筛选","ws-link",()=>directory.reset()));
      else blank.append(link("验证 IT 工单分派","./templates.html?scene=it-routing","ws-primary"));
      if(canEdit())blank.append(action("新建工作流","ws-secondary",()=>openDialog("create")));
      list.append(blank);
    }
  }
  async function load(append=false){
    if(directory)return directory.load(1);
    const token=++version,q=search.value.trim(),kind=kindFilter.value,cursor=append?next:null;
    if(!append){seen.clear();list.replaceChildren(el("p","ws-muted","正在读取工作流…"));}
    more.disabled=true;
    try{
      const modern=await capabilities;
      typeFilter.hidden=!modern;
      if(modern){
        if(token!==version)return;
        directory=DirectoryUI.management({kind:"workflows",host:list,input:search,filters:{type:typeFilter,kind:kindFilter},render:renderPage,onError:views.clear});
        await directory.initial();
        return;
      }
      const response=await api.list({q,kind,cursor,type:modern?typeFilter.value:null});if(token!==version)return;
      if(!append)list.replaceChildren();
      for(const r of response.items){if(!seen.has(r.id)){seen.add(r.id);list.append(views.card(r));}}
      next=response.nextCursor;more.hidden=!next;
      if(!seen.size){
        const filtered=q||kind||typeFilter.value;
        const blank=empty(filtered?"没有匹配的工作流":"创建第一张工作流画布",filtered?"试试其他名称、类型或用途。":"可以从空白画布开始，也可以选用已有流程模板。");
        if(filtered||canEdit())blank.append(action(filtered?"清除筛选":"新建工作流","ws-primary",()=>{if(filtered){kindFilter.value=typeFilter.value="";clearSearch();}else openDialog("create");}));
        list.append(blank);
      }
    }catch(e){if(token!==version)return;more.hidden=true;if(!append)list.replaceChildren();list.append(el("p","ws-error",e.message),action("重新加载","ws-secondary",()=>load()));}
    finally{if(token===version)more.disabled=false;}
  }
  function openDialog(mode,row=null){
    if(!canEdit(row?.id))return;
    edit={mode,row,key:crypto.randomUUID()};form.reset();$("#dialog-error").textContent="";
    for(const input of [$("#workflow-name"),outputKey]){
      input.removeAttribute("aria-invalid");
      input.removeAttribute("aria-errormessage");
    }
    const adding=mode==="create",removing=mode==="delete",importing=mode==="import";
    $("#dialog-title").textContent=adding?"新建工作流":importing?"导入本机草稿":removing?"删除工作流":"重命名工作流";
    $("#name-field").hidden=removing;$("#workflow-name").required=!removing;
    $("#workflow-name").value=row?.name??(importing?legacy.name:"");
    creation?.box.remove();
    creation=(adding||importing)&&directory?DirectoryUI.creation("workflows",directory.category):null;
    if(creation)$("#name-field").after(creation.box);
    $(removing?"#delete-message":"#name-field").after($("#dialog-error"));
    $("#kind-field").hidden=!adding;$("#template-field").hidden=!adding;
    $("#output-key-field").hidden=true;outputKey.required=false;outputKey.disabled=true;
    $("#delete-message").hidden=!removing;
    if(removing)$("#delete-message").textContent="删除「"+row.name+"」后会从管理列表移除。已提交的运行和节点日志仍可在保留期内查看。";
    const submit=$("#commit-workflow");submit.textContent=removing?"确认删除":mode==="rename"?"保存名称":"创建并打开";submit.classList.toggle("dangerous",removing);
    submit.disabled=false;previewHost.hidden=true;
    if(adding){kindInput.value=kindFilter.value==="general"?"general":"scenario";chooseKind();}
    dialog.showModal();if(!removing)$("#workflow-name").focus();
  }
  async function updateWorkflow(row,mode,name){
    // 回执丢失时仅按同一 ID 读回，不把未确认的操作当成已成功的写入。
    const removing=mode==="delete";
    async function check(){
      try{
        const current=await api.get(row.id);
        if(!removing&&current.id===row.id&&current.graph?.name===name&&
          (current.revision===row.revision+1||current.revision===row.revision&&row.name===name))
          return "已重新核对，当前名称与提交一致。";
      }catch(error){
        if(removing&&error.status===404&&error.code==="WORKFLOW_NOT_FOUND")
          return "已重新核对，此工作流已不在列表中。";
        if(error.status===401||error.status===403)throw error;
      }
      return null;
    }
    if(edit.uncertain){
      const message=await check();
      if(message)return message;
    }
    try{
      if(removing)await api.remove(row.id,row.revision);
      else await api.rename(row.id,row.revision,name);
      return removing?"工作流已删除":"工作流已改名";
    }catch(error){
      if(error.rejected)throw error;
      edit.uncertain=true;
      const message=await check();
      if(message)return message;
      throw error;
    }
  }
  form.onsubmit=async e=>{
    e.preventDefault();if(!edit||$("#commit-workflow").disabled||!canEdit(edit.row?.id))return;
    const {mode,row}=edit,field=$("#workflow-name"),name=field.value.trim(),submit=$("#commit-workflow");
    const general=mode==="create"&&kindInput.value==="general";
    const keyName=outputKey.value.trim();
    function reject(control,message){
      const error=$("#dialog-error");
      control.closest("label").after(error);
      error.textContent=message;
      control.setAttribute("aria-invalid","true");
      if(control===outputKey)control.setAttribute("aria-errormessage",error.id);
      control.focus({preventScroll:true});
      control.scrollIntoView({block:"center"});
      error.scrollIntoView({block:"nearest"});
    }
    if(mode!=="delete"&&!name)return reject(field,"请输入工作流名称，不能只填空格。");
    if(general&&(!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(keyName)||["constructor","prototype"].includes(keyName)))
      return reject(outputKey,"请输入有效的系统变量名，不能使用保留名称。");
    if(mode!=="delete")$("#name-field").after($("#dialog-error"));
    const buttonText=submit.textContent;
    $("#dialog-error").textContent="";
    edit.submitting=true;submit.disabled=true;
    submit.textContent=mode==="delete"?"删除中…":mode==="rename"?"保存中…":"创建中…";
    form.inert=true;
    dialog.setAttribute("aria-busy","true");
    dialog.focus({preventScroll:true});
    try{
      if(mode==="rename"||mode==="delete")toast(await updateWorkflow(row,mode,name));
      else{
        const graph=mode==="import"?structuredClone(legacy):general?FlowKit.example("blank"):preview.graph();graph.name=name;
        if(general){
          graph.workflowType="general";graph.outputKey=keyName;
        }
        if(mode==="create"&&!general&&templates.value!=="blank")await TemplateChecks.prepare(graph,{},true);
        const category=creation?.read()||{};
        const fingerprint=JSON.stringify({...graph,...category});
        if(edit.fingerprint!==undefined&&edit.fingerprint!==fingerprint)edit.key=crypto.randomUUID();
        edit.fingerprint=fingerprint;
        let key=edit.key;
        if(mode==="import"){
          try{const saved=JSON.parse(localStorage.getItem("model-ui.legacy-import.key"));if(saved?.graph===fingerprint)key=saved.key;else localStorage.setItem("model-ui.legacy-import.key",JSON.stringify({key,graph:fingerprint}));}catch{}
        }
        const created=await api.create(graph,key,mode==="import"?{...category,editorScope:"local"}:category);
        if(mode==="import")try{localStorage.setItem("model-ui.legacy-import.done",JSON.stringify({source:JSON.stringify(legacy),id:created.id}));}catch{}
        location.assign(editorURL(created.id));return;
      }
      // 关闭后可以马上打开另一张表单，前一次的刷新不再持有弹窗锁。
      dialog.close();if(directory)void directory.refresh(row.id);else void load();
    }catch(err){
      $("#dialog-error").textContent=err.message;
      if(access.denied(err)){
        permissionButtons();
        for(const b of list.querySelectorAll(".flow-actions button"))b.disabled=true;
      }
      if(err.status===409||err.status===404)void load();
    }finally{
      form.inert=false;edit.submitting=false;submit.textContent=buttonText;
      dialog.removeAttribute("aria-busy");
      submit.disabled=!canEdit(row?.id)||edit.mode==="create"&&kindInput.value!=="general"&&!preview.ready;
      if(dialog.open&&$("#dialog-error").textContent)(mode==="delete"?$("#cancel-dialog"):field).focus();
    }
  };
  form.addEventListener("input",event=>{
    if(edit)edit.changed=true;
    if(event.target.id==="workflow-name"||event.target===outputKey||event.target===kindInput){
      const invalid=form.querySelector("[aria-invalid=true]");
      if(!invalid||invalid===event.target||invalid===outputKey&&event.target===kindInput){
        invalid?.removeAttribute("aria-invalid");
        invalid?.removeAttribute("aria-errormessage");
        $("#dialog-error").textContent="";
      }
    }
  });
  function closeForm(){
    if(edit?.submitting)return;
    if(edit?.changed&&!confirm("放弃尚未保存的工作流修改？"))return;
    dialog.close();
  }
  dialog.addEventListener("cancel",event=>{event.preventDefault();closeForm();});
  $("#new-workflow").onclick=()=>openDialog("create");
  $("#dismiss").onclick=$("#cancel-dialog").onclick=closeForm;
  $("#workflow-search").onsubmit=e=>{e.preventDefault();clearTimeout(delay);void load();};
  search.oninput=()=>{rememberSearch();clearTimeout(delay);delay=setTimeout(()=>load(),220);};
  typeFilter.onchange=kindFilter.onchange=()=>{clearTimeout(delay);rememberSearch();void load();};
  $("#clear-workflow-q").onclick=clearSearch;rememberSearch();more.onclick=()=>load(true);
  function enableLocalDraft(){
    $(".draft-links").hidden=false;
    try{
      const raw=localStorage.getItem("model-ui.workflow.v1");if(raw)legacy=FlowKit.validateGraph(window.ModelUIParse(raw));
      if(legacy){
        const b=$("#import-legacy"),done=JSON.parse(localStorage.getItem("model-ui.legacy-import.done"));b.hidden=false;
        if(done?.source===JSON.stringify(legacy)){
          b.textContent="打开已导入的工作流";b.onclick=async()=>{
            try{await api.get(done.id);location.assign(editorURL(done.id));}
            catch(err){if(err.status===404){localStorage.removeItem("model-ui.legacy-import.key");localStorage.removeItem("model-ui.legacy-import.done");openDialog("import");}else toast(err.message);}
          };
        }
        else b.onclick=()=>openDialog("import");
      }
    }catch{}
  }
  capabilities.then(()=>{
    if(route.get("open")==="template"){
      const u=new URL(location.href);u.searchParams.delete("open");history.replaceState(history.state,"",u);
      $("#agent-template").click();
    }
    const linkedScene=route.get("scene");
    if(linkedScene&&canEdit()&&FlowKit.scenes.some(s=>s.id===linkedScene)){
      openDialog("create");kindInput.value="scenario";templates.value=linkedScene;chooseKind();
    }
  });
  void load();
})();
