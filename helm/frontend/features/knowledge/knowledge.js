(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const {el, action, toast} = WorkspaceUI;
  const access=ResourceForms.permissions("knowledge");
  const base = "/api/model-ui/v1/knowledge-bases";
  let libraries = [], current = null, selection = 0, submitDialog;
  let saving = null, formDirty = false, lastSearch = null, searchVersion = 0;
  // 对比当前表单与打开时的值。只预览文件、或把改动改回去时，无需确认。
  let initialForm;
  function formValues(){
    return JSON.stringify([...$("dialog-fields").querySelectorAll('input:not([type="file"]),select,textarea')]
      .map(field=>field.type==="checkbox"?field.checked:field.value));
  }
  $("kb-form").addEventListener("input",event=>{
    if(event.target.type!=="file")formDirty=formValues()!==initialForm;
  });
  if(window.parent===window)window.addEventListener("beforeunload",event=>{
    if(formDirty&&$("kb-dialog").open){event.preventDefault();event.returnValue=true;}
  });
  if (window.parent !== window) {
    window.modelUIResourceBeforeClose = async () => {
      if (saving) await saving.catch(()=>{});
      return !$("kb-dialog").open || !formDirty || confirm("知识库表单有未保存的修改，放弃修改并返回 Agent？");
    };
  }
  async function api(path = "", method = "GET", body, key) {
    const response = await fetch(base + path, {method, headers: body ? {"Content-Type":"application/json",...(key?{"Idempotency-Key":key}:{})} : {}, body:body ? JSON.stringify(body) : undefined})
      .catch(()=>{throw Error("网络请求中断。请保留输入，恢复后重试。");});
    const data = await response.json();
    if (!response.ok) {
      const error=Object.assign(new Error(data.error?.message || "知识库服务暂时不可用"),data.error||{},{status:response.status});
      if(access.denied(error)){
        $("new-library").disabled=true;
        $("apply-dialog").hidden=true;
        holdChunks(true);
      }
      throw error;
    }
    return data;
  }
  const tags=id=>[...new Set($(id).value.split(/[,，、]/).map(s=>s.trim()).filter(Boolean))];
  function tagField(id,values=[]){
    const wrap=field("标签（逗号分隔）",id,values.join("，"));wrap.querySelector("input").required=false;return wrap;
  }
  // 内容只在统一批准后生效，提交时沿用登记的实际版本。
  async function submitReview(info,change){
    const agentId=info.agentId, quality=QualityApi.scope(agentId);
    const {stableReleaseId}=await quality.releases();
    if(!stableReleaseId)throw Error("请先在工作台登记该 Agent 的稳定版本。");
    const owned=(info.references||[]).filter(ref=>ref.agentId===agentId);
    const baseReleaseId=owned.find(ref=>ref.releaseId===stableReleaseId)?.releaseId||owned[0]?.releaseId||stableReleaseId;
    const result=await quality.write(quality.agent+"/repairs",{baseReleaseId,dependencySelection:change});
    const link=el("a","ws-link","查看修复任务 ↗");
    link.target="_blank";link.rel="noopener";
    link.href="./quality.html"+ModelWorkspace.params({agent:agentId,view:"repairs",repairId:result.repairId});
    $("dialog-error").replaceChildren("已提交候选，全部引用方回归并批准后生效。 ",link);
    $("kb-dialog").dataset.submitted="1";
    $("apply-dialog").hidden=true;$("cancel-dialog").textContent="关闭";
    formDirty=false;
  }
  function compareContent(before,after){
    const comparison=el("div","kb-compare");
    for(const [label,item] of [["当前内容",before],["候选内容",after]]){
      const block=el("div");
      block.append(el("strong","",label));
      if(!item)block.append(el("p","","无"));
      else{
        block.append(el("p","",item.question??item.searchText),el("p","",item.answer??item.text));
        if(item.alternatives?.length)block.append(el("p","","相似问 · "+item.alternatives.join("、")));
        block.append(el("small","ws-muted",(item.active===false?"停用":"启用")+" · "+(item.tags?.join("、")||"无标签")));
      }
      comparison.append(block);
    }
    return comparison;
  }
  function reviewChange(error,after,chunk){
    const container=$("dialog-error");
    const diff=compareContent(chunk,after);
    $("dialog-fields").append(diff);
    diff.scrollIntoView({block:"center"});
    const status=el("span","","该库已受保护。请核对差异，提交后需经全部引用方回归。");
    const jump=action("转入候选修复","ws-link",async()=>{
      if(jump.disabled||saving)return;
      jump.disabled=true;$("apply-dialog").disabled=true;$("dialog-fields").inert=true;
      const change={objectKind:"knowledge",resourceId:error.libraryId||current.id,fieldPath:"content",
        chunkId:chunk?.id,sourceRevision:chunk?.revision,after};
      try {
        saving=submitReview(error,change);
        await saving;
      }catch(e){status.textContent=e.message;jump.disabled=false;$("dialog-fields").inert=false;}
      finally{saving=null;$("apply-dialog").disabled=false;}
    });
    const link=el("a","ws-link","打开质量工作台 ↗");
    link.target="_blank";link.rel="noopener";
    link.href="./quality.html"+ModelWorkspace.params({agent:error.agentId,view:"traffic",releases:"1"});
    container.replaceChildren(status," ",jump," ",link);
    $("apply-dialog").hidden=true;
    $("kb-form").addEventListener("input",()=>{
      if(container.contains(status)){container.replaceChildren();$("apply-dialog").hidden=false;}
      diff.remove();
    },{once:true});
    jump.focus({preventScroll:true});
  }
  function report(e) { if(!e.reported)$("kb-status").textContent = e.message; }
  let directory;
  let directoryTicket=0,directoryDelay,libraryPage=1,libraryPages=0,libraryTotal=0;
  let pendingLibrary="";
  function clearLibrary(){
    clearTimeout(delay);
    selection++;openTicket++;searchVersion++;
    pendingLibrary="";lastSearch=null;current=null;
    $("hits").replaceChildren();$("chunks").replaceChildren();
    $("chunks").removeAttribute("aria-busy");$("chunk-panel").classList.remove("kb-loading");
    $("kb-notice").replaceChildren();
    $("library-title").textContent=$("library-meta").textContent=$("kb-count").textContent="";
    $("kb-status").textContent="";
    $("kb-empty").textContent=libraries.length?"请从列表中选择知识库。":"当前列表为空，可切换分类或新建知识库。";
    drawLibraries();render();savePosition();
  }
  function drawLibraries() {
    $("library-count").textContent=libraryTotal;
    $("libraries").replaceChildren(...libraries.map(lib=>{
      const button=action("","kb-lib",async()=>{
        try{
          await select(lib.id);
          if(current?.id===lib.id)directory?.focus(lib.id);
        }catch(e){report(e);}
      });
      button.dataset.catalogId=lib.id;button.title=[lib.name,lib.path,lib.id].filter(Boolean).join("\n");
      const title=el("span","");
      title.append(el("strong","kb-name",lib.name));
      if(lib.path)title.append(el("small","kb-path",lib.path));
      button.append(WorkspaceUI.glyph("knowledge"),title,el("small","kb-chunk-total",lib.chunkCount==null?"":lib.chunkCount+" 条"));
      return button;
    }));
    if(!libraries.length){
      const params=new URLSearchParams(location.search);
      const filtered=$("library-filter").value||directory?.category||params.has("lib-tag")||params.has("lib-scene");
      $("libraries").append(el("small","ws-muted",filtered?"没有匹配的知识库":"暂无知识库"));
    }
    markLibrary();
    $("lib-nav").hidden=!!directory||libraryPages<2;
    $("lib-prev").disabled=libraryPage<=1;$("lib-next").disabled=libraryPage>=libraryPages;
    $("lib-page").textContent=libraryPage+" / "+libraryPages;
  }
  async function loadDirectory(page=1){
    clearTimeout(directoryDelay);
    const ticket=++directoryTicket,q=$("library-filter").value.trim();
    let data;
    if(await supportsCatalog){
      if(!directory){
        directory=DirectoryUI.management({kind:"knowledge",host:$("libraries"),input:$("library-filter"),compact:true,
          render:data=>{
            $("new-library").disabled=!access.can("edit");
            libraries=data.items;libraryTotal=data.total;libraryPage=data.page;libraryPages=data.pages;
            const selected=pendingLibrary||current?.id;
            if(selected&&!saving&&!$("kb-dialog").open&&!libraries.some(lib=>lib.id===selected)){
              clearLibrary();
            }else drawLibraries();
            $("libraries").scrollTop=0;
          },onError:error=>{
            if(error.status===401||error.status===403){
              access.denied(error);
              libraryTotal=libraryPages=0;libraries=[];
              $("new-library").disabled=true;
              if($("kb-dialog").open)$("kb-dialog").close();
              clearLibrary();
            }
          }});
        return directory.initial();
      }
      directory.refreshCounts();
      return directory.load(page);
    }else{
      const all=(await api()).items.filter(lib=>[lib.name,lib.id,...(lib.tags||[])].some(x=>x.toLowerCase().includes(q.toLowerCase())));
      const pages=Math.ceil(all.length/50);
      page=Math.min(page,pages||1);
      data={items:all.slice((page-1)*50,page*50),page,pages,total:all.length};
    }
    if(ticket!==directoryTicket)return false;
    libraries=data.items;libraryTotal=data.total;libraryPage=data.page;libraryPages=data.pages;
    drawLibraries();
    $("libraries").scrollTop=0;
    return true;
  }
  $("lib-prev").onclick=()=>loadDirectory(libraryPage-1).catch(report);
  $("lib-next").onclick=()=>loadDirectory(libraryPage+1).catch(report);
  $("library-filter").oninput=()=>{
    clearTimeout(directoryDelay);directoryTicket++;
    directoryDelay=setTimeout(()=>loadDirectory().catch(report),200);
  };
  const filters={q:"chunk-filter",kind:"chunk-kind",active:"chunk-active",source:"chunk-source",tags:"chunk-tags",sort:"chunk-sort",pageSize:"chunk-size"};
  const defaults={sort:"id",pageSize:"50"};
  let delay,openTicket=0;
  $("new-library").disabled=true;
  const supportsCatalog=access.load().then(h=>{
    $("new-library").disabled=!access.can("edit");
    return h?.capabilities?.catalog===true;
  });
  // 未升级的本机服务只支持小库详情，保留旧入口直至正式切换。
  async function legacyPage(id,params,target){
    const lib=await api("/"+id),q=params.q?.toLowerCase(),size=Number(params.pageSize);
    const source=params.source?.toLowerCase(),wanted=tags("chunk-tags");
    const rows=lib.chunks.filter(c=>
      (!params.kind||params.kind===c.kind)&&(!params.active||String(c.active)===params.active)
      &&(!source||[c.source,c.sheet].some(x=>x?.toLowerCase().includes(source)))
      &&(!wanted.length||wanted.some(t=>c.tags.includes(t)))
      &&(!q||c.id===q||[c.title,c.text,c.searchText,c.source,c.sheet,...c.tags].some(x=>x?.toLowerCase().includes(q))));
    if(params.sort==="id")rows.sort((a,b)=>a.id.localeCompare(b.id));
    const pages=Math.ceil(rows.length/size),page=Math.min(target,pages);
    return {...lib,all:lib.chunks,chunks:rows.slice(Math.max(0,(page-1)*size),page*size),pages,page,total:rows.length};
  }
  function criteria(){
    return Object.fromEntries(Object.entries(filters).map(([name,id])=>[name,$(id).value.trim()]).filter(([,v])=>v));
  }
  function showFilters(query){
    for(const [key,id] of Object.entries(filters)){
      const control=$(id);
      control.value=query.get("kb-"+key)||defaults[key]||"";
      if(control.selectedIndex===-1)control.value=defaults[key]||"";
    }
  }
  function savePosition(){
    const url=new URL(location.href);
    for(const key of Object.keys(filters))url.searchParams.delete("kb-"+key);
    for(const name of ["chunk","chunkRevision","kb-page","library"])url.searchParams.delete(name);
    if(current){
      url.searchParams.set("library",current.id);
      for(const [key,value] of Object.entries(criteria()))if(defaults[key]!==value)url.searchParams.set("kb-"+key,value);
      if(current.page>1)url.searchParams.set("kb-page",current.page);
    }
    history.replaceState(history.state,"",url);
  }
  let evidenceLibrary="";
  // 读取切片结束时保留左侧按钮，避免异步返回打断键盘选择或将滚动位置重置。
  function markLibrary(){
    for(const b of $("libraries").querySelectorAll("[data-catalog-id]"))
      b.setAttribute("aria-pressed",String(b.dataset.catalogId===current?.id));
    $("kb-detached").hidden=!current||!directory||libraries.some(lib=>lib.id===current.id)||window.parent!==window;
    if(!$("kb-detached").hidden)$("kb-detached").textContent="当前知识库不在这一页的筛选结果中。";
  }
  function render(){
    access.describe(current?.id);
    markLibrary();
    $("kb-empty").hidden=!!current;$("kb-detail").hidden=!current;
    const version=current?.id+":"+current?.revision;
    if(evidenceLibrary!==version){
      evidenceLibrary=version;
      $("kb-resource-impact").replaceChildren();
      if(current)document.dispatchEvent(new CustomEvent("knowledge-selected",{detail:{libraryId:current.id,revision:current.revision}}));
    }
    if(!current)return;
    $("library-title").textContent=current.name;
    const enabled=current.activeCount??current.all?.filter(row=>row.active).length;
    const available=enabled==null?"":(enabled?enabled+" 条启用":"暂无启用内容")+" · ";
    $("library-meta").textContent=available+[current.chunkCount+" 条切片","修订 "+current.revision,...current.tags].join(" · ");
    const refs=current.protectedReleases;
    $("kb-guard").hidden=!refs;
    $("kb-guard").textContent=current.restrictedReferences?"共享知识 · 该库存在受限引用，请联系有权核对全部引用的成员。":refs?"共享知识 · "+refs+" 个发布版本引用。内容修改需回归并统一发布。":"";
    const {chunks,page,pages,total}=current;
    $("chunks").replaceChildren(...chunks.map(ch=>{
      const button=action("","kb-row",()=>openChunk(ch.id,ch.revision));
      button.dataset.chunkId=ch.id;
      const label=ch.kind==="faq"?"FAQ":ch.source+(ch.sheet?" / "+ch.sheet:"")+" · 第 "+ch.line+" 行";
      button.append(el("small","",label+" · "+(ch.active?"已启用":"已停用")+" · "+ch.id),
        el("strong","",ch.title),el("span","",ch.text));
      if(ch.tags.length)button.append(el("small","",ch.tags.join(" · ")));
      return button;
    }));
    if(!total)$("chunks").append(el("p","ws-muted",current.chunkCount?"没有匹配的切片。请修改筛选或重置。":"尚无内容，可导入表格或添加 FAQ。"));
    $("kb-count").textContent="共 "+total+" 条"+(pages?" · "+page+" / "+pages:"");
    $("chunk-jump").value=page||"";$("chunk-jump").max=pages;
    $("chunk-jump").disabled=$("chunk-go").disabled=!pages;
    $("chunk-first").disabled=$("chunk-prev").disabled=page<=1;
    $("chunk-last").disabled=$("chunk-next").disabled=page>=pages;
    $("chunks").scrollTop=0;
    $("chunks").removeAttribute("aria-busy");
  }
  function holdChunks(hold){
    $("chunks").inert=$("kb-pages").inert=hold;
    for(const id of ["new-faq","import-table","rename-library","delete-library"])$(id).disabled=hold||!access.can("edit",current?.id);
    $("search-tab").disabled=!access.can("debug",current?.id);
  }
  async function select(id,page,continuation=false){
    if(!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id))throw Error("知识库编号无效。");
    clearTimeout(delay);
    const ticket=++selection,changed=current?.id!==id;
    pendingLibrary=id;
    openTicket++;
    const url=new URL(location.href);
    if(changed){
      const restoring=!current&&url.searchParams.get("library")===id;
      showFilters(restoring?url.searchParams:new URLSearchParams());
      page=restoring?Number(url.searchParams.get("kb-page"))||1:1;
      lastSearch=null;searchVersion++;
      $("hits").replaceChildren();$("search-panel").querySelector("button").disabled=false;
      tab(false);
    }
    let target=Number.isSafeInteger(page)&&page>0?page:changed?1:current.page||1;
    const params=criteria(),fresh=()=>ticket===selection;
    if(continuation&&current?.snapshot)params.snapshot=current.snapshot;
    $("chunks").inert=true;
    $("chunks").setAttribute("aria-busy","true");
    $("chunk-panel").classList.remove("kb-stale");
    $("kb-notice").textContent="正在读取切片…";
    $("chunk-panel").classList.add("kb-loading");
    let message="";
    try{
      for(let attempts=0;attempts<3;attempts++){
        let result;
        try{result=await supportsCatalog?await api("/"+id+"/chunks?"+new URLSearchParams({...params,page:target})):await legacyPage(id,params,target);}
        catch(e){
          if(!fresh())return;
          if(e.code==="PAGE_EXPIRED"){delete params.snapshot;message="原分页已失效，已按当前条件刷新。";continue;}
          if(e.code==="PAGE_RANGE"){target=e.pages||1;message="原页已不存在，已定位到有效页。";continue;}
          throw e;
        }
        if(!fresh())return;
        current=result;
        holdChunks(false);
        $("kb-status").textContent="";
        $("kb-notice").textContent=message||(result.changed?"内容有更新，当前页序保持不变。刷新后查看最新结果。":"");
        render();savePosition();return;
      }
      throw Error("切片更新频繁，请重试。");
    }catch(e){
      if(!fresh())return;
      if(e.status===401||e.status===403||e.code==="LIBRARY_NOT_FOUND")clearLibrary();
      else {
        const retry=action("重试","ws-link",async()=>{
          retry.disabled=true;
          await select(id,target).catch(report);
          if(document.activeElement===document.body&&!$("chunks").hasAttribute("aria-busy")){
            const box=current?$("kb-notice"):$("kb-empty");
            (box.querySelector("button:enabled")||$("chunk-filter")).focus();
          }
        });
        const hint=changed?"知识库读取失败。":"切片读取失败。";
        const stale=current?"下方是上次结果，暂不可编辑。":"";
        const box=current?$("kb-notice"):$("kb-empty");
        box.replaceChildren(el("span","",hint+stale+e.message)," ",retry);
        if(current){
          holdChunks(true);
          $("kb-count").textContent="上次结果 · "+current.total+" 条";
          $("chunk-panel").classList.add("kb-stale");
        }
        e.reported=true;
      }
      throw e;
    }finally{
      if(fresh()){pendingLibrary="";$("chunks").removeAttribute("aria-busy");$("chunk-panel").classList.remove("kb-loading");}
    }
  }
  function turnPage(page){
    if(!current||!Number.isInteger(page)||page<1||page>current.pages){
      $("kb-notice").textContent="请输入 1 至 "+(current?.pages||1)+" 的整数页码。";return;
    }
    select(current.id,page,true).catch(report);
  }
  $("chunk-first").onclick=()=>turnPage(1);
  $("chunk-prev").onclick=()=>turnPage(current.page-1);
  $("chunk-next").onclick=()=>turnPage(current.page+1);
  $("chunk-last").onclick=()=>turnPage(current.pages);
  $("chunk-go").onclick=()=>turnPage($("chunk-jump").valueAsNumber);
  $("chunk-jump").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();$("chunk-go").click();}};
  $("chunk-refresh").onclick=()=>select(current.id,current.page||1).catch(report);
  function searchChunks(wait=0){
    clearTimeout(delay);selection++;
    delay=setTimeout(()=>{if(current)select(current.id,1).catch(report);},wait);
  }
  $("chunk-reset").onclick=()=>{showFilters(new URLSearchParams());searchChunks();};
  for(const id of Object.values(filters)){
    const control=$(id);
    if(control.tagName==="SELECT")control.onchange=()=>searchChunks();
    else{
      control.oninput=()=>searchChunks(200);
      control.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();searchChunks();}};
    }
  }
  async function openChunk(chunkId,revision){
    const ticket=++openTicket,lib=current.id;
    try{
      const ch=await supportsCatalog?await api("/"+encodeURIComponent(lib)+"/chunks/"+encodeURIComponent(chunkId)):current.all?.find(c=>c.id===chunkId);
      if(!ch)throw Error("原来源已删除或不再可用。");
      if(ticket!==openTicket||current?.id!==lib||$("kb-dialog").open)return;
      editChunk(ch);
      if(revision&&String(ch.revision)!==String(revision))
        $("dialog-fields").prepend(el("p","kb-note","来源已更新。原记录为修订 "+revision+"，当前显示修订 "+ch.revision+"，不会修改原执行记录。"));
    }catch(e){
      if(ticket!==openTicket)return;
      $("kb-notice").textContent=e.message;report(e);toast(e.message);
    }
  }
  async function refresh(id=current?.id, requireTarget=false) {
    if(!await loadDirectory(libraryPage))return false;
    const selected=id||(requireTarget?null:libraries[0]?.id);
    if(selected){
      const restore=history.state?.dirFocus===selected;
      await select(selected);
      if(restore&&current?.id===selected)directory?.focus(selected);
    }
    else clearLibrary();
    return true;
  }
  function field(label,id,value="",kind="input") {
    const wrap=el("label","kb-field",label), input=el(kind);
    input.id=id;input.value=value;input.required=true;
    if(kind==="textarea")input.rows=4;
    wrap.append(input); return wrap;
  }
  function check(label,id,value=false) {
    const wrap=el("label","kb-check"), control=el("input");
    control.type="checkbox";control.id=id;control.checked=value;
    wrap.append(control,document.createTextNode(label));return wrap;
  }
  function dialog(title,submitLabel,fields,save) {
    formDirty = false;
    delete $("kb-dialog").dataset.savedMessage;delete $("kb-dialog").dataset.submitted;
    $("dialog-fields").oninput=null;$("dialog-fields").inert=false;
    $("apply-dialog").hidden=false;$("cancel-dialog").textContent="取消";
    $("kb-dialog").dataset.returnChunk = document.activeElement?.dataset.chunkId || "";
    $("dialog-title").textContent=title; $("apply-dialog").textContent=submitLabel;
    $("dialog-fields").replaceChildren(...fields); $("dialog-error").textContent="";
    initialForm=formValues();
    $("apply-dialog").disabled=false; submitDialog=save; $("kb-dialog").showModal();
    $("dialog-fields").querySelector('input:not([type="file"]):not([type="checkbox"]),textarea')?.focus();
  }
  $("kb-form").onsubmit=async event=>{
    event.preventDefault();
    if($("apply-dialog").disabled||$("apply-dialog").hidden||saving)return;
    for(const [key,name] of [["kb-name","知识库名称"],["kb-question","标准问题"],["kb-answer","答案"],["kb-index","检索文本"],["kb-text","切片正文"]]){
      const control=$(key);
      if(control&&!control.value.trim()){
        $("dialog-error").textContent="请输入"+name+"。";
        ResourceForms.mark(control,$("dialog-error"));
        return;
      }
    }
    const btn=$("apply-dialog");
    btn.disabled=true;$("dialog-fields").inert=true;$("dialog-error").textContent="处理中…";
    saving = (async () => {
      try {
        const id=await submitDialog();
        if(id===null)return;
        let refreshed = false;
        try{refreshed=await refresh(id);}catch(e){report(e);}
        const returnChunk = $("kb-dialog").dataset.returnChunk;
        $("kb-dialog").close();
        if(!refreshed){
          const message="已保存，列表刷新失败。请重试读取，无需重复提交。";
          $("kb-status").textContent=message;
          toast(message);return;
        }
        toast($("kb-dialog").dataset.savedMessage||"知识库已更新");
        if (!current) return;
        if (returnChunk) {
          const row = $("chunks").querySelector('[data-chunk-id="'+CSS.escape(returnChunk)+'"]');
          const target = $("search-panel").hidden ? row || $("chunk-filter") : $("hits");
          target.focus({preventScroll:true});
          if(row&&target===row)row.scrollIntoView({block:"nearest"});
        }
        if (lastSearch) void runSearch(lastSearch,{returnChunk,refresh:true});
      } catch(e){$("dialog-error").textContent=e.message;}
    })();
    try { await saving; } finally { btn.disabled=false; saving=null; if(!$("kb-dialog").dataset.submitted)$("dialog-fields").inert=false; }
  };
  function closeDialog(){
    if(saving||(formDirty&&!confirm("放弃本次未保存的修改？")))return;
    $("kb-dialog").close();
  }
  $("cancel-dialog").onclick=$("close-dialog").onclick=closeDialog;
  $("kb-dialog").addEventListener("cancel",event=>{event.preventDefault();closeDialog();});
  $("new-library").onclick=()=>{
    const submissionId=crypto.randomUUID();
    const choice=directory?DirectoryUI.creation("knowledge",directory.category):null;
    const fields=[field("知识库名称","kb-name"),tagField("kb-lib-tags")];
    if(choice)fields.push(choice.box);
    dialog("新建知识库","创建",fields,async()=>(await api("","POST",{name:$("kb-name").value,
      tags:tags("kb-lib-tags"),...choice?.read()},submissionId)).id);
  };
  $("rename-library").onclick=()=>{
    const {id,name,revision}=current;
    dialog("修改知识库名称","保存",[field("知识库名称","kb-name",name),tagField("kb-lib-tags",current.tags)],async()=>(await api("/"+id,"PUT",{name:$("kb-name").value,revision,tags:tags("kb-lib-tags")})).id);
  };
  $("delete-library").onclick=()=>{
    const {id,name,revision}=current;
    dialog("移除知识库","确认移除",[el("p","","移除「"+name+"」及其中所有切片？引用此库的画布下次运行将提示知识库不可用，历史请求保留当时的命中。")],async()=>{await api("/"+id,"DELETE",{revision});return "";});
  };
  function showIndexPlan(note,data){
    if(!data){note.textContent="";return;}
    const count=data.maxTokens?"最长 "+data.maxTokens+" 个词元，单段上限 "+data.limitTokens+"。":"";
    const segmented=data.splitRows?data.splitRows+" 条长文需要分段，共索引 "+data.segments+" 段。按最相关段评分，每条只返回一次完整正文。":"";
    note.textContent=[data.warning,count,segmented].filter(Boolean).join(" ");
  }
  function editChunk(chunk) {
    const {id,revision}=current;
    const faq=!chunk||chunk.kind==="faq",submissionId=crypto.randomUUID();
    const fields=[];
    if(chunk){
      const identity=el("p","ws-muted","切片 ID　"+chunk.id+" · 修订 "+chunk.revision);
      identity.classList.add("kb-chunk-id");fields.push(identity);
    }
    if(faq) {
      fields.push(field("标准问题","kb-question",chunk?.question), field("答案","kb-answer",chunk?.answer,"textarea"),field("相似问（可选，每行一个）","kb-alternatives",(chunk?.alternatives||[]).join("\n"),"textarea"));
    }else{
      fields.push(el("p","ws-muted",chunk.source+" · "+(chunk.sheet?chunk.sheet+" · ":"")+"第 "+chunk.line+" 行"));
      const original=el("details");original.open=true;original.append(el("summary","","原始表格行"));
      const props=el("dl","kb-source");
      Object.entries(chunk.original||{}).forEach(([k,v])=>props.append(el("dt","",k),el("dd","",v)));
      original.append(props);fields.push(original,field("用于检索的文本","kb-index",chunk.searchText,"textarea"),field("返回给下游的正文","kb-text",chunk.text,"textarea"));
    }
    const segmentNote=el("p","kb-index-plan");
    segmentNote.setAttribute("role","status");
    fields.push(segmentNote,tagField("kb-chunk-tags",chunk?.tags));
    if(chunk) fields.push(check("启用此切片","kb-active",chunk.active));
    dialog(chunk?(faq?"编辑 FAQ":"编辑表格切片"):"添加 FAQ","保存",fields,async()=>{
      const body=faq?{question:$("kb-question").value,answer:$("kb-answer").value,alternatives:$("kb-alternatives").value.split("\n").map(s=>s.trim()).filter(Boolean)}:{searchText:$("kb-index").value,text:$("kb-text").value};
      body.tags=tags("kb-chunk-tags");
      try {
        if(chunk) await api("/"+id+"/chunks/"+chunk.id,"PUT",{...body,active:$("kb-active").checked,revision:chunk.revision});
        else await api("/"+id+"/faqs","POST",{...body,revision},submissionId);
      } catch(e) {
        if(e.code!=="KNOWLEDGE_REVIEW_REQUIRED"||!e.agentId)throw e;
        reviewChange(e,{...body,active:chunk?$("kb-active").checked:true},chunk);
        return null;
      }
      return id;
    });
    if (faq) $("kb-alternatives").required=false;
    if(!access.can("edit",id)){
      $("dialog-title").textContent=faq?"查看 FAQ · 只读":"查看表格切片 · 只读";
      $("apply-dialog").hidden=true;
      $("cancel-dialog").textContent="关闭";
      for(const field of $("dialog-fields").querySelectorAll("input,textarea")){
        if(field.type==="checkbox")field.disabled=true;
        else field.readOnly=true;
      }
      return;
    }
    let pending,sequence=0;
    const inspect=()=>{
      clearTimeout(pending);
      const ticket=++sequence;
      const searchText=faq?[...new Set([$("kb-question").value.trim(),...$("kb-alternatives").value.split("\n").map(s=>s.trim()).filter(Boolean)])].join("\n"):$("kb-index").value.trim();
      segmentNote.textContent=searchText.length>510?"正在核对检索分段…":"";
      if(searchText.length<=510)return;
      pending=setTimeout(async()=>{
        if(!segmentNote.isConnected||!$("kb-dialog").open)return;
        try{
          const plan=await api("/"+id+"/index-preview","POST",{searchText});
          if(ticket===sequence)showIndexPlan(segmentNote,plan);
        }catch(e){if(ticket===sequence)segmentNote.textContent="暂时无法检查分段。"+e.message;}
      },250);
    };
    for(const key of faq?["kb-question","kb-alternatives"]:["kb-index"])$(key).addEventListener("input",inspect);
    inspect();
  }
  $("new-faq").onclick=()=>editChunk(null);

  function tab(search){
    $("chunks-tab").setAttribute("aria-pressed",String(!search));
    $("search-tab").setAttribute("aria-pressed",String(search));
    $("chunk-panel").hidden=search; $("search-panel").hidden=!search;
  }
  $("chunks-tab").onclick=()=>tab(false);$("search-tab").onclick=()=>tab(true);
  async function runSearch(payload,{returnChunk,refresh=false}={}) {
    if(!access.can("debug",current?.id))return;
    const token=++searchVersion, libraryId=current.id;
    lastSearch=payload;
    const button=$("search-panel").querySelector("button");
    // 保存后自动重查时保留原生表单的回车提交，新问题用 searchVersion 接管结果。
    button.disabled=!refresh;$("hits").textContent="正在计算本机语义向量与关键词得分…";
    try {
      const result=await api("/"+libraryId+"/search","POST",payload);
      if(token!==searchVersion || current?.id!==libraryId)return;
      $("hits").replaceChildren();
      const scope=payload.contentTags.length ? " · "+payload.contentTags.join("、") : "";
      $("hits").append(el("small","ws-muted","本次试检 · "+result.libraryName+" · 修订 "+result.revision+" · "+result.model));
      $("hits").append(el("p","ws-muted","「"+payload.query+"」"+scope+" · "+(result.hits.length?"命中 "+result.hits.length+" 条":"没有命中相关切片。")));
      if(result.clarification)$("hits").append(el("p","kb-note",result.clarification));
      if(result.budget){
        const b=result.budget,box=el("div","kb-budget");
        box.append(el("strong","","节点正文 "+b.usedBytes.toLocaleString()+" / "+b.limitBytes.toLocaleString()+" 字节"),
          el("div","ws-muted","候选 "+b.requestedHits+" 条（含分隔符合计 "+b.requestedBytes.toLocaleString()+" 字节） · 保留 "+b.selectedHits+" 条"));
        if(b.excluded.length){
          box.append(el("p","","已按排名整条排除 "+b.excluded.length+" 条。请缩短展示内容，或减少返回条数。"));
          for(const h of b.excluded)box.append(el("div","",h.rank+". "+h.title+" · "+h.bytes.toLocaleString()+" 字节 · "+(h.reason==="text"?"正文超限":"记录超限")));
        }
        box.append(el("small","ws-muted","实际节点记录还包含上游变量，合计不得超过 "+(b.recordLimitBytes/1024)+" KiB。"));
        $("hits").append(box);
      }
      result.hits.forEach(hit=>{
        const item=el("article","kb-hit");
        item.append(el("strong","",hit.rank+". "+hit.title),el("p","",hit.text),el("small","","综合 "+hit.score.toFixed(3)+" · 关键词 "+hit.keywordScore.toFixed(3)+" · 语义 "+hit.semanticScore.toFixed(3)+" · 修订 "+hit.revision+" · "+(hit.tags||[]).join("、")));
        item.append(el("br"),el("small","ws-muted",hit.source+(hit.sheet?" / "+hit.sheet:"")+(hit.line?" · 第 "+hit.line+" 行":"")+" · "+hit.id));
        if(hit.semanticSegments>1)item.append(el("div","kb-index-plan","语义最相关段 "+hit.semanticSegment+" / "+hit.semanticSegments+(hit.semanticTokens?" · 共 "+hit.semanticTokens+" 个词元":"")));
        if(hit.segmentWarning)item.append(el("div","kb-index-plan",hit.segmentWarning));
        const source=action("查看来源","ws-link",()=>openChunk(hit.id,hit.revision));
        source.dataset.chunkId=hit.id;
        item.append(el("br"),source);
        $("hits").append(item);
      });
    } catch(e){if(token===searchVersion)$("hits").textContent=e.message;}
    finally{if(token===searchVersion)button.disabled=false;}
    if(token===searchVersion && returnChunk && document.activeElement===$("hits")) {
      const source=$("hits").querySelector('[data-chunk-id="'+CSS.escape(returnChunk)+'"]');
      (source || button).focus({preventScroll:true});
    }
  }
  $("search-panel").onsubmit=event=>{
    event.preventDefault();
    if(current) void runSearch({query:$("test-query").value.trim(),topK:Number($("test-top").value),contentTags:tags("test-tags")});
  };
  $("import-table").onclick=()=>{
    const {id,revision}=current; const picker=el("input");picker.type="file";picker.id="kb-file";picker.required=true;picker.accept=".csv,.xlsx";
    const label=el("label","kb-field","选择 UTF-8 CSV 或 XLSX 首张工作表（最多 700 KB、500 行）");
    label.append(picker,el("small","kb-note","XLSX 请先重新计算，再将首张工作表中的公式粘贴为纯值。"));
    const mapping=el("div","kb-table-wrap"), sample=el("div","kb-table-wrap");let file, preview,ticket=0,prior;
    function mappedColumns(){
      const selection={};
      for(const key of ["search","display","metadata","exact"])
        selection[key]=[...mapping.querySelectorAll("input[data-kind='"+key+"']:checked")].map(n=>n.value);
      if(!selection.exact.length)delete selection.exact;
      if($("kb-identity").value)selection.identityColumn=$("kb-identity").value;
      return selection;
    }
    const changes=el("div","kb-diff");
    let reviewed="",protectedImport=false,submissionId=crypto.randomUUID();
    function invalidate(){
      reviewed="";protectedImport=false;submissionId=crypto.randomUUID();
      changes.replaceChildren();$("apply-dialog").textContent="导入切片";$("dialog-error").textContent="";
    }
    dialog("导入字段表格","导入切片",[label,tagField("kb-import-tags"),mapping,sample,check("替换库内同名工作表及其编辑过的切片","kb-replace"),changes],async()=>{
      if(!preview)throw Error("请先预览表格并确认映射。");
      const selection=mappedColumns();
      const body={...file,revision,mapping:selection,...(tags("kb-import-tags").length?{tags:tags("kb-import-tags")} : {}),replace:$("kb-replace").checked};
      if(body.replace&&!await supportsCatalog&&current.all?.some(c=>!c.active&&c.source===body.filename&&c.sheet===preview.sheet)
          &&!confirm("旧版覆盖导入会恢复该来源中已停用的切片，请确认继续。"))return null;
      if((body.replace||current.protectedReleases)&&await supportsCatalog){
        const signature=JSON.stringify(body);
        if(reviewed!==signature){
          const diff=await api("/"+id+"/import-preview","POST",body);
          changes.replaceChildren(el("strong","", "新增 "+diff.added+" · 更新 "+diff.updated+" · 删除 "+diff.removed+" · 重新启用 "+diff.reactivated));
          const details=el("details");details.append(el("summary","","查看逐行影响"));
          for(const change of diff.changes){
            const verb={add:"新增",update:"更新",delete:"删除"}[change.action];
            details.append(el("p","kb-row-diff",verb+" · "+(change.previousLine?"原第 "+change.previousLine+" 行 ":"")+
              (change.line?"第 "+change.line+" 行 ":"")+(change.reactivate?"重新启用 ":"")+
              (change.action==="add"?"":change.id||"")));
            if(change.before||change.after)
              details.append(compareContent(change.before?{...change.before,active:change.wasActive}:null,change.after));
          }
          changes.append(details);
          protectedImport=!!diff.protectedReleases;
          if(diff.restrictedReferences){
            $("dialog-error").textContent="存在受限引用，请由能核对全部引用的成员提交变更。";return null;
          }
          if(protectedImport)changes.append(el("p","kb-note","本库有 "+diff.protectedReleases+" 个受保护的引用版本。提交整批候选后，各引用方均须回归并经统一批准，当前内容保持不变。"));
          if(diff.reactivated)changes.append(check("确认重新启用新表第 "+diff.restoreLines.join("、")+" 行","kb-reactivate"));
          if(!diff.changes.length){
            $("dialog-error").textContent="内容与当前版本一致，无需导入。";
            changes.scrollIntoView({block:"center"});return null;
          }
          reviewed=signature;$("apply-dialog").textContent=protectedImport?"提交共享候选":"确认导入";
          $("dialog-error").textContent="请核对导入影响。";changes.scrollIntoView({block:"center"});return null;
        }
        if($("kb-reactivate")){
          if(!$("kb-reactivate").checked)throw Error("请确认重新启用，或取消本次导入。");
          body.confirmReactivation=true;
        }
      }
      if(protectedImport){
        const staged=await api("/"+id+"/import-review","POST",body,submissionId);
        await submitReview(staged,staged.change);
        return null;
      }
      const result=await api("/"+id+"/import","POST",body,submissionId);
      $("kb-dialog").dataset.savedMessage="已导入 "+result.imported+" 条，库中共 "+result.library.chunkCount+" 条";return id;
    });
    $("dialog-fields").oninput=e=>{if(!changes.contains(e.target))invalidate();};
    $("apply-dialog").disabled=true;
    picker.onchange=async()=>{
      if(preview&&file)prior={source:file.filename,sheet:preview.sheet,columns:preview.columns,selection:mappedColumns()};
      const t=++ticket;preview=null;file=null;mapping.replaceChildren();sample.replaceChildren();$("apply-dialog").disabled=true;
      const chosen=picker.files[0];if(!chosen)return;
      try{
        if(chosen.size>700000)throw Error("文件超过 700 KB。");
        const bytes=new Uint8Array(await chosen.arrayBuffer());let raw="";
        for(let i=0;i<bytes.length;i+=16384)raw+=String.fromCharCode(...bytes.subarray(i,i+16384));
        const payload={filename:chosen.name,data:btoa(raw)};
        $("dialog-error").textContent="正在读取表格…";
        const data=await api(await supportsCatalog?"/"+id+"/preview":"/preview","POST",{...payload,libraryId:id});
        if(t!==ticket||!picker.isConnected)return;
        file=payload;preview=data;$("dialog-error").textContent="";$("apply-dialog").disabled=false;
        mapping.append(el("h3","","列映射"));
        // 只在本次对话内重用同一来源的同名列。新列未经核对不得自动加入检索或展示。
        const same=prior&&prior.source===file.filename&&prior.sheet===data.sheet;
        if(same){
          const count=data.columns.filter(c=>prior.columns.includes(c)).length;
          const note=el("p","kb-note","沿用 "+count+" 列的映射。新增 "+(data.columns.length-count)+" 列未勾选，原有 "+(prior.columns.length-count)+" 列已移除。");
          if(prior.selection.identityColumn&&!data.columns.includes(prior.selection.identityColumn)){
            $("kb-replace").checked=false;
            note.append("原识别列已移除，已取消覆盖，请重新核对。");
          }
          mapping.append(note);
        }else if(prior){
          $("kb-replace").checked=false;
          mapping.append(el("p","kb-note","来源已更换，请重新核对列映射和覆盖设置。"));
        }
        const identity=el("select");identity.id="kb-identity";
        identity.add(new Option("按完整原始行匹配",""));
        for(const column of data.columns)identity.add(new Option(column,column));
        const key=same?prior.selection.identityColumn:data.identityColumn||current.all?.find(c=>c.source===file.filename&&c.sheet===data.sheet)?.mapping?.identityColumn;
        if(key&&data.columns.includes(key))identity.value=key;
        const keyField=el("label","kb-field","覆盖导入时的唯一识别列");
        keyField.append(identity,el("small","","匹配成功的行继承原标签。若内容会修改，请选择值唯一且稳定的列。填写导入标签会统一替换。"));
        mapping.append(keyField,el("p","ws-muted","精确标识列适用于 K100、AB-102 等字母数字型号。选择后按该列完整匹配，忽略大小写和全半角。"));
        const table=el("table"), head=table.createTHead().insertRow();
        ["原始列","参与检索","展示","元数据","精确标识"].forEach(name=>head.append(el("th","",name)));
        const tbody=table.createTBody();
        const segmentNote=el("p","kb-index-plan");
        segmentNote.setAttribute("role","status");
        showIndexPlan(segmentNote,data.indexing);
        let pending,sequence=0;
        const inspect=()=>{
          clearTimeout(pending);
          const seq=++sequence;
          const search=[...table.querySelectorAll("input[data-kind='search']:checked")].map(n=>n.value);
          segmentNote.textContent=search.length?"正在核对分段…":"请选择检索列。";
          if(!search.length)return;
          pending=setTimeout(async()=>{
            if(!table.isConnected||!$("kb-dialog").open)return;
            try{
              const plan=await api("/"+id+"/preview","POST",{...payload,libraryId:id,search});
              if(seq===sequence)showIndexPlan(segmentNote,plan.indexing);
            }catch(e){if(seq===sequence)segmentNote.textContent="暂时无法检查分段。"+e.message;}
          },250);
        };
        table.addEventListener("change",e=>{if(["search","exact"].includes(e.target.dataset.kind))inspect();});
        for(const column of data.columns){
          const row=tbody.insertRow(); row.append(el("th","",column));
          for(const [key,caption] of [["search","检索"],["display","展示"],["metadata","元数据"],["exact","精确标识"]]){
            const c=el("input");c.type="checkbox";c.dataset.kind=key;c.value=column;c.checked=key==="search"||key==="display";
            if(key==="exact"){
              const search=row.querySelector("[data-kind=search]");
              c.checked=!!data.exactColumns?.includes(column);
              c.onchange=()=>{if(c.checked)search.checked=true;};
              search.onchange=()=>{if(!search.checked)c.checked=false;};
            }
            if(same)c.checked=!!prior.selection[key]?.includes(column);
            c.setAttribute("aria-label",column+" "+caption);row.insertCell().append(c);
          }
        }
        mapping.append(table,segmentNote);sample.append(el("h3","","预览 · 共 "+data.rowCount+" 行"));
        if(same)inspect();
        if(!formDirty)initialForm=formValues();
        const grid=el("table"), h=grid.createTHead().insertRow();h.append(el("th","","行号"));data.columns.forEach(c=>h.append(el("th","",c)));
        const body=grid.createTBody();
        data.preview.forEach(r=>{const tr=body.insertRow();tr.insertCell().textContent=r.line;data.columns.forEach(c=>tr.insertCell().textContent=r.original[c]);});sample.append(grid);
      }catch(e){if(t===ticket&&picker.isConnected)$("dialog-error").textContent=e.message;}
    };
  };
  const initial=new URLSearchParams(location.search),initialLibrary=initial.get("library");
  refresh(initialLibrary,Boolean(initialLibrary)).then(()=>{
    if(initial.get("chunk")&&current?.id===initialLibrary)openChunk(initial.get("chunk"),initial.get("chunkRevision"));
  }).catch(report);
})();
