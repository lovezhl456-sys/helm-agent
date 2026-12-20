(function(){
  "use strict";
  const root="/api/model-ui/v1";
  const pendingKey="model-ui.backend.pending.v1";
  const viewKey="model-ui.backend.view.v1";
  const recentKey="model-ui.backend.recent.v1";
  const terminal=new Set(["succeeded","failed","cancelled"]);
  const kinds=["run.queued","run.started","run.waiting_approval","run.succeeded","run.failed","run.cancelled","node.started","node.succeeded","node.degraded","node.skipped","node.failed","node.cancelled","route.decided","edge.taken","edge.breakpoint_hit","edge.breakpoint_released","approval.requested","approval.resolved","model.intent_recorded","mcp.started","mcp.succeeded","mcp.failed","model.continued"];
  function stored(storage,key){try{return storage.getItem(key);}catch{return null;}}
  function save(storage,key,value){try{if(value===null)storage.removeItem(key);else storage.setItem(key,value);}catch{}}
  function decode(raw, readOnly) {
    return JSON.parse(raw, (key, value, context) => {
      if (!Number.isInteger(value) || Number.isSafeInteger(value)) return value;
      // 调用证据只供展示，可直接显示原文。编辑数据不能把舍入的数字或变更后的类型保存回服务端。
      if (readOnly && context?.source) return context.source;
      const error = new Error("数值超出浏览器安全整数范围，请将长编号改用字符串后再操作。");
      error.code = "UNSAFE_INTEGER";
      throw error;
    });
  }
  function assertSession(){
    if(window.helmSessionChanged===true)
      throw Object.assign(Error("团队登录状态已变化，请重新打开页面。"),{status:401,code:"TEAM_CHANGED"});
  }
  async function request(path,options={}){
    assertSession();
    let resp;
    try{resp=await fetch(root+path,{cache:"no-store",...options});}
    catch(cause){if(options.signal?.aborted)throw cause;throw new Error("无法连接工作流后端。可保留草稿，稍后重新连接。");}
    const readOnly = (!options.method || options.method==="GET") &&
      /^\/(?:request-logs|node-logs|runs|quality\/(?:requests|replays|inspections|outcomes|gates))(?:[/?]|$)/.test(path);
    let json;
    try {
      json = decode(await resp.text(), readOnly);
    } catch (cause) {
      if (options.signal?.aborted) throw cause;
      if (cause.code==="UNSAFE_INTEGER") throw cause;
      json = null;
    }
    assertSession();
    if(!resp.ok||json===null){
      const error=new Error(json?.error?.message || `工作流后端不可用（HTTP ${resp.status}）。`);
      if(resp.status===401&&json?.error?.code==="TEAM_LOGIN"&&!location.pathname.endsWith("/team.html")&&!document.getElementById("team-login-link")){
        const login=document.createElement("a");login.id="team-login-link";login.href="./team.html";
        login.textContent="成员身份已失效 · 在新标签页登录";login.className="ws-primary";
        login.target="_blank";login.rel="noopener";
        login.style.cssText="position:fixed;top:70px;right:20px;z-index:10000;padding:12px 16px;background:var(--accent,#5350bf);color:var(--surface,#fff);border-radius:8px";
        document.body.append(login);
      }
      error.status=resp.status;
      error.code=json?.error?.code;
      // 收到状态行后，正文仍可能断流。只有已解析的业务拒绝才允许放弃幂等键。
      error.rejected=Boolean(error.code) && resp.status>=400 && resp.status<500 && ![408,429].includes(resp.status);
      throw error;
    }
    return json;
  }
  const post=(path,data,headers={},signal)=>request(path,{method:"POST",headers:{"Content-Type":"application/json",...headers},body:JSON.stringify(data),signal});
  class BackendRuns{
    constructor(scope="",workflow=null){this.workflow=workflow;this.pendingKey=pendingKey+scope;this.viewKey=viewKey+scope;this.recentKey=recentKey+scope;this.generation=0;this.source=null;this.abort=null;this.retryTimer=null;}
    // 调试提交含完整图和输入。团队模式只允许本页在同一身份下重试，切换成员后不继承。
    usePrivateCache(verify){
      this.verifyMember=verify;
      this.clearPending();
      save(sessionStorage,this.viewKey,null);
      save(localStorage,this.recentKey,null);
    }
    pending(){
      try{
        const p=this.verifyMember?this.retry:JSON.parse(stored(sessionStorage,this.pendingKey));
        if(p&&Date.now()-p.at<7*86400000)return p;
      }catch{}
      this.clearPending();return null;
    }
    clearPending(){this.retry=null;save(sessionStorage,this.pendingKey,null);}
    async submit(graph,input,retry=false,binding={}){
      let p=retry?this.pending():null;
      if(retry&&!p)throw Error("原提交已失效，请明确发起新运行。");
      if(!p){
        const body={graph:structuredClone(graph),input,...binding};
        const report=await window.TemplateChecks?.prepare(body.graph,binding);
        p={key:crypto.randomUUID(),at:Date.now(),body};
        if(report)p.preflight=TemplateChecks.headers(report);
        if(this.verifyMember)this.retry=p;
        else save(sessionStorage,this.pendingKey,JSON.stringify(p));
      }
      try{
        if(this.verifyMember)await this.verifyMember();
        const head=await post(p.preflight?"/template-check/run":"/runs",p.body,{"Idempotency-Key":p.key,...p.preflight});
        if(this.pending()?.key===p.key)this.clearPending();
        if(!this.verifyMember)save(localStorage,this.recentKey,head.runId);
        return head;
      }catch(error){if(error.rejected&&this.pending()?.key===p.key)this.clearPending();throw error;}
    }
    current(){return this.verifyMember?null:stored(sessionStorage,this.viewKey);}
    latest(){return this.verifyMember?null:stored(localStorage,this.recentKey);}
    detach(forget=true){
      this.generation++;clearTimeout(this.retryTimer);this.source?.close();this.abort?.abort();this.source=null;this.abort=null;
      if(forget)save(sessionStorage,this.viewKey,null);
    }
    health(){return request("/health");}
    history(cursor){return request("/runs?limit=10"+(this.workflow?"&workflowId="+encodeURIComponent(this.workflow):"")+(cursor?"&cursor="+encodeURIComponent(cursor):""));}
    detail(id,node){return request("/runs/"+encodeURIComponent(id)+"/nodes/"+encodeURIComponent(node));}
    cancel(id){return post("/runs/"+encodeURIComponent(id)+"/cancel",{});}
    release(id,edge){return post(`/runs/${encodeURIComponent(id)}/breakpoints/${encodeURIComponent(edge)}/release`,{});}
    decide(id,approval,yes){return post(`/runs/${encodeURIComponent(id)}/approvals/${encodeURIComponent(approval)}/decision`,{decision:yes?"approve":"reject"});}
    async watch(id,handlers,initial){
      this.detach(false);if(!this.verifyMember)save(sessionStorage,this.viewKey,id);
      const generation=this.generation, abort=new AbortController();this.abort=abort;
      const alive=()=>generation===this.generation;
      const resync=()=>{if(alive())void this.watch(id,handlers);};
      try{
        const snap=initial??await request("/runs/"+encodeURIComponent(id),{signal:abort.signal});
        if(!alive())return;
        let seq=snap.run.lastSeq;handlers.snapshot(snap);
        if(terminal.has(snap.run.status))return;
        const es=new EventSource(`${root}/runs/${encodeURIComponent(id)}/events?after=${seq}`);
        this.source=es;
        for(const kind of kinds)es.addEventListener(kind,event=>{
          if(!alive())return;
          let e;try{e=decode(event.data,true);}catch{resync();return;}
          if(e.runId!==id||e.seq<=seq)return;
          if(e.seq!==seq+1){resync();return;}
          seq=e.seq;
          handlers.event(e);
          if(["run.succeeded","run.failed","run.cancelled","edge.breakpoint_hit","edge.breakpoint_released","approval.requested","approval.resolved"].includes(e.kind))resync();
        });
        es.onopen=()=>{if(alive())handlers.connection("");};
        es.onerror=()=>{
          if(!alive())return;
          handlers.connection("事件连接中断，正在恢复同一次运行。");
          if(es.readyState===EventSource.CLOSED){clearTimeout(this.retryTimer);this.retryTimer=setTimeout(resync,1000);}
        };
      }catch(error){
        if(!alive())return;
        if(error.rejected||[401,403,404,410].includes(error.status)){
          this.detach();
          if(handlers.unavailable)handlers.unavailable(error);else handlers.connection(error.message);
          return;
        }
        handlers.connection(error.message);
        this.retryTimer=setTimeout(resync,3000);
      }
    }
  }
  window.ModelUIParse=raw=>decode(raw,false);
  window.ModelUIRequest=request;
  window.ModelBackendRuns=BackendRuns;
})();
