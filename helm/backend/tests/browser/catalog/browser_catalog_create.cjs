async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("仅供隔离站点使用。");
  const errors=[],cases=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  const check=(ok,msg)=>{if(!ok)throw Error(msg);};
  page.setDefaultTimeout(6000);
  const time=Date.now().toString().slice(-9);
  for(const [kind,create,editor,save] of [
    ["agents","#new-agent","#create-name","#commit-create"],
    ["workflows","#new-workflow","#workflow-name","#commit-workflow"],
    ["knowledge","#new-library","#kb-name","#apply-dialog"],
    ["functions","#new-function","#fn-name","#fn-form [type=submit]"]
  ]){
    const prefix=api+"/catalog/"+kind;
    const name="工单"+kind+time;
    const result=await page.request.post(prefix+"/categories",{headers:{Origin:origin},data:{name}});
    check(result.ok(),"新建分类失败 "+kind);const target=await result.json();
    await page.goto(base+kind+".html");
    await page.locator(".dir-status").filter({hasText:"项"}).waitFor();
    if(kind==="functions")await page.locator("#fn-fields:not([disabled])").waitFor();
    await page.locator(create).click();
    if(kind==="workflows")await page.locator("#workflow-template").selectOption("blank");
    await page.locator(editor).fill(name);
    const box=page.locator(".dir-create");
    const search=box.getByRole("searchbox");
    await search.fill(name);await search.press("Enter");
    await box.getByRole("combobox").selectOption(target.id);
    const response=page.waitForResponse(r=>r.request().method()==="POST"&&r.url()===api+"/"+(kind==="knowledge"?"knowledge-bases":kind));
    await page.locator(save).click();
    const created=await response;
    check(created.ok(),"创建失败 "+kind+" "+created.status());
    const members=await (await page.request.get(prefix+"/items?category="+target.id)).json();
    check(members.total===1&&members.items[0].id&&members.items[0].categoryId===target.id&&members.items[0].name===name,"资源归类未持久化 "+kind);
    cases.push(kind);
  }
  check(!errors.length,JSON.stringify(errors.slice(0,3)));
  return {cases,errors};
}
