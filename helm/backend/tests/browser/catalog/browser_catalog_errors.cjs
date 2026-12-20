async page=>{
  // 011 AC016、017。仅在浏览器测试副本模拟断网、撤权和过期，真实团队撤权另由 catalog_team.py 覆盖。
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("非隔离站点");
  const check=(ok,msg)=>{if(!ok)throw Error(msg);};
  const errors=[],intercepts=[];
  page.setDefaultTimeout(6500);page.on("pageerror",e=>errors.push(e.message));
  await page.setViewportSize({width:1280,height:800});
  let failure=0,released,started;
  const blocked=new Promise(resolve=>{released=resolve;}),pending=new Promise(resolve=>{started=resolve;});
  await page.route(api+"/catalog/functions/items?*",async route=>{
    const q=new URL(route.request().url()).searchParams;
    if(failure){
      const status=failure;failure=0;intercepts.push(status);
      return route.fulfill({status,json:{error:{code:status===409?"PAGE_EXPIRED":status===403?"TEAM_DENIED":"STORE_UNAVAILABLE",message:"测试响应 "+status}}});
    }
    if(q.get("q")==="函数00002"){
      const response=await route.fetch();started();await blocked;return route.fulfill({response});
    }
    return route.continue();
  });
  const selector="#fn-list [data-catalog-id]",input=page.locator("#search");
  const search=async v=>{await input.fill(v);await input.press("Enter");};
  await page.goto(base+"functions.html?q=函数&page=201&sort=id");
  await page.locator(selector).first().filter({hasText:"函数10001"}).waitFor();
  const next=page.locator(".dir-pager").getByRole("button",{name:"下一页"});
  failure=503;await next.click();
  await page.locator(".dir-notice").filter({hasText:"测试响应 503"}).waitFor();
  check(!await page.locator(selector).count(),"错误状态仍显示旧行");
  await page.locator(".dir-notice button").click();
  await page.locator(selector).first().filter({hasText:"函数10051"}).waitFor();
  failure=409;await next.click();await page.locator(".dir-notice").filter({hasText:"失效"}).waitFor();
  check((await input.inputValue())==="函数"&&await page.getByLabel("列表页码").inputValue()==="203","过期后未保留条件和页码");
  failure=403;await next.click();await page.locator(".dir-notice").filter({hasText:"测试响应 403"}).waitFor();
  check(!await page.locator(selector).count()&&!((await page.locator(".dir-status").innerText())+(await page.locator("#count").innerText())).includes("12037")&&!(await page.locator("#editor-title").innerText()).includes("10001"),"撤权后旧总数残留");
  await search("函数00002");await pending;await search("函数00003");
  await page.locator(selector).first().filter({hasText:"函数00003"}).waitFor();
  const prior=page.waitForResponse(r=>r.url().startsWith(api+"/catalog/functions/items")&&new URL(r.url()).searchParams.get("q")==="函数00002");
  released();await prior;await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  check(await page.locator(selector).count()===1&&((await page.locator(selector).first().innerText()).includes("函数00003")),"迟到响应覆盖新结果");
  await search("不存在的资源-011");await page.locator(".dir-status").filter({hasText:"共 0 项"}).waitFor();
  check(await page.locator(".dir-pager").isHidden(),"空页仍显示分页");
  await page.locator(".dir-tree-body").waitFor();await page.getByRole("button",{name:"清除筛选"}).click();
  await page.locator(selector).first().waitFor();check(await input.inputValue()==="","未清除筛选");
  check(!errors.length,errors.join(" / "));return {intercepts,errors};
}
