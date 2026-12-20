"use strict";
// 每个回环站点只代理一位已登录的临时成员。只操作待办，实际审批和放行留给服务端用例。
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {chromium}=require("playwright");
const scope=require("../support/browser_fixture_scope.cjs");

async function visit(browser,members,width,height,colorScheme){
  const m=members[0],local=m.mode==="local",contexts=[],pages=[],errors=[];
  const key=[m.mode,width,colorScheme].join("-");
  const route="/api/model-ui/v1/overview/waiting/"+m.approval+"/owner";
  const row=page=>page.locator('[data-waiting-run="'+m.approval+'"]');
  const action=(page,verb)=>row(page).locator('[data-waiting-action="'+verb+'"]');
  const capture=async(page,label)=>{
    const dir=process.env.QUALITY_SCREENSHOTS;
    if(!dir)return;
    fs.mkdirSync(dir,{recursive:true});
    await page.screenshot({path:path.join(dir,"waiting-"+key+"-"+label+".png")});
  };
  async function ready(page){
    await page.locator('#board[aria-busy="false"] #waiting-runs').waitFor();
    assert.equal(await page.locator("html").getAttribute("data-theme"),colorScheme);
    assert.equal(await page.locator("#waiting-count").innerText(),local?"3":"2");
    assert.equal(await page.locator("#waiting-overdue").innerText(),local?"已超时 3 条":"已超时 2 条");
    assert.equal(await row(page).getAttribute("data-waiting-kind"),"approval");
    assert.equal(await page.locator('[data-waiting-run="'+m.pause+'"]').getAttribute("data-waiting-kind"),"breakpoint");
    assert.equal(await page.locator('[data-waiting-run="'+m.foreign+'"]').count(),local?1:0);
    assert.equal(await page.locator('[data-waiting-run="'+m.debug+'"]').count(),0);
    assert.equal(await page.evaluate(()=>[document.documentElement,document.querySelector("#waiting-list")]
      .some(n=>n.scrollWidth>n.clientWidth+1)),false);
  }
  async function write(page,verb,status=200,keyboard=false){
    const done=page.waitForResponse(r=>r.request().method()==="POST"&&new URL(r.url()).pathname===route);
    if(keyboard)await action(page,verb).press("Enter");else await action(page,verb).click();
    const result=await done;
    assert.equal(result.status(),status);
    const body=result.request().postDataJSON();
    assert.deepEqual(Object.keys(body).sort(),["action","eventSeq","revision"]);
    assert.equal(body.action,verb);
    if(status===200){
      await action(page,verb==="claim"?"release":"claim").waitFor();
      await page.locator('#waiting-feedback[data-problem="false"]:visible').waitFor();
    }
    return body;
  }
  async function reload(page){
    const got=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/model-ui/v1/overview");
    await page.locator("#waiting-reload").press("Enter");
    assert.equal((await got).status(),200);
    await ready(page);
  }
  try{
    for(const member of members){
      const ctx=await scope.context(browser,member,{viewport:{width,height},colorScheme});
      contexts.push(ctx);
      const page=await ctx.newPage();
      pages.push(page);
      page.setDefaultTimeout(9500);
      page.on("pageerror",error=>errors.push(error.message));
      page.on("response",response=>{
        const p=new URL(response.url()).pathname;
        if(response.status()>=400&&!(response.status()===409&&p===route))errors.push([p,response.status()]);
        if(response.request().method()!=="GET"&&p!==route)errors.push(["意外写入",p]);
      });
      page.on("console",message=>{
        if(message.type()==="error"&&!/Failed to load resource.*409/.test(message.text()))errors.push(message.text());
      });
      const root=member.origin+"/practice/model-ui/";
      if(local){
        await page.goto(root+"operations.html");
        const link=page.locator("#operations-waiting");
        await link.waitFor();
        assert.match(await link.innerText(),/线上待处理.*3/);
        await link.press("Enter");
      }else await page.goto(root+"overview.html#waiting-runs");
      await ready(page);
      assert.equal(new URL(page.url()).hash,"#waiting-runs");
    }
    const [a,b]=pages;
    if(local){
      assert.equal(await a.locator("[data-waiting-action]").count(),0);
      assert.match(await row(a).innerText(),/本机操作者/);
      await capture(a,"queue");
    }else{
      // 两页持有同一修订。暂停乙的真实请求至甲已落库，再让乙收到服务端 409。
      let sent,resume;
      const started=new Promise(resolve=>{sent=resolve;}),gate=new Promise(resolve=>{resume=resolve;});
      await b.route(members[1].origin+route,async request=>{sent();await gate;await request.continue();},{times:1});
      const delayed=write(b,"claim",409);
      let won;
      try{
        await Promise.race([started,delayed]);
        won=await write(a,"claim",200,true);
      }finally{resume();}
      assert.deepEqual(await delayed,won);
      assert.match(await row(a).innerText(),/值班甲/);
      await b.locator('#waiting-feedback[data-problem="true"]').filter({hasText:"重新读取"}).waitFor();
      assert.equal(await action(b,"claim").getAttribute("aria-disabled"),"true");
      await capture(b,"conflict");
      await reload(b);
      await row(b).filter({hasText:"值班甲"}).waitFor();
      assert.equal(await row(b).locator("[data-waiting-action]").count(),0);
      await write(a,"release");
      await reload(b);
      await write(b,"claim",200,true);
      assert.match(await row(b).innerText(),/值班乙/);
      await capture(b,"claimed");
      await write(b,"release");
      assert.match(await row(b).innerText(),/未认领/);
      await reload(a);
    }
    const request=row(a).locator("[data-waiting-request]");
    assert.equal(await request.innerText(),m.approval);
    await request.click();
    await a.locator("#trace-content").waitFor();
    assert.equal(new URL(a.url()).searchParams.get("runId"),m.approval);
    assert((await a.locator("#trace-meta").innerText()).includes(m.approval));
    await a.goBack();
    await ready(a);
    await a.waitForFunction(id=>document.activeElement?.dataset.waitingRequest===id,m.approval);
    assert.deepEqual(errors,[]);
    console.log(key,"超时、原请求往返和焦点通过",local?"本机只读":"双成员认领冲突、重读和退回通过");
  }catch(error){
    for(const [i,page] of pages.entries())await capture(page,"failure-"+i);
    throw Error([key,...errors,error.stack].join("\n"));
  }finally{await Promise.all(contexts.map(ctx=>ctx.close()));}
}

(async()=>{
  const sites=await Promise.all(process.argv.slice(2).map(url=>scope.fixture(url,"phase1-waiting")));
  assert(["team","local"].includes(sites[0].mode));
  assert.equal(sites.length,sites[0].mode==="local"?1:2);
  assert.equal(new Set(sites.map(s=>s.origin)).size,sites.length);
  assert(sites.every(s=>s.approval===sites[0].approval&&s.agentId===sites[0].agentId));
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [w,h] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"])
      await visit(browser,sites,w,h,theme);
  }finally{await browser.close();}
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
