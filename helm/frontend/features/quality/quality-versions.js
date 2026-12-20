(() => {
  "use strict";
  const Q=Quality;
  const {arr,asTime,badge,box,button,control,details,edit,el,external,facts,glyph,id,jump,mono,note,pct,row,short,small,stack}=Q;
  const records=Q.versionRecords;
  const sources={initial:"首次登记",draft:"草稿候选",repair:"修复候选",restore:"恢复候选"};
  const fields={name:"名称",opening:"开场白",libraries:"知识库",persona:"人设",personaModules:"人设模块",
    tools:"MCP 工具",flows:"业务流程",contentTags:"内容标签",preprocessors:"前置工作流",inputOrder:"输入顺序",outputOrder:"输出顺序"};
  const named=(element,name)=>Object.assign(element,{id:"versions-"+name});
  const active=ctx=>ctx.generation===Q.state.generation;
  const source=v=>sources[v?.sourceKind]||"来源未知";
  const linkTo=(key,text,cls)=>jump(text,"versions",{releaseId:key},cls);
  const versionTitle=v=>v.stable?"当前稳定版":v.previousStable?"上一稳定版":source(v);
  const current=(ctx,data)=>data.agentId===ctx.agent&&active(ctx);
  const action=(ctx,key)=>!ctx.stale&&!ctx.releaseError&&ctx.releases.allowedActions?.[key]===true;
  const role={edit:"编辑",register:"登记稳定版",review:"回归评测",apply:"申请实验"};
  const denied=key=>note("当前成员没有"+role[key]+"权限。","warn");
  function versionState(v,live){
    if(v.stable)return badge("stable","稳定版");
    if(v.previousStable)return badge("draft","上一稳定版");
    if(live?.candidateReleaseId===v.releaseId){
      if(live.activeBps>0)return badge("active","实验中 "+pct(live.activeBps));
      if(live.pendingApproval)return badge("pending",live.pendingApproval.status==="approved"?"待生效":"待审批");
      return badge("active",live.activeBps===0?"实验已创建":"流量未知");
    }
    return v.latestBatch?.gate?records.verdict(v.latestBatch.gate):v.latestBatch?badge(v.latestBatch.status):small("未回归");
  }
  function failure(error,retry){
    if(error?.status===403)return note("没有查看此版本或关联资源的权限，请联系团队管理员。","warn");
    return stack(note(error?.message||"暂时无法读取版本。","bad"),row(button("重新读取",retry,"ws-link")));
  }
  function listQuery(page){
    return {vQuery:page.q,vSource:page.sourceKind,vCursor:page.cursors[page.index],vPage:page.index?page.index+1:null};
  }
  function readPage(ctx){
    const {vQuery="",vSource="",vPage,vCursor}=ctx.query;
    const q=/^[a-f0-9-]{0,36}$/i.test(vQuery)?vQuery:"";
    const sourceKind=Object.hasOwn(sources,vSource)?vSource:"";
    const index=vCursor&&vCursor.length<=256&&/^[1-9]\d{0,5}$/.test(vPage)?Number(vPage)-1:0;
    const saved=ctx.filters.versions;
    const cursors=saved?.q===q&&saved.sourceKind===sourceKind&&saved.cursors[index]===(index?vCursor:null)
      ?saved.cursors.slice(0,index+1):[null];
    if(index)cursors[index]=vCursor;
    return {q,sourceKind,index,cursors};
  }
  function overview(ctx){
    const {stable,query,releases:p,occupying:e}=ctx;
    const diff=p.comparison?.total;
    const cards=box("vr-cards");
    function card(link,name,icon,caption,value,hint,selected){
      const entry=named(link,name);
      entry.className="vr-tile";
      if(selected)entry.setAttribute("aria-current","true");
      entry.replaceChildren(box("vr-mark",glyph(icon)),box("vr-card-text",small(caption),el("strong","",value),small(hint)));
      cards.append(entry);
    }
    card(linkTo(null,""),"draft","file","已保存草稿",p.agentRevision?"配置 v"+p.agentRevision+" · 主图 v"+p.workflowRevision:"暂不可用",
      ctx.releaseError||p.draftError?"请核对配置":!stable?"待首次登记":diff===0?"与稳定版一致":(diff??"未知")+" 项变更",!query.releaseId);
    card(stable?linkTo(stable,""):linkTo(null,""),"stable",stable?"check":"stack","当前稳定版",
      stable?short(stable):ctx.releaseError?"状态未知":"尚未登记",
      ctx.previous?"上一稳定版 "+short(ctx.previous):stable?"暂无可核实的上一稳定版":"查看已保存配置",!!stable&&query.releaseId===stable);
    const pending=e?.pendingApproval;
    const hint=pending?(pending.status==="approved"?"待生效 ":"待审批 ")+pct(pending.targetBps):
      e?"实验 "+short(e.experimentId):"查看实验记录";
    card(jump("","experiments",e?{experimentId:e.experimentId}:{}),"live","branch","实验流量",
      ctx.listError&&!ctx.detail?"状态未知":e?records.applied(e):"暂无进行中实验",hint);
    return cards;
  }
  function historyPane(ctx){
    const page=ctx.page;
    const search=el("form","vr-filters"),list=box("vr-list"),indicator=small("");
    const query=named(el("input"),"query");
    query.type="search";query.autocomplete="off";query.placeholder="版本 ID 或前缀";
    query.setAttribute("aria-label","按版本 ID 或前缀检索");query.maxLength=36;query.value=page.q;
    query.oninput=()=>query.setCustomValidity("");
    const filter=named(el("select"),"source");
    filter.setAttribute("aria-label","候选来源");
    filter.add(new Option("全部来源",""));
    for(const [key,title] of Object.entries(sources))filter.add(new Option(title,key));
    filter.value=page.sourceKind;
    const submit=named(el("button","ws-secondary","检索"),"search");submit.type="submit";
    const reset=button("重置",()=>{query.value=filter.value="";return load(0,true);},"ws-link");
    search.append(box("vr-search",query,submit),box("vr-search",filter,reset));
    const prev=named(button("上一页",()=>load(page.index-1),"ws-link"),"prev");
    const next=named(button("下一页",()=>load(page.index+1),"ws-link"),"next");
    const host=box("vr-history",box("vr-spread",el("h2","","版本历史"),
      ctx.previous?linkTo(ctx.previous,"上一稳定版"):null),search,list,box("vr-spread vr-pager",prev,indicator,next));
    let sequence=0;
    function draw(){
      prev.disabled=page.index===0;next.disabled=!ctx.list?.nextCursor;
      prev.textContent=page.index>1&&!page.cursors[page.index-1]?"回到首页":"上一页";
      indicator.textContent="第 "+(page.index+1)+" 页";
      list.replaceChildren();
      if(ctx.listError){
        list.append(failure(ctx.listError,()=>load(page.index)));
        return;
      }
      for(const v of arr(ctx.list?.items)){
        const link=jump("","versions",{releaseId:v.releaseId,...listQuery(page)},"vr-line");
        link.addEventListener("click",()=>{
          if(active(ctx))page.scroll=list.scrollTop;
        },true);
        link.dataset.versionId=v.releaseId;link.title=v.releaseId;
        if(v.releaseId===ctx.query.releaseId)link.setAttribute("aria-current","page");
        const title=el("strong","",source(v));
        const flag=versionState(v,ctx.list.occupying);
        link.append(box("vr-spread",title,flag),box("vr-spread",mono(short(v.releaseId)),small("主图 v"+(v.workflowRevision??"—"))),
          small(asTime(v.createdAt)));
        list.append(link);
      }
      if(!list.childElementCount)list.append(note(page.q||page.sourceKind?"未找到匹配版本，可重置筛选。":"还没有登记版本。"));
      const selected=list.querySelector("[aria-current]");
      requestAnimationFrame(()=>{
        if(!list.isConnected)return;
        list.scrollTop=page.scroll||0;
        if(selected?.isConnected){
          const r=selected.getBoundingClientRect(),b=list.getBoundingClientRect();
          if(r.top<b.top||r.bottom>b.bottom)list.scrollTop+=r.top<b.top?r.top-b.top-4:r.bottom-b.bottom+4;
        }
      });
    }
    async function load(index,resetPage=false){
      query.setCustomValidity(/^[0-9a-f-]{0,36}$/i.test(query.value.trim())?"":"请输入完整的版本 ID 或编号前缀。");
      if(!query.reportValidity())return;
      if(index>0&&!page.cursors[index])index=0;
      const updated=resetPage?{index:0,q:query.value.trim(),sourceKind:filter.value,cursors:[null]}:{...page,index};
      if(index<0||index>=updated.cursors.length)return;
      const token=++sequence;
      const origin=document.activeElement;
      ctx.content.inert=list.inert=true;
      list.setAttribute("aria-busy","true");
      prev.disabled=next.disabled=true;indicator.textContent="读取中…";
      try{
        const response=await fetchPage(ctx,updated);
        if(!active(ctx)||token!==sequence)return;
        const recover=!!ctx.listError;
        ctx.list=response;ctx.listError=null;
        Object.assign(page,updated,{scroll:0});
        page.cursors=page.cursors.slice(0,index+1);
        if(response.nextCursor)page.cursors.push(response.nextCursor);
        const url=Q.url("versions",{...ctx.query,...listQuery(page)});
        history.replaceState(history.state,"",url);
        Q.state.location=location.href;
        if(recover||response.stableReleaseId!==ctx.stable||response.occupying?.experimentId!==ctx.occupying?.experimentId||
            response.occupying?.activeBps!==ctx.occupying?.activeBps){
          await Q.refresh();
          if(Q.state.generation===ctx.generation+1&&document.activeElement===document.body)
            document.querySelector(".vr-list a, #versions-query")?.focus({preventScroll:true});
          return;
        }
        ctx.showDetail(true);
      }catch(error){
        if(!active(ctx)||token!==sequence)return;
        ctx.listError=error;
        ctx.content.replaceChildren(note("版本列表读取失败，重新读取后再核对详情。","warn"));
        list.replaceChildren(failure(error,()=>load(index,resetPage)));
        indicator.textContent="读取失败";
        list.removeAttribute("aria-busy");ctx.content.inert=list.inert=false;
        if([401,403].includes(error.status))return Q.refresh();
        list.querySelector("button")?.focus({preventScroll:true});
        return;
      }
      if(active(ctx)&&token===sequence){
        list.removeAttribute("aria-busy");ctx.content.inert=list.inert=false;draw();
        if((origin===prev||origin===next)&&document.activeElement===document.body)
          (list.querySelector("a")||query).focus({preventScroll:true});
      }
    }
    search.onsubmit=event=>{event.preventDefault();load(0,true);};
    filter.onchange=()=>load(0,true);
    query.onkeydown=e=>{
      if(e.key==="Escape"&&!e.isComposing){
        e.preventDefault();e.stopPropagation();query.value="";load(0,true);
      }
    };
    draw();
    return host;
  }
  function submit(ctx,operation){
    const {api,stable,releases:p,detail:d}=ctx;
    const restore=operation==="restore",initial=operation==="initial";
    const title=restore?"创建恢复候选":initial?"登记首次稳定版":"从草稿创建候选";
    const path=restore?"/versions/"+id(d.version.releaseId)+"/restore-candidates":initial?"/releases":"/draft-candidates";
    const body=restore?{baseReleaseId:stable,dependencyDigest:d.restore.dependencyDigest}:
      {agentRevision:p.agentRevision,workflowRevision:p.workflowRevision,dependencyDigest:p.dependencyDigest,
        ...initial?{}:{baseReleaseId:stable}};
    const explanation=initial?"确认后，已保存的配置将登记为该 Agent 的首个稳定版。":
      restore?"只创建独立候选，保留当前草稿和线上流量，知识库使用最新内容。恢复前仍需回归和人工审批。":
      "冻结当前已保存的配置和流程。创建候选后需要回归和人工审批，当前流量保持不变。";
    const reason=control(initial?"登记原因":"创建原因","reason","",{type:"textarea",required:true,maxLength:2000});
    named(reason.input,"reason");
    const target=restore?d.version:p;
    const summary=facts([["当前稳定版",mono(stable||"尚未登记")],
      ...(restore?[["恢复来源",mono(target.releaseId)]]:[]),
      ["Agent 修订","v"+target.agentRevision],["主图修订","v"+target.workflowRevision]]);
    edit(title,[note(explanation),summary,reason],async({reason})=>{
      if(!active(ctx))throw Error("Agent 已切换，请在当前页面重新核对。");
      if(!reason?.trim())throw Error("请填写原因。");
      const result=await api.write(api.agent+path,{...body,reason:reason.trim()});
      if(!active(ctx))return ()=>{};
      Q.scopeCheck(result);
      const key=result.releaseId||result.stableReleaseId;
      if(!key)throw Error("登记回执缺少版本编号，请刷新核对记录。");
      return ()=>{
        delete ctx.filters.versions;
        Q.toast(initial?"已登记首次稳定版":"已创建独立候选，当前流量保持不变");
        return Q.go("versions",{releaseId:key});
      };
    },restore?"确认创建恢复候选":initial?"确认登记":"创建候选");
  }
  function comparison(ctx,data,draft){
    const changes=arr(data?.items);
    const total=data?.total??changes.length;
    const label=data?.baseReleaseId?"对照版本 "+short(data.baseReleaseId):"没有更早的构建基线";
    const result=stack();
    if(!draft){
      const pick=named(el("select"),"compare");
      pick.setAttribute("aria-label","选择对照版本");
      const custom=named(el("input"),"compare-id");
      custom.placeholder="输入同一 Agent 的完整版本 ID";custom.maxLength=64;
      custom.setAttribute("aria-label","输入对照版本 ID");
      const go=value=>Q.go("versions",{releaseId:ctx.query.releaseId,compareTo:value,...listQuery(ctx.page)});
      const apply=named(button("对照",()=>{
        if(!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(custom.value.trim()))
          throw Error("请输入完整版本 ID。");
        return go(custom.value.trim());
      }),"compare-apply");
      const direct=box("vr-search",custom,apply);
      direct.hidden=true;
      ctx.updateOptions=()=>{
        const selected=ctx.query.compareTo||"";
        const choices=new Map([["","默认基线"]]);
        if(ctx.stable&&ctx.stable!==ctx.query.releaseId)choices.set("stable","当前稳定版 · "+short(ctx.stable));
        for(const v of arr(ctx.list?.items))if(v.releaseId!==ctx.query.releaseId)
          choices.set(v.releaseId,source(v)+" · "+short(v.releaseId));
        if(selected&&!choices.has(selected))choices.set(selected,"指定版本 · "+short(selected));
        choices.set("custom","输入其他版本 ID…");
        pick.replaceChildren(...Array.from(choices,([key,title])=>new Option(title,key)));
        pick.value=selected;
      };
      ctx.updateOptions();
      pick.onchange=()=>{
        direct.hidden=pick.value!=="custom";
        if(direct.hidden)go(pick.value);else custom.focus();
      };
      custom.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing){e.preventDefault();apply.click();}};
      result.append(box("vr-spread",row(el("h3","","版本对照"),small(label)),pick),direct);
    }
    if(!data){result.append(note("缺少可核对的变更记录。","warn"));return result;}
    if(!total){
      result.append(box("vr-empty",glyph(data.baseReleaseId?"check":"stack"),el("strong","",draft&&!ctx.stable?"尚未登记稳定版":
        data.baseReleaseId?"与对照版本没有执行差异":"没有可比较的基线"),
        small(draft&&!ctx.stable?"确认配置后可登记首次稳定版，后续变更须先回归、再审批。":
          draft?"可在 Agent 或主工作流中编辑并保存配置。":"可从上方选择同一 Agent 的其他历史版本。")));
      return result;
    }
    const compareNames=box("vr-columns vr-column-head",
      el("strong","",(draft?"当前稳定版":"对照版本")+" · "+short(data.baseReleaseId)),
      el("strong","",draft?"已保存草稿":"所选版本 · "+short(ctx.query.releaseId)));
    result.append(box("vr-spread",el("h3","","变更明细"),small(total+" 项变更")),compareNames);
    for(const c of changes){
      const operation=({add:"新增",remove:"移除",change:"修改"})[c.operation]||c.operation||"变更";
      const location=[c.nodeId&&"节点 "+c.nodeId,c.edgeId&&"连线 "+c.edgeId].filter(Boolean).join(" · ");
      const value=(v,side)=>el("div","vr-value "+side,v==null?"—":v===""?"（空）":v);
      result.append(box("vr-change",row(badge("draft",operation),el("strong","",fields[c.fieldPath]||c.label||c.fieldPath||records.kind(c.objectKind)),
        location?small(location):null,c.abbreviated?small("已节选"):null),
        box("vr-columns",value(c.before,"before"),value(c.after,"after"))));
    }
    if(changes.length<total)result.append(small("当前展示前 "+changes.length+" 项，共 "+total+" 项。"));
    return result;
  }
  function draftPane(ctx){
    if(ctx.releaseError)return failure(ctx.releaseError,Q.refresh);
    const p=ctx.releases,initial=!ctx.stable;
    const error=p.draftError;
    const freeze=named(button(initial?"登记首次稳定版":"从草稿创建候选",
      ()=>submit(ctx,initial?"initial":"draft"),"ws-primary","plus"),"create");
    const permission=initial?"register":"edit";
    freeze.disabled=!action(ctx,permission)||!p.dependencyDigest||!!error||(!initial&&!p.comparison?.total);
    return stack(box("vr-spread",row(el("h2","","已保存草稿"),badge("draft","仅调试")),freeze),
      error?stack(note((error.nodeId?"节点 "+error.nodeId+" · ":"")+(error.message||"依赖不可用，请重新检查。"),"bad"),
        external("检查 Agent 绑定 ↗","./agents.html"+ModelWorkspace.params({agent:ctx.agent}))):
        row(small("Agent v"+p.agentRevision),small("主图 v"+p.workflowRevision),small("模板 v"+(p.templateRevision??"—")),
          p.workflowId?external("查看主工作流 ↗","./"+ModelWorkspace.params({workflow:p.workflowId})):null),
      !ctx.stale&&!action(ctx,permission)?denied(permission):null,
      error?null:comparison(ctx,p.comparison,true));
  }
  function tabs(ctx){
    const view=ctx.detail;
    const data=[
      ["changes","变更对照",()=>comparison(ctx,view.comparison,false)],
      ["batches","回归证据",()=>records.batches(ctx),view.batchCount??arr(view.batches).length],
      ["traffic","审批与流量",()=>records.traffic(ctx),view.experimentCount??arr(view.experiments).length],
      ["dependencies","依赖资源",()=>records.dependencies(ctx)]
    ];
    const bar=box("vr-tabs"),body=named(box("vr-tabbody"),"tab-content");
    bar.setAttribute("role","tablist");bar.setAttribute("aria-label","版本详情");
    body.setAttribute("role","tabpanel");body.tabIndex=0;
    const buttons=data.map(([key,title,,count],index)=>{
      const b=named(el("button","vr-tab",title),"tab-"+key);
      if(count!=null)b.append(el("span","",count));
      b.type="button";b.setAttribute("role","tab");b.setAttribute("aria-controls",body.id);
      b.onclick=()=>select(index,true);
      b.onkeydown=event=>{
        const n=data.length;
        const selected={ArrowRight:(index+1)%n,ArrowLeft:(index+n-1)%n,Home:0,End:n-1}[event.key];
        if(selected!=null){event.preventDefault();select(selected,true);buttons[selected].focus();}
      };
      return b;
    });
    function select(index,remember){
      buttons.forEach((b,i)=>{b.setAttribute("aria-selected",String(i===index));b.tabIndex=i===index?0:-1;});
      body.setAttribute("aria-labelledby",buttons[index].id);
      body.replaceChildren(data[index][2]());
      if(remember){
        ctx.query.tab=data[index][0];
        const url=Q.url("versions",{releaseId:ctx.query.releaseId,tab:data[index][0],compareTo:ctx.query.compareTo,...listQuery(ctx.page)});
        history.replaceState(history.state,"",url);
        Q.state.location=location.href;
      }
    }
    bar.append(...buttons);
    select(Math.max(0,data.findIndex(([key])=>key===ctx.query.tab)),false);
    return box("vr-sections",bar,body);
  }
  function detailPane(ctx){
    const d=ctx.detail,v=d.version,actions=row(),links=row();
    const live=d.occupying,latest=v.latestBatch||arr(d.batches)[0],gate=latest?.gate;
    const canRestore=d.restore?.allowed===true&&v.releaseId===d.previousStableReleaseId;
    const disabled=[];
    if(v.baseReleaseId)links.append(linkTo(v.baseReleaseId,"构建基线 "+short(v.baseReleaseId)));
    if(v.restoreFromReleaseId)links.append(linkTo(v.restoreFromReleaseId,"恢复来源 "+short(v.restoreFromReleaseId)));
    if(v.candidateId)links.append(jump("查看候选","repairs",{candidateId:v.candidateId}));
    if(v.candidateId&&!v.stable&&v.baseReleaseId===d.stableReleaseId){
      if(action(ctx,"review"))actions.append(named(jump("新建回归","replay",{new:1,candidateId:v.candidateId,
        baselineReleaseId:v.baseReleaseId},"ws-secondary"),"replay"));
      else if(!ctx.stale)disabled.push(denied("review"));
      if(gate?.eligible&&!gate.stale&&gate.decision==="pass"&&gate.gateId&&!live){
        if(action(ctx,"apply"))actions.append(named(jump("创建实验","experiments",{new:1,candidateId:v.candidateId,
          gateId:gate.gateId,baselineReleaseId:v.baseReleaseId},"ws-primary"),"experiment"));
        else if(!ctx.stale)disabled.push(denied("apply"));
      }
    }
    if(canRestore&&d.restore.dependencyDigest&&action(ctx,"edit")){
      actions.append(named(button("创建恢复候选",()=>submit(ctx,"restore"),"ws-primary","undo"),"restore"));
    }
    if(live?.candidateReleaseId===v.releaseId)
      links.append(jump("查看当前实验","experiments",{experimentId:live.experimentId}));
    const copy=button("复制 ID",async()=>{
      await navigator.clipboard.writeText(v.releaseId);Q.toast("版本 ID 已复制");
    },"ws-link");
    return stack(box("vr-spread",row(el("h2","",versionTitle(v)),v.stable||v.previousStable?
      badge("draft",source(v)):versionState(v,live)),actions),
      row(mono(v.releaseId),copy),row(small("Agent v"+(v.agentRevision??"—")),small("主图 v"+(v.workflowRevision??"—")),
        small("模板 v"+(v.templateRevision??"—")),small(asTime(v.createdAt))),links.childElementCount?links:null,
      v.previousStable&&!canRestore?note(d.restore?.reason||"没有核实恢复所需的历史凭据。","warn"):null,
      v.candidateId&&v.baseReleaseId!==d.stableReleaseId&&!v.stable&&!v.previousStable?
        small("构建基线与当前稳定版不同。请使用当前稳定版重新创建候选。"):null,...disabled,tabs(ctx));
  }
  function fetchPage(ctx,page){
    return ctx.api.get(ctx.api.agent+"/versions",{limit:12,cursor:page.cursors[page.index],sourceKind:page.sourceKind,q:page.q})
      .then(data=>{
        if(!current(ctx,data))throw Error("未能确认版本记录归属。");
        return Q.scopeCheck(data);
      });
  }
  Q.views.versions=async ctx=>{
    const {api,query,filters}=ctx;
    const prior=filters.versions;
    const page=ctx.page=filters.versions=readPage(ctx);
    if(prior?.index===page.index&&prior.q===page.q&&prior.sourceKind===page.sourceKind)page.scroll=prior.scroll;
    const path=api.agent+"/versions";
    const [list,detail]=await Promise.allSettled([fetchPage(ctx,page),query.releaseId?
      api.get(path,{releaseId:query.releaseId,compareTo:query.compareTo}):Promise.resolve(null)]);
    if(!active(ctx))return box("");
    if(detail.value&&(!current(ctx,detail.value)||detail.value.version?.releaseId!==query.releaseId))
      throw Error("版本或 Agent 已变化，请从列表重新打开。");
    ctx.list=list.value;ctx.listError=list.reason;ctx.detail=detail.value;
    if(ctx.list?.nextCursor)page.cursors[page.index+1]=ctx.list.nextCursor;
    const summary=ctx.detail||ctx.list||ctx.releases;
    ctx.stable=summary.stableReleaseId;ctx.previous=summary.previousStableReleaseId;ctx.occupying=summary.occupying;
    ctx.stale=!!ctx.listError||!!ctx.releaseError||ctx.releases.stableReleaseId!==ctx.stable||
      ctx.list?.stableReleaseId!==ctx.stable;
    if(ctx.listError?.status===403)return failure(ctx.listError,Q.refresh);
    if(ctx.stale&&!ctx.releaseError)Q.notice("版本状态暂时无法确认，请刷新后再创建候选。","warn");
    if(ctx.releaseError&&ctx.detail)Q.notice("当前草稿或操作权限无法核实，暂时只能查看已授权的版本记录。","warn");
    const content=ctx.content=named(box("vr-detail"),"detail");
    ctx.showDetail=(browsing=false)=>{
      const found=arr(ctx.list?.items).some(v=>v.releaseId===query.releaseId);
      const outside=query.releaseId&&!found&&(browsing||page.q||page.sourceKind||page.index);
      const right=ctx.listError?note("暂时无法核对版本，请重新读取列表。","warn"):
        outside?stack(note("已查看的版本不在当前结果中，请从左侧重新选择。"),
          linkTo(query.releaseId,"清除筛选并查看原版本")):
        detail.reason?stack(failure(detail.reason,Q.refresh),
          query.compareTo?linkTo(query.releaseId,"恢复默认对照"):linkTo(null,"返回已保存草稿")):
        ctx.detail?detailPane(ctx):draftPane(ctx);
      content.replaceChildren(right);
    };
    ctx.showDetail();
    return named(stack(overview(ctx),box("vr-columns-main",historyPane(ctx),content)),"center");
  };
})();
