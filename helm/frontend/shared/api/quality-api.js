(() => {
  "use strict";
  const prefix = "/quality";
  const id = value => encodeURIComponent(value);
  const {params} = ModelWorkspace;
  // 回执中断时保留同一标签页的幂等键。持久键只含正文摘要，不把审批意见和原始请求存进浏览器。
  async function receiptSlot(identity){
    if(!crypto.subtle)return null;
    const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(identity));
    return "helm.quality.pending."+Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,"0")).join("");
  }
  function savedToken(slot){
    try{return slot&&sessionStorage.getItem(slot);}catch{return null;}
  }
  const pending = new Map();
  let readScope = new AbortController();
  const get = (path, values) => ModelUIRequest(prefix + path + params(values), {signal:readScope.signal});
  async function write(path, body, method="POST") {
    const data=JSON.stringify(body);
    const identity=method+" "+path+"\n"+data;
    const slot=await receiptSlot(identity);
    const key=slot||identity;
    const token=pending.get(key)||savedToken(slot)||crypto.randomUUID();
    pending.set(key,token);
    try{if(slot)sessionStorage.setItem(slot,token);}catch{/* 本页内重试仍保留相同幂等键。 */}
    function clear(){
      if(pending.get(key)===token)pending.delete(key);
      if(savedToken(slot)===token)try{sessionStorage.removeItem(slot);}catch{}
    }
    try {
      const response=await ModelUIRequest(prefix+path,{method,body:data,
        headers:{"Content-Type":"application/json","Idempotency-Key":token}});
      clear();
      return response;
    } catch(error) {
      if(error.rejected)clear();
      if(!error.rejected && error.code!=="UNSAFE_INTEGER" && (!error.status || error.status<400)){
        error.message="未收到处理结果。按原内容重试将沿用同一请求编号。";
      }
      throw error;
    }
  }
  // 同一份静态页面还可能连到未提供分类接口的旧 Java 服务。仅在健康响应明确为旧版时兼容。
  let directorySupport;
  async function agentsPage(values){
    if(directorySupport===undefined){
      const health=await ModelUIRequest("/health");
      const legacy=health.status==="ready"&&health.implementation==="java-spring-boot"&&health.apiVersion==="v1"
        &&health.engineVersion==="v1.0"&&!["capabilities","readReady","writeReady"].some(key=>Object.hasOwn(health,key));
      directorySupport=!legacy;
    }
    if(directorySupport)return ModelUIRequest("/catalog/agents/items"+params(values));
    const data=await ModelUIRequest("/agents");
    const keyword=(values.q||"").trim().toLowerCase();
    const rows=data.items.filter(entry=>values.ids?entry.id===values.ids:
      !keyword||[entry.id,entry.name].some(value=>value.toLowerCase().includes(keyword)));
    const pages=Math.ceil(rows.length/values.size),page=Math.max(1,Math.min(values.page||1,pages));
    return {page,pages,total:rows.length,items:rows.slice((page-1)*values.size,page*values.size)};
  }
  const api = {
    id,get,write,
    agentsPage,
    reset(){readScope.abort();readScope=new AbortController();},
    scope(agentId) {
      const agent="/agents/"+id(agentId);
      return {
        agent, get, write,
        list:(path,values)=>get(path,{...values,agentId}),
        policy:values=>get(agent+"/policy",values),
        save:(revision,sections)=>write(agent+"/policy",{expectedRevision:revision,sections},"PUT"),
        releases:releaseId=>get(agent+"/releases",{releaseId}),
        assets:path=>ModelUIRequest(path,{signal:readScope.signal})
      };
    }
  };
  window.QualityApi=api;
})();
