(()=>{
  "use strict";
  const bar=document.querySelector(".ws-header,.app-bar"),canvas=bar?.classList.contains("app-bar");
  if(!bar||window.frameElement||bar.querySelector(".helm-nav"))return;
  const file=location.pathname.split("/").pop()||"index.html";
  const sections=[
    ["工作台","overview.html",["团队成员","team.html"]],
    ["Agent","agents.html",["Agent 列表","agents.html"],["分类目录","resources.html?kind=agents"]],
    ["工作流","workflows.html",["工作流管理","workflows.html"],["场景模板中心","templates.html"],["Agent 公共模板","workflows.html?open=template"],["分类目录","resources.html?kind=workflows"]],
    ["资源中心","resources.html?kind=knowledge",["知识库","knowledge.html"],["MCP 工具","mcp.html"],["API 管理","apis.html"],["函数管理","functions.html"],["模型配置","models.html"],["分类与场景","resources.html?kind=knowledge"]],
    ["运行监控","logs.html",["运行状态","operations.html"],["执行日志","logs.html"],["会话记录","logs.html?view=sessions"],
      ["请求证据","quality.html?view=traffic"],["业务结果","quality.html?view=outcomes"]],
    ["质量优化","quality.html?view=inspection",["会话巡检","quality.html?view=inspection"],["评测标准","quality.html?view=inspection&standards=1"],
      ["归因修复","quality.html?view=repairs"],["控制变量回归","quality.html?view=replay"]],
    ["发布管理","quality.html?view=experiments",["A/B 实验与放量","quality.html?view=experiments"],
      ["阶段指标","quality.html?view=stages"],["知识与准入","quality.html?view=gates"],["版本中心","quality.html?view=versions"]]
  ];
  const nav=document.createElement("nav");
  nav.className="helm-nav";nav.setAttribute("aria-label","工作区导航");
  const active=query=>{
    if(canvas)return 2;
    if(file==="resources.html")return ({agents:1,workflows:2})[query.get("kind")||"agents"]??3;
    if(file==="quality.html"){
      const view=query.get("view");
      if(["experiments","release","rollout","approvals","stages","gates","versions"].includes(view)||query.has("releases"))return 6;
      return ["traffic","outcomes"].includes(view)?4:5;
    }
    return ({ "overview.html":0,"team.html":0,"agents.html":1,"workflows.html":2,"templates.html":2,"logs.html":4,"operations.html":4 })[file]??3;
  };
  let expanded;
  function close(focus=false){
    if(!expanded)return;
    const {panel,button}=expanded;
    panel.hidden=true;button.setAttribute("aria-expanded","false");expanded=null;
    if(focus)button.focus();
  }
  function link(label,path){
    const a=document.createElement("a");
    a.textContent=label;a.dataset.path=path;a.href="./"+path;
    if(canvas)a.classList.add("work-nav");
    return a;
  }
  function dropdown(host,label,items){
    const button=document.createElement("button"),panel=document.createElement("div");
    button.type="button";button.className="hn-trigger";button.setAttribute("aria-label",label+"菜单");
    button.setAttribute("aria-expanded","false");button.title=label+"菜单";
    panel.hidden=true;panel.className="hn-dropdown";
    panel.id="helm-menu-"+nav.children.length;
    button.setAttribute("aria-controls",panel.id);
    panel.setAttribute("role","group");panel.setAttribute("aria-label",label);
    for(const [text,path] of items)panel.append(link(text,path));
    function open(e){
      if(expanded?.button===button){close(true);return;}
      close();panel.hidden=false;expanded={button,panel};
      const rect=host.getBoundingClientRect();
      panel.style.left=Math.max(8,Math.min(rect.left,innerWidth-panel.offsetWidth-8))+"px";
      panel.style.top=Math.min(innerHeight-panel.offsetHeight-8,rect.bottom+6)+"px";
      button.setAttribute("aria-expanded","true");
      if(!e.detail) (e.key==="ArrowUp"?panel.lastElementChild:panel.firstElementChild)?.focus();
    }
    button.onclick=open;
    host.onkeydown=e=>{
      if(e.key!=="ArrowDown"&&e.key!=="ArrowUp")return;
      e.preventDefault();
      if(panel.hidden){open(e);return;}
      const items=[...panel.querySelectorAll("a")],idx=items.indexOf(document.activeElement);
      const start=idx<0&&e.key==="ArrowUp"?0:idx;
      items[(start+(e.key==="ArrowDown"?1:-1)+items.length)%items.length].focus();
    };
    host.append(button,panel);
    return button;
  }
  if(canvas){
    const host=document.createElement("span");host.className="hn-group";
    const menu=dropdown(host,"工作区",sections);
    menu.textContent="工作区";nav.append(host);
    bar.querySelector(".app-name").after(nav);
  }else{
    for(const [name,href,...items] of sections){
      const group=document.createElement("span");group.className="hn-group";
      group.append(link(name,href));dropdown(group,name,items);nav.append(group);
    }
    const old=bar.querySelector("nav");if(old)old.replaceWith(nav);else bar.querySelector(".ws-brand")?.after(nav);
  }
  document.addEventListener("pointerdown",e=>{if(!expanded?.button.parentNode.contains(e.target))close();});
  document.addEventListener("focusin",e=>{if(!expanded?.button.parentNode.contains(e.target))close();});
  document.addEventListener("keydown",e=>{if(expanded&&e.key==="Escape"){e.preventDefault();e.stopPropagation();close(true);}},true);
  window.addEventListener("resize",()=>close());
  window.addEventListener("scroll",()=>close(),{passive:true});
  const context=link("当前 Agent","agents.html");context.classList.add("hn-agent");
  context.hidden=true;nav.after(context);
  function refresh(){
    const q=new URLSearchParams(location.search),idx=active(q);
    const selected=document.querySelector(q.get("view")==="sessions"?"#session-agent":"#q-agent,#log-filters [name=agentId],#scope [name=agentId]");
    const agent=q.get("agent")||q.get("agentId")||selected?.value;
    const hasAgent=/^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(agent||"");
    context.hidden=!hasAgent;
    if(hasAgent){
      const name=document.querySelector("#agent-title")?.textContent||(selected?.value===agent&&selected.selectedOptions[0]?.textContent);
      context.textContent=name&&name!=="Agent 配置"?name:"Agent · "+agent.slice(0,8);
      context.title="打开当前 Agent · "+context.textContent;context.href="./agents.html?agent="+encodeURIComponent(agent);
    }
    for(const a of nav.querySelectorAll("a[data-path]")){
      const route=new URL("./"+a.dataset.path,location);
      if(hasAgent&&/^quality\.html/.test(a.dataset.path))route.searchParams.set("agent",agent);
      if(hasAgent&&a.dataset.path==="logs.html?view=sessions")route.searchParams.set("agentId",agent);
      a.href=route;
    }
    const top=canvas?nav.querySelectorAll(".hn-dropdown a"):nav.querySelectorAll(".hn-group>a");
    top.forEach((a,i)=>{if(i===idx)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");});
  }
  refresh();window.addEventListener("popstate",refresh);document.addEventListener("change",refresh);
  document.addEventListener("helm-context",refresh);
  for(const node of document.querySelectorAll("#q-agent,#agent-title,#q-nav,#kinds,#session-agent,#scope [name=agentId]"))
    new MutationObserver(refresh).observe(node,{childList:true,subtree:true,attributes:true,attributeFilter:["aria-current"]});
})();
