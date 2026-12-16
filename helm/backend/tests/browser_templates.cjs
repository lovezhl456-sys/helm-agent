async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要测试服务");
  const errors=[],report=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  let calls=0;
  page.on("request",r=>{if(r.url().endsWith("/template-check/run"))calls++;});
  const check=(ok,text)=>{if(!ok)throw Error(text);};
  const get=id=>page.locator("#tc-"+id);
  page.setDefaultTimeout(5500);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await page.goto(base+"templates.html");
    await page.waitForFunction(()=>document.querySelectorAll("[data-scene]").length===9&&!document.querySelector("#tc-list").textContent.includes("检查中"));
    check(await page.locator(".helm-nav .hn-group > a").count()===7,"主导航");
    check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&[...document.querySelectorAll(".hn-group")].every(n=>n.getBoundingClientRect().right<innerWidth)),"横向溢出");
    const button=page.locator(".hn-trigger").nth(2);await button.focus();await button.press("Enter");
    await page.getByRole("link",{name:"场景模板中心",exact:true}).waitFor();
    await page.keyboard.press("Escape");check(await button.evaluate(b=>document.activeElement===b),"菜单焦点");
    await get("group").selectOption("办公协作");
    check(await page.locator("[data-scene]").count()===2,"办公筛选");
    await get("needs").selectOption("local");await get("ready").check();
    check(await page.locator("[data-scene]").count()===1,"免模型筛选");
    const before=calls;
    await get("run").click();await page.locator('#tc-results [data-verdict="pass"]').nth(2).waitFor();
    check(calls-before===3,"三组应恰好执行三次");
    const cases=page.locator(".tc-case");
    for(const [i,desk] of ["账号支持组","网络支持组","综合服务台"].entries()){
      const result=await cases.nth(i).locator("output").innerText();
      check(result.includes(desk)&&result.includes("路径")&&result.includes("接收工单"),result);
    }
    const first=cases.first();
    await first.locator("input").fill("不相符占位");await first.getByRole("button").click();
    await page.locator('[data-verdict="fail"]').waitFor();check(calls-before===4,"单项复查不重跑其余输入");
    await get("ready").uncheck();await get("group").selectOption("");await get("needs").selectOption("model");
    await page.locator('[data-scene="support"]').click();
    const info=await get("deps").innerText();
    check(!await get("run").isDisabled()&&info.includes("费用"),"已配置模型应可用 "+info);
    check((await get("source").innerText()).includes("未连接客户系统"),"内置来源");
    await get("run").click();await page.locator(".tc-confirm[open]").getByRole("button",{name:"取消"}).click();
    await get("partial").click();await get("perform").click();
    await get("status").filter({hasText:"整图未验证"}).waitFor();
    check(calls-before===4,"取消或部分验证产生外部请求");
    const result=await get("results").innerText();check(result.includes("跳过")&&result.includes("生成答复")&&result.includes("依赖跳过"),result);
    await get("needs").selectOption("mcp");check(await get("run").isDisabled(),"无 MCP 不应执行");
    check((await get("deps").innerText()).includes("microsoft_docs_fetch"),"缺失工具说明");
    report.push([width,colorScheme,calls-before]);
  }
  check(!errors.length,JSON.stringify(errors.slice(0,4)));
  return {report,errors};
}
