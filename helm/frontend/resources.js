(async()=>{
  "use strict";
  if(!await window.HelmDirectoryReady)return;
  const $=id=>document.getElementById(id), {el,action,link,empty}=WorkspaceUI;
  const qs=new URLSearchParams(location.search), names={agents:"Agent",workflows:"工作流",knowledge:"知识库",functions:"函数"};
  const kind=Object.hasOwn(names,qs.get("kind"))?qs.get("kind"):"agents";
  const endpoint="/catalog/"+kind;
  const request=(url,method="GET",body)=>ModelUIRequest(endpoint+url,body?{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});
  const params=ModelWorkspace.params;
  const selected=new Map(),expanded=new Set();
  let category=qs.get("category")||"",path="",scenes=[],applied={},snapshot="start",data,version=0,treeTicket=0;
  const dialog=$("dialog"),fields=$("fields");
  for(const [key,title] of Object.entries(names)){
    const a=link(title,"./resources.html?kind="+key);
    if(key===kind)a.setAttribute("aria-current","page");
    $("kinds").append(a);
  }
  $("manage").href="./"+kind+".html";
  $("manage").textContent="返回"+({agents:" Agent 管理",workflows:"工作流管理",knowledge:"知识库",functions:"函数管理"})[kind];
  $("purpose").hidden=$("type").hidden=kind!=="workflows";
  $("scenes").hidden=$("scene-filter").hidden=kind!=="knowledge";
  $("term").value=qs.get("q")||"";
  $("tag").hidden=kind!=="knowledge";
  $("tag").value=kind==="knowledge"?qs.get("tag")||"":"";
  for(const [id,key] of [["type","type"],["purpose","purpose"],["sort","sort"],["size","size"]]){
    if([...$(id).options].some(o=>o.value===qs.get(key)))$(id).value=qs.get(key);
  }
  const chosenScenes=new Set((qs.get("scene")||"").split(",").filter(Boolean));
  let returnId=null,editTicket=0;
  const detail=key=>request("/categories/"+encodeURIComponent(key));
  function error(ex){$("error").textContent=ex.message;$("error").hidden=false;}
  function edit(title,content,submit,save){
    fields.replaceChildren(...content);
    $("dialog-title").textContent=title;
    $("dialog-error").textContent="";
    $("submit").hidden=!save;
    $("submit").textContent=submit;
    $("editor").onsubmit=async e=>{
      e.preventDefault();
      if(!save||$("submit").disabled)return;
      $("submit").disabled=true;
      try{
        await save();
        try{localStorage.setItem("helm.directory.changed."+kind,crypto.randomUUID());}catch{}
        dialog.close();
        await refresh();
      }catch(ex){
        if(ex.status===403||ex.status===404||ex.code==="CATALOG_CONFLICT"&&$("dialog-title").textContent==="移动到分类"){
          dialog.close();selected.clear();sync();
          await refresh();error(ex);
        }else $("dialog-error").textContent=ex.message;
      }
      finally{$("submit").disabled=false;}
    };
    if(!dialog.open)dialog.showModal();
    fields.querySelector("input,select")?.focus();
  }
  $("cancel").onclick=$("close").onclick=()=>dialog.close();
  function textInput(name,value=""){
    const i=el("input");i.placeholder=name;i.setAttribute("aria-label",name);
    i.value=value;i.required=true;i.maxLength=120;return i;
  }
  function picker(id,label,except){
    const input=textInput("搜索目标分类");input.required=false;input.type="search";
    const list=el("select");list.setAttribute("aria-label","目标分类");
    list.add(new Option(id?"保留当前分类":label,id||""));
    const note=el("small","ws-muted");
    const nav=el("div","pick-nav");
    const prev=action("上一组","ws-link",()=>find(page-1)),next=action("下一组","ws-link",()=>find(page+1));
    nav.append(prev,note,next);
    let ticket=0,page=1,delay;
    async function find(target=1){
      const n=++ticket;
      try{
        const result=await request("/categories"+params({q:input.value.trim(),browse:"all",size:50,page:target}));
        if(n!==ticket)return;
        const old=list.value,caption=list.selectedOptions[0]?.text;
        page=result.page;
        list.replaceChildren(new Option(label,""));
        if(id)list.add(new Option("保留当前分类",id));
        for(const x of result.items)if(x.id!==except&&x.id!==id)list.add(new Option(x.path,x.id));
        if(old&&![...list.options].some(o=>o.value===old))list.add(new Option(caption,old));
        list.value=old;
        note.textContent=result.items.length?"第 "+page+" 组":"无匹配分类";
        prev.disabled=page===1;next.disabled=!result.more;
        nav.hidden=page===1&&!result.more&&!!result.items.length;
      }catch(ex){nav.hidden=false;note.textContent=ex.message;}
    }
    input.oninput=()=>{ticket++;clearTimeout(delay);delay=setTimeout(()=>find(),160);};
    input.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();clearTimeout(delay);find();}};
    void find();
    return {controls:[input,list,nav],read:()=>list.value};
  }
  function categoryForm(item,mode){
    const editing=mode==="edit";
    const name=textInput("分类名称",editing?item.name:"");
    const parent=picker(editing?item.parentId:item?.id,"顶层",editing?item.id:null);
    const affected=editing?item.path+" · 包含 "+item.descendantCount+" 个下级分类、"+item.resourceCount+
        " 项资源（其中直属 "+item.directCount+" 项）。":item?"上级分类 · "+item.path:"新建顶层分类";
    const content=[el("p","",affected),name,...parent.controls];
    if(editing){
      const preview=el("p","pick-impact");
      const update=()=>{
        const to=parent.read();
        if(to===(item.parentId||"")){preview.textContent="";return;}
        preview.textContent="将移至 "+(to?parent.controls[1].selectedOptions[0].text:"顶层")+" / "+
          name.value.trim()+"，所有下级分类和资源随之移动。";
      };
      name.oninput=parent.controls[1].onchange=update;
      content.push(preview,action("新建子分类","ws-link",()=>categoryForm(item,"add")),
        action("删除空分类","ws-link",()=>edit("删除分类",[el("p","",affected),
          el("p","",item.descendantCount||item.resourceCount?"请先移动子分类和已归类的资源。":"确认后无法恢复此分类。")],
          "确认删除",async()=>{
            await request("/categories/"+item.id,"DELETE",{revision:item.revision,impactKey:item.impactKey});
            if(item.id===category){category="";path="";selected.clear();}
          })));
    }
    edit(editing?"编辑分类":"新建分类",content,"保存",async()=>{
      const result=await request("/categories"+(editing?"/"+item.id:""),editing?"PUT":"POST",
        {name:name.value.trim(),parentId:parent.read(),revision:item?.revision,impactKey:editing?item.impactKey:undefined});
      if(result.parentId)expanded.add(result.parentId);
      if(category===result.id)path=result.path;
    });
  }
  $("new-category").onclick=()=>{editTicket++;categoryForm(null,"add");};
  function move(items){
    const target=picker(null,"未分类");
    edit("移动到分类",[el("p","","本次只移动选中的 "+items.length+" 项。"),...target.controls],"确认移动",async()=>{
      await request("/assign","POST",{items:items.map(x=>({id:x.id,expected:x.categoryId})),categoryId:target.read()});
      selected.clear();
    });
  }
  function sceneForm(scene){
    const name=textInput("场景名称",scene?.name);
    const content=[name];
    if(scene)content.push(action("删除场景","ws-link",()=>edit("删除场景",[el("p","",scene.name+" · 已关联 "+scene.count+" 个库，请先解除关联。")],"确认删除",async()=>{
      await request("/scenes/"+scene.id,"DELETE",{revision:scene.revision});chosenScenes.delete(scene.id);
    })));
    edit(scene?"修改场景":"新建场景",content,"保存",()=>request("/scenes"+(scene?"/"+scene.id:""),scene?"PUT":"POST",{name:name.value,revision:scene?.revision}));
  }
  $("scenes").onclick=()=>{
    const find=textInput("按名称查找场景");find.required=false;find.type="search";
    find.oninput=()=>{
      for(const item of fields.querySelectorAll(".selection-row"))
        item.hidden=!item.querySelector("span").textContent.toLowerCase().includes(find.value.trim().toLowerCase());
    };
    edit("知识库场景",[find,
    el("p","","场景只用于管理和选库，不改变已绑定的知识或召回范围。"),
    action("＋ 新建场景","ws-secondary",()=>sceneForm()),
    ...scenes.map(x=>{const r=el("div","selection-row");r.append(el("span","",x.name+" · "+x.count+" 个库"),action("编辑","ws-link",()=>sceneForm(x)));return r;})
  ]);
  };
  function checkLabel(id,name,set,update){
    const label=el("label"),input=el("input");input.type="checkbox";input.checked=set.has(id);
    input.onchange=()=>{if(input.checked)set.add(id);else set.delete(id);update?.(id);};
    label.append(input,name);return label;
  }
  function assignScenes(row){
    const checked=new Set(row.scenes);
    if(!scenes.length){$("scenes").click();return;}
    edit("设置场景",[el("p","",row.name+" · 仅用于管理和选库"),...scenes.map(s=>checkLabel(s.id,s.name,checked))],"保存",
      ()=>request("/items/"+row.id+"/scenes","PUT",{expected:row.scenes,scenes:[...checked]}));
  }
  function drawScenes(){
    $("scene-filter").replaceChildren(...[{id:"none",name:"未指定场景"},...scenes].map(s=>checkLabel(s.id,s.name,chosenScenes,id=>{
      if(id==="none"&&chosenScenes.has(id)){chosenScenes.clear();chosenScenes.add(id);}
      else chosenScenes.delete("none");
      if(!change())restore();drawScenes();
    })));
  }
  async function tree(locate=false){
    const ticket=++treeTicket,term=$("find-category").value.trim();
    const host=$("tree"),pages=new Map();
    const key=category;
    if(!term&&key&&key!=="none"){
      const branch=await detail(key);
      if(ticket!==treeTicket)return;
      for(const step of branch.trail){
        pages.set(step.parentId||"",step.page);
        if(step.id!==key)expanded.add(step.id);
      }
    }
    function choice(name,key){
      const button=action(name,"tree-label",()=>{
        const old=category;category=key;
        if(!change()){category=old;return;}
        path=name;
        host.querySelectorAll("[aria-current]").forEach(b=>b.removeAttribute("aria-current"));
        button.setAttribute("aria-current","true");
        if(term&&key&&key!=="none"){
          $("find-category").value="";
          tree(true).catch(error);
        }
      });
      if(category===key)button.setAttribute("aria-current","true");
      return button;
    }
    async function level(parent,box,page=pages.get(parent)||1,direction=0){
      const result=await request("/categories"+params({parentId:parent,q:term,page}));
      if(ticket!==treeTicket)return;
      const rows=document.createDocumentFragment();
      if(direction<0)box.querySelector(":scope > .tree-prev")?.remove();
      if(direction>0)box.querySelector(":scope > .tree-more")?.remove();
      if(page>1&&direction<=0)rows.append(action("加载前一组分类","ws-link tree-prev",more=>{more.currentTarget.disabled=true;level(parent,box,page-1,-1).catch(error);}));
      for(const x of result.items){
        const line=el("div","tree-line"),sub=el("div","tree-level");
        const expand=action("›","ws-icon",async()=>{
          if(!expanded.delete(x.id)){expanded.add(x.id);await show().catch(error);}
          else{sub.hidden=true;expand.textContent="›";expand.setAttribute("aria-expanded","false");}
        });
        expand.setAttribute("aria-label","展开 "+x.path);expand.setAttribute("aria-expanded","false");
        expand.style.visibility=x.hasChildren&&!term?"visible":"hidden";expand.disabled=!x.hasChildren||!!term;
        const show=async()=>{
          expand.textContent="⌄";expand.setAttribute("aria-expanded","true");sub.hidden=false;
          if(!sub.children.length)await level(x.id,sub);
        };
        const label=choice(term?x.path:x.name,x.id);label.title=x.path;
        const settings=action("⋯","ws-icon",async()=>{
          const n=++editTicket;
          try{
            const item=await detail(x.id);
            if(n===editTicket&&settings.isConnected)categoryForm(item,"edit");
          }catch(e){if(n===editTicket)error(e);}
        });
        settings.setAttribute("aria-label","编辑 "+x.path);
        line.append(expand,label,settings);rows.append(line,sub);
        if(!term&&expanded.has(x.id))await show();
      }
      if(result.more&&direction>=0)rows.append(action("加载更多分类","ws-link tree-more",more=>{more.currentTarget.disabled=true;level(parent,box,page+1,1).catch(error);}));
      if(ticket!==treeTicket)return;
      if(direction<0)box.prepend(rows);else box.append(rows);
      if(!result.items.length&&!parent)box.append(el("p","ws-muted",term?"没有匹配的分类":"还没有分类"));
    }
    host.replaceChildren();
    for(const [id,name] of [["","全部"],["none","未分类"]]){
      const line=el("div","tree-line");line.append(choice(name,id));host.append(line);
    }
    await level("",host);
    if(ticket!==treeTicket||term)return;
    const selected=host.querySelector("[aria-current]");
    if(locate)selected?.focus({preventScroll:true});
    if(selected&&key)host.scrollTop=selected.getBoundingClientRect().top-host.getBoundingClientRect().top+host.scrollTop-40;
  }
  let timer;
  $("find-category").oninput=()=>{treeTicket++;clearTimeout(timer);timer=setTimeout(()=>tree().catch(error),200);};
  function sync(){
    $("chosen").textContent="已选 "+selected.size+" 项";$("clear").hidden=!selected.size;$("move").disabled=!selected.size;
    const checks=[...$("results").querySelectorAll("input")];
    for(const x of checks)x.checked=selected.has(x.value);
    const count=checks.filter(x=>x.checked).length;
    $("all").checked=!!count&&count===checks.length;$("all").indeterminate=!!count&&count<checks.length;
    $("all").disabled=!checks.length;
  }
  $("clear").onclick=()=>{selected.clear();sync();};
  $("move").onclick=()=>move([...selected.values()]);
  $("all").onchange=()=>{for(const x of data.items)if($("all").checked)selected.set(x.id,x);else selected.delete(x.id);sync();};
  function row(x){
    const line=el("div","catalog-row"),check=el("input");
    check.type="checkbox";check.value=x.id;check.setAttribute("aria-label","选择 "+x.name);
    check.onchange=()=>{if(check.checked)selected.set(x.id,x);else selected.delete(x.id);sync();};
    const url={workflows:"./?workflow=",functions:"./functions.html?function=",knowledge:"./knowledge.html?library=",agents:"./agents.html?agent="}[kind];
    const title=el("div"),a=link(x.name,url+encodeURIComponent(x.id));a.target="_blank";a.rel="noopener";
    a.setAttribute("aria-label",x.name+" · 在新标签页打开");
    a.dataset.id=x.id;a.onclick=()=>{returnId=x.id;};
    const meta=el("small","result-info","修订 "+x.revision+" · "+x.id.slice(-8));meta.title=x.id;
    title.append(a,meta);
    const info=el("div"),actions=el("div","result-actions");
    info.append(el("span","",x.path));
    if(kind==="workflows")info.append(el("small","result-info",x.agentId?"Agent 主图 · "+(x.agentName||x.agentId.slice(-8)):x.kind==="agentTemplate"?"公共模板":x.kind==="general"?"普通 · 通用前置":"普通 · 业务场景"));
    if(kind==="functions")info.append(el("small","result-info",x.latestVersion?"发布 v"+x.latestVersion:"未发布"));
    if(kind==="knowledge"){
      if(x.tags.length)title.append(el("small","result-info",x.tags.join(" · ")));
      info.append(el("small","result-info",scenes.filter(s=>x.scenes.includes(s.id)).map(s=>s.name).join("、")||"未指定场景"));
      actions.append(action("场景","ws-link",()=>assignScenes(x)));
    }
    actions.append(action("归类","ws-link",()=>move([x])));
    line.append(check,title,info,actions);return line;
  }
  function read(){
    return {category,q:$("term").value.trim(),tag:$("tag").value.trim(),sort:$("sort").value,size:$("size").value,
      type:$("type").value,purpose:$("purpose").value,scene:[...chosenScenes].join(",")};
  }
  function restore(){
    category=applied.category;$("term").value=applied.q;$("tag").value=applied.tag;
    for(const key of ["type","purpose","sort","size"])$(key).value=applied[key];
    chosenScenes.clear();for(const id of applied.scene.split(",").filter(Boolean))chosenScenes.add(id);
  }
  function change(){
    if(selected.size&&!confirm("更换条件将清空已选的 "+selected.size+" 项，继续吗？")){restore();return false;}
    selected.clear();snapshot="start";applied=read();load(1);return true;
  }
  async function load(page,returnTo=null){
    const id=++version;
    $("total").textContent="正在读取…";$("error").hidden=true;
    $("results").inert=$("batch").inert=true;
    try{
      const {purpose,...rest}=applied;
      const result=await request("/items"+params({...rest,page,kind:purpose,snapshot}));
      if(id!==version)return;
      snapshot=result.snapshot;data=result;
      $("selection").textContent=result.categoryPath||(!category?"全部":category==="none"?"未分类":path||"所选分类");
      $("total").textContent="共 "+data.total.toLocaleString()+" 项";
      $("results").replaceChildren(...data.items.map(row));
      if(!data.total)selected.clear();
      if(!data.total)$("results").append(empty("没有匹配的资源","可以调整分类、关键词或筛选条件。"));
      $("results").scrollTop=0;
      $("page").value=data.pages?data.page:"";$("page").disabled=!data.pages;$("jump").disabled=!data.pages;$("page").max=Math.max(1,data.pages);$("pages-max").textContent="/ "+data.pages+" 页";
      document.querySelectorAll("[data-to]").forEach(b=>{b.disabled=["first","prev"].includes(b.dataset.to)?data.page<=1:data.page>=data.pages;});
      history.replaceState(null,"","./resources.html"+params({kind,...applied,page:data.page}));
      document.dispatchEvent(new Event("helm-context"));
      if(page!==data.page)error(Error("页码已失效，已定位到最后一页。"));
      sync();
      if(returnTo){
        $("results").inert=false;
        const a=$("results").querySelector('[data-id="'+CSS.escape(returnTo)+'"]');
        if(a){a.focus({preventScroll:true});a.scrollIntoView({block:"nearest"});}
        else{error(Error("原资源已移走、删除或不再可见。已保留其余筛选条件。"));$("term").focus();}
      }
    }catch(ex){
      if(id!==version)return;
      if([401,403,404].includes(ex.status)){
        selected.clear();data=null;snapshot="start";sync();
        $("page").value="";$("pages-max").textContent="";
        document.querySelectorAll("[data-to]").forEach(b=>b.disabled=true);
      }
      if(ex.code==="CATALOG_CONFLICT"&&category){
        category="";selected.clear();snapshot="start";applied=read();
        await Promise.all([tree(),load(1)]);
        if(id+1===version)error(Error("原分类已失效，已回到全部并清空勾选。"));
        return;
      }
      if(ex.code==="PAGE_EXPIRED"&&snapshot!=="start"){
        selected.clear();snapshot="start";
        await load(page);
        if(version===id+1)error(Error("原分页已失效，已按当前可见范围重查并清空勾选。"));
        return;
      }
      error(ex);$("total").textContent="检索未完成";
      $("results").replaceChildren(action("重新加载","ws-link",()=>load(page)));
      $("batch").inert=true;
    }finally{if(id===version){$("results").inert=false;$("batch").inert=!$("error").hidden&&!$("results").querySelector(".catalog-row");}}
  }
  // 新标签编辑后按当前可见范围重新核对已选项，不把勾选或权限写入分享链接。
  async function resume(){
    if(!returnId||!data||document.hidden)return;
    const id=returnId;returnId=null;
    const ticket=++version,ids=[...selected.keys()];
    const {purpose,...rest}=applied;
    $("results").inert=$("batch").inert=true;
    try{
      let stale=false;
      for(let offset=0;offset<ids.length;offset+=50){
        const keys=ids.slice(offset,offset+50);
        const result=await request("/items"+params({...rest,kind:purpose,size:50,ids:keys.join(",")}));
        if(ticket!==version)return;
        if(result.total!==keys.length||result.items.some(x=>selected.get(x.id)?.categoryId!==x.categoryId)){stale=true;break;}
      }
      if(stale)selected.clear();
      snapshot="start";await load(data.page,id);
      if(stale&&version===ticket+1)error(Error("部分原勾选已失效，已清空勾选，请重新核对。"));
    }catch(ex){
      if(ticket!==version)return;
      selected.clear();await refresh();error(ex);
    }
  }
  window.addEventListener("focus",resume);
  document.addEventListener("visibilitychange",resume);
  async function refresh(){
    try{
      if(kind==="knowledge"){scenes=(await request("/scenes")).items;drawScenes();}
      snapshot="start";applied=read();
      await Promise.all([tree(),load(data?.page||Math.max(1,parseInt(qs.get("page"))||1))]);
    }catch(ex){error(ex);}
  }
  $("filters").onsubmit=e=>{e.preventDefault();change();};
  $("filters").onreset=e=>{
    e.preventDefault();$("term").value=$("tag").value=$("type").value=$("purpose").value=category="";
    $("sort").value="name";$("size").value="50";chosenScenes.clear();
    if(change()){$("find-category").value="";tree().catch(error);}drawScenes();
  };
  for(const key of ["type","purpose","sort","size"])$(key).onchange=change;
  $("pages").onsubmit=e=>{e.preventDefault();load(Number($("page").value));};
  document.querySelectorAll("[data-to]").forEach(b=>b.onclick=()=>{
    if(data)load({first:1,prev:data.page-1,next:data.page+1,last:data.pages}[b.dataset.to]);
  });
  void refresh();
})();
