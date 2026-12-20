"use strict";
// 06-09 观察当前页、滚动容器、选中对象和对应详情。仅在专用的万条临时目录夹具中删除合成样本。
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const scope=require("../support/browser_fixture_scope.cjs");

async function visit(browser,meta,width,height,colorScheme,remove){
  const ctx=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
  const base=meta.origin+"/practice/model-ui/",page=await ctx.newPage(),errors=[];
  const q=selector=>page.locator(selector);
  page.setDefaultTimeout(12000);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push([r.status(),new URL(r.url()).pathname]);});
  page.on("console",m=>{if(m.type()==="error")errors.push(m.text().slice(0,120));});
  const evidence={width,height,colorScheme};
  async function ready(size){
    await page.waitForFunction(n=>document.querySelectorAll("[data-catalog-id]").length===n&&
      document.querySelector(".dir-status").textContent.includes("项"),size);
    assert.equal(await q("html").getAttribute("data-theme"),colorScheme);
    assert(!await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1));
  }
  async function read(host,rows,at){
    return page.evaluate(({host,rows,at})=>{
      const list=document.querySelector(host),bounds=list.getBoundingClientRect();
      const items=[...list.querySelectorAll(rows)],row=items.at(at);
      const inView=b=>{
        const r=b.getBoundingClientRect();
        return r.height>0&&r.top>=bounds.top-1&&r.bottom<=bounds.bottom+1&&r.top>=0&&r.bottom<=innerHeight+1;
      };
      return {count:items.length,visible:items.filter(inView).length,at,shown:inView(row),page:scrollY,
        top:list.scrollTop,y:Math.round(row.getBoundingClientRect().top),focus:row===document.activeElement};
    },{host,rows,at});
  }
  try{
    await page.goto(base+"workflows.html?type=ordinary&sort=name&q=工作流");
    await ready(50);
    assert.equal(await q(".dir-status").innerText(),"共 12037 项");
    evidence.initial=await read("#workflow-list",".wf-title",0);
    const tree=id=>q('.dt-row[data-id="'+id+'"]'),toggle=tree(meta.parent).locator(".dt-toggle");
    await toggle.click();
    await tree(meta.child).locator(".dt-pick").press("Enter");
    await q('.dir-status').filter({hasText:"共 0 项"}).waitFor();
    const search=q(".dt-search input");
    for(const expanded of [true,false]){
      if(!expanded)await toggle.click();
      await search.fill("退款");
      await q(".dt-hit .dt-label").filter({hasText:"售后 / 退款"}).waitFor();
      await search.fill("不存在的分类");
      await q(".dt-empty").waitFor();
      await search.press("Escape");
      assert.equal(await toggle.getAttribute("aria-expanded"),String(expanded));
      assert.equal(await tree(meta.child).locator(".dt-pick").isVisible(),expanded);
      assert.equal(new URL(page.url()).searchParams.get("category"),meta.child);
    }
    await q(".dt-quick .dt-pick").first().click();
    await ready(50);
    await page.getByLabel("列表每页条数").selectOption("100");
    await ready(100);
    const view=k=>q('#workflow-views [data-view="'+k+'"]').click();
    await view("preview");
    const pick=q(".wf-entry");
    const preview=async at=>{
      const key=await pick.nth(at).getAttribute("data-catalog-id");
      await page.waitForFunction(id=>document.querySelector(".wf-detail")?.dataset.workflowId===id,key);
      assert.equal(await q(".wf-entry[aria-pressed=true]").getAttribute("data-catalog-id"),key);
      assert.equal(await q(".wf-detail h3").innerText(),await pick.nth(at).locator("strong").innerText());
      assert.equal(await q('.wf-entry[tabindex="0"]').count(),1);
      const data=await read(".wf-entries",".wf-entry",at);
      assert(data.shown&&data.focus,JSON.stringify(data));
      assert(await q(".wf-detail h3").evaluate(n=>n.getBoundingClientRect().bottom<=innerHeight));
      return {...data,name:await q(".wf-detail h3").innerText()};
    };
    await pick.first().click();
    evidence.first=await preview(0);
    await pick.nth(49).click();
    await page.keyboard.press("ArrowDown");
    evidence.mid=await preview(50);
    const active=await pick.nth(50).getAttribute("data-catalog-id");
    await page.keyboard.press("Tab");
    assert(await page.evaluate(()=>!!document.activeElement.closest(".wf-detail")));
    await q(".wf-detail .ws-open").press("Enter");
    await page.waitForURL(u=>u.searchParams.get("workflow")===active);
    await q(".app-name").waitFor();
    await page.goBack();
    await ready(100);
    evidence.back=await preview(50);
    assert.equal(evidence.back.name,evidence.mid.name);
    assert(Math.abs(evidence.mid.y-evidence.back.y)<=1);
    await page.keyboard.press("End");
    evidence.endKey=await preview(99);
    await page.keyboard.press("Home");
    await preview(0);
    await pick.last().scrollIntoViewIfNeeded();
    evidence.before=await read(".wf-entries",".wf-entry",99);
    await pick.last().click();
    evidence.after=await preview(99);
    assert(evidence.before.shown&&Math.abs(evidence.after.y-evidence.before.y)<=1);
    await view("table");
    evidence.table=await read("#workflow-list",".wf-title",99);
    assert(evidence.table.shown&&evidence.table.top>0);
    await view("cards");
    assert((await read("#workflow-list",".wf-title",99)).shown);
    await view("preview");
    assert.equal(await q(".wf-detail h3").innerText(),evidence.after.name);
    const input=q("#workflow-q");
    await input.fill("没有这个工作流");await input.press("Enter");
    await q(".ws-empty").waitFor();
    assert.equal(await q(".wf-detail").count(),0);
    await q(".ws-empty .ws-link").click();await ready(50);
    assert.equal(await input.inputValue(),"");
    assert.equal(await q("#workflow-type-filter").inputValue(),"");
    await page.goto(base+"functions.html");
    await ready(50);
    await q(".dt-row").nth(49).waitFor();
    await q(".dt-list .dt-pick").nth(49).press("ArrowDown");
    assert(await q(".dt-page button").evaluate(n=>n===document.activeElement));
    await page.keyboard.press("Enter");await q(".dt-row").nth(99).waitFor();
    assert(await q(".dt-list .dt-pick").nth(50).evaluate(n=>n===document.activeElement));
    await q(".dt-list .dt-pick").nth(90).focus();
    evidence.treeBefore=await read(".dt-scroll",".dt-row",90);
    await search.fill("不存在的分类");await q(".dt-empty").waitFor();await search.fill("");
    evidence.treeAfter=await read(".dt-scroll",".dt-row",90);
    assert.deepEqual(evidence.treeAfter,evidence.treeBefore);
    for(const [kind,prefix,host] of [["functions","函数","#fn-list"],["knowledge","知识库","#libraries"],["agents","助手","#agents"]]){
      if(kind!=="functions")await page.goto(base+kind+".html?"+(kind==="knowledge"?"lib-":"")+"q="+prefix);
      await ready(50);
      const entries=host+" [data-catalog-id]";
      const row=q(entries);
      await page.getByLabel("列表每页条数").selectOption("100");await ready(100);
      if(kind==="functions")await q("#fn-fields:not([disabled])").waitFor();
      if(kind==="agents")await q(".ag-card-info").nth(99).waitFor({state:"attached"});
      assert.equal(await q(".dir-status").innerText(),"共 12037 项");
      const data=evidence[kind]={};
      for(const i of [0,49,99]){
        if(kind==="agents"&&i!==99)continue;
        const choice=row.nth(i),id=await choice.getAttribute("data-catalog-id");
        await choice.scrollIntoViewIfNeeded();
        if(i===99)data.before=await read(host,"[data-catalog-id]",i);
        if(i===49||kind==="agents")await choice.press("Enter");else await choice.click();
        if(kind==="agents"){
          await page.waitForURL(u=>u.searchParams.get("agent")===id);
          await q(".ag-title-group a").waitFor();
          await page.goBack();await ready(100);
          await q(".ag-card-info").nth(99).waitFor({state:"attached"});
        }else{
          const title=kind==="functions"?"#fn-name":"#library-title";
          await page.waitForFunction(({id,title})=>{
            const current=document.querySelector('[data-catalog-id="'+id+'"]');
            const text=document.querySelector(title);
            return current?.matches('[aria-current=true],[aria-pressed=true]')&&
              current.querySelector("strong").textContent===(text?.value||text?.textContent);
          },{id,title});
        }
        await page.waitForFunction(id=>document.activeElement?.dataset.catalogId===id,id);
        data[i]=await read(host,"[data-catalog-id]",i);
        assert(data[i].shown&&data[i].focus,JSON.stringify({kind,at:data[i]}));
      }
    }
    if(remove){
      await page.goto(base+"workflows.html?type=ordinary&sort=name&size=100&q=工作流");
      await ready(100);await view("table");
      assert.equal(await q(".dir-status").innerText(),"共 12037 项");
      const last=q(".wf-table tr").last();
      const deleted=await last.getAttribute("data-workflow-id");
      assert.equal(deleted,"40000000-0000-4000-8000-000000000100");
      await last.locator('[aria-label^="删除 "]').press("Enter");
      await q("dialog[open] #commit-workflow").waitFor();
      assert.match(await q("#delete-message").innerText(),/工作流00100/);
      // 分开验证删除响应、目录刷新与最终焦点，避免将任一失败误报为等待计数超时。
      const [,refreshed]=await Promise.all([
        page.waitForResponse(r=>r.request().method()==="DELETE"&&new URL(r.url()).pathname.endsWith("/workflows/"+deleted))
          .then(async removed=>{
            assert.equal(removed.status(),200,await removed.text());
            assert.deepEqual(await removed.json(),{id:deleted,deleted:true});
          }),
        page.waitForResponse(r=>new URL(r.url()).pathname.endsWith("/catalog/workflows/items")),
        q("#commit-workflow").press("Enter")
      ]);
      assert.equal(refreshed.status(),200,JSON.stringify(errors));
      assert.equal((await refreshed.json()).total,12036);
      await q(".dir-status").filter({hasText:"共 12036 项"}).waitFor();
      assert.equal(await q(".dir-status").innerText(),"共 12036 项",JSON.stringify(errors));
      await page.waitForFunction(()=>document.activeElement.matches(".wf-title"));
      assert.notEqual(await last.getAttribute("data-workflow-id"),deleted);
      evidence.deleted=await read("#workflow-list",".wf-title",99);
      assert(evidence.deleted.shown&&evidence.deleted.focus);
    }
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify(evidence));
  }finally{await ctx.close();}
}
(async()=>{
  const meta=await scope.fixture(process.argv[2],"product-directory");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [w,h] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"])
      await visit(browser,meta,w,h,theme,w===1920&&theme==="dark");
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
