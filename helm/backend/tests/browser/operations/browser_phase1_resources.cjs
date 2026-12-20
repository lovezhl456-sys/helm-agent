"use strict";
// 独立工作区验证建库重试、整段保留、来源回查和资源验证状态。
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const scope=require("../support/browser_fixture_scope.cjs");

async function checkDesktop(browser, meta, width, height, colorScheme) {
  const {origin}=meta;
  const ctx=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
  const page=await ctx.newPage();
  const base=origin+"/practice/model-ui/", api=origin+"/api/model-ui/v1";
  const $=id=>page.locator("#"+id);
  const dialog=$("kb-dialog"),submit=$("apply-dialog"),errors=[],trace={create:[],faq:[]};
  const name="重试 "+width+" "+colorScheme;
  const checkFit=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    [...document.querySelectorAll("dialog[open]")].every(d=>d.scrollWidth<=d.clientWidth+1)));
  page.setDefaultTimeout(12000);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{
    if(r.status()>=400&&!(r.status()===503&&r.url().includes("/catalog/knowledge/items")))
      errors.push(r.status()+" "+new URL(r.url()).pathname);
  });
  const waitClosed=()=>dialog.waitFor({state:"hidden"});
  async function tryTwice(kind) {
    await submit.click();
    await $("dialog-error").filter({hasText:/failed|fetch|网络|中断|错误/i}).waitFor();
    await submit.click();
    await waitClosed();
    const calls=trace[kind];
    assert.equal(calls.length,2);
    assert.ok(calls[0].key&&calls[0].id);
    assert.deepEqual(calls[0],calls[1]);
  }
  // 页面 load 早于权限请求完成。验证核对期间的禁用态，再按真实用户能操作的时点进入表单。
  let resume;
  const held=new Promise(resolve=>{resume=resolve;});
  // 两层路由接力时，等上下文完成真实请求再撤下页面路由。
  const health=async route=>{await held;return route.fallback();};
  await page.route(api+"/health",health);
  await page.goto(base+"knowledge.html");
  try{
    assert(await $("new-library").isDisabled());
    await $("new-library").focus();
    await page.keyboard.press("Enter");
    assert(!await dialog.isVisible());
  }finally{resume();}
  await page.locator("#new-library:enabled").waitFor();
  await page.unroute(api+"/health",health);
  await $("new-library").focus();
  assert.equal(await page.evaluate(()=>document.activeElement.id),"new-library");
  await page.keyboard.press("Enter");
  await $("kb-name").waitFor();
  assert.equal(await page.evaluate(()=>document.activeElement.id),"kb-name");
  await page.keyboard.press("Escape");
  await waitClosed();
  assert.equal(await page.evaluate(()=>document.activeElement.id),"new-library");
  const modelQuery="ｋ１００";
  let holdRefresh;
  const searchRequest=(req,text)=>req.method()==="POST"
    &&req.url()===api+"/knowledge-bases/"+trace.create[0]?.id+"/search"&&req.postDataJSON().query===text;
  await page.route(api+"/knowledge-bases**",async route=>{
    const req=route.request(), path=new URL(req.url()).pathname;
    if(holdRefresh&&searchRequest(req,modelQuery))await holdRefresh;
    if(req.method()!=="POST"||!path.endsWith("/knowledge-bases")&&!path.endsWith("/faqs"))return route.continue();
    const kind=path.endsWith("/faqs")?"faq":"create";
    const reply=await route.fetch({maxRedirects:0});
    assert.equal(reply.status(),201);
    trace[kind].push({key:req.headers()["idempotency-key"],id:(await reply.json()).id});
    if(trace[kind].length===1)await route.abort("failed");
    else await route.fulfill({response:reply});
  });
  await $("new-library").click();
  await $("kb-name").fill(name);
  await tryTwice("create");
  await $("new-faq").click();
  await $("kb-question").fill("多久返回");
  await $("kb-answer").fill("1 日");
  await tryTwice("faq");
  await page.reload();
  const copies=page.locator("#libraries .kb-name").filter({hasText:name});
  await copies.first().waitFor();
  assert.equal(await copies.count(),1);
  const list=await (await scope.api(page.request,meta,api+"/knowledge-bases")).json();
  assert.equal(list.items.filter(lib=>lib.name===name).length,1);
  const detail=await (await scope.api(page.request,meta,api+"/knowledge-bases/"+trace.create[0].id)).json();
  assert.equal(detail.chunks.length,1);
  assert.equal(detail.chunks[0].id,trace.faq[0].id);
  await copies.first().click();
  await page.locator(".kb-row").filter({hasText:"1 日"}).first().waitFor();

  async function upload(filename, text) {
    await $("import-table").click();
    await $("kb-file").setInputFiles({name:filename,mimeType:"text/csv",buffer:Buffer.from(text)});
    await page.getByRole("heading",{name:"列映射"}).waitFor();
  }
  async function save() {
    await checkFit();
    await submit.click();
    await waitClosed();
  }
  async function search(text, count, tag="") {
    await $("search-tab").click();
    await $("test-query").fill(text);
    await $("test-top").fill(String(count));
    await $("test-tags").fill(tag);
    const answer=page.waitForResponse(r=>searchRequest(r.request(),text));
    await $("test-query").press("Enter");
    const response=await answer;
    assert.equal(response.status(),200);
    assert.deepEqual(response.request().postDataJSON(),{query:text,topK:count,contentTags:tag?[tag]:[]});
    await page.locator(".kb-budget").waitFor();
    await checkFit();
    return response.json();
  }
  await upload("型号.csv","型号,说明\nK1009,兼容 K100 但只适用旧型号\nK100,本型号一年保修");
  await page.getByLabel("型号 精确标识",{exact:true}).check();
  await $("kb-import-tags").fill("产品");
  await save();
  const exact=await search(modelQuery,3,"产品");
  assert.equal(exact.hits.length,1);
  await page.locator(".kb-hit").filter({hasText:"一年保修"}).waitFor();
  assert.doesNotMatch(await $("hits").innerText(),/旧型号/);

  await $("chunks-tab").click();
  const pad=Array.from({length:16},(_,i)=>"第"+i+"段。门店营业时间、位置、停车场和周边公交线路，购票和入场须知，儿童票与老年票规定。").join("");
  await upload("退款.csv","索引,内容\n"+pad+"退款到账时间,已受理。");
  await $("kb-import-tags").fill("长文");
  await page.getByLabel("内容 检索",{exact:true}).uncheck();
  await page.getByLabel("索引 展示",{exact:true}).uncheck();
  await page.locator(".kb-index-plan").filter({hasText:"长文需要分段"}).waitFor();
  // 导入会重跑上一次检索。控制旧请求晚到，确保此时键盘提交的新问题仍能执行。
  let release,match,lateResponse;
  holdRefresh=new Promise(resolve=>{release=resolve;});
  try{
    const [refresh]=await Promise.all([page.waitForRequest(req=>searchRequest(req,modelQuery)),save()]);
    assert.deepEqual(refresh.postDataJSON(),{query:modelQuery,topK:3,contentTags:["产品"]});
    match=await search("钱什么时候回来",1,"长文");
    lateResponse=page.waitForResponse(r=>r.request()===refresh);
  }finally{
    release();
    holdRefresh=null;
  }
  const late=await lateResponse;
  assert.equal(late.status(),200);
  await late.finished();
  assert.match(await $("hits").innerText(),/钱什么时候回来/);
  assert.ok(match.hits[0].semanticSegments>1&&match.hits[0].semanticScore>0);
  await page.locator(".kb-hit .kb-index-plan").filter({hasText:"语义最相关段"}).waitFor();
  await page.getByRole("button",{name:"查看来源"}).first().click();
  await page.locator("#kb-dialog .kb-index-plan").filter({hasText:"需要分段"}).waitFor();
  await checkFit();
  await page.keyboard.press("Escape");
  await waitClosed();

  await $("chunks-tab").click();
  const lines=Array.from({length:4},(_,i)=>"退款办理"+i+","+"注意事项。".repeat(570)+","+"更多条款。".repeat(570));
  await upload("限额.csv","项目,说明,条款\n"+lines.join("\n"));
  await $("kb-import-tags").fill("限额");
  await page.getByLabel("项目 展示",{exact:true}).uncheck();
  await page.getByLabel("说明 检索",{exact:true}).uncheck();
  await page.getByLabel("条款 检索",{exact:true}).uncheck();
  await save();
  const trial=await search("退款办理",4,"限额");
  assert.equal(trial.budget.requestedBytes,68482);
  assert.equal(trial.budget.usedBytes,51361);
  assert.equal(await page.locator(".kb-hit").count(),3);
  assert.match(await page.locator(".kb-budget").innerText(),/整条排除 1 条/);
  await checkFit();

  // 首个请求已成功，仅读取刷新失败。应关闭弹窗，重试仅读，不再提交创建。
  await page.route("**/catalog/knowledge/items**",route=>route.fulfill({
    status:503,contentType:"application/json",json:{error:{code:"TEMPORARY",message:"暂时无法读取"}}
  }),{times:1});
  await $("new-library").click();
  await $("kb-name").fill(name+"二次");
  await submit.click();
  await waitClosed();
  await $("kb-status").filter({hasText:"已保存，列表刷新失败"}).waitFor();
  await page.getByRole("button",{name:"重试",exact:true}).click();
  await page.locator("#libraries .kb-name").filter({hasText:name+"二次"}).waitFor();
  assert.equal(trace.create.length,3);
  assert.notEqual(trace.create[0].key,trace.create[2].key);

  await page.goto(base+"apis.html");
  await $("api-list").getByText("桌面状态核验",{exact:true}).first().click();
  await page.getByRole("button",{name:"验证与引用"}).click();
  const result=page.locator(".ri-evidence").first();
  await result.filter({hasText:"HTTP 200 · API_OUTPUT_TYPE"}).waitFor();
  assert.match(await result.innerText(),/同修订上次成功/);
  await checkFit();
  assert.deepEqual(errors,[]);
  await ctx.close();
  return {width,height,colorScheme,retries:2,receipts:2,kept:trial.hits.length,errors};
}

(async()=>{
  const meta=await scope.fixture(process.argv[2],"phase1-resources");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try {
    for(const [w,h] of [[1280,800],[1920,1080]])for(const mode of ["light","dark"])
      console.log(JSON.stringify(await checkDesktop(browser,meta,w,h,mode)));
  } finally {
    await browser.close();
  }
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
