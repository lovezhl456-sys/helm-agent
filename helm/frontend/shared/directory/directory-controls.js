/* 目录的原生管理入口共用分类选择、稳定翻页和返回定位。 */
(() => {
  "use strict";
  const {el,action}=WorkspaceUI;
  const request=(kind,route,params={},signal)=>{
    const values=new URLSearchParams();
    for(const [key,v] of Object.entries(params))if(v!=null&&v!=="")values.set(key,v);
    return ModelUIRequest("/catalog/"+kind+"/"+route+(values.size?"?"+values:""),{signal});
  };
  const options=(label,entries)=>{
    const select=el("select");select.setAttribute("aria-label",label);
    for(const [name,key] of entries)select.add(new Option(name,key));
    return select;
  };
  const field=(name,placeholder=name)=>{
    const node=el("input");node.type="search";node.placeholder=placeholder;node.setAttribute("aria-label",name);node.maxLength=256;
    return node;
  };
  const press=(node,cb)=>{
    let delay;
    node.addEventListener("keydown",e=>{
      if(e.key==="Enter"&&!e.isComposing){e.preventDefault();clearTimeout(delay);cb();}
    });
    node.addEventListener("input",()=>{clearTimeout(delay);delay=setTimeout(cb,180);});
  };
  function category(kind,initial="",filter=false){
    const box=el("div","dir-choose");
    const label=filter?"筛选分类":"新建归属分类";
    const search=field("搜索"+label,"查找分类");
    const list=options(label,filter?[["全部分类",""],["未分类","none"]]:[["未分类",""]]);
    const note=el("small","ws-muted");
    const nav=el("div","dir-choose-pager");
    const prev=action("上一组","ws-link",()=>load(page-1)),next=action("下一组","ws-link",()=>load(page+1));
    nav.append(prev,note,next);nav.hidden=true;
    const title=el("span","dir-choose-title",filter?"分类":"归属分类");
    box.append(title,search,list,nav);
    let ticket=0,page=1;
    function setSelected(key,path) {
      if(![...list.options].some(x=>x.value===key))list.add(new Option(path||"当前分类",key));
      list.value=key;
    }
    setSelected(initial);
    async function load(target=1){
      const id=++ticket;
      try{
        const entries=await request(kind,"categories",{browse:"all",q:search.value.trim(),page:target,size:50});
        if(id!==ticket)return;
        page=entries.page;
        const before=list.value,caption=list.selectedOptions[0]?.text;
        list.replaceChildren(new Option(filter?"全部分类":"未分类",""));
        if(filter)list.add(new Option("未分类","none"));
        for(const x of entries.items)list.add(new Option(x.path,x.id));
        setSelected(before,caption);
        nav.hidden=page===1&&!entries.more;
        prev.disabled=page<=1;next.disabled=!entries.more;
        note.textContent="第 "+page+" 组";
        if(before&&before!=="none"&&list.selectedOptions[0].text==="当前分类"){
          const chosen=await request(kind,"categories/"+encodeURIComponent(before));
          if(id===ticket&&list.value===before)list.selectedOptions[0].text=chosen.path;
        }
      }catch(err){
        if(id!==ticket)return;
        note.textContent=err.message;nav.hidden=false;next.disabled=true;prev.disabled=page<=1;
      }
    }
    search.oninput=()=>{ticket++;};
    press(search,()=>load());
    return {box,list,load,reset:()=>{search.value="";list.value="";void load();}};
  }

  // 创建时只在提交载荷上加入归属。旧服务仍接受原来的创建格式。
  function creation(kind,initial=""){
    const choice=category(kind,initial==="none"?"":initial);
    choice.box.classList.add("dir-create");
    void choice.load();
    return {box:choice.box,read:()=>choice.list.value?{categoryId:choice.list.value}:{}};
  }

  const allKeys=["q","category","sort","size","page","kind","type","tag","scene"];
  function back(kind,params,focus){
    const target=new URL("./"+kind+".html",location.href);
    for(const key of allKeys){
      const value=params.get("list"+key[0].toUpperCase()+key.slice(1));
      if(value)target.searchParams.set(key,value);
    }
    if(focus&&params.has("listPage"))target.searchParams.set("focus",focus);
    return target.href;
  }

  function management({kind,host,input,filters={},render,compact=false,onError}){
    const isLibrary=kind==="knowledge",isWorkflow=kind==="workflows";
    const prefix=isLibrary?"lib-":"";
    const url=new URL(location.href),get=key=>url.searchParams.get(prefix+key)||"";
    const pageNo=Math.max(1,parseInt(get("page"),10)||1);
    const desktop=!window.frameElement&&!!window.DirectoryShell&&!!window.DirectoryTree;
    let categoryId=get("category"),shell;
    const categoryPicker=desktop?null:category(kind,categoryId,true);
    const tag=field("按库标签筛选","库标签"),sceneSet=new Set(get("scene").split(",").filter(Boolean));
    const wrap=el("div","dir-list"+(compact?" dir-compact":""));
    const details=el("details","dir-more"),label=el("summary"),extra=el("div","dir-filters");
    const controls=el("div","dir-controls"),stats=el("span","dir-status");
    const bar=el("div","dir-pager"),warning=el("div","dir-notice");
    const scenePicker=el("div","dir-scenes");
    let attempt=0,seq=0,activePage=pageNo,latest,applied,ready=false,timer,inFlight;
    const initialSort=kind==="functions"?"name":"updated";
    const sort=options("列表排序",[...(kind==="functions"?[]:[["最近更新","updated"]]),["名称升序","name"],["ID 升序","id"]]);
    const size=options("列表每页条数",[20,50,100].map(n=>[n+" 条 / 页",n]));
    const jump=el("input");
    jump.type="number";jump.min="1";jump.step="1";jump.required=true;jump.setAttribute("aria-label","列表页码");
    const totalPages=el("span","ws-muted");
    const first=action("首页","ws-link",()=>load(1,true)),prev=action("上一页","ws-link",()=>load(activePage-1,true));
    const next=action("下一页","ws-link",()=>load(activePage+1,true)),last=action("末页","ws-link",()=>load(latest.pages,true));
    function go(){
      if(!jump.reportValidity())return;
      load(Number(jump.value),true);
    }
    const goto=action("跳转","ws-secondary",go);
    jump.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();go();}};
    const clear=action("清除筛选","ws-link",reset);
    bar.append(first,prev,jump,totalPages,goto,next,last);
    details.append(label,extra);
    if(categoryPicker)extra.append(categoryPicker.box);
    if(isLibrary)extra.append(tag,scenePicker);
    stats.setAttribute("role","status");warning.setAttribute("role","status");
    if(desktop){
      const choose=(id,resetPage)=>{
        const changed=id!==categoryId;categoryId=id;
        return load(changed||resetPage?1:activePage);
      };
      shell=DirectoryShell.mount({kind,input,initial:categoryId,
        onSelect:id=>choose(id,true),onRefresh:id=>choose(id,false)});
      if(isLibrary)controls.append(details);
      controls.append(sort,clear);
      if(compact)host.before(controls);
      else {
        const panel=host.closest(".panel-surface");
        (panel.querySelector(".dir-tool-slot")||panel.querySelector(".surface-bar")).append(controls);
      }
      wrap.append(warning,stats,size,bar);
      host.after(wrap);
    }else{
      if(compact){extra.append(sort,size,clear);controls.append(details,stats);}
      else controls.append(details,sort,size,clear,stats);
      wrap.append(controls,bar,warning);
      host.before(wrap);
    }
    sort.value=[...sort.options].some(o=>o.value===get("sort"))?get("sort"):initialSort;
    size.value=["20","50","100"].includes(get("size"))?get("size"):"50";
    input.value=get("q");tag.value=get("tag");
    for(const [key,node] of Object.entries(filters))if([...node.options].some(o=>o.value===get(key)))node.value=get(key);
    let scenes=[];
    async function openFilters(){
      const token=++attempt;
      void categoryPicker?.load();
      if(!isLibrary)return;
      try{
        const result=await request(kind,"scenes");
        if(token!==attempt)return;
        scenes=[{id:"none",name:"未指定场景"},...result.items];
        showScenes();
      }catch(e){if(token===attempt)warning.textContent=e.message;}
    }
    function showScenes(){
      scenePicker.replaceChildren(...scenes.map(x=>{
        const b=action(x.name,"ws-link",()=>{
          if(!sceneSet.delete(x.id)){
            if(x.id==="none")sceneSet.clear();else sceneSet.delete("none");
            sceneSet.add(x.id);
          }
          for(const item of scenePicker.children)item.setAttribute("aria-pressed",String(sceneSet.has(item.dataset.key)));
          load(1);
        });
        b.dataset.key=x.id;b.setAttribute("aria-pressed",String(sceneSet.has(x.id)));return b;
      }));
    }
    details.ontoggle=()=>{if(details.open)openFilters();};
    function values(){
      return {q:input.value.trim(),size:size.value,sort:sort.value,category:categoryPicker?.list.value??categoryId,
        ...(isLibrary?{tag:tag.value.trim(),scene:[...sceneSet].join(",")}:{}),
        ...Object.fromEntries(Object.entries(filters).map(([k,v])=>[k,v.value]))};
    }
    function reset(){
      categoryId="";shell?.reset();categoryPicker?.reset();sort.value=initialSort;size.value="50";input.value=tag.value="";
      sceneSet.clear();showScenes();
      Object.values(filters).forEach(x=>x.value="");
      load(1);input.focus();
    }
    function syncUrl(query,page,focusId){
      const target=new URL(location.href);
      for(const key of Object.keys(query)){
        const keep=query[key]&&!(key==="size"&&query[key]==="50"||key==="sort"&&query[key]===initialSort);
        if(keep)target.searchParams.set(prefix+key,query[key]);else target.searchParams.delete(prefix+key);
      }
      if(page>1)target.searchParams.set(prefix+"page",page);else target.searchParams.delete(prefix+"page");
      target.searchParams.delete("focus");
      const dirAnchor=focusId&&focusId===history.state?.dirAnchor?.id?history.state.dirAnchor:null;
      history.replaceState({...history.state,dirFocus:focusId||null,dirAnchor},"",target);
    }
    function detail(target){
      const dest=new URL(target,location.href);
      for(const [key,value] of Object.entries({...applied,page:activePage})){
        if(value)dest.searchParams.set("list"+key[0].toUpperCase()+key.slice(1),value);
      }
      return dest.href;
    }
    function pinCard(target,anchor){
      // Agent 主列表先显示卡片，再同批补齐发布摘要。只校正一次，用户主动操作后放弃校正。
      const top=anchor?.id===target.dataset.catalogId?anchor.top:target.getBoundingClientRect().top-host.getBoundingClientRect().top;
      const events=new AbortController();
      const changes=new MutationObserver(()=>{
        stop();
        if(!Number.isFinite(top)||!target.isConnected||document.activeElement!==target)return;
        host.scrollTop+=target.getBoundingClientRect().top-host.getBoundingClientRect().top-top;
        target.scrollIntoView({block:"nearest"});
      });
      const stop=()=>{events.abort();changes.disconnect();};
      changes.observe(host,{childList:true,subtree:true});
      for(const type of ["keydown","wheel","pointerdown","focusout"])
        host.addEventListener(type,stop,{capture:true,passive:true,signal:events.signal});
    }
    function focus(id,anchor){
      const target=host.querySelector('[data-catalog-id="'+CSS.escape(id)+'"]');
      if(target){
        target.focus({preventScroll:true});
        if(anchor?.id===id&&anchor.view===host.dataset.view&&Number.isFinite(anchor.top)){
          const scroller=target.closest(".wf-entries")||host;
          scroller.scrollTop+=target.getBoundingClientRect().top-scroller.getBoundingClientRect().top-anchor.top;
        }
        target.scrollIntoView({block:"nearest"});
        if(kind==="agents")pinCard(target,anchor);
      }
      else{
        warning.textContent="原资源已移走、删除或不再可见，已保留其余筛选条件。";
        input.focus({preventScroll:true});
      }
    }
    function remember(n){
      const rows=[...host.querySelectorAll("[data-catalog-id]")];
      const index=n?rows.findIndex(row=>row.dataset.catalogId===n):-1;
      const node=rows[index],scroller=node?.closest(".wf-entries")||host;
      const dirAnchor=node?{id:n,index,view:host.dataset.view,top:node.getBoundingClientRect().top-scroller.getBoundingClientRect().top}:null;
      history.replaceState({...history.state,dirFocus:n,dirAnchor},"");
    }
    host.addEventListener("click",e=>{
      const item=e.target.closest(isWorkflow?"[data-catalog-id],[data-workflow-id]":"[data-catalog-id]");
      if(item)remember(item.dataset.catalogId||item.dataset.workflowId);
    },true);
    async function load(page=1,continuation=false,focusId=null){
      clearTimeout(timer);
      const query=values(),token=++seq,origin=document.activeElement;
      inFlight?.abort();
      const controller=new AbortController();
      inFlight=controller;
      const paging=bar.contains(origin)||warning.contains(origin);
      // 用户已提交检索，先保留条件。返回后仍以服务端校正的有效页码为准。
      if(!continuation)syncUrl(query,page,focusId);
      const key=continuation&&JSON.stringify(query)===JSON.stringify(applied)?latest?.snapshot:"start";
      const categoryCount=Number(!desktop&&!!query.category)+Number(!!query.scene)+Number(!!query.tag);
      label.textContent=(desktop?"场景与标签":isLibrary?"分类与场景":"分类筛选")+(categoryCount?" · "+categoryCount:"");
      // 快速响应只更新计数，慢请求才显示等待文案。无论快慢均立即阻止重复操作。
      const pending=setTimeout(()=>{if(token===seq)stats.textContent="检索中…";},180);
      // 与目录健康检查使用相同的等待上限。卡住的只读检索可由用户按原条件重试。
      const timeout=setTimeout(()=>controller.abort(),12000);
      warning.textContent="";bar.inert=host.inert=true;
      host.setAttribute("aria-busy","true");
      try{
        const data=await request(kind,"items",{...query,page,snapshot:key||"start",cards:isWorkflow?"true":undefined},controller.signal);
        if(token!==seq)return false;
        const reordered=applied&&applied.sort!==query.sort&&
          Object.keys(query).every(k=>k==="sort"||query[k]===applied[k]);
        applied=query;latest=data;activePage=data.page;
        if(continuation||page!==data.page)syncUrl(query,data.page,focusId);
        shell?.sync(query.category,data.categoryPath);
        stats.textContent="共 "+data.total+" 项";
        bar.hidden=data.pages<=1;
        first.disabled=prev.disabled=data.page<=1;
        last.disabled=next.disabled=data.page>=data.pages;
        jump.disabled=goto.disabled=!data.pages;
        jump.max=Math.max(1,data.pages);jump.value=data.pages?data.page:"";
        totalPages.textContent="/ "+data.pages+" 页";
        if(data.page!==page)warning.textContent="原页码超出范围，已定位到末页。";
        host.inert=false;host.scrollTop=0;
        const anchor=history.state?.dirAnchor;
        // 删除后优先落在补位的记录。末页已收缩时落在新末页的最后一项。
        let focusTarget=focusId;
        if(isWorkflow&&focusId&&data.items.length&&!data.items.some(r=>r.id===focusId)){
          const index=page>data.page?data.items.length-1:anchor?.index??0;
          focusTarget=data.items[Math.min(index,data.items.length-1)]?.id;
          warning.textContent="原工作流已移走、删除或不再可见，已定位到相邻工作流。";
        }
        render(data,focusTarget,reordered);
        if(focusTarget){
          focus(focusTarget,anchor);
          if(focusTarget!==focusId)remember(focusTarget);
        }
        return true;
      }catch(error){
        if(token!==seq)return false;
        if(error.code==="PAGE_EXPIRED"&&key!=="start"){
          const done=await load(page,false,focusId);
          if(done&&seq===token+1)warning.textContent="此前的分页已失效，已按当前可见范围刷新。";
          return done;
        }
        stats.textContent="检索未完成";
        if(error.status===401||error.status===403){
          latest=null;jump.value="";totalPages.textContent="";remember(null);shell?.denied();
        }
        bar.hidden=true;host.replaceChildren();
        const reason=controller.signal.aborted?"检索超时，已保留筛选条件。":error.message;
        warning.replaceChildren(reason," ",action("重试","ws-link",()=>load(page,false,focusId)));
        onError?.(error);
        return false;
      }finally{
        clearTimeout(pending);clearTimeout(timeout);
        if(inFlight===controller)inFlight=null;
        if(token===seq){
          bar.inert=host.inert=false;
          host.removeAttribute("aria-busy");
          if(paging&&document.activeElement===document.body){
            const enabled=bar.contains(origin)&&!bar.hidden&&!origin.disabled;
            const dest=warning.querySelector("button")||(enabled?origin:!bar.hidden?jump:input);
            dest.focus();
          }
        }
      }
    }
    function search(){
      seq++;clearTimeout(timer);inFlight?.abort();
      timer=setTimeout(()=>load(1),160);
    }
    for(const control of [size,sort,categoryPicker?.list,...Object.values(filters)].filter(Boolean))control.onchange=()=>load(1);
    for(const control of [input,tag]){
      control.oninput=search;
      control.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();load(1);}};
    }
    // 独立管理页可改变归属，返回时重新核对当前权限和分类，不覆盖资源编辑器草稿。
    window.addEventListener("pagehide",()=>{
      seq++;clearTimeout(timer);inFlight?.abort();
    });
    window.addEventListener("pageshow",event=>{
      if(event.persisted&&ready){shell?.refresh();load(activePage,false,history.state?.dirFocus);}
    });
    if(desktop){
      window.addEventListener("storage",event=>{
        if(event.key==="helm.directory.changed."+kind){shell.refresh();load(activePage);}
      });
      document.addEventListener("click",event=>{
        if(details.open&&!details.contains(event.target))details.open=false;
      });
      details.addEventListener("keydown",event=>{
        if(event.key==="Escape"){details.open=false;label.focus();}
      });
    }
    return {
      initial(){ready=true;return load(pageNo,false,get("focus")||history.state?.dirFocus);},
      load,detail,reset,focus,remember,refresh(id){shell?.refresh();return load(activePage,false,id);},
      refreshCounts(){return shell?.refresh();},
      get page(){return activePage;},
      get category(){return categoryPicker?.list.value??categoryId;}
    };
  }
  window.DirectoryUI={creation,management,back};
})();
