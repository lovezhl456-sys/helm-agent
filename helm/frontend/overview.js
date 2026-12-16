(async()=>{
  "use strict";
  if(!await window.HelmDirectoryReady)return;
  const {el,action,link,glyph,time}=WorkspaceUI,{params}=ModelWorkspace;
  const $=id=>document.getElementById(id),form=$("scope"),inputs=form.elements;
  const initial=new URLSearchParams(location.search);
  const day=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
  const today=()=>day(new Date());
  const boundary=(raw,after=false)=>{
    const [y,m,d]=raw.split("-").map(Number);
    return new Date(y,m-1,d+(after?1:0)).getTime();
  };
  const pct=(a,b)=>b?Number((100*a/b).toFixed(1))+"%":"—";
  const short=id=>String(id||"").slice(0,8);
  const items={
    rollback:["已回滚","风险规则触发，流量已归零","查看风险","experiments","experimentId"],
    failed:["执行异常","线上请求失败，核对失败节点","查请求","traffic","runId"],
    approval:["待审批","候选正在申请扩大流量","核对申请","experiments","experimentId"],
    repair:["待确认","修复方案等待人工确认","查看方案","repairs","repairId"],
    blocked:["回归阻断","准入未通过，检查缺失证据","看报告","gates","gateId"],
    review:["待复核","会话发现问题或缺少依据","复核问题","inspection","inspectionId"]
  };
  const state={
    agent:initial.get("agentId")||initial.get("agent")||"",
    type:Object.hasOwn(items,initial.get("type"))?initial.get("type"):"",
    page:Math.max(1,Number(initial.get("page"))||1),trafficPage:Math.max(1,Number(initial.get("trafficPage"))||1),
    sort:initial.get("sort")==="time"?"time":"priority"
  };
  const a=inputs.agentId;
  if(state.agent){a.add(new Option("Agent "+short(state.agent),state.agent));a.value=state.agent;}
  inputs.start.value=initial.get("start")||today();inputs.end.value=initial.get("end")||today();
  $("task-sort").value=state.sort;
  let ticket=0,searchTicket=0,searchTimer,staleTimer,lookupPage=1,ready=false;
  const text=(tag,label,cls="")=>el(tag,cls,label);
  const muted=s=>text("small",s,"ws-muted");
  const stack=(...children)=>{const cell=el("span","ov-cell");cell.append(...children);return cell;};
  const empty=(label,href,caption)=>{
    const line=el("div","ov-note",label);
    if(href)line.append(link(caption,href,"ws-link"));
    return line;
  };
  const quality=(agent,view,query={})=>"./quality.html"+params({agent,view,...query});
  function notice(message,kind="",retry=false){
    const n=$("notice");n.hidden=!message;n.dataset.kind=kind;n.replaceChildren(message);
    if(retry)n.append(action("重新读取","ws-link",()=>refresh()));
  }
  function pageButtons(target,key,info,total,size){
    const box=$(target);
    box.replaceChildren();
    if(total<=size&&info.page===1)return;
    const change=delta=>{state[key]=info.page+delta;refresh(true);};
    const prev=action("上一页","ws-link",()=>change(-1));
    const next=action("下一页","ws-link",()=>change(1));
    prev.disabled=info.page<=1;next.disabled=info.page*size>=total;
    box.append(prev,"第 "+info.page+" 页 · 共 "+total+" 条",next);
  }
  function taskType(type){
    state.type=type;state.page=1;refresh(true);
  }
  const waitingPanel=$("waiting-runs"),waitingList=$("waiting-list");
  let updatingOwner=false,jumpToWaiting=location.hash==="#waiting-runs";
  function waitingAge(ms){
    if(!Number.isFinite(ms)||ms<0)return "未知";
    const seconds=Math.floor(ms/1000),minutes=Math.floor(seconds/60);
    if(minutes<1)return seconds+" 秒";
    if(minutes<60)return minutes+" 分 "+seconds%60+" 秒";
    return Math.floor(minutes/60)+" 小时 "+minutes%60+" 分";
  }
  function waitingNotice(message,problem=false){
    const n=$("waiting-feedback");
    n.hidden=!message;n.textContent=message;n.dataset.problem=String(problem);
  }
  function ownerControls(busy,blocked=false){
    waitingList.setAttribute("aria-busy",String(busy));
    for(const b of waitingList.querySelectorAll("[data-waiting-action]"))
      b.setAttribute("aria-disabled",String(busy||blocked));
  }
  async function changeOwner(item,trigger){
    if(!ready||updatingOwner||!trigger.isConnected||trigger.getAttribute("aria-disabled")==="true")return;
    const {runId,eventSeq,revision}=item,agent=state.agent;
    updatingOwner=true;ownerControls(true);waitingNotice("正在更新处理人…");
    try{
      await ModelUIRequest("/overview/waiting/"+encodeURIComponent(runId)+"/owner",{
        method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},signal:AbortSignal.timeout(12000),
        body:JSON.stringify({action:item.action,eventSeq,revision})
      });
      if(agent!==state.agent)return;
      await refresh(false,true);
      if(ready&&agent===state.agent&&!waitingPanel.hidden)
        waitingNotice("请求 "+short(runId)+(item.action==="claim"?" 已认领。":" 已退回，等待认领。"));
    }catch(error){
      if(agent!==state.agent)return;
      if(error.status===401||error.status===403){
        waiting(null);await refresh(false,true);
        if(ready)notice("当前成员无权更改此请求的处理人，请核对成员权限。","error");
        return;
      }
      // 写入回执丢失时先核对服务端状态，不能直接对旧的挂起事件重新派发。
      waitingNotice(error.status===409?"处理人或等待状态已变化，请重新读取后再操作。":
        "暂时无法确认处理人是否已更新，请重新读取后核对。",true);
      $("waiting-reload").focus({preventScroll:true});
    }finally{
      updatingOwner=false;
      ownerControls(false,$("waiting-feedback").dataset.problem==="true");
    }
  }
  function waiting(data,keepPosition=false){
    const rows=Array.isArray(data?.items)?data.items:[];
    const body=$("waiting-rows"),top=keepPosition?waitingList.scrollTop:0;
    waitingPanel.hidden=rows.length===0;
    waitingNotice("");body.replaceChildren();
    $("waiting-count").textContent=rows.length?data.total:"";
    $("waiting-overdue").textContent=rows.length?"已超时 "+data.overdue+" 条":"";
    $("waiting-overdue").dataset.active=String(data?.overdue>0);
    if(!rows.length)return;
    for(const item of rows){
      const row=body.insertRow();
      row.dataset.waitingRun=item.runId;row.dataset.waitingKind=item.kind;
      row.dataset.overdue=String(item.overdue===true);
      const field=label=>{const cell=row.insertCell();cell.textContent=label;return cell;};
      const name=field(item.name||"未命名 Agent");name.title=name.textContent;
      field(item.kind==="approval"?"业务审批":"断点");
      const duration=field(waitingAge(item.waitingMs));
      if(item.overdue)duration.append(el("span","ov-overdue","超时"));
      const owner=field(item.owner||"未认领");owner.title=owner.textContent;
      const request=link(item.runId,ModelWorkspace.logURL({runId:item.runId}),"ws-link");
      request.dataset.waitingRequest=item.runId;request.dataset.target="request-"+item.runId;
      request.title="查看原请求 "+item.runId;
      row.insertCell().append(request);
      const controls=row.insertCell();
      if(item.action==="claim"||item.action==="release"){
        const claim=item.action==="claim";
        const b=action(claim?"认领":"退回",claim?"ws-secondary":"ws-link",e=>changeOwner(item,e.currentTarget));
        b.dataset.waitingAction=item.action;b.dataset.target="owner-"+item.runId;
        b.setAttribute("aria-describedby","waiting-hint");
        controls.append(b);
      }else controls.append(muted("只读"));
    }
    waitingList.scrollTop=top;ownerControls(updatingOwner);
  }
  $("waiting-reload").onclick=()=>{if(!updatingOwner)refresh(false,true);};
  function tasks(data){
    const {counts,total,filtered,items:rows}=data.tasks;
    $("task-heading").textContent="运营待办 · "+total;
    $("task-tabs").replaceChildren(...["",...Object.keys(items)].map(k=>{
      const b=action((k?items[k][0]:"全部")+" "+(k?counts[k]||0:total),"",()=>taskType(k));
      b.setAttribute("aria-pressed",String(k===state.type));return b;
    }));
    $("tasks").replaceChildren(...rows.map(row=>{
      const [title,reason,cta,view,key]=items[row.kind];
      const extra=row.kind==="approval"?{approvalId:row.id}:row.kind==="review"?{findingId:row.id}:{};
      const route=link("",quality(row.agentId,view,{[key]:row.target,...extra}));
      const tag=text("span",title,"ov-label");tag.dataset.kind=row.kind;
      route.dataset.kind=row.kind;route.dataset.target=row.id;route.title=row.id;
      route.append(tag,stack(text("strong",reason),muted(short(row.id)+" · "+time(row.updatedMs))),
        stack(text("strong",row.name),muted(row.owner?"处理人 · "+row.owner:"Agent · "+short(row.agentId))),
        text("span",cta+" ›","ov-action"));
      return route;
    }));
    if(!rows.length)$("tasks").append(empty(filtered?"运营待办数量已变化，请返回上一页。":"当前范围暂无此类运营待办。"));
    pageButtons("task-pages","page",data.tasks,filtered,data.pageSize);
  }
  function traffic(data){
    const {items:rows,total}=data.experiments;
    $("traffic").replaceChildren(...rows.map(r=>{
      const route=link("",quality(r.agentId,"experiments",{experimentId:r.id}));
      const title=el("div","traffic-title");
      title.append(text("strong",r.name),text("b","已生效 "+r.activeBps/100+"%"));
      route.dataset.target=r.id;
      const pending=r.pendingBps==null?"":" · 申请 "+r.pendingBps/100+"%";
      const observational=r.exposures?"候选曝光 "+r.candidateExposures+" / "+r.exposures+" · 观测占比 "+pct(r.candidateExposures,r.exposures):"所选时段暂无实验曝光";
      route.append(title,muted("实验 "+short(r.id)+" · 候选 "+short(r.candidateId)+pending),text("span",observational));
      return route;
    }));
    if(!rows.length)$("traffic").append(empty("暂无生效或待审实验，所选时段无实验曝光。",state.agent?quality(state.agent,"experiments"):null,"查看发布管理"));
    pageButtons("traffic-pages","trafficPage",data.experiments,total,data.pageSize);
    $("recent").replaceChildren(...data.recent.map(r=>{
      const route=link("","./agents.html"+params({agent:r.id}));
      route.append(stack(text("strong",r.name),muted(time(r.updatedMs))),muted("配置 v"+r.revision+(r.workflowRevision?" · 主图 v"+r.workflowRevision:"")));
      route.dataset.target=r.id;return route;
    }));
    if(!data.recent.length)$("recent").append(empty("暂无已保存的 Agent。","./agents.html","查看 Agent"));
  }
  function numbers(data){
    const {requests:r,inspections:i,repairs:p,tasks:t}=data;
    const traffic=data.traffic;
    function metric(icon,name,value,hint,...links){
      const col=el("article"),head=el("div","metric-head"),bar=el("div","metric-links");
      head.append(glyph(icon),name);
      bar.append(...links.filter(Boolean));col.append(head,text("strong",value,"metric-value"),muted(hint),bar);return col;
    }
    const logs=(label,source,status)=>link(label,"./logs.html"+params({agentId:state.agent,from:data.from,to:data.to,source,status}),"ws-link");
    const qlink=(title,view)=>state.agent?link(title,quality(state.agent,view),"ws-link"):null;
    const queue=(title,k)=>action(title,"ws-link",()=>taskType(k));
    $("numbers").replaceChildren(
      metric("history",traffic?.decisionPurpose==="acceptance"?"模拟线上请求":"业务线上请求",r.total,"未终结 "+r.active+" · 已终结 "+r.terminal,
        traffic?muted("业务 "+traffic.business+" · 验收 "+traffic.acceptance+" · 影子 "+traffic.shadow+" · 未标注 "+traffic.unspecified):null,
        logs("线上","online"),logs("调试 "+r.debug,"debug"),logs("回归 "+r.replay,"replay")),
      metric("check","技术成功率",pct(r.succeeded,r.terminal),"成功 "+r.succeeded+" / "+r.terminal+" · 其中降级 "+r.degraded,
        logs("失败 "+r.failed,"online","failed"),logs("取消 "+r.cancelled,"online","cancelled")),
      metric("inspect","会话问题率",pct(i.problems,i.evaluated),"问题 "+i.problems+" / 已评 "+i.evaluated+" · 缺证 "+i.unknown+" · 未评 "+i.unscored,
        queue("待复核 "+(t.counts.review||0),"review"),qlink("巡检详情","inspection")),
      metric("tool","自动修复完成",p.completed+" / "+p.total,"失败 "+p.failed+" · 业务办结 "+r.settled+" 笔",
        queue("待确认 "+(t.counts.repair||0),"repair"),qlink("修复记录","repairs")),
      metric("branch","待批申请",t.counts.approval||0,"当前存量 · 不限提交日期",queue("核对申请","approval"),qlink("发布管理","experiments")));
  }
  function filters(){
    return {agentId:state.agent,sort:state.sort,type:state.type,page:state.page,trafficPage:state.trafficPage};
  }
  let displayed;
  function invalidRange(){
    clearTimeout(staleTimer);ticket++;ready=false;
    $("board").hidden=true;$("board").setAttribute("aria-busy","false");
    $("scope-time").textContent="请修正日期后刷新";
    inputs.end.setAttribute("aria-invalid","true");
    notice("截止日期不能早于开始日期。","error");
    $("notice").append(action("查看今天","ws-link",()=>$("today").click()));
  }
  async function refresh(keep=false,background=false){
    const start=inputs.start.value,end=inputs.end.value;
    if(!form.reportValidity())return;
    const from=boundary(start),to=boundary(end,true);
    if(!(from<to)){invalidRange();return;}
    inputs.end.removeAttribute("aria-invalid");
    const generation=++ticket;
    const board=$("board");
    const args=filters();
    const scope=params({agentId:args.agentId,start,end});
    const updateInPlace=displayed===scope&&!board.hidden;
    clearTimeout(staleTimer);ready=false;board.setAttribute("aria-busy","true");
    if(!updateInPlace){board.hidden=true;notice("正在核对工作台数据…");}
    history.replaceState(history.state,"",location.pathname+params({...args,start,end})+location.hash);
    document.dispatchEvent(new Event("helm-context"));
    try{
      const data=await ModelUIRequest("/overview"+params({...args,from,to}));
      if(generation!==ticket)return;
      if((data.agentId||"")!==state.agent)throw Error("返回数据与当前所选 Agent 不一致。");
      const focusKey=updateInPlace?document.activeElement.closest("[data-target]")?.dataset.target:null;
      const previousTop=scrollY;
      displayed=scope;
      $("scope-time").textContent=start+" 至 "+end+" · 本地时间 · 更新于 "+time(data.asOf);
      numbers(data);tasks(data);traffic(data);waiting(data.waiting,updateInPlace);
      board.hidden=false;board.setAttribute("aria-busy","false");ready=true;
      if(start!==inputs.start.value||end!==inputs.end.value)notice("日期已更改。请刷新以查看新时段的统计。");
      else if(!data.recent.length&&!data.requests.total)notice("还没有 Agent。可从「Agent 列表」创建并开始调试。");
      else if(!data.requests.total)notice("所选时段没有线上请求，比例无分母。可调整时间或切换 Agent。");
      else notice("");
      const remaining=Math.max(0,300000-Math.max(0,Date.now()-data.asOf));
      staleTimer=setTimeout(()=>{if(ticket===generation)notice("数据已超过 5 分钟，处理前请重新读取。","",true);},remaining);
      const target=background?focusKey:history.state?.target;
      if(background&&updateInPlace)scrollTo(0,previousTop);
      if(target&&!keep){
        const focus=[...board.querySelectorAll("[data-target]")].find(n=>n.dataset.target===target);
        if(focus){focus.focus({preventScroll:true});focus.scrollIntoView({block:"nearest"});}
      }
      if(keep)document.querySelector('#task-tabs [aria-pressed="true"]')?.focus({preventScroll:true});
      if(jumpToWaiting){
        jumpToWaiting=false;
        if(waitingPanel.hidden)notice(data.waiting?"当前范围没有等待业务审批或断点放行的线上请求。":"当前服务暂未提供线上待处理清单。");
        else if(!target){waitingPanel.focus({preventScroll:true});waitingPanel.scrollIntoView({block:"start"});}
      }
    }catch(e){
      if(ticket!==generation)return;
      const denied=e.status===403||e.status===401;
      board.hidden=true;board.setAttribute("aria-busy","false");
      if(denied){
        ++searchTicket;clearTimeout(searchTimer);
        waiting(null);
        a.replaceChildren(new Option("全部 Agent",""));$("matches").replaceChildren();
        $("available").textContent="请重新查找有权访问的 Agent";$("more").hidden=true;
        for(const id of ["numbers","tasks","task-tabs","traffic","recent","task-pages","traffic-pages"])$(id).replaceChildren();
        $("task-heading").textContent="运营待办";
        state.agent="";state.page=state.trafficPage=1;
      }
      $("scope-time").textContent="当前范围未取得统计数据";
      notice(denied?"访问权限已变化，请核对成员身份后重新读取。":"无法读取工作台。"+e.message,"error",true);
      if(denied)$("notice").querySelector("button").onclick=()=>{lookup();refresh();};
    }
  }
  async function lookup(page=1){
    const t=++searchTicket,query=$("query").value.trim();
    if(page===1)$("matches").replaceChildren();
    $("available").textContent="正在查询…";$("more").hidden=true;
    try{
      const res=await ModelUIRequest("/catalog/agents/items"+params({q:query,size:25,page}));
      if(t!==searchTicket)return;
      lookupPage=page;
      if(!query&&page===1){
        const label=a.selectedOptions[0]?.textContent||state.agent;
        a.replaceChildren(new Option("全部 Agent",""),...res.items.map(x=>new Option(x.name+" · "+short(x.id),x.id)));
        if(state.agent&&!res.items.some(x=>x.id===state.agent))a.add(new Option(label,state.agent));
        a.value=state.agent;
      }
      $("matches").append(...res.items.map(x=>action(x.name+" · "+short(x.id),"ws-link",()=>{
        if(![...a.options].some(o=>o.value===x.id))a.add(new Option(x.name+" · "+short(x.id),x.id));
        a.value=x.id;$("lookup").open=false;a.dispatchEvent(new Event("change",{bubbles:true}));a.focus();
      })));
      $("available").textContent="匹配 "+res.total+" 个 Agent";
      $("more").hidden=page>=res.pages;
    }catch(e){if(t===searchTicket)$("available").textContent=e.message;}
  }
  $("query").oninput=()=>{clearTimeout(searchTimer);searchTicket++;searchTimer=setTimeout(()=>lookup(),180);};
  $("query").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();clearTimeout(searchTimer);lookup();}};
  $("lookup").ontoggle=()=>{if($("lookup").open)$("query").focus();};
  document.addEventListener("focusin",e=>{if(!$("lookup").contains(e.target))$("lookup").open=false;});
  $("lookup").onkeydown=e=>{if(e.key==="Escape"){$("lookup").open=false;$("lookup").querySelector("summary").focus();}};
  $("more").onclick=()=>lookup(lookupPage+1);
  document.addEventListener("click",e=>{if(!$("lookup").contains(e.target))$("lookup").open=false;});
  const resetPage=()=>{state.page=state.trafficPage=1;refresh();};
  for(const field of [inputs.start,inputs.end])field.onchange=()=>{
    if(!inputs.start.value||!inputs.end.value)return;
    if(inputs.end.value<inputs.start.value){invalidRange();return;}
    inputs.end.removeAttribute("aria-invalid");
    if(displayed!==params({agentId:state.agent,start:inputs.start.value,end:inputs.end.value}))
      notice("日期已更改。请刷新以查看新时段的统计。");
    else if(!$("board").hidden)notice("");
  };
  a.onchange=()=>{state.agent=a.value;resetPage();};
  form.onsubmit=e=>{e.preventDefault();resetPage();};
  $("today").onclick=()=>{inputs.start.value=inputs.end.value=today();resetPage();};
  $("task-sort").onchange=e=>{state.sort=e.target.value;state.page=1;refresh(true);};
  $("board").addEventListener("click",e=>{
    const target=e.target.closest("[data-target]")?.dataset.target;
    history.replaceState({target},"");
  });
  window.addEventListener("pageshow",e=>{if(e.persisted)refresh();});
  window.addEventListener("focus",()=>{
    if(ready&&!updatingOwner&&displayed===params({agentId:state.agent,start:inputs.start.value,end:inputs.end.value}))refresh(false,true);
  });
  lookup();refresh();
})();
