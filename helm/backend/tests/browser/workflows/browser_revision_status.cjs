async page=>{
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)||/:8080$|:8794$/.test(base)||!(await page.request.get(base+"/fixture/refund")).ok())throw Error("需要隔离的浏览器验收服务");
  const api=async(path,method="GET",data)=>{
    const r=await page.request.fetch(base+"/api/model-ui/v1"+path,{method,headers:{Origin:base,"Idempotency-Key":crypto.randomUUID()},data});
    if(!r.ok())throw Error(path+" "+r.status());
    return r.json();
  };
  const flow=async title=>api("/workflows","POST",{graph:{version:1,name:title,nodes:[
    {id:"s",type:"start",name:"开始",config:{},x:0,y:0},
    {id:"t",type:"prompt",name:"组织结果",config:{template:title},x:225,y:0},
    {id:"out",type:"end",name:"结束",config:{template:title},x:450,y:0}
  ],edges:[{id:"e",from:"s",to:"t",port:"next"},{id:"k",from:"t",to:"out",port:"next"}]}});
  const order=await flow("查询订单"),review=await flow("人工复核");
  const a=await api("/agents","POST",{id:crypto.randomUUID(),config:{name:"复核助手",persona:"核实回执",flows:[
    {workflowId:order.id,intent:"order",priority:1,description:"订单"},
    {workflowId:review.id,intent:"review",priority:2,description:"复核",rule:{kind:"rule",field:"question",op:"contains",value:"VIP",priority:50}}]}});
  const run=await api("/runs","POST",{workflowId:order.id,workflowRevision:1,graph:order.graph,input:"A1024 修订测试"});
  for(let i=0;i<60;i++){
    if((await api("/runs/"+run.runId)).run.status==="succeeded")break;
    await page.waitForTimeout(100);
  }
  await api("/workflows/"+order.id,"PATCH",{revision:1,name:"新修订"});
  const result=[],errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.url().startsWith(base)&&r.status()>=400)errors.push([r.status(),r.url()]);});
  page.setDefaultTimeout(5000);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await page.goto(root+"workflows.html");
    const card=page.locator('[data-workflow-id="'+order.id+'"]');
    await card.getByText("本版未见运行").waitFor();
    await card.getByText("历史修订 1 · 成功").waitFor();
    await page.locator("#workflow-type-filter").selectOption("agent");
    const main=page.locator('[data-workflow-id="'+a.workflowId+'"]');
    await main.locator("a.ws-open").click();
    await page.locator(".wf-node").nth(13).waitFor({state:"attached"});
    const obs=()=>page.evaluate(()=>{
      const e=[...document.querySelectorAll(".node-titles strong")].find(n=>n.textContent==="生成会话答复"),n=e.closest(".wf-node"),r=n.getBoundingClientRect(),board=document.querySelector("#stage").getBoundingClientRect();
      return {px:Math.round(10*parseFloat(getComputedStyle(e).fontSize)*r.width/n.offsetWidth)/10,visible:r.left>=board.left-1&&r.right<=board.right+1,overflow:document.documentElement.scrollWidth>innerWidth};
    });
    await page.waitForTimeout(300);
    const before=await obs();
    await page.locator("#open-run").click();await page.waitForTimeout(350);
    const after=await obs();
    if(before.px<12||before.px!==after.px||!after.visible||after.overflow)throw Error(JSON.stringify({before,after}));
    await page.goto(root+"logs.html");
    await page.locator("#log-more summary").click();
    await Promise.all([page.waitForResponse(r=>r.url().includes("/catalog/agents/items?")&&r.url().includes(a.id)&&r.status()===200),
      page.locator("#find-agent").fill(a.id)]);
    await page.locator('select[name="agentId"] option[value="'+a.id+'"]').waitFor({state:"attached"});
    await page.locator("#log-q").fill("修订测试");await page.locator("#log-q").press("Enter");
    await page.locator('[data-run-id="'+run.runId+'"] a').click();
    await page.locator("#trace-result").getByText("查询订单",{exact:true}).waitFor();
    await page.locator("#back-requests").click();
    await page.waitForFunction(id=>document.activeElement?.closest("tr")?.dataset.runId===id,run.runId);
    result.push({width,colorScheme,before,after});
  }
  if(errors.length)throw Error(JSON.stringify(errors));
  return result;
}
