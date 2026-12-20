/* 四种资源共用的分类侧栏。分类搜索独立于资源查询，先定位祖先所在的页，再加载可见分支。 */
(()=>{
  "use strict";
  const names={agents:"Agent",workflows:"工作流",knowledge:"知识库",functions:"函数"};
  const icons={
    all:'<rect x="3" y="3" width="7" height="7" rx="1.3"/><rect x="14" y="3" width="7" height="7" rx="1.3"/><rect x="3" y="14" width="7" height="7" rx="1.3"/><rect x="14" y="14" width="7" height="7" rx="1.3"/>',
    none:'<path d="M2 13h6l1.5 3h5l1.5-3h6M2 13l3.5-8h13l3.5 8v5a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z"/>',
    folder:'<path d="M4 19h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-9L8.5 3.5H4a2 2 0 0 0-2 2V17a2 2 0 0 0 2 2Z" fill="currentColor" fill-opacity=".08"/>',
    opened:'<path d="M2 17V5a1.5 1.5 0 0 1 1.5-1.5h5.3L12 6.5h7A1.5 1.5 0 0 1 20.5 8M2 18l2.2-7.1A1.4 1.4 0 0 1 5.6 10h15.8a1 1 0 0 1 1 1.3L20 18.5a1.6 1.6 0 0 1-1.5 1.1h-15A1.5 1.5 0 0 1 2 18Z" fill="currentColor" fill-opacity=".12"/>',
    add:'<path d="M20 19H4a2 2 0 0 1-2-2V5.5a2 2 0 0 1 2-2h5l3.5 3.2H20a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2ZM12 10v6m-3-3h6"/>',
    fold:'<path d="m6 3 6 6 6-6m-12 18 6-6 6 6"/>',
    more:'<g fill="currentColor" stroke="none"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></g>',
    tree:'<rect x="9" y="2.5" width="6" height="5" rx="1.3"/><rect x="2" y="16.5" width="6" height="5" rx="1.3"/><rect x="16" y="16.5" width="6" height="5" rx="1.3"/><path d="M12 8v4M5 16v-4h14v4"/>'
  };
  function icon(name){
    if(!icons[name])return WorkspaceUI.glyph(name);
    const node=WorkspaceUI.el("span","ws-glyph");
    node.setAttribute("aria-hidden","true");
    node.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+icons[name]+'</svg>';
    return node;
  }
  function mount({host,kind,initial="",onSelect,onRefresh}){
    const {el,action,link}=WorkspaceUI,base="/catalog/"+kind+"/categories";
    const detail=id=>ModelUIRequest(base+"/"+encodeURIComponent(id));
    const listing=(args,signal)=>ModelUIRequest(base+"?"+new URLSearchParams({size:50,...args}),{signal});
    const expanded=new Set();
    let chosen=initial,request,searchTimer,canEdit=false,editTicket=0,menuClose,activePath="";
    const iconButton=(title,key,fn,cls="")=>{
      const b=action("","dt-icon "+cls,fn);
      b.title=title;b.setAttribute("aria-label",title);b.append(icon(key));return b;
    };
    const title=el("div","dt-heading");
    const add=iconButton("新建一级分类","add",()=>edit("add"));
    add.hidden=true;
    title.append(el("h2","","分类目录"),add);
    const searchBox=el("label","dt-search"),search=el("input");
    search.type="search";search.maxLength=256;search.placeholder="搜索分类";search.setAttribute("aria-label","搜索分类");
    searchBox.append(icon("search"),search);
    const quick=el("div","dt-quick"),top=el("div","dt-caption");
    const caption=el("span","","我的分类");
    const fold=iconButton("折叠全部","fold",()=>{
      expanded.clear();
      for(const toggle of list.querySelectorAll('.dt-toggle[aria-expanded="true"]'))toggle.click();
    });
    top.append(caption,fold);
    const note=el("div","dt-message"),scroll=el("div","dt-scroll");
    let list=el("ul","dt-list"),beforeSearch=null;
    note.setAttribute("role","status");
    list.setAttribute("aria-label",names[kind]+"分类树");
    const foot=el("div","dt-foot"),manage=link("","./resources.html?kind="+kind,"dt-manage");
    manage.append(icon("tree"),kind==="knowledge"?"管理分类与场景":"管理分类",icon("right"));
    manage.target="_blank";manage.rel="noopener";manage.title="在新标签页管理分类和资源归属";
    foot.append(manage);
    const all=choice("",kind==="agents"?"全部 Agent":"全部"+names[kind],"all");
    const none=choice("none","未分类","none");
    quick.append(all,none);
    scroll.append(quick,top,note,list);
    host.replaceChildren(title,searchBox,scroll,foot);

    function choice(id,name,symbol){
      const b=action("","dt-pick",()=>choose(id));
      b.dataset.id=id;b.setAttribute("aria-label",name);b.title=name;
      const count=el("span","dt-count");count.setAttribute("aria-hidden","true");
      b.append(icon(symbol),el("span","dt-label",name),count);
      return b;
    }
    function showCount(button,count){
      button.lastElementChild.textContent=count;
      if(count==="")button.removeAttribute("aria-description");
      else button.setAttribute("aria-description",count+" 项");
    }
    function mark(){
      for(const b of host.querySelectorAll(".dt-pick")){
        if(b.dataset.id===chosen)b.setAttribute("aria-current","true");
        else b.removeAttribute("aria-current");
      }
      manage.href="./resources.html?"+new URLSearchParams({kind,...(chosen?{category:chosen}:{})});
      return host.querySelector('.dt-pick[aria-current="true"]');
    }
    function choose(id){
      const locate=!!search.value;
      chosen=id;activePath="";mark();
      if(locate){search.value="";void draw(true);}
      onSelect(id);
    }
    function updateCounts(data){
      if(data.totalCount!=null)showCount(all,data.totalCount);
      if(data.uncategorizedCount!=null)showCount(none,data.uncategorizedCount);
      canEdit=data.canEdit!==false;
      add.hidden=!canEdit;
      host.classList.toggle("dt-readonly",!canEdit);
    }
    function deny(){
      canEdit=false;add.hidden=true;host.classList.add("dt-readonly");
      showCount(all,"");showCount(none,"");
      menuClose?.();
      request?.abort();beforeSearch?.request?.abort();beforeSearch=null;list.replaceChildren();expanded.clear();
      notice("分类访问权限已变化。");
    }
    function notice(msg){
      note.replaceChildren(msg,action("刷新分类","dt-link",()=>draw()));
    }
    // 搜索结果是独立视图。清空时恢复原树，避免丢失手动折叠、增量加载的页和滚动位置。
    function searchInput(immediate=false){
      clearTimeout(searchTimer);menuClose?.();
      if(!search.value.trim()){
        if(!beforeSearch)return draw();
        request?.abort();
        const saved=beforeSearch;beforeSearch=null;
        list.replaceWith(saved.list);list=saved.list;request=saved.request;
        caption.textContent="我的分类";fold.hidden=false;
        fold.disabled=!list.querySelector('.dt-toggle[aria-expanded="true"]');
        note.replaceChildren(...saved.message);
        mark();scroll.scrollTop=saved.top;
        return;
      }
      if(!beforeSearch&&!fold.hidden&&list.childElementCount&&!list.querySelector(".dt-message")){
        beforeSearch={list,request,top:scroll.scrollTop,message:[...note.childNodes]};
        const results=list.cloneNode(false);
        list.replaceWith(results);list=results;request=null;
      }
      request?.abort();list.replaceChildren();note.textContent="正在检索…";
      if(immediate)draw();else searchTimer=setTimeout(()=>draw(),170);
    }
    function invalidateSearch(){
      beforeSearch?.request?.abort();beforeSearch=null;
    }
    // 一个新检索代次会立即取消旧的分支读取，展开相邻节点则各自独立。
    async function draw(locate=false){
      clearTimeout(searchTimer);request?.abort();menuClose?.();
      request=new AbortController();
      const {signal}=request,term=search.value.trim(),target=chosen,pages=new Map();
      if(!term||locate)invalidateSearch();
      caption.textContent=term?"搜索结果":"我的分类";
      fold.hidden=!!term;fold.disabled=true;
      note.textContent="正在读取分类…";list.replaceChildren();mark();
      if(!term&&target&&target!=="none"){
        try{
          const data=await ModelUIRequest(base+"/"+encodeURIComponent(target),{signal});
          if(signal.aborted)return;
          activePath=data.path;
          for(const step of data.trail){
            pages.set(step.parentId||"",step.page);
            if(step.id!==target)expanded.add(step.id);
          }
        }catch(e){
          if(signal.aborted)return;
          if(e.status===401||e.status===403)return deny();
          notice(e.message);
        }
      }
      if(!note.childElementCount)note.textContent="";
      async function load(box,parent,depth,page=pages.get(parent)||1,replace=null,direction=0){
        const marker=el("li","dt-message","正在读取分类…");
        const restore=replace?.contains(document.activeElement);
        if(replace)replace.replaceWith(marker);else box.append(marker);
        if(restore){marker.tabIndex=-1;marker.focus({preventScroll:true});}
        let data;
        try{
          data=await listing({parentId:parent,q:term,page,counts:true},signal);
        }catch(e){
          if(signal.aborted)return;
          if(e.status===401||e.status===403)return deny();
          marker.replaceChildren(e.message,action("重试","dt-link",()=>load(box,parent,depth,page,marker,direction)));
          if(document.activeElement===marker)marker.querySelector("button").focus();
          return;
        }
        if(signal.aborted)return;
        updateCounts(data);
        const frag=document.createDocumentFragment(),pending=[];
        function more(step){
          const li=el("li","dt-page");
          li.append(action(step<0?"加载前一组分类":"加载更多分类","dt-link",()=>load(box,parent,depth,page+step,li,step)));
          frag.append(li);
        }
        if(page>1&&direction<=0)more(-1);
        for(const x of data.items){
          const branch=el("li","dt-branch"),row=el("div","dt-row");
          row.dataset.id=x.id;row.style.setProperty("--dt-depth",Math.min(4,depth));
          const pick=choice(x.id,term?x.path:x.name,"folder");
          pick.title=x.path;showCount(pick,x.resourceCount??(!x.hasChildren?x.directCount:"")??"");
          if(term)row.classList.add("dt-hit");
          if(x.hasChildren&&!term){
            const sub=el("ul","dt-children");
            const toggle=iconButton("展开 "+x.path,"right",()=>show(sub.hidden),"dt-toggle");
            const show=async yes=>{
              if(yes)expanded.add(x.id);else expanded.delete(x.id);
              sub.hidden=!yes;
              toggle.setAttribute("aria-expanded",String(yes));
              fold.disabled=!list.querySelector('.dt-toggle[aria-expanded="true"]');
              toggle.title=(yes?"收起 ":"展开 ")+x.path;toggle.setAttribute("aria-label",toggle.title);
              pick.firstElementChild.replaceWith(icon(yes?"opened":"folder"));
              if(yes&&!sub.childElementCount)await load(sub,x.id,depth+1);
            };
            sub.hidden=true;toggle.setAttribute("aria-expanded","false");
            row.append(toggle);branch.append(sub);
            if(expanded.has(x.id))pending.push(()=>show(true));
          }else if(!term)row.append(el("span","dt-indent"));
          row.append(pick);
          if(canEdit){
            const menu=iconButton("管理 "+x.path,"more",()=>operations(x,menu),"dt-more");
            menu.setAttribute("aria-haspopup","true");menu.setAttribute("aria-expanded","false");
            row.append(menu);
          }
          branch.prepend(row);frag.append(branch);
        }
        if(data.more&&direction>=0)more(1);
        if(!data.items.length&&!parent){
          const empty=el("li","dt-empty");
          empty.append(el("span","",term?"没有匹配的分类":"还没有分类"));
          if(!term&&canEdit)empty.append(action("创建第一个分类","dt-link",()=>edit("add")));
          frag.append(empty);
        }
        const focusNext=document.activeElement===marker;
        const added=focusNext?frag.querySelectorAll(".dt-pick"):null;
        marker.replaceWith(frag);mark();
        if(focusNext)(added[direction<0?added.length-1:0]||search).focus();
        await Promise.all(pending.map(show=>show()));
      }
      await load(list,"",0);
      if(signal.aborted||term||chosen!==target)return;
      const current=mark();
      if(current){
        if(locate)current.focus({preventScroll:true});
        if(target)current.scrollIntoView({block:"nearest"});
      }
    }
    search.oninput=()=>searchInput();
    search.onkeydown=e=>{
      if(e.isComposing)return;
      if(e.key==="Enter"){e.preventDefault();searchInput(true);}
      if(e.key==="Escape"&&search.value){e.preventDefault();search.value="";searchInput();}
      if(e.key==="ArrowDown"){e.preventDefault();list.querySelector(".dt-pick")?.focus();}
    };
    scroll.addEventListener("keydown",e=>{
      const button=e.target.closest(".dt-pick,.dt-page button");
      if(!button)return;
      const parent=button.closest(".dt-branch"),toggle=parent?.querySelector(":scope > .dt-row > .dt-toggle");
      if(e.key==="ArrowLeft"){
        if(toggle?.getAttribute("aria-expanded")==="true")toggle.click();
        else parent?.parentElement.closest(".dt-branch")?.querySelector(".dt-pick")?.focus();
      }else if(e.key==="ArrowRight"){
        if(toggle?.getAttribute("aria-expanded")==="false")toggle.click();
        else parent?.querySelector(":scope > .dt-children .dt-pick")?.focus();
      }else if(e.key==="ArrowUp"||e.key==="ArrowDown"){
        const buttons=[...scroll.querySelectorAll(".dt-pick,.dt-page button")].filter(b=>!b.closest("[hidden]"));
        buttons[buttons.indexOf(button)+(e.key==="ArrowDown"?1:-1)]?.focus();
      }else return;
      e.preventDefault();
    });

    function operations(item,anchor){
      if(menuClose){const same=anchor.getAttribute("aria-expanded")==="true";menuClose();if(same)return;}
      const menu=el("div","dt-actions");
      const close=()=>{
        menu.remove();anchor.setAttribute("aria-expanded","false");
        document.removeEventListener("pointerdown",outside,true);
        document.removeEventListener("focusin",outside,true);
        scroll.removeEventListener("scroll",close);window.removeEventListener("resize",close);
        menuClose=null;
      };
      function outside(e){if(!menu.contains(e.target)&&!anchor.contains(e.target))close();}
      menuClose=close;
      for(const [mode,name] of [["add","新增子分类"],["rename","重命名"],["move","移动分类"],["remove","删除空分类"]]){
        const b=action(name,"dt-"+mode,()=>{close();anchor.focus({preventScroll:true});edit(mode,item);});
        menu.append(b);
      }
      document.body.append(menu);
      const rect=anchor.getBoundingClientRect();
      menu.style.left=Math.max(8,rect.right-menu.offsetWidth)+"px";
      menu.style.top=(rect.bottom+menu.offsetHeight+8>innerHeight?rect.top-menu.offsetHeight-4:rect.bottom+4)+"px";
      anchor.setAttribute("aria-expanded","true");menu.firstElementChild.focus({preventScroll:true});
      menu.onkeydown=e=>{
        if(e.key==="Escape"){e.stopPropagation();close();anchor.focus({preventScroll:true});}
        if(e.key==="ArrowDown"||e.key==="ArrowUp"){
          e.preventDefault();
          const next=e.key==="ArrowDown"?e.target.nextElementSibling||menu.firstElementChild:e.target.previousElementSibling||menu.lastElementChild;
          next.focus();
        }
      };
      document.addEventListener("pointerdown",outside,true);
      document.addEventListener("focusin",outside,true);
      scroll.addEventListener("scroll",close);window.addEventListener("resize",close);
    }

    // 移动目标同样按需分组，输入新关键词后不能提交上一轮的选择。
    function targetPicker(item,form,submit){
      const group=el("label","","目标分类"),input=el("input"),target=el("select");
      input.type="search";input.maxLength=256;input.placeholder="搜索目标分类";input.setAttribute("aria-label","搜索目标分类");
      target.setAttribute("aria-label","目标分类");target.required=true;
      const bar=el("div","dt-target-tools"),preview=el("p"),status=el("small");
      const prev=action("上一组","ws-link",()=>load(page-1)),next=action("下一组","ws-link",()=>load(page+1));
      bar.append(prev,status,next);group.append(target);
      form.append(input,group,bar,preview);
      let page=1,ticket=0,timer;
      function clear(){target.replaceChildren();target.disabled=submit.disabled=next.disabled=prev.disabled=true;preview.textContent="";}
      async function load(n=1){
        const t=++ticket;
        clearTimeout(timer);clear();status.textContent="正在查找…";
        try{
          const result=await listing({browse:"all",q:input.value.trim(),page:n});
          if(t!==ticket||!form.isConnected)return;
          page=result.page;
          const placeholder=new Option("请选择目标分类","");placeholder.disabled=true;
          target.add(placeholder);
          if(item.parentId)target.add(new Option("顶层目录","root"));
          for(const row of result.items){
            if(row.id===item.id||row.id===item.parentId||row.parentId===item.id)continue;
            target.add(new Option(row.path,row.id));
          }
          target.selectedIndex=0;
          target.disabled=target.options.length===1;
          status.textContent=target.disabled?"本组无可用分类":"第 "+page+" 组";
          prev.disabled=page===1;next.disabled=!result.more;
        }catch(e){
          if(t!==ticket||!form.isConnected)return;
          status.replaceChildren(e.message,action("重试","ws-link",()=>load(n)));
        }
      }
      const value=()=>target.value==="root"?"":target.value;
      target.onchange=()=>{
        submit.disabled=!target.value;
        preview.textContent="移动后路径 · "+(value()?target.selectedOptions[0].text+" / ":"")+item.name;
      };
      input.oninput=()=>{ticket++;clear();clearTimeout(timer);timer=setTimeout(()=>load(),180);};
      input.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();load();}};
      load();
      return value;
    }
    async function edit(mode,ref){
      if(!canEdit)return;
      const ticket=++editTicket;
      const creating=mode==="add",removing=mode==="remove";
      const dialog=el("dialog","ws-dialog dt-dialog"),form=el("form");
      const heading=el("div","dialog-heading"),actions=el("div","dialog-actions");
      const title=creating?ref?"新增子分类":"新建一级分类":{rename:"重命名分类",move:"移动分类",remove:"删除空分类"}[mode];
      const cancel=action("取消","ws-secondary",()=>dialog.close()),submit=el("button","ws-primary",removing?"确认删除":mode==="move"?"确认移动":"保存");
      const close=iconButton("关闭","close",()=>dialog.close());
      const fields=el("div","dt-fields"),error=el("p","dt-error");
      error.setAttribute("role","alert");
      submit.type="submit";submit.disabled=true;
      dialog.setAttribute("aria-label",title);
      heading.append(el("h2","",title),close);
      actions.append(cancel,submit);form.append(heading,fields,error,actions);
      dialog.append(form);document.body.append(dialog);
      let saving=false,item;
      dialog.oncancel=e=>{if(saving)e.preventDefault();};
      dialog.onclose=()=>dialog.remove();
      dialog.showModal();
      if(ref){
        fields.textContent="正在核对分类…";
        try{
          item=await detail(ref.id);
          if(ticket!==editTicket||!dialog.open)return;
        }catch(e){
          if(ticket!==editTicket||!dialog.open)return;
          fields.textContent="";submit.hidden=true;
          if(e.status===401||e.status===403){dialog.close();deny();return;}
          error.replaceChildren(e.message,action("刷新分类","ws-link",()=>{dialog.close();draw();}));
          return;
        }
      }
      fields.replaceChildren();
      let parent=()=>creating?item?.id||"":item.parentId||"";
      if(item){
        fields.append(el("p","dt-path",(creating?"上级分类":"当前路径")+" · "+item.path));
        if(!creating)fields.append(el("p","","包含 "+item.descendantCount+" 个下级分类、"+item.resourceCount+" 项资源，直属 "+item.directCount+" 项。"));
      }
      const name=el("input");
      submit.disabled=false;
      if(removing){
        const blocked=!!(item.descendantCount||item.resourceCount);
        fields.append(el("p","",blocked?"请先移走下级分类和已归类的资源。":"删除后无法恢复此分类。"));
        submit.classList.add("dangerous");submit.disabled=blocked;
      }else if(mode==="move"){
        fields.append(el("p","","下级分类和已归类的资源将一起移动。"));
        parent=targetPicker(item,fields,submit);
      }else{
        const field=el("label","","分类名称");
        name.required=true;name.maxLength=120;name.placeholder="输入分类名称";
        name.value=creating?"":item.name;
        field.append(name);fields.append(field);
      }
      fields.querySelector("input")?.select();
      form.onsubmit=async e=>{
        e.preventDefault();
        if(saving||submit.disabled||!canEdit)return;
        const value=mode==="move"?item.name:name.value.trim();
        if(!removing&&!value){error.textContent="请输入分类名称。";name.focus();return;}
        const payload={...(!creating?{revision:item.revision,impactKey:item.impactKey}:{}),
          ...(!removing?{name:value,parentId:parent()}:{})};
        saving=true;error.textContent="";cancel.disabled=submit.disabled=close.disabled=true;fields.inert=true;
        let result;
        try{
          result=await ModelUIRequest(base+(creating?"":"/"+encodeURIComponent(item.id)),{
            method:creating?"POST":removing?"DELETE":"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)
          });
        }catch(ex){
          if(ex.status===403||ex.status===401){dialog.close();deny();return;}
          saving=false;cancel.disabled=close.disabled=false;fields.inert=false;
          error.textContent=ex.message;
          if(ex.status===409||ex.status===404||!ex.rejected){
            error.append(action("刷新后核对","ws-link",()=>{dialog.close();draw();onRefresh(chosen);}));
          }
          submit.disabled=ex.status===404||ex.code==="CATALOG_CHANGED"||!ex.rejected;
          return;
        }
        dialog.close();
        if(removing){
          expanded.delete(item.id);
          if(chosen===item.id)chosen=item.parentId||"";
        }else{
          if(result.parentId)expanded.add(result.parentId);
          if(creating)chosen=result.id;
        }
        activePath="";
        try{localStorage.setItem("helm.directory.changed."+kind,crypto.randomUUID());}catch{}
        search.value="";draw(true);onRefresh(chosen);
      };
    }
    function select(id,reset=false){
      const previous=chosen;
      chosen=id||"";
      if(reset&&search.value){search.value="";return draw();}
      const row=mark();
      if(!search.value&&chosen!==previous&&(!row||row.closest("[hidden]")))return draw();
    }
    searchBox.title="按分类名称查找，选择结果后展开完整路径";
    draw();
    return {
      deny,
      select:id=>select(id,true),
      sync(id,path){
        select(id);
        if(activePath&&path&&path!==activePath&&!search.value){
          activePath=path;draw();
        }
      },
      refresh:()=>{invalidateSearch();return draw();}
    };
  }
  window.DirectoryTree={mount};
})();
