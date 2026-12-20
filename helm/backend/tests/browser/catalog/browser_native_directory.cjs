async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要 --agent --pickers 临时站点");
  const errors=[],report=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  const check=(ok,text)=>{if(!ok)throw Error(text+" "+page.url());};
  page.setDefaultTimeout(5000);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    for(const [kind,prefix,index,back] of [["agents","助手",2,".ag-title-group a"],["workflows","工作流",4,".app-name"],["knowledge","知识库",3],["functions","函数",1]]){
      const key=index+"0000000-0000-4000-8000-000000010001",query=kind==="knowledge"?"lib-":"";
      const params=new URLSearchParams({[query+"q"]:prefix,[query+"page"]:"201",[query+"sort"]:"id"});
      if(kind==="workflows"){params.set("kind","scenario");params.set("type","ordinary");}
      const url=base+kind+".html?"+params;
      await page.goto(url);
      const row=page.locator('[data-catalog-id="'+key+'"]');
      await row.waitFor();
      const count=page.locator(".dir-status");await count.filter({hasText:"12037"}).waitFor();
      check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"横向溢出");
      check(await page.locator("[data-catalog-id]").count()===50,"默认页长");
      if(kind==="functions")await page.locator("#fn-fields:not([disabled])").waitFor();
      await row.focus();await row.press("Enter");
      if(back){
        const anchor=page.locator(back).first();
        await anchor.waitFor();
        await page.waitForFunction(selector=>document.querySelector(selector).href.includes("page=201"),back);
        await anchor.click();
      }else{
        await page.waitForFunction(id=>location.href.includes(id)&&document.activeElement?.dataset.catalogId===id,key);
        await page.reload();
      }
      await page.waitForFunction(id=>document.activeElement?.dataset.catalogId===id,key);
      check(await page.getByLabel("列表页码").inputValue()==="201","返回页码");
      check(await page.getByLabel("列表排序").inputValue()==="id","返回排序");
      const pager=page.locator(".dir-pager");
      await pager.getByRole("button",{name:"末页"}).click();
      await page.waitForFunction(()=>document.querySelectorAll("[data-catalog-id]").length===37);
      await page.locator(".dir-tree-body").waitFor();
      await page.getByLabel("列表每页条数").selectOption("100");
      await page.waitForFunction(()=>document.querySelectorAll("[data-catalog-id]").length===100);
      check(await page.getByLabel("列表页码").inputValue()==="1","新页长回到首页");
      report.push([width,colorScheme,kind]);
    }
  }
  check(!errors.length,JSON.stringify(errors.slice(0,4)));
  return {report,errors};
}
