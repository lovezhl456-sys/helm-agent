async page=>{
  // 在浏览器内重建长快照、加载失败和保存反馈。所有业务接口都由本测试接管。
  const root=new URL("/practice/model-ui/",page.url()).href,api="**/api/model-ui/v1/**";
  const assert=(ok,message)=>{if(!ok)throw Error(message);};
  const $=s=>page.locator(s),focus=()=>page.evaluate(()=>document.activeElement.id);
  const agent={id:"agent-demo",workflowId:"flow-demo",templateId:"demo",revision:1,workflowRevision:1,
    appliedRevision:1,templateRevision:1,config:{name:"验收助手",opening:"欢迎",persona:"测试人设",libraries:[],tools:[],flows:[]}};
  const nodes=Array.from({length:78},(_,i)=>({
    id:"node"+i,name:"测试节点 "+(i+1),type:i===0?"start":i===31?"end":"prompt",
    config:{template:"{{text}}"},x:i*220,y:0
  }));
  const edges=nodes.slice(1,32).map((n,i)=>({id:"e"+i,from:nodes[i].id,to:n.id,port:"next"}));
  const graph={version:1,nodes,edges,name:"长快照"};
  const records=nodes.map((n,i)=>({nodeId:n.id,state:i<32?"succeeded":"skipped",visited:i<32}));
  const snapshot={run:{runId:"run-demo",status:"succeeded",lastSeq:64,workflowId:"flow-demo",workflowRevision:1},
    workflowAvailable:true,graph,nodes:records,takenEdges:edges.map(e=>e.id),outputs:[]};
  const session={id:"chat-demo",turns:[{question:"测试",status:"succeeded",runId:"run-demo",workflowRevision:1}]};
  const failures=new Set(["agents/agent-demo","agents/agent-demo/sessions"]);
  const unexpected=[];
  let allowTrace;
  const delayed=new Promise(resolve=>{allowTrace=resolve;});
  const respond=async route=>{
    const req=route.request(),path=new URL(req.url()).pathname.split("/v1/")[1];
    const send=json=>route.fulfill({json});
    if(req.method()==="PUT"&&path==="agents/agent-demo")return send({...agent,revision:2,config:req.postDataJSON().config});
    if(req.method()!=="GET"){unexpected.push(path);return route.abort();}
    if(failures.delete(path))return route.fulfill({status:503,json:{error:{message:"模拟暂不可用"}}});
    if(path==="health")return send({capabilities:{}});
    if(path==="agents/agent-demo")return send(agent);
    if(path==="agents/agent-demo/sessions")return send({items:[session]});
    if(path==="agents/agent-demo/sessions/chat-demo")return send(session);
    if(path==="runs/run-demo")return send(snapshot);
    if(path.startsWith("runs/run-demo/nodes/"))return send({node:records.find(r=>r.nodeId===path.split("/").at(-1)),output:{text:"测试输出"}});
    if(path==="request-logs/run-demo"){await delayed;return send({nodes:records});}
    if(path==="workflows/flow-demo")return send({graph:await page.evaluate(()=>FlowKit.example("support")),revision:2});
    if(path==="workflows")return send({items:[{id:"flow-demo",revision:2}]});
    return send({items:[]});
  };
  await page.route(api,respond);
  try{
    await page.goto(root+"agents.html?agent=agent-demo");
    await $("#config-load button").waitFor();
    assert(await $("#save-agent").isDisabled()&&await $("#config-side").isHidden(),"未加载配置仍可编辑");
    await $("#config-load button").click();
    await $("#chat-load button").waitFor();
    assert(await $("#save-agent").isEnabled()&&await $("#chat-input").isDisabled(),"会话失败影响已加载的配置");
    await $("#chat-load button").click();
    await $("#chat-input").fill("未发送的草稿");
    const link=$(".ag-trace a[href*='logs.html']").first();
    assert(await link.getAttribute("target")==="_blank"&&await link.getAttribute("rel")==="noopener","查看运行日志会替换调试页");
    await $("#ag-opening").fill("新开场白");
    assert(await $("#send-turn").isDisabled()&&await $("#chat-save-hint").isVisible(),"未保存时发送仍可用");
    await $("#save-agent").click();await $("#send-turn:enabled").waitFor();
    assert(await $("#chat-input").inputValue()==="未发送的草稿","保存丢失会话草稿");
    await page.goto(root+"?workflow=flow-demo");
    const locate=$("#locate-node");
    await locate.focus();await locate.press("ArrowDown");await locate.press("Tab");
    assert(await focus()==="panel-title","键盘定位未进入面板");
    await page.keyboard.press("Escape");
    assert(await focus()==="locate-node","关闭后焦点未归还");
    await page.goto(root+"?run=run-demo");
    await $("#replay-position").waitFor();
    await locate.selectOption("node25");
    allowTrace();
    const step=n=>$("#replay-position").filter({hasText:n+" / 32"}).waitFor();
    await step(26);await $("#replay-next").click();await step(27);
    await locate.selectOption("node25");await $("#replay-prev").click();await step(25);
    assert(await $("#graph-count").evaluate(e=>e.getBoundingClientRect().bottom<=e.closest(".document-bar").getBoundingClientRect().bottom),"快照标题被裁切");
    await $("#stage [data-quick=fit]").click();
    assert(await $("#stage [data-quick=minus]").isDisabled()&&await $("#stage [data-cmd=minus]").isDisabled(),"下限应禁用缩小");
    const group=$("#run-log details");
    assert(await $("#run-log>.log-row").count()===32&&await group.locator(".log-row").count()===46&&!await group.evaluate(g=>g.open),"运行记录分组错误");
    await group.locator("summary").click();
    for(const i of [0,38,77]){
      const row=$("#run-log .log-row").nth(i);
      await row.focus();const before=(await row.boundingBox()).y;
      if(i===38)await row.click();else await row.press("Enter");
      await $("#node-data").getByText("返回试运行").click();
      assert(await row.evaluate(e=>e===document.activeElement)&&Math.abs((await row.boundingBox()).y-before)<=2,"返回丢失行 "+(i+1));
    }
    assert(!unexpected.length,"出现非预期写入请求");
    return {agent:"ok",steps:[25,26,27],rows:[1,39,78]};
  }finally{allowTrace();await page.unroute(api,respond);}
}
