(function(){
  "use strict";
  const request=window.ModelUIRequest;
  const encoded=id=>encodeURIComponent(id);
  const listParams=new URLSearchParams(location.search),listQuery=listParams.get("listQ"),listKind=listParams.get("listKind");
  function params(values={}){
    const q=new URLSearchParams();
    for(const [key,value] of Object.entries(values))if(value!==""&&value!=null)q.set(key,String(value));
    return q.size?"?"+q.toString():"";
  }
  const send=(path,method,data,key)=>request(path,{method,headers:{"Content-Type":"application/json",...(key?{"Idempotency-Key":key}:{})},body:JSON.stringify(data)});
  window.ModelWorkspace={
    list:(f={})=>request("/workflows"+params(f)),
    get:id=>request("/workflows/"+encoded(id)),
    create:(graph,key=crypto.randomUUID(),category={})=>send("/workflows","POST",{graph,...category},key),
    save:(id,revision,graph,editorScope)=>send("/workflows/"+encoded(id),"PUT",{revision,graph,editorScope}),
    rename:(id,revision,name)=>send("/workflows/"+encoded(id),"PATCH",{revision,name}),
    remove:(id,revision)=>send("/workflows/"+encoded(id),"DELETE",{revision}),
    servers:()=>request("/mcp/servers"),
    saveServer:(data,id)=>send("/mcp/servers"+(id?"/"+encoded(id):""),id?"PUT":"POST",data),
    removeServer:(id,revision)=>send("/mcp/servers/"+encoded(id),"DELETE",{revision}),
    discover:data=>send("/mcp/discover","POST",data),
    generate:data=>send("/canvas/generate","POST",data),
    logs:(f={})=>request("/node-logs"+params(f)),
    requests:(f={})=>request("/request-logs"+params(f)),
    trace:(id,f={})=>request("/request-logs/"+encoded(id)+params(f)),
    snapshot:id=>request("/runs/"+encoded(id)),
    timeline:(id,f={})=>request("/runs/"+encoded(id)+"/timeline"+params(f)),
    detail:(run,node)=>request("/runs/"+encoded(run)+"/nodes/"+encoded(node)),
    workflowURL:(id,node,listQ=listQuery,kind=listKind,type=listParams.get("listType"))=>"./"+params({workflow:id,node,listQ,listKind:kind,listType:type}),
    runURL:(run,node)=>"./"+params({run,node,listQ:listQuery,listKind}),
    logURL:(f={})=>"./logs.html"+params(f),params
  };
})();
