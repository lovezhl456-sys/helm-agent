(() => {
  "use strict";
  const {el,action}=WorkspaceUI, {params}=ModelWorkspace;
  const request=window.ModelUIRequest;
  const editing=new URLSearchParams(location.search).get("agent");
  const access=ResourceForms.permissions("agents",editing?document.getElementById("config-version"):null);
  const health=access.load().then(r=>!!r?.capabilities?.catalog);
  const input=(name)=>{
    const x=el("input");x.type="search";x.placeholder=name;x.maxLength=256;x.setAttribute("aria-label",name);return x;
  };
  function mount({area,name,selected,editURL,flag,agent}){
    const library=area.id==="lib-choices",general=area.id==="preprocessor-choices";
    const path="/catalog/"+(library?"knowledge":"workflows");
    const eligibility=library?{}:{kind:general?"general":"scenario",exclude:agent.workflowId};
    const box=el("div","ag-catalog"),filters=el("div","ag-catalog-search"),q=input("搜索"+name+"名称或 ID");
    const categories=el("select"),term=input("查找分类"),libTag=input("库标签"),scenes=el("div","ag-scenes");
    const choose=el("select"),message=el("span","ws-muted"),list=el("ul","ag-selected"),pager=el("div","ag-catalog-page");
    const more=el("details"),sceneKeys=new Set();
    let page=1,ticket=0,categoryTicket=0,current=[],seen=new Map(),categoryTimer,searchTimer,snapshot,categoryPage=1;
    const groups=el("div","ag-catalog-page"),catPrev=action("上页分类","ws-link",()=>findCategory(categoryPage-1)),catNext=action("下页分类","ws-link",()=>findCategory(categoryPage+1));
    groups.append(catPrev,catNext);groups.hidden=true;
    const prev=action("上一页","ws-link",()=>refresh(page-1,true)),next=action("下一页","ws-link",()=>refresh(page+1,true));
    const retry=action("重试","ws-link",async()=>{
      const focused=document.activeElement===retry;
      await refresh(page);
      if(focused&&box.isConnected&&document.activeElement===document.body)
        (retry.hidden?(choose.disabled?q:choose):retry).focus({preventScroll:true});
    });
    message.setAttribute("role","status");choose.setAttribute("aria-label","选择"+name);choose.disabled=true;
    list.setAttribute("aria-label",general?"可启用的前置工作流":"已选"+name);
    categories.setAttribute("aria-label",name+"分类");
    more.append(el("summary","",library?"分类、场景与库标签":"分类筛选"));
    const extra=el("div","ag-catalog-search");extra.append(term,categories);
    more.append(extra,groups);
    if(library)more.append(libTag,scenes);
    filters.append(q,action("查找","ws-link",()=>refresh(1)));
    pager.append(message,retry,prev,next);
    box.append(filters,more);
    if(!general)box.append(choose);
    box.append(pager,list);
    area.replaceChildren(box);

    function show(unavailable=false){
      const canEdit=access.can("edit",agent.id);
      choose.replaceChildren(new Option("选择"+name+"…",""));
      for(const row of current)if(!selected.has(row.id)){
        const text=current.some(x=>x.id!==row.id&&x.name===row.name)?row.name+" · "+row.id.slice(-8):row.name;
        choose.add(new Option(text,row.id));
      }
      choose.disabled=!canEdit||choose.length===1;
      if(!canEdit)choose.options[0].text="仅查看已绑定"+name;
      else if(choose.disabled)choose.options[0].text=unavailable?"暂时无法读取"+name:current.length?"本页均已绑定":"没有匹配的"+name;
      list.replaceChildren();
      const ids=general?new Set([...selected,...current.map(row=>row.id)]):selected;
      for(const id of ids){
        const row=seen.get(id),title=row?.name||((unavailable?"暂无法核对的":"已失效的")+name);
        const item=el("li"),actions=el("div","ag-row-actions"),text=el("span","",title);
        if(row){item.dataset.resourceId=id;text.title=id;}
        if(general){
          const label=el("label","ag-preprocessor-choice"),toggle=el("input");
          toggle.type="checkbox";toggle.checked=selected.has(id);toggle.disabled=!canEdit||unavailable;toggle.setAttribute("aria-label",title);
          toggle.onchange=()=>{
            if(toggle.checked&&selected.size>=16){toggle.checked=false;message.textContent="最多启用 16 项，请先关闭一项。";return;}
            if(toggle.checked)selected.add(id);else selected.delete(id);
            flag();
            if(!toggle.checked&&!current.some(r=>r.id===id)){item.remove();q.focus();}
          };
          if(row?.outputKey)text.append(el("small","","system."+row.outputKey));
          const fallback=row&&FlowKit.builtInRecovery(id);if(fallback)text.append(el("small","",fallback));
          label.append(toggle,text);item.append(label);
        }else item.append(text);
        if(row){
          const verb=access.can("edit",id,library?"knowledge":"workflows")?"编辑":"查看";
          const edit=action(verb,"ag-edit",()=>openAgentResourceEditor(edit,name,title,editURL(id),async()=>{
            await refresh(page);
            return list.querySelector('[data-resource-id="'+CSS.escape(id)+'"] button')||q;
          }));
          edit.setAttribute("aria-haspopup","dialog");edit.setAttribute("aria-label",verb+title);
          actions.append(edit);
        }
        if(!general&&canEdit){
          const remove=action("删除","ag-remove",()=>{selected.delete(id);flag();show();(choose.disabled?q:choose).focus();});
          remove.setAttribute("aria-label","删除"+title+"绑定");remove.disabled=unavailable;actions.append(remove);
        }
        item.append(actions);list.append(item);
      }
    }
    choose.onchange=()=>{
      if(!choose.value||!access.can("edit",agent.id))return;
      if(selected.size>=16){choose.value="";message.textContent="最多绑定 16 项，请先解除一项。";return;}
      selected.add(choose.value);flag();show();
    };
    async function refresh(n,retain=false){
      const seq=++ticket;
      clearTimeout(searchTimer);message.textContent="查找中…";retry.hidden=true;
      prev.disabled=next.disabled=choose.disabled=true;
      try{
        const args={...eligibility,q:q.value.trim(),page:n,size:20,snapshot:retain&&snapshot?snapshot:"start",category:categories.value,tag:libTag.value.trim(),scene:[...sceneKeys].join(",")};
        const keys=[...selected].join(",");
        const [data,bound]=await Promise.all([request(path+"/items"+params(args)),
          keys?request(path+"/items"+params({...eligibility,ids:keys})):Promise.resolve({items:[]})]);
        if(seq!==ticket||!box.isConnected)return;
        current=data.items;page=data.page;snapshot=data.snapshot;
        seen=new Map([...current,...bound.items].map(r=>[r.id,r]));
        message.textContent=data.total?data.total+" 项 · "+page+" / "+data.pages+" 页":"没有匹配的"+name;
        prev.hidden=next.hidden=data.pages<2;prev.disabled=page<=1;next.disabled=page>=data.pages;
        show();
      }catch(error){
        if(seq!==ticket)return;
        if(error.code==="PAGE_EXPIRED"&&retain){
          await refresh(n);
          if(seq+1===ticket)message.textContent="可见范围已更新 · "+message.textContent;
          return;
        }
        // 目录读取失败不证明资源不存在。隐藏可能失权的旧名称，保留原绑定，重读后再编辑。
        current=[];seen.clear();show(true);
        message.textContent=error.message+(selected.size?" 已保留原绑定，请重试后核对。":"");retry.hidden=false;
      }
    }
    async function findCategory(target=1){
      const seq=++categoryTicket,old=categories.value;
      try{
        const data=await request(path+"/categories"+params({q:term.value.trim(),browse:"all",size:50,page:target}));
        if(seq!==categoryTicket)return;
        const prior=categories.selectedOptions[0]?.text;
        categories.replaceChildren(new Option("全部分类",""),new Option("未分类","none"));
        for(const x of data.items)categories.add(new Option(x.path,x.id));
        if(old&&!Array.from(categories.options).some(o=>o.value===old))categories.add(new Option(prior,old));
        categories.value=old;
        categoryPage=data.page;groups.hidden=!data.more&&categoryPage<2;
        catPrev.disabled=categoryPage<=1;catNext.disabled=!data.more;
      }catch(e){if(seq===categoryTicket)message.textContent=e.message;}
    }
    async function findScenes(){
      try{
        const {items}=await request(path+"/scenes");
        scenes.replaceChildren(...[{id:"none",name:"未指定场景"},...items].map(x=>{
          const button=action(x.name,"ws-link",()=>{
            if(!sceneKeys.delete(x.id)){
              if(x.id==="none")sceneKeys.clear();else sceneKeys.delete("none");
              sceneKeys.add(x.id);
            }
            for(const b of scenes.children)b.setAttribute("aria-pressed",String(sceneKeys.has(b.dataset.key)));
            refresh(1);
          });
          button.dataset.key=x.id;button.setAttribute("aria-pressed",String(sceneKeys.has(x.id)));return button;
        }));
      }catch(e){message.textContent=e.message;}
    }
    more.ontoggle=()=>{if(more.open){findCategory();if(library)findScenes();}};
    categories.onchange=()=>refresh(1);
    term.oninput=()=>{clearTimeout(categoryTimer);categoryTicket++;categoryTimer=setTimeout(findCategory,180);};
    for(const node of [q,libTag]){
      node.oninput=()=>{clearTimeout(searchTimer);ticket++;choose.disabled=prev.disabled=next.disabled=true;searchTimer=setTimeout(()=>refresh(1),180);};
      node.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();refresh(1);}};
    }
    refresh(1);
  }
  window.AgentPicker={health,mount,access};
})();
