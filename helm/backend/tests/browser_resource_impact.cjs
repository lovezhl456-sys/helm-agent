async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin))throw Error("需要 --agent --catalog-journey");
  const res=await page.request.get(origin+"/fixture/catalog-journey");
  if(!res.ok()||!res.headers()["content-type"].includes("json"))throw Error("需要验收夹具");
  const ids=await res.json(),errors=[],report=[];
  const post=async(path,data)=>{
    const r=await page.request.post(api+path,{headers:{Origin:origin},data});
    if(!r.ok())throw Error(path+" "+r.status());return r.json();
  };
  const get=async path=>{const r=await page.request.get(api+path);if(!r.ok())throw Error(path+" "+r.status());return r.json();};
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  const check=(ok,msg)=>{if(!ok)throw Error(msg);};
  const suffix=Date.now();
  const mcp=await post("/mcp/servers",{name:"回环工具"+suffix,endpoint:origin+"/fixture/tool",tools:[{name:"echo",description:"仅核对定义",inputSchema:{type:"object",properties:{}}}]});
  const asset=await post("/http-apis",{definition:{name:"回环 API "+suffix,method:"GET",url:origin+"/fixture/refund",timeoutMs:1000,inputs:[],outputs:[{name:"name",type:"string",path:"name"}],auth:{mode:"none"}}});
  const dialog=page.locator(".ri-dialog");
  page.setDefaultTimeout(6500);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    const entries=[
      ["functions.html?function="+ids.function,".ri-mount button","换货判定","functions"],
      ["knowledge.html?library="+ids.policy,"#kb-resource-impact button","换货政策","knowledge"],
      ["mcp.html?server="+mcp.id,".ri-mount button",mcp.name,"mcp"],
      ["apis.html",".ri-mount button",asset.name,"apis"],
      ["models.html",".ri-mount button","服务","models"]
    ];
    for(const [path,opener,name,kind] of entries){
      await page.goto(base+path);
      if(kind==="apis")await page.locator("#api-list button").filter({hasText:asset.name}).click();
      const open=page.locator(opener).first();
      await open.waitFor();await open.focus();await open.press("Enter");
      await dialog.locator(".ri-flags strong").waitFor();
      const text=await dialog.innerText();
      if(kind!=="models")check(text.includes(name),text.slice(0,120));
      check(text.includes("最近验证")&&text.includes("可见引用"),kind+" 缺少证据");
      if(kind==="functions"||kind==="knowledge")check(text.includes("换货客服"),kind+" 未见引用");
      if(kind==="mcp")check(text.includes("定义已登记")&&text.includes("暂无验证记录"),"发现与调试混淆");
      check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"页面溢出 "+path);
      check(await dialog.evaluate(n=>n.scrollWidth<=n.clientWidth+1),"对话框溢出 "+path);
      await page.keyboard.press("Escape");await dialog.waitFor({state:"detached"});
      check(await open.evaluate(n=>document.activeElement===n),"焦点未还原 "+kind);
      const remove=kind==="apis"?"#api-archive":kind==="mcp"?"#delete-server":kind==="functions"?"#publish":null;
      if(remove){
        await page.locator(remove).click();await dialog.locator(".ri-flags").waitFor();
        await dialog.getByRole("button",{name:"取消"}).click();await dialog.waitFor({state:"detached"});
      }
      report.push([kind,width,colorScheme]);
    }
  }
  check((await get("/functions/"+ids.function)).latestVersion===2,"取消发布改变版本");
  check((await get("/mcp/servers")).items.some(r=>r.id===mcp.id),"取消后服务丢失");
  check((await get("/http-apis")).items.some(r=>r.id===asset.id),"取消后接口丢失");
  check(!errors.length,JSON.stringify(errors.slice(0,4)));
  return {entries:report.length,errors};
}
