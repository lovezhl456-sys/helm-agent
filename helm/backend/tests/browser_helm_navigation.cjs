async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要 --agent --pickers 隔离站点");
  const errors=[],checks=[];
  const assert=(ok,why)=>{if(!ok)throw Error(why+" "+page.url());};
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url().split("?")[0]);});
  page.setDefaultTimeout(8000);
  const agent="20000000-0000-4000-8000-000000010001";
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await page.goto(base+"workflows.html");
    for(const title of ["工作台","Agent","工作流","资源中心","运行监控","质量优化","发布管理"]){
      const nav=page.locator("nav.helm-nav"),visible=nav.locator(".hn-group > a");
      assert(await visible.count()===7,"导航项数");
      const button=visible.filter({hasText:new RegExp("^"+title+"$")});
      await button.click();
      const current=page.locator('.hn-group > a[aria-current="page"]').filter({hasText:title});
      await current.waitFor();
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"页面横向溢出");
    }
    await page.goto(base+"agents.html?q=助手&page=201&sort=id");
    const row=page.locator('[data-catalog-id="'+agent+'"]');await row.waitFor();await row.focus();await row.press("Enter");
    await page.locator(".hn-agent").filter({hasText:"助手10001"}).waitFor();
    await page.goBack();await row.waitFor();
    await page.waitForFunction(id=>document.activeElement?.dataset.catalogId===id,agent);
    assert(await page.getByLabel("列表页码").inputValue()==="201","浏览器返回丢失页码");
    const resources=page.locator(".hn-trigger").nth(3);await resources.click();
    await page.locator(".hn-dropdown:visible").getByRole("link",{name:"模型配置"}).click();
    await page.locator(".ri-model").first().waitFor();
    checks.push([width,colorScheme]);
  }
  assert(!errors.length,JSON.stringify(errors.slice(0,3)));
  return {checks,errors};
}
