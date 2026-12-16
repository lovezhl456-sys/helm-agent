"use strict";
const {chromium}=require("playwright"),assert=require("node:assert/strict"),path=require("node:path");
(async()=>{
  const base=new URL(process.argv[2]);
  assert.equal(base.hostname,"127.0.0.1");
  assert.ok(base.port&& !["8080","18080"].includes(base.port));
  const root=base.origin+"/practice/model-ui/";
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      const context=await browser.newContext({viewport:{width,height},colorScheme});
      const meta=await (await context.request.get(base.origin+"/fixture/quality")).json();
      assert.equal(meta.fixture,"helm-ops-016");
      const page=await context.newPage(),errors=[];
      page.setDefaultTimeout(10000);
      page.on("pageerror",e=>errors.push(e.message));
      page.on("console",m=>{if(m.type()==="error")errors.push(m.text());});
      page.on("response",r=>{if(r.status()>=400)errors.push([r.status(),r.url()]);});
      page.on("requestfailed",r=>{if(!r.failure()?.errorText.includes("ABORTED"))errors.push(r.url());});
      const $=s=>page.locator(s);
      await page.goto(root+"logs.html");
      const menu=page.getByRole("button",{name:"运行监控菜单"});
      await menu.focus();
      await page.keyboard.press("ArrowDown");
      assert.equal(await page.evaluate(()=>document.activeElement.textContent),"运行状态");
      await page.keyboard.press("Enter");
      await $("#status-board").waitFor();
      assert.equal(await $("html").getAttribute("data-theme"),colorScheme);
      assert.equal(await $("#stats>div").count(),6);
      assert.ok((await $("#queues").innerText()).includes("待审批"));
      assert.ok((await $("#timings tbody tr").count())>=6);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      assert.equal(await $("#problem:visible").count(),0);
      if(process.env.HELM_UI_PROOFS)await page.screenshot({fullPage:true,path:path.join(process.env.HELM_UI_PROOFS,"operations-"+width+"-"+colorScheme+".png")});
      await $("#interval").selectOption("15");
      await $("#interval").selectOption("0");
      await Promise.all([page.waitForResponse(r=>r.url().endsWith("/operations")),$("#refresh").click()]);
      await $("#warnings a[href='#waiting']").click();
      await $("#admission a").waitFor();
      await $(".theme-button").click();
      assert.notEqual(await $("html").getAttribute("data-theme"),colorScheme);
      await $("#admission a").click();
      await page.waitForURL("**/logs.html?runId="+meta.runId);
      await page.getByText("请求 ID "+meta.runId,{exact:true}).first().waitFor();
      await page.goBack();
      await $("#status-board").waitFor();
      assert.deepEqual(errors,[]);
      // 人为断网和权限收回。临时断网保留带提示的旧值，失去权限后必须立即清屏。
      if(width===1280&&colorScheme==="light"){
        const url="**/api/model-ui/v1/operations";
        await page.route(url,async route=>{
          const data=await (await route.fetch()).json();
          Object.assign(data.dependencies,{inputSources:0,activeExperiments:1,experiment:{agentId:"test-agent",experimentId:"test-experiment"}});
          await route.fulfill({json:data});
        },{times:1});
        await $("#refresh").click();
        const target=page.locator("#warnings").getByRole("link",{name:"查看实验",exact:true});
        await target.waitFor();
        assert.equal(await target.getAttribute("href"),"./quality.html?agent=test-agent&view=experiments&experimentId=test-experiment");
        await page.route("**/api/model-ui/v1/operations",route=>route.fulfill({status:503,json:{error:{message:"暂不可用"}}}),{times:1});
        await $("#refresh").click();
        await $("#status-board[data-stale]").waitFor();
        assert.match(await $("#problem").innerText(),/上次/);
        await page.route("**/api/model-ui/v1/operations",route=>route.fulfill({status:403,json:{error:{message:"禁止访问"}}}),{times:1});
        await $("#refresh").click();
        await $("#status-board").waitFor({state:"hidden"});
        assert.match(await $("#problem").innerText(),/管理权限/);
        await $("#refresh").click();
        await $("#status-board").waitFor();
      }
      console.log(width,colorScheme,"菜单、主题、刷新、等待详情、原始请求、返回均通过");
      await context.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
