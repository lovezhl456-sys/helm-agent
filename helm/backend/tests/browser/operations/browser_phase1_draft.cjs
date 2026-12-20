"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const scope=require("../support/browser_fixture_scope.cjs");
const [base,agent]=process.argv.slice(2);
(async()=>{
  const meta=await scope.fixture(base,"phase1-draft");
  assert.equal(agent,meta.agent);
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [width,height,colorScheme] of [[1280,800,"light"],[1920,1080,"dark"]]){
      const errors=[];
      const ctx=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
      const page=await ctx.newPage();
      page.setDefaultTimeout(10000);
      page.on("pageerror",e=>errors.push(e.message));
      page.on("response",r=>{if(r.status()>=400)errors.push([new URL(r.url()).pathname,r.status()]);});
      const button=name=>page.getByRole("button",{name,exact:true});
      const url=base+"/practice/model-ui/quality.html?agent="+agent+"&view=traffic&releases=1";
      await page.goto(url);
      await page.locator('#q-main[data-ready="traffic"]').waitFor();
      await button("从草稿创建候选").press("Enter");
      const fields=page.locator("#q-fields");
      assert.match(await fields.innerText(),/人设/);
      assert.match(await fields.innerText(),/知识库/);
      await fields.locator("textarea").fill("隔离草稿回归");
      const ready=page.waitForResponse(r=>r.url().endsWith("/draft-candidates")&&r.request().method()==="POST");
      await button("创建候选").click();
      const c=await (await ready).json();
      assert.ok(c.candidateId);
      await page.locator('#q-main[data-ready="repairs"]').waitFor();
      await page.reload();
      const jump=page.getByRole("link",{name:"新建回归",exact:true});
      await jump.waitFor();
      assert.match(await page.locator("#q-main").innerText(),/已保存草稿/);
      await jump.click();
      for(const node of ["answer","recall"]){
        const control=page.locator(".q-node[data-node-id="+node+"] input");
        await control.waitFor();
        assert(await control.isChecked()&&await control.isDisabled());
      }
      await button("选中本页").click();
      const done=page.waitForResponse(r=>r.url().endsWith("/replays")&&r.request().method()==="POST");
      await button("开始回归").click();
      const batch=await (await done).json();
      assert.equal(batch.candidateId,c.candidateId);
      await page.getByRole("heading",{name:"回归报告",exact:true}).waitFor();
      await page.getByRole("link",{name:"查看准入",exact:true}).waitFor({timeout:30000});
      await page.getByRole("link",{name:"对照两版",exact:true}).click();
      await page.waitForFunction(()=>document.querySelectorAll(".q-reply").length===2);
      assert.deepEqual(await page.locator(".q-reply").allTextContents(),["旧发布结果","新画布结果"]);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
      assert.deepEqual(errors,[]);
      await ctx.close();
      console.log("R08 草稿、刷新读回、强制重跑、双侧答复通过",width,height,colorScheme);
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
