async page=>{
  // 仅在测试标签页模拟质量接口。用一条前页近似命中和一条后页精确命中检验游标及权限。
  const base=new URL("/practice/model-ui/quality.html",page.url());
  const agent="00000000-0000-4000-a000-000000000010",other=agent.slice(0,-1)+"1";
  const query="仅在本页使用的查询",runId="replay-0023",requests=[],invalid=[];
  const assert=(ok,what)=>{if(!ok)throw Error(what);};
  const mock=async route=>{
    const req=route.request(),url=new URL(req.url()),key=url.pathname.split("/v1/")[1];
    const args=Object.fromEntries(url.searchParams),ok=json=>route.fulfill({json});
    if(req.method()!=="GET"){invalid.push(req.method());return route.abort();}
    if(key==="health")return ok({status:"ready",capabilities:{}});
    if(key==="catalog/agents/items")return ok({items:[{id:agent,name:"测试助手"},{id:other,name:"另一助手"}],total:2,page:1,pages:1});
    if(key.endsWith("/releases"))return ok({stableReleaseId:"ver1",items:[]});
    if(key.endsWith("/policy"))return ok({revision:1,policy:{}});
    if(key==="request-logs"){
      requests.push(args);
      const item={agentId:args.agentId,runId,trafficSource:"replay",batchId:"batch",status:"completed"};
      if(args.q==="denied")return ok({items:[{...item,agentId:other,runId:"denied"}]});
      if(args.q==="retry")return route.fulfill({status:503,json:{error:{message:"模拟读取失败"}}});
      if(args.q==="loop")return ok({items:[],nextCursor:"loop"});
      if(args.q===query||args.q===runId){
        if(!args.cursor)return ok({items:[{...item,runId:runId+"-extra"}],nextCursor:"next",unavailableSources:["online"]});
        return ok({items:[item]});
      }
      return ok({items:[item]});
    }
    if(key==="quality/experiments")return ok({items:[]});
    if(key==="quality/experiments/exp")return ok({agentId:agent,experimentId:"exp",status:"ended",approvals:
      Array.from({length:12},(_,i)=>({approvalId:"review-"+i,fromBps:0,targetBps:100,status:"approved"}))});
    invalid.push(key);return route.abort();
  };
  const $=s=>page.locator(s);
  const ready=async(view="traffic")=>$('#q-main[data-ready="'+view+'"]').waitFor();
  const field=name=>$('.q-filters [name="'+name+'"]');
  const search=async(value,view)=>{
    await field("runId").fill(value);await field("runId").press("Enter");await ready(view);
  };
  const rows=$("#q-main tbody tr"),api="**/api/model-ui/v1/**";
  await page.route(api,mock);
  try{
    await page.goto(base+"?agent="+agent+"&view=traffic");await ready();
    await field("trafficSource").selectOption("replay");await field("status").selectOption("completed");
    await field("q").fill(query);await search(runId);
    const last=requests.slice(-2);
    assert(last[1].cursor==="next"&&last.every(r=>r.q===query&&r.agentId===agent&&r.source==="replay"&&r.status==="completed"),"组合筛选或游标丢失");
    assert(await rows.count()===1&&await rows.locator("a").first().innerText()===runId,"精确编号混入近似结果");
    assert(await $("#q-main").getByText(/部分来源未能读取/).isVisible(),"丢失前页的来源不可用提示");
    const privateText=await page.evaluate(()=>[decodeURIComponent(location.search),decodeURIComponent(document.querySelector("#q-tools a").href),
      JSON.stringify(history.state),JSON.stringify(localStorage),JSON.stringify(sessionStorage)].join(" "));
    assert(!privateText.includes(query)&&!privateText.includes(runId),"手动输入被写到地址栏或持久存储");
    await page.reload();await ready();
    assert(await field("trafficSource").inputValue()==="replay"&&await field("status").inputValue()==="completed","刷新丢失筛选");
    assert(!await field("q").inputValue()&&!await field("runId").inputValue()&&await $(".q-filters .q-note").isVisible(),"文本未清除或未提示");
    await $("#q-agent").selectOption(other);
    await page.waitForURL(u=>u.searchParams.get("agent")===other);await ready();
    assert(!await field("trafficSource").inputValue(),"跨 Agent 保留了上个筛选");
    await page.goBack();await ready();
    assert(await field("trafficSource").inputValue()==="replay","后退没有恢复对应 Agent 的筛选");
    await $(".q-filters").getByText("重置").click();await ready();
    assert(!await field("trafficSource").inputValue(),"重置未清空");
    await search("partial");assert(!await rows.count(),"不能把近似编号当作精确结果");
    for(const [value,message] of [["denied","属于另一个 Agent"],["loop","分页异常"],["retry","模拟读取失败"]]){
      await page.goto(base+"?agent="+agent+"&view=traffic");await ready();
      await search(value,"error");assert((await $("#q-main").innerText()).includes(message),"错误状态不准确 "+value);
    }
    const link=base+"?view=experiments&agent="+agent+"&experimentId=exp&approvalId=";
    await page.goto(link+"review-1");await ready("experiments");
    const target=$("summary[data-q-target]");
    assert(await target.evaluate(el=>el===document.activeElement&&el.closest("details").open&&el.getBoundingClientRect().top>56&&el.getBoundingClientRect().bottom<innerHeight),"审批未聚焦或被遮挡");
    assert(await $("#q-main details[open]").count()===1,"展开了无关审批");
    await page.goto(link+"missing");await ready("experiments");
    assert(await $("#q-main").getByText(/未找到指定审批记录/).isVisible()&&!await $("#q-main details[open]").count(),"未明确说明审批缺失");
    await page.goto(base+"?agent="+agent+"&view=stages");await ready("stages");
    await $("#q-tools button").click();await $("#q-expand").click();
    assert(await $("#q-expand").getAttribute("aria-label")==="退出全屏"&&await $("#q-expand").getAttribute("aria-pressed")==="true","全屏状态不符");
    await $("#q-expand").click();await page.keyboard.press("Escape");
    assert(await $("#q-expand").getAttribute("aria-pressed")==="false"&&await $("#q-tools button").evaluate(n=>n===document.activeElement),"还原或焦点归还失败");
    assert(!invalid.length,"出现意外请求 "+invalid);
    return {combined:2,errors:3,approval:true,privacy:true};
  }finally{await page.unroute(api,mock);}
}
