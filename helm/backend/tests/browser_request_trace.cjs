async page=>{
  // 在浏览器内提供一条长请求，不运行工作流，也不需要向工作区写入测试数据。
  const url=new URL("/practice/model-ui/logs.html?runId=trace-list",page.url());
  const assert=(ok,msg)=>{if(!ok)throw Error(msg);};
  const nodes=Array.from({length:78},(_,i)=>({
    nodeId:"step-"+(i+1),name:"第 "+(i+1)+" 个节点",type:i===25?"flowOutput":"prompt",
    visited:i<32,state:i<32?"succeeded":"skipped"
  }));
  nodes[25].name="费用预览";
  const request={runId:"trace-list",name:"长路径",status:"succeeded",trafficSource:"debug",lastSeq:64};
  const outputs=[{text:"第一段\n第二段\n第三段\n第四段\n最后一段"}];
  let fail=false;
  const api="**/api/model-ui/v1/**";
  const mock=async route=>{
    const {pathname,searchParams:q}=new URL(route.request().url());
    if(pathname.endsWith("/request-logs/trace-list")){
      if(fail)return route.fulfill({status:503,json:{error:{message:"测试检索失败"}}});
      const matches=n=>(!q.has("state")||q.get("state")===n.state)&&(!q.has("q")||n.visited);
      return route.fulfill({json:{request,outputs,nodes:nodes.map(n=>({...n,matches:matches(n)}))}});
    }
    const node=nodes.find(n=>pathname.endsWith("/nodes/"+n.nodeId));
    if(!node)return route.abort();
    const output={message:{routePlan:{route:"passenger_cancel"}},result:{stage:"preview",previewSlip:"演示预览单"}};
    return route.fulfill({json:{node,output:node===nodes[25]?output:null}});
  };
  const $=s=>page.locator(s),rows=$("#node-results .node-choice"),group=$("#other-nodes");
  const count=text=>$("#node-count").filter({hasText:text}).waitFor();
  const reset=async()=>{await $("#node-filters button[type=reset]").click();await count("共 78");};
  const metrics=()=>page.evaluate(()=>{
    const $=s=>document.querySelector(s),r=s=>$(s).getBoundingClientRect(),list=r("#node-results");
    const row=$("#node-results [aria-current]"),title=r("#record-title"),box=row?.getBoundingClientRect();
    return {y:scrollY,height:document.documentElement.scrollHeight,top:$("#node-results").scrollTop,
      visible:box&&box.top>=list.top&&box.bottom<=Math.min(list.bottom,innerHeight)&&title.top>r(".ws-header").bottom&&
        title.bottom<innerHeight&&row.querySelector("strong").textContent===$("#record-title").textContent};
  });
  await page.route(api,mock);
  try{
    await page.goto(url.href);
    await $("#trace-status").filter({hasText:"未提交取消"}).waitFor();
    await $("#trace-answer + button").click();
    await $("#trace-status a").click();
    await $("#node-state").selectOption("failed");await count("0 / 78");
    assert(await $("#record-notice").isVisible(),"未说明原详情来源");
    await reset();
    assert(await $("#trace-answer + button").innerText()==="收起","展开状态被重置");
    await page.evaluate(()=>scrollTo(0,document.documentElement.scrollHeight));
    const start=await metrics();
    for(const open of [false,true]){
      if(open)await $("#jump-other").click();
      await $("#node-state").selectOption("skipped");await count("46 / 78");
      assert(await group.evaluate(el=>el.open),"筛选命中未展开");
      await reset();
      assert(await group.evaluate(el=>el.open)===open,"清空后没有恢复原分组");
    }
    for(const i of [0,38,77]){
      const row=rows.nth(i);
      await row.focus();
      const before=await metrics();
      if(i===38)await row.click();else await row.press("Enter");
      const after=await metrics();
      assert(after.visible&&after.y===before.y&&after.height===start.height,"选择后跳动或离屏 "+(i+1));
      await page.keyboard.press("Shift+Tab");
      assert(await row.evaluate(el=>el===document.activeElement),"焦点未回到原行");
    }
    // 复现 R17。滚到新目标后再点击，浏览器历史必须保存原详情的行。
    async function restored(i) {
      await page.waitForFunction(id=>document.querySelector("#node-results [aria-current]")?.dataset.nodeId===id &&
        document.querySelector("#node-results").getAttribute("aria-busy")!=="true","step-"+i);
      assert((await metrics()).visible,"后退或前进后当前行离屏 "+i);
      assert(await rows.nth(i-1).evaluate(el=>el===document.activeElement),"历史焦点未跟随当前节点 "+i);
    }
    await page.goBack();await restored(39);
    await page.goForward();await restored(78);
    await rows.nth(38).click();await rows.nth(77).click();
    await page.goBack();await restored(39);
    await page.goForward();await restored(78);
    await $("#node-q").fill("已执行");await count("32 / 78");
    await rows.last().focus();
    const before=await metrics();
    await rows.last().press("Enter");
    await page.goBack();await count("32 / 78");
    const back=await metrics();
    assert(back.top===before.top&&back.y===before.y&&await rows.last().evaluate(el=>el===document.activeElement),"后退丢失位置");
    fail=true;
    await $("#node-state").selectOption("failed");await $("#node-feedback").waitFor();
    assert(await rows.count()===32&&await $("#node-feedback button").evaluate(el=>el.getBoundingClientRect().bottom<innerHeight),"旧结果或重试位置异常");
    fail=false;
    await $("#node-feedback button").click();await count("0 / 78");
    assert(await $("#node-feedback").isHidden()&&await $("#node-empty").isVisible(),"重试后未恢复");
    return {height:start.height,restored:back.top};
  }finally{await page.unroute(api,mock);}
}
