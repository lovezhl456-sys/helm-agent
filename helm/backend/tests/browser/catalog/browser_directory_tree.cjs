async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("仅适用于隔离的目录测试站点。");
  page.setDefaultTimeout(7000);
  const errors=[],cases=[],suffix=Date.now().toString().slice(-7);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  const q=s=>page.locator(s),check=(ok,reason)=>{if(!ok)throw Error(reason+" "+page.url());};
  const row=id=>q('.dt-row[data-id="'+id+'"]');
  async function menu(id,cmd){
    const item=row(id);await item.hover();await item.locator(".dt-more").click();
    await q(".dt-actions .dt-"+cmd).click();
    await q(".dt-dialog .dt-fields").waitFor();
  }
  async function save(name){
    if(name)await q(".dt-dialog input").fill(name);
    await q(".dt-dialog .ws-primary").click();
    await q(".dt-dialog").waitFor({state:"detached"});
  }
  async function add(name,parent){
    if(parent)await menu(parent,"add");
    else await page.getByLabel("新建一级分类").click();
    await save(name);
    const pick=q(".dt-row .dt-pick[aria-current]").filter({hasText:name});
    await pick.waitFor();
    const id=await pick.getAttribute("data-id");
    await page.waitForFunction(id=>location.search.includes(id),id);
    return id;
  }
  for(const [kind,create,field,submit] of [
    ["workflows","#new-workflow","#workflow-name","#commit-workflow"],
    ["agents","#new-agent","#create-name","#commit-create"],
    ["functions","#new-function","#fn-name","#fn-form [type=submit]"],
    ["knowledge","#new-library","#kb-name","#apply-dialog"]
  ]){
    const root="验收"+suffix,leaf="售后"+suffix,name="退款"+suffix;
    const url=base+kind+".html",api=origin+"/api/model-ui/v1/"+(kind==="knowledge"?"knowledge-bases":kind);
    await page.goto(url);
    await q(".dir-status").filter({hasText:"项"}).waitFor();
    const parent=await add(root),child=await add(leaf,parent);
    await menu(child,"rename");await save(name);
    await row(child).locator(".dt-label").filter({hasText:name}).waitFor();
    await menu(child,"move");await q(".dt-dialog select").selectOption("root");await save();
    await q('.dt-list > li > .dt-row[data-id="'+child+'"]').waitFor();
    await menu(child,"move");await q(".dt-dialog input").fill(root);
    await q(".dt-dialog select").selectOption(parent);await save();
    await row(parent).locator(".dt-toggle[aria-expanded=true]").waitFor();
    await row(child).locator(".dt-pick").focus();await page.keyboard.press("Enter");
    await q(".dir-path").filter({hasText:root+" / "+name}).waitFor();
    await q(".dir-status").filter({hasText:"共 0 项"}).waitFor();
    await q(create).click();
    if(kind==="workflows")await q("#workflow-template").selectOption("blank");
    await q(field).fill(name);
    check(await q(".dir-create select").inputValue()===child,"未继承分类");
    const posted=page.waitForResponse(r=>r.request().method()==="POST"&&r.url()===api);
    await q(submit).click();
    const response=await posted;check(response.ok(),"新建失败");
    const assigned=await (await page.request.get(origin+"/api/model-ui/v1/catalog/"+kind+"/items?category="+child)).json();
    check(assigned.total===1&&assigned.items[0].name===name,"归属未持久化");
    const resource=assigned.items[0].id;
    await page.goto(url);
    const search=page.getByLabel("搜索分类",{exact:true});
    await search.fill(name);await search.press("Enter");
    await row(child).locator(".dt-pick").click();
    await q('[data-catalog-id="'+resource+'"]').waitFor();
    await row(parent).locator(".dt-toggle[aria-expanded=true]").waitFor();
    for(const id of [child,parent])check(await row(id).locator(".dt-count").textContent()==="1","分类计数错误");
    await row(parent).locator(".dt-toggle").click();
    check(!await row(child).isVisible()&&page.url().includes(child),"收起改变选中分类");
    await row(parent).locator(".dt-pick").click();
    await page.waitForFunction(id=>location.search.includes(id),parent);
    await q('[data-catalog-id="'+resource+'"]').waitFor();
    check(await q(".dir-pager").isHidden(),"单页不应显示跳页");
    await menu(parent,"remove");
    await q(".dt-dialog .dt-fields").filter({hasText:"请先移走"}).waitFor();
    check(await q(".dt-dialog .ws-primary").isDisabled(),"非空分类允许删除");
    await page.keyboard.press("Escape");
    const extra=await add("空目录"+suffix,parent);
    await menu(extra,"remove");await save();
    await row(parent).locator(".dt-pick[aria-current]").waitFor();
    await q('[data-catalog-id="'+resource+'"]').waitFor();
    if(kind==="workflows"){
      const view=id=>q('#workflow-views [data-view="'+id+'"]').click();
      await view("table");await q(".wf-table .wf-title").waitFor();
      await q("#workflow-type-filter").selectOption("ordinary");
      await page.waitForFunction(()=>location.search.includes("type=ordinary"));
      const filtered=page.url();
      await view("cards");await q(".wf-thumbnail .wf-diagram").waitFor();
      await q(".wf-thumbnail").click();await q(".wf-map .wf-diagram").waitFor();
      check(await q(".wf-entry[aria-pressed=true]").getAttribute("data-catalog-id")===resource,"切换后预览错位");
      await q('.wf-map-tools [aria-label="放大"]').click();await q(".wf-scroll.zoomed").waitFor();
      await q('.wf-map-tools [aria-label="适应全图"]').click();
      check(page.url()===filtered&&!await q(".wf-scroll.zoomed").count(),"视图切换丢失筛选或缩放失败");
      await page.reload();await q(".wf-map .wf-diagram").waitFor();
      check(await q("#workflow-type-filter").inputValue()==="ordinary","重开丢失类型筛选");
      await view("table");
    }
    cases.push(kind);
  }
  check(!errors.length,JSON.stringify(errors.slice(0,3)));
  return {cases,errors};
}
