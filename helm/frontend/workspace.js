(function(){
  "use strict";
  const labels={pending:"待执行",queued:"排队中",running:"执行中",waiting_approval:"待审批",succeeded:"成功",failed:"失败",skipped:"分支跳过",cancelled:"已取消",unreached:"未到达"};
  function el(tag,cls,text){
    const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;
  }
  function glyph(name){const n=el("span","ws-glyph");n.setAttribute("aria-hidden","true");n.innerHTML=FlowKit.icon(name);return n;}
  function action(label,cls,fn){const b=el("button",cls,label);b.type="button";b.addEventListener("click",fn);return b;}
  function link(label,href,cls){const a=el("a",cls,label);a.href=href;return a;}
  function badge(state){const b=el("span","ws-badge",labels[state]||state);b.dataset.state=state;return b;}
  function time(iso,precise=false){
    if(!iso)return "—";const date=new Date(iso);
    const label=new Intl.DateTimeFormat("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false}).format(date);
    return precise?label+"."+String(date.getMilliseconds()).padStart(3,"0"):label;
  }
  function duration(ms){if(ms==null)return "—";return ms<1000?ms+" ms":ms<60000?(ms/1000).toFixed(2)+" s":Math.floor(ms/60000)+" 分 "+Math.floor(ms%60000/1000)+" 秒";}
  let timer;
  function toast(msg){clearTimeout(timer);const h=document.querySelector("#ws-toast");h.textContent=msg;timer=setTimeout(()=>h.textContent="",3000);}
  function empty(title,description){const d=el("div","ws-empty");d.append(glyph("flow"),el("h3","",title),el("p","",description));return d;}
  for(const s of document.querySelectorAll("[data-glyph]"))s.append(glyph(s.dataset.glyph));
  const theme=document.querySelector(".theme-button");
  // 登录状态按站点共享。另一个标签页切换成员后，旧表单不能继续在新身份下读写。
  const accountKey="model-ui.team.changed";
  function accountEpoch(){
    try{return localStorage.getItem(accountKey);}catch{return null;}
  }
  const initialEpoch=accountEpoch();
  function sessionChanged(){
    if(window.helmSessionChanged)return;
    window.helmSessionChanged=true;
    document.body.inert=true;
    document.body.hidden=true;
    // 身份已失效，旧成员的离开确认不能把旧页面重新展示给下一位成员。
    window.addEventListener("beforeunload",event=>event.stopImmediatePropagation(),{capture:true});
    location.replace("./team.html?changed=1");
  }
  window.addEventListener("storage",event=>{
    if(event.key===accountKey&&event.newValue!==initialEpoch)sessionChanged();
  });
  window.addEventListener("pageshow",event=>{
    if(event.persisted&&initialEpoch!==accountEpoch())sessionChanged();
  });
  if(location.pathname.endsWith("/team.html")&&new URLSearchParams(location.search).get("changed")==="1"){
    const notice=el("p","ws-muted","团队登录状态已变化，旧页面已关闭，未提交的修改没有写入。请核对当前成员后重新打开。");
    notice.setAttribute("role","status");notice.id="account-changed";
    document.querySelector("#team-context")?.after(notice);
  }
  function renderTheme(){
    const isDark=document.documentElement.dataset.theme==="dark";
    theme.replaceChildren(glyph(isDark?"sun":"moon"));theme.setAttribute("aria-label",isDark?"切换浅色模式":"切换深色模式");
  }
  theme.onclick=()=>{const value=document.documentElement.dataset.theme==="dark"?"light":"dark";document.documentElement.dataset.theme=value;try{localStorage.setItem("model-ui-theme",value);}catch{}renderTheme();};
  renderTheme();
  function resultSummary(r){
    const states={pending:"待核实",succeeded:"已完成",failed:"失败",conflict:"回执冲突",unknown:"结果未知"};
    const notes=[];
    if(r.pendingBreakpoint)notes.push("连线断点 · 已暂停");
    if(r.status==="waiting_approval")notes.push("等待人工确认");
    if(r.status==="cancelled")notes.push("已取消 · 已执行的操作请按回执核实");
    if(r.degradedCount)notes.push(r.terminalNodeId?"已回复 · 降级结束":r.degradedCount+" 处降级");
    if(r.outcomes?.length)for(const o of r.outcomes)notes.push((o.actionType||"业务")+" · "+(states[o.status]||o.status));
    else if(r.terminalNodeId)notes.push("业务待核实");
    if(r.trafficSource==="online"){
      const check=r.inspection;
      if(check?.issue)notes.push("巡检发现问题");
      if(check?.incomplete)notes.push("巡检缺证 · 待复核");
      if(!check?.issue&&!check?.incomplete)notes.push(check?.rejected?"问题已排除":check?.state==="completed"?"巡检结束":"尚无巡检结论");
    }
    if(r.status==="completed")notes.push("回归已执行，判分见报告");
    return notes.join("  /  ");
  }
  const reservedOutputs=new Set(["apiResult","apiCall","text","question","vars","nodes","__proto__","prototype","constructor",
    "session","system","message","approved","conversation","routeDecision","degradation","workflowResult","flowTerminal",
    "endValue","terminal","_scopeWrites","_generalRecovery","_approvedActions"]);
  function apiOutputError(name){
    return reservedOutputs.has(name)?"出参「"+name+"」与工作流保留字段重名，请修改字段名并保留原响应路径。":"";
  }
  window.WorkspaceUI={resultSummary,el,glyph,action,link,badge,labels,time,duration,toast,empty,apiOutputError,sessionChanged};
})();
