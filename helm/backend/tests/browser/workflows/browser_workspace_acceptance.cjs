async page=>{
  // 所有业务读取均由当前标签页的夹具接管。先核对 164 条请求，再检查会话、模型与团队异步状态。
  const base=new URL("/practice/model-ui/",page.url()).href;
  const $=s=>page.locator(s),check=(ok,message)=>{if(!ok)throw Error(message);};
  const uuid=n=>"00000000-0000-4000-8000-"+String(n).padStart(12,"0");
  const agent={id:uuid(7),name:"验收助手"},sessions=Array.from({length:50},(_,i)=>({id:uuid(i+1),createdAt:1797047651500-i*1000}));
  const records=Array.from({length:164},(_,i)=>({runId:uuid(i+1),name:"核对记录 "+(i+1),
    createdAt:1797047651500-i*1000,visitedCount:i,status:"succeeded",trafficSource:"debug"}));
  const api="**/api/model-ui/v1/**",unexpected=[];
  let releaseTask;
  const pending=new Promise(resolve=>{releaseTask=resolve;});
  let failHealth=false;
  const mock=async route=>{
    const req=route.request(),u=new URL(req.url()),key=u.pathname.split("/v1/")[1],q=u.searchParams;
    const ok=json=>route.fulfill({json});
    if(req.method()!=="GET"){unexpected.push(req.method());return route.abort();}
    if(key==="health"){
      if(failHealth){failHealth=false;return route.fulfill({status:503,json:{error:{message:"测试读取失败"}}});}
      return ok({capabilities:{catalog:true,team:true},models:[{id:"test/model",configured:true}]});
    }
    if(["workflows","catalog/knowledge/items","team/members"].includes(key))return ok({items:[]});
    if(key==="catalog/agents/items")return ok({items:[agent],page:1,pages:1,total:1});
    if(key==="request-logs"){
      const start=Number(q.get("cursor")),end=start+Number(q.get("limit"));
      return ok({items:records.slice(start,end),nextCursor:end<records.length?String(end):null});
    }
    if(key.startsWith("request-logs/"))return ok({request:{...records.find(r=>key==="request-logs/"+r.runId),lastSeq:1},nodes:[],outputs:[]});
    if(key==="agents/"+agent.id+"/sessions")return ok({items:sessions});
    if(key.startsWith("agents/"+agent.id+"/sessions/")){
      const id=key.split("/").pop();
      return ok({id,agentId:agent.id,createdAt:sessions.find(s=>s.id===id).createdAt,
        turns:[{runId:id,status:"succeeded",question:"测试内容",outputs:[{text:"已收到"}]}]});
    }
    if(key==="team/session")return ok({authenticated:true,member:{...agent,actions:["manage"],resources:{}},settings:{}});
    if(key==="team/tasks"){await pending;return ok({items:[]});}
    unexpected.push(key);return route.abort();
  };
  await page.route(api,mock);
  try{
    await page.goto(base+"logs.html");
    const count=n=>page.waitForFunction(n=>document.querySelectorAll("#log-rows tr").length===n,n);
    const pos=()=>$(".ledger-scroll").evaluate(el=>el.scrollTop);
    await count(25);
    await $("#more-logs").click();await count(50);
    await $("#log-rows a").last().focus();
    const top=await pos();
    await page.keyboard.press("Enter");await $("#trace-content").waitFor();
    await page.goBack();await count(50);
    check(Math.abs(await pos()-top)<2&&await $("#log-rows a").last().evaluate(a=>a===document.activeElement),"返回丢失第 50 条");
    for(const n of [75,100,125,150,164]){await $("#more-logs").click();await count(n);}
    await $("#log-rows a").last().focus();
    const screen=await page.evaluate(()=>{
      const r=s=>document.querySelector(s).getBoundingClientRect();
      return {height:document.documentElement.scrollHeight,viewport:innerHeight,
        top:r("#log-filters").top,header:r("#log-table thead").bottom,last:r("#log-rows tr:last-child a").top};
    });
    check(screen.height===screen.viewport&&screen.top>=56&&screen.last>screen.header&&screen.last<screen.viewport,"列表撑高或表头遮挡");
    // 补到 550 条，打开第 525 条后应从原批次继续，不能回到前 500 条。
    while(records.length<550){
      const n=records.length+1;
      records.push({...records[0],runId:uuid(n),name:"核对记录 "+n,createdAt:records[0].createdAt-n*1000});
    }
    await $("#refresh-logs").click();await count(25);
    for(let n=50;n<=525;n+=25){await $("#more-logs").click();await count(n);}
    const deep=$("#log-rows tr[data-run-id='"+uuid(525)+"'] a");
    await deep.press("Enter");await $("#trace-content").waitFor();
    await page.goBack();await deep.waitFor();
    check(await deep.evaluate(e=>e===document.activeElement)&&await $("#log-partial").isVisible(),"深页未还原选中请求");
    await $("#more-logs").click();await $("#log-rows tr[data-run-id='"+uuid(550)+"']").waitFor();
    await $("#log-partial button").click();await count(25);
    check(await $("#log-rows tr").first().getAttribute("data-run-id")===uuid(1),"未返回首页");
    await $("#open-sessions").click();await $("#session-list a[aria-current]").waitFor();
    check(await page.title()==="会话记录 · Helm","会话记录与执行日志的标签页标题没有区分");
    await $("#session-list a").first().press("End");
    await page.waitForFunction(id=>document.querySelector(".session-turn a")?.href.includes(id),uuid(50));
    await page.keyboard.press("Tab");
    check(await $("#session-turns").evaluate(e=>document.activeElement===e),"会话切换后不能直接进入内容");
    await page.reload();await $("#session-turns .session-turn").waitFor();
    check(await $("#session-list a[aria-current]").getAttribute("data-session")===uuid(50),"重新加载没有还原会话");
    await page.goto(base+"models.html");await $(".ri-model").waitFor();failHealth=true;
    await $("#model-refresh").click();await $("#model-info button").waitFor();
    await $("#model-search").fill("test");
    check((await $("#model-info").innerText()).includes("读取失败"),"搜索覆盖读取失败");
    await $("#model-info button").click();await $(".ri-model").waitFor();
    await page.goto(base+"team.html");
    const delayed=page.waitForResponse(r=>r.url().endsWith("/team/tasks"));
    await $('[data-key="tasks"]').click();await $('[data-key="profile"]').click();
    releaseTask();await (await delayed).finished();
    await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
    check(new URL(page.url()).searchParams.get("view")==="profile"&&await $("#profile").isVisible(),"慢响应覆盖团队页签");
    check(!unexpected.length,"意外请求 "+unexpected);
    return {screen,scrollTop:top,sessions:sessions.length};
  }finally{releaseTask();await page.unroute(api,mock);}
}
