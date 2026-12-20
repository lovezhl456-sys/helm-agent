// 工作台和资源目录共用这次健康检查。先确认服务版本，再启用对应的数据请求和交互。
window.HelmDirectoryReady=(async()=>{
  "use strict";
  const {el,action,link}=WorkspaceUI;
  const state=document.getElementById("entry-state"),app=document.getElementById("directory-app");
  const legacy=document.getElementById("legacy");
  function stop(title,message,login=false){
    const head=el("div"),row=el("div","surface-bar");
    head.append(el("h1","",title),el("p","ws-muted",message));
    row.append(head);
    if(login){
      const anchor=document.getElementById("team-login-link")||link("登录团队","./team.html","ws-primary");
      anchor.removeAttribute("style");
      anchor.target="_blank";anchor.rel="noopener";anchor.textContent="在新标签页登录";
      row.append(anchor);
    }
    row.append(action("重新检查","ws-secondary",()=>location.reload()));
    state.replaceChildren(row);
    return false;
  }
  const login=()=>stop("请先登录团队","登录后返回本页，点击「重新检查」继续。",true);
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),12000);
  let health;
  try{
    health=await ModelUIRequest("/health",{signal:controller.signal});
  }catch(error){
    if(error.status===401)return login();
    if(error.status===403)return stop("当前成员无访问权限","请联系团队管理员核对授权。");
    return stop("暂时无法连接服务","请检查网络或稍后重试，页面尚未加载业务数据。");
  }finally{clearTimeout(timer);}
  if(health?.status==="protected")return login();
  if(health?.status!=="ready"||health.readReady===false)
    return stop("服务尚未就绪","服务恢复后可重新检查。");
  if(health.capabilities?.catalog===true){
    state.remove();legacy.remove();app.hidden=false;
    return true;
  }
  // 仅识别既有 Java v1 的完整特征。权限受限、部分响应或能力信息异常不能触发兼容入口。
  if(health.apiVersion==="v1"&&health.engineVersion==="v1.0"&&health.implementation==="java-spring-boot"
     &&!Object.hasOwn(health,"capabilities")&&!Object.hasOwn(health,"readReady")&&!Object.hasOwn(health,"writeReady")){
    const manage=document.getElementById("legacy-manage");
    if(manage){
      const kind=new URLSearchParams(location.search).get("kind");
      const links=[...legacy.querySelectorAll("a[data-kind]")];
      const selected=links.find(a=>a.dataset.kind===kind)||links[0];
      selected.classList.add("is-selected");
      manage.href=selected.href;
      manage.textContent="打开"+(selected.dataset.kind==="agents"?" ":"")+selected.querySelector("strong").textContent;
    }
    document.getElementById("legacy-check").onclick=()=>location.reload();
    state.remove();app.remove();legacy.hidden=false;
    return false;
  }
  return stop("无法确认服务能力","请检查前后端版本是否匹配，或联系管理员。");
})();
