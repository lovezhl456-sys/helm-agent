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
  const errors=[],result=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("console",e=>{if(e.type()==="error")errors.push(e.text());});
  page.on("response",r=>{if(r.url().startsWith(base)&&r.status()>=400)errors.push([r.status(),r.url()]);});
  page.setDefaultTimeout(5000);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    const order=await flow("售后核对");
    const agent=await api("/agents","POST",{id:crypto.randomUUID(),config:{name:"售后新旧版本",persona:"根据查单结果答复",flows:[{workflowId:order.id}]}});
    order.graph.nodes.find(n=>n.type==="end").config.template="新答复";
    await api("/workflows/"+order.id,"PUT",{revision:1,graph:order.graph});
    const detail=()=>api("/agents/"+agent.id);
    await page.goto(root+"agents.html?agent="+agent.id);
    const change=page.locator("#agent-sources input[type=checkbox]");
    await change.waitFor();
    await page.locator("#ag-opening").fill("这里是售后");
    await page.locator("#save-agent").click();
    await page.locator("#config-status").filter({hasText:"已保存"}).waitFor();
    if((await detail()).sources[0].revision!==1)throw Error("开场白带入新版");
    await change.check();
    const box=page.locator("dialog.ag-preview");
    await page.locator("#save-agent").click();
    await box.getByText(/采用 .*v1 → v2/).waitFor();
    await box.getByRole("button",{name:"取消"}).click();
    if(!await change.isChecked()||(await detail()).sources[0].revision!==1)throw Error("取消预览改变状态");
    await page.locator("#save-agent").click();
    await box.getByRole("button",{name:"确认并生成"}).click();
    await page.locator("#config-status").filter({hasText:"已保存"}).waitFor();
    await page.reload();
    await page.locator("#agent-sources summary").waitFor();
    const fresh=await detail();
    if(fresh.sources[0].revision!==2||fresh.config.opening!=="这里是售后")throw Error("升级未保存");
    const graph=(await api("/workflows/"+agent.workflowId)).graph;
    if(!graph.nodes.some(n=>n.type==="flowOutput"&&n.config.template==="新答复"))throw Error("图未采用");
    // 在刚刚重开的同版本来源上模拟旧主图提示，检查勾选、预览、取消及刷新，不改真实版本。
    await page.evaluate(saved=>{
      saved.sources[0].policyUpdateAvailable=true;
      AgentSourcePanel.render(saved,()=>{});
    },fresh);
    if(await change.isChecked())throw Error("旧图工具设置不能自动选中");
    const selectPolicy=async preview=>page.evaluate(({saved,preview})=>{
      const payload={config:saved.config};
      const source=saved.sources[0];
      source.policyUpdateAvailable=true;
      AgentSourcePanel.render(saved,()=>{},true);
      const changed=AgentSourcePanel.prepare(saved,payload);
      if(preview)void AgentSourcePanel.confirmPreview(saved,payload,{
        workflowRevision:saved.workflowRevision,templateRevision:saved.templateRevision,nodes:5,edges:4,changes:[]
      },true);
      return {changed,adopt:payload.adoptSources};
    },{saved:fresh,preview});
    const prior=await selectPolicy(false);
    if(prior.changed||prior.adopt)throw Error("未勾选却提交了工具设置");
    await change.focus();await change.press("Space");
    const update=await selectPolicy(true);
    if(!update.changed||update.adopt?.[order.id]!==2)throw Error("补入同修订工具设置未加入预览");
    await box.getByText(/补入工具调用设置.*v2/).waitFor();
    if(/v(\d+) → v\1\b/.test(await box.innerText()))throw Error("同修订预览不能伪造版本升级");
    await box.getByRole("button",{name:"取消"}).click();
    if(!await change.isChecked())throw Error("取消预览不应清除明确选项");
    await page.evaluate(saved=>AgentSourcePanel.render(saved,()=>{},true),fresh);
    if(await change.count())throw Error("刷新后工具设置已应用，仍显示旧选项");
    if(!await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))throw Error("来源面板溢出");
    result.push([width,colorScheme,fresh.workflowRevision]);
  }
  if(errors.length)throw Error(JSON.stringify(errors));return {result,errors};
}
