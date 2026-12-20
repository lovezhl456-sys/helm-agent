"use strict";
// 只访问本脚本启动的临时工作区。旧版、拒绝和断网仅拦截健康检查，新版请求走真实测试服务。
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {createInterface} = require("node:readline");
const path = require("node:path");
const {chromium} = require("playwright");

const legacy = {status:"ready",apiVersion:"v1",engineVersion:"v1.0",implementation:"java-spring-boot",models:[]};
const cases = {
  legacy:[200,legacy],
  protected:[200,{status:"protected",readReady:true,capabilities:{team:true}}],
  expired:[401,{error:{code:"TEAM_LOGIN"}}],
  denied:[403,{error:{code:"TEAM_DENIED"}}],
  maintenance:[503,{status:"unavailable"}],
  incomplete:[200,{...legacy,readReady:true,writeReady:true}],
  unknown:[200,{status:"ready",capabilities:{}}],
  offline:null
};

async function check(browser, port) {
  assert(Number.isInteger(port)&&port>0&&port!==8080&&port!==8794);
  const origin="http://127.0.0.1:"+port, base=origin+"/practice/model-ui/";
  const page=await browser.newPage();
  page.setDefaultTimeout(5000);
  const calls=[],errors=[],badAssets=[];
  let mode="legacy";
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400&&!r.url().includes("/api/"))badAssets.push(r.url());});
  await page.route("**/*",async route=>{
    const url=new URL(route.request().url());
    if(url.origin!==origin)return route.abort();
    if(!url.pathname.startsWith("/api/model-ui/v1/"))return route.continue();
    const resource=url.pathname.slice("/api/model-ui/v1".length);
    calls.push(resource);
    if(resource!=="/health"||mode==="modern")return route.continue();
    if(mode==="offline")return route.abort("internetdisconnected");
    const [status,json]=cases[mode];
    await route.fulfill({status,json});
  });
  async function open(screen,condition){
    calls.length=0;
    await page.goto(base+screen);
    await page.locator(condition).waitFor();
    assert.equal(await page.locator(".helm-nav .hn-group").count(),7);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    if(mode!=="modern")assert.deepEqual(calls,["/health"]);
  }
  const assets=new Set();
  const kinds=["agents","workflows","knowledge","functions"];
  let desktops=0;
  for(const [width,height] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme:theme});
    const kind=kinds[desktops++];
    for(const screen of ["overview.html","resources.html?kind="+kind]){
      await open(screen,"#legacy");
      assert.ok((await page.locator("#legacy").innerText()).includes("升级"));
      assert.equal(await page.locator("html").getAttribute("data-theme"),theme);
      if(screen.startsWith("resources")){
        const next=base+kind+".html";
        assert.equal(await page.locator("#legacy-manage").evaluate(a=>a.href),next);
        assert.equal(await page.locator("#legacy .is-selected").evaluate(a=>a.href),next);
      }
      const links=await page.locator("#legacy nav a").evaluateAll(nodes=>nodes.map(a=>a.href));
      for(const href of links)assets.add(href);
      assert.equal(new Set(links).size,screen.startsWith("resources")?6:8);
      await page.locator("#legacy nav a").first().focus();
      await page.keyboard.press("Tab");
      assert.equal(await page.evaluate(()=>document.activeElement.href),links[1]);
      if(process.env.HELM_SCREENSHOTS)await page.screenshot({path:path.join(process.env.HELM_SCREENSHOTS,
        screen.split(".")[0]+"-"+width+"-"+theme+".png")});
    }
  }
  for(const href of assets){
    assert.ok(href.startsWith(base));
    const response=await page.request.get(href);
    assert.equal(response.status(),200);
    assert.ok(response.headers()["content-type"].startsWith("text/html"));
  }
  for(const key of Object.keys(cases).filter(k=>k!=="legacy")){
    mode=key;
    for(const view of ["overview.html","resources.html?kind=knowledge"]){
      await open(view,"#entry-state button");
      assert.equal(await page.locator("#legacy").isVisible(),false);
      assert.equal(await page.locator("#directory-app").isVisible(),false);
      const login=page.locator('#entry-state a[href="./team.html"]');
      assert.equal(await login.count(),["protected","expired"].includes(key)?1:0);
      if(await login.count())assert.equal(await login.getAttribute("target"),"_blank");
      if(key==="protected"&&process.env.HELM_SCREENSHOTS)
        await page.screenshot({path:path.join(process.env.HELM_SCREENSHOTS,view.split(".")[0]+"-protected.png")});
    }
  }
  mode="modern";calls.length=0;
  await page.locator("#entry-state button").click();
  await page.locator("#total").filter({hasText:"共 "}).waitFor();
  assert.equal(calls[0],"/health");
  assert.ok(calls.includes("/catalog/knowledge/items")&&calls.includes("/catalog/knowledge/scenes"));
  assert.equal(await page.locator("#legacy").count(),0);
  await open("overview.html","#board");
  assert.equal(calls[0],"/health");
  assert.ok(calls.includes("/overview")&&calls.includes("/catalog/agents/items"));
  mode="legacy";
  await open("resources.html?kind=workflows","#legacy");
  mode="modern";
  await page.locator("#legacy-check").click();
  await page.locator("#total").filter({hasText:"共 "}).waitFor();
  assert.ok(calls.includes("/catalog/workflows/items"));
  assert.equal(await page.locator("#type").isVisible(),true);
  assert.deepEqual(errors,[]);assert.deepEqual(badAssets,[]);
  await page.close();
  console.log(JSON.stringify({desktops,legacyScreens:9,managementLinks:assets.size,blockedScreens:14,modernScreens:3}));
}

(async()=>{
  const child=spawn("python3",["-B","-m", "tests.support.desktop.browser_fixture","deploy/java-test-service.sh"],
    {cwd:path.resolve(__dirname,"../../.."),stdio:["ignore","pipe","inherit"]});
  const lines=createInterface({input:child.stdout});
  let browser;
  try{
    const [line]=await Promise.race([once(lines,"line"),once(child,"exit").then(()=>{throw Error("隔离服务启动失败");})]);
    browser=await chromium.launch({headless:true,executablePath:process.env.HELM_TEST_CHROMIUM||undefined});
    await check(browser,JSON.parse(line).port);
  }finally{
    if(browser)await browser.close();
    if(child.exitCode===null){const ended=once(child,"exit");child.kill("SIGTERM");await ended;}
    lines.close();
  }
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
