async page=>{
  const origin=new URL(page.url()).origin;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin))throw Error("仅运行于临时服务");
  const fixture=await (await page.request.get(origin+"/fixture/quality")).json();
  if(fixture.fixture!=="helm-010-navigation"||origin!==fixture.origin)throw Error("需要 --approval-copy --navigation 独立库");
  const j=fixture.journey,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1/";
  const dashboard=base+"quality.html?view=replay&agent="+j.agentId;
  const assert=(ok,message)=>{if(!ok)throw Error(message);};
  const $=s=>page.locator(s),button=name=>page.getByRole("button",{name,exact:true});
  const count=$("#q-agent-count"),query=$("#q-agent-query"),agent=$("#q-agent");
  const ready=view=>$('#q-main[data-ready="'+view+'"]').waitFor();
  const matches=(locator,text)=>locator.filter({hasText:text}).waitFor();
  const issues=[],directory=[],replays=[],results=[],expected=[];
  let allowFailure=false;
  const stayed=async()=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"出现横向溢出");
  const seen=r=>{
    if(!r.url().startsWith(origin))return;
    if(r.status()>=400)(allowFailure?expected:issues).push([r.status(),new URL(r.url()).pathname.split("/").at(-1)]);
    const u=new URL(r.url()),p=u.searchParams;
    if(r.url().startsWith(api+"catalog/agents/items"))directory.push({id:p.get("ids"),size:Number(p.get("size")),q:p.get("q")});
    if(u.pathname.endsWith("/quality/replays"))replays.push(p.get("cursor"));
    if(u.pathname==="/api/model-ui/v1/agents")issues.push("使用了不分页的 Agent 列表");
  };
  const error=e=>issues.push(e.message);
  const consoleIssue=m=>{if(m.type()==="error"&&!(allowFailure&&m.text().includes("Failed to load resource")))issues.push(m.text());};
  page.on("response",seen);page.on("pageerror",error);page.on("console",consoleIssue);
  page.setDefaultTimeout(5000);
  const gate=$('#q-main a[href*="gateId='+j.gateId+'"]');
  const run=api+"runs/"+j.runId,link=base+"?run="+j.runId;
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"]){
      await page.setViewportSize({width,height});
      await page.evaluate(v=>localStorage.setItem("model-ui-theme",v),theme);
      const before=directory.length;
      await page.goto(dashboard);await ready("replay");
      assert(await page.evaluate(()=>document.documentElement.dataset.theme)===theme,"主题未生效");
      await matches(count,"共 10002 个");await stayed();
      const initial=directory.slice(before);
      assert(initial.length===2&&initial[0].size===25&&initial[1].size===1&&initial[1].id===j.agentId,"需要 25 条目录及独立的非首屏回显");
      assert(await agent.inputValue()===j.agentId&&await $("#q-agent option").count()===26,"深链选择错误");
      await $("#q-agent-next").click();await matches(count,"2 / 401");
      assert(await agent.inputValue()===j.agentId,"换页丢失当前 Agent");
      await $("#q-agent-prev").click();await matches(count,"1 / 401");
      await query.fill("同名客服");await query.press("Enter");await matches(count,"共 2 个");
      const names=(await $("#q-agent option").allTextContents()).filter(t=>t.includes("同名客服"));
      assert(names.length===2&&names[0]!==names[1]&&await agent.inputValue()===j.agentId,"重名混淆或误切换");
      await query.fill("不存在的客服");await matches(count,"无匹配结果");
      assert(await agent.inputValue()===j.agentId,"检索未命中时清除了正在查看的 Agent");
      await query.fill(fixture.alternate);await query.press("Enter");
      await page.waitForURL(u=>u.searchParams.get("agent")===fixture.alternate);await ready("replay");
      await matches($("#q-caption"),"巡检客服04836");
      await query.press("Escape");await matches(count,"共 10002 个");
      await page.goBack();await ready("replay");await matches($("#q-caption"),"售后服务助手");
      assert(await agent.inputValue()===j.agentId,"浏览器返回时 Agent 丢失");
      const rows=$("#q-main tbody tr"),sizes=[await rows.count()];
      for(const n of [60,90,102]){
        await button("加载更多").click();await rows.nth(n-1).waitFor();sizes.push(await rows.count());
      }
      assert(sizes.join()==="30,60,90,102"&&await rows.nth(100).locator('a[href*="'+j.gateId+'"]').count()===1,"目标报告不在第 101 行");
      await gate.scrollIntoViewIfNeeded();await gate.focus();
      const top=await gate.evaluate(a=>a.getBoundingClientRect().top);
      const cursor=replays.at(-1);
      if(theme==="dark")await gate.press("Enter");else await gate.click();
      await ready("gates");await button("对比此报告").click();
      await matches($("#q-dialog"),"逐项差异");await stayed();
      await page.keyboard.press("Escape");await $("#q-dialog").waitFor({state:"hidden"});
      const n=replays.length;
      if(theme==="dark")await page.goBack();else await $("#q-tools .q-back").click();
      await ready("replay");await gate.waitFor();
      const focus=await gate.evaluate(a=>({focused:document.activeElement===a,top:a.getBoundingClientRect().top}));
      assert(await rows.count()===12&&replays.length===n+1&&cursor&&replays.at(-1)===cursor,"返回未按原页游标单次取回目标");
      assert(focus.focused&&focus.top>50&&focus.top<height-15&&Math.abs(top-focus.top)<4,"焦点或位置未保持 "+JSON.stringify({top,focus}));
      await stayed();
      await button("从第一页查看").click();await rows.nth(29).waitFor();
      assert(await rows.count()===30&&!await gate.count(),"无法重回第一页");
      results.push({width,height,theme,directoryTotal:10002,displayed:26,duplicateNames:names,report:101,pageRows:12,restoredByOneRequest:true,focusDelta:Math.round(Math.abs(top-focus.top))});
    }
    // 失效游标必须有明确提示，不可从第一页无限拉取直到找到失效报告。
    await page.evaluate(()=>history.replaceState({...history.state,ledger:{source:"/replays",cursor:"stale"}},""));
    await page.evaluate(()=>{history.pushState({child:true},"",location.href);});
    const stale=replays.length;allowFailure=true;
    await page.goBack();await matches($("#q-main"),"之前的分页已失效");
    assert(replays.length===stale+2&&replays.at(-2)==="stale"&&replays.at(-1)===null,"失效分页缺少单次兜底");
    const pinned=api+"catalog/agents/items?ids="+j.agentId+"&size=1";
    await page.route(pinned,r=>r.fulfill({json:{items:[],total:0,page:1,pages:0}}),{times:1});
    await query.fill("同名客服");await ready("empty");
    assert(await agent.inputValue()===""&&!await $("#q-main tbody tr").count(),"移除授权后仍展示旧报告或自动选择其他 Agent");
    await query.press("Escape");await matches(count,"共 10002 个");
    await $("#q-refresh").click();await ready("replay");
    assert(await agent.inputValue()===j.agentId,"恢复授权后未重新验证原 Agent");
    // 访问过期记录使用真实 404；撤权及延迟响应由浏览器单独注入。
    await page.goto(base+"?run=&workflow="+j.workflowId);await matches($("#workspace-message"),"运行编号不能为空");
    await page.goto(base+"?run=00000000-0000-4000-9000-000000000404");
    await matches($("#workspace-message"),"找不到这次运行");
    const hidden=async()=>assert(await $("#studio").isHidden()&&await $("#open-run").isHidden()&&!(await $("#stage .wf-node").count()),"不可访问的运行出现了画布或试运行");
    await hidden();await stayed();
    for(const status of [401,403]){
      await page.route(run,r=>r.fulfill({status,json:{error:{code:"TEAM_DENIED",message:"临时成员权限过期"}}}));
      await page.goto(link);await matches($("#workspace-message"),"当前无权");await hidden();
      await page.unroute(run);
    }
    let release,requests=0;
    const waiting=new Promise(resolve=>release=resolve);
    await page.route(run,async r=>{requests++;await waiting;await r.continue();});
    allowFailure=false;
    const request=page.waitForRequest(run);
    await $("#reload-definition").click({noWaitAfter:true});await request;
    await hidden();release();
    await matches($("#graph-count"),"运行快照 · 只读");
    const nodes=await $("#stage .wf-node").count();
    assert(requests===1&&nodes===14,"成功重读出现重复请求或节点缺失");await page.unroute(run);
    const deny=r=>r.fulfill({status:403,json:{error:{code:"TEAM_DENIED",message:"临时成员权限撤销"}}});
    let checks=0,events=0;allowFailure=true;
    await page.route(run,async r=>{
      if(++checks>1)return deny(r);
      const response=await r.fetch(),snap=await response.json();
      snap.run.status="running";await r.fulfill({response,json:snap});
    });
    await page.route(run+"/events**",r=>{events++;return deny(r);});
    await page.goto(link);await matches($("#workspace-message"),"当前无权");await hidden();
    await page.waitForTimeout(3200);
    assert(checks===2&&events===1,"撤权后仍有后台重试");
    assert(directory.every(a=>a.size>=1&&a.size<=25),"存在超出页上限的请求");
    assert(!issues.length,JSON.stringify(issues));
    return {results,expiredCursorFallback:true,run:{nodes,requests,checks,events,afterRevocationRetries:checks-2},expected,issues};
  }finally{
    page.off("response",seen);page.off("pageerror",error);page.off("console",consoleIssue);
    await page.unroute(run);await page.unroute(run+"/events**");
  }
}
