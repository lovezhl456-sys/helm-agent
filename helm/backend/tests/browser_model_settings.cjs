"use strict";
// model_settings.py --browser 创建临时服务，所有模型仅编辑配置，无线上调用。
const assert=require("node:assert/strict");
const {randomUUID}=require("node:crypto");
const {chromium}=require("playwright");
const scope=require("./browser_fixture_scope.cjs");

async function exercise(browser,meta,viewport,colorScheme){
  const ctx=await scope.context(browser,meta,{viewport,colorScheme});
  try{
    const page=await ctx.newPage(),$=s=>page.locator(s);
    const href=meta.origin+"/practice/model-ui/models.html",seen=[],issues=[],key=randomUUID();
    const open=$('[data-provider="qwen"]'),save=$("#model-save"),editor=$("#model-editor");
    const focus=s=>page.waitForFunction(s=>document.activeElement?.matches(s),s);
    const attempt=async()=>{
      const response=page.waitForResponse(r=>r.request().method()==="PUT");
      await save.click();
      const result=await response;
      assert.equal(result.status(),200);
      assert(!(await result.text()).includes(key));
      const req=result.request().postDataJSON();
      assert.equal(req.provider,"qwen");
      await editor.waitFor({state:"hidden"});await focus('[data-provider="qwen"]');
      return req;
    };
    async function secretAbsent(){
      assert(await page.evaluate(k=>![document.documentElement.outerHTML,JSON.stringify(localStorage),
        JSON.stringify(sessionStorage),location.href,document.querySelector("#model-key").value].some(s=>s.includes(k)),key));
    }
    async function fits(){
      assert(await page.evaluate(()=>{
        const d=document.querySelector("#model-editor");
        return document.documentElement.scrollWidth<=innerWidth && (!d.open ||
          (d.scrollWidth<=d.clientWidth+1&&d.scrollHeight<=d.clientHeight+1&&d.getBoundingClientRect().bottom<=innerHeight));
      }),"页面或弹窗存在横向溢出或按钮被裁切");
    }
    page.setDefaultTimeout(8000);
    page.on("pageerror",e=>issues.push(e.name));
    page.on("console",msg=>{if(msg.type()==="error")issues.push("浏览器错误");});
    page.on("response",r=>{if(r.status()>=400)issues.push(r.status());});
    page.on("request",r=>{if(r.method()!=="GET")seen.push([r.method(),new URL(r.url()).pathname]);});
    await page.goto(href);await open.waitFor();
    assert.equal(await page.locator("html").getAttribute("data-theme"),colorScheme);
    assert.equal(await $("#model-providers button").count(),3);
    await fits();
    await open.press("Enter");await focus("#model-names");await fits();
    await page.keyboard.press("Shift+Tab");await focus("#model-save");
    await page.keyboard.press("Tab");await focus("#model-names");
    await $("#model-key").fill(key);await page.keyboard.press("Escape");await focus('[data-provider="qwen"]');
    await secretAbsent();
    assert.equal(seen.length,0);
    await open.click();
    const initial=await $("#model-default").inputValue();
    assert.match(initial,/^deepseek\//);
    await $("#model-names").fill("sample-chat\nsample-chat");await save.click();
    await focus("#model-names");assert.match(await $("#model-field-error").innerText(),/重复/);
    await $("#model-names").fill("sample-chat\nsample-long");
    await $("#model-default").selectOption("qwen/sample-chat");
    await $("#model-stream").check();
    assert.equal(await $("#model-verify").isChecked(),false);
    assert.match(await $("#model-verify-hint").innerText(),/可能计费/);
    await $("#model-verify").check();
    assert.equal(await $("#model-key").getAttribute("type"),"password");
    await $("#model-key").fill(key);
    const patch=await attempt();
    assert(patch.apiKey===key&&patch.streamTools&&patch.verifyTextTools);
    assert.deepEqual(patch.models,["sample-chat","sample-long"]);
    assert.equal(patch.defaultModel,"qwen/sample-chat");
    await secretAbsent();
    await page.reload();await open.waitFor();
    // 模型配置必须能被实际画布选到。只更改本页的浏览器草稿，不提交工作流和模型请求。
    await page.goto(meta.origin+"/practice/model-ui/?draft=1");
    const llm=$('#stage .wf-node[data-id="model"]');
    await llm.click();
    assert.match(await $("#llm-model option").first().textContent(),/qwen\/sample-chat/);
    await $("#llm-model").selectOption("qwen/sample-long");
    await page.reload();await llm.click();
    assert.equal(await $("#llm-model").inputValue(),"qwen/sample-long");
    await $("#close-panel").click();await $("#open-generate").click();
    await $("#generate-submit:enabled").waitFor();
    assert.equal(await $("#generate-model").inputValue(),"qwen/sample-chat");
    await page.keyboard.press("Escape");
    await $(".app-bar .brand").click();
    await page.getByRole("button",{name:"资源中心菜单"}).click();
    await page.locator(".hn-dropdown:visible").getByRole("link",{name:"模型配置"}).click();
    await open.waitFor();
    assert.equal(await $(".model-verify-on").count(),1);
    await $("#model-search").fill("千问");assert.equal(await $(".ri-model").count(),2);
    await $(".ri-model").filter({hasText:"sample-chat"}).filter({hasText:"默认"}).waitFor();
    await $(".ri-model .ri-mount button").first().waitFor();await fits();
    await open.click();await secretAbsent();
    assert.equal(await $("#model-key-action").inputValue(),"keep");
    assert(await $("#model-key").isHidden());
    assert(await $("#model-stream").isChecked());
    assert(await $("#model-verify").isChecked());
    await $("#model-stream").uncheck();
    const unchanged=await attempt();
    assert(!("apiKey" in unchanged)&&!("clearKey" in unchanged));
    assert(!unchanged.streamTools&&unchanged.verifyTextTools);
    await open.click();
    assert.equal(await $("#model-key-action").inputValue(),"keep");
    assert(await $("#model-verify").isChecked());
    await $("#model-verify").uncheck();
    await $("#model-names").fill("");await save.click();await focus("#model-default");
    await $("#model-default").selectOption(initial);
    await $("#model-key-action").selectOption("clear");
    await save.click();await focus("#model-confirm");await fits();
    await $("#model-confirm").check();
    const cleared=await attempt();
    assert(cleared.clearKey&&!("apiKey" in cleared));
    assert.equal(cleared.verifyTextTools,false);
    assert.equal(await $(".model-verify-on").count(),0);
    assert.equal(cleared.defaultModel,initial);
    assert.equal(await $(".ri-model").count(),0);
    await $("#model-info button").click();await focus("#model-search");
    assert.deepEqual(seen,Array(3).fill(["PUT","/api/model-ui/v1/model-settings"]));
    assert.deepEqual(issues,[]);
    console.log(viewport.width,colorScheme,"模型列表、密钥、默认模型、画布选择、SSE 与工具复核读回通过");
  }finally{await ctx.close();}
}

async function protections(browser,meta){
  const ctx=await scope.context(browser,meta);
  try{
    const p=await ctx.newPage(),$=s=>p.locator(s);
    p.setDefaultTimeout(8000);
    const href=meta.origin+"/practice/model-ui/models.html";
    let mode="legacy",reads=0,writes=0;
    await p.route("**/api/model-ui/v1/health",route=>route.fulfill({json:{
      models:[{id:"deepseek/initial",configured:true}],
      capabilities:mode==="legacy"?{}:{modelSettings:mode!=="viewer"}
    }}));
    await p.route("**/api/model-ui/v1/model-settings",route=>{
      if(route.request().method()==="PUT"){
        writes++;
        return route.fulfill({status:409,json:{error:{code:"MODEL_SETTINGS_CONFLICT"}}});
      }
      reads++;
      return route.fulfill({json:{revision:"A",readOnlyReason:mode==="mounted"?"文件只读":null,
        defaultModel:"deepseek/initial",providers:[{provider:"deepseek",models:["initial"],
          keySource:"environment",configured:true,streamTools:false,endpointHost:"example.invalid"}]}});
    });
    for(mode of ["legacy","viewer","mounted"]){
      await p.goto(href);await $(".ri-model").waitFor();await $("#model-notice").waitFor();
      assert.equal(await $("#model-providers button").count(),0);
    }
    assert.equal(reads,1);
    mode="env";await p.goto(href);
    await $("#model-providers button").click();
    assert(await $("#model-verify").isHidden());
    assert(await $("#model-key-action").isDisabled());assert(await $("#model-key").isHidden());
    await $("#model-stream").check();await $("#model-save").click();
    await $("#model-reload").waitFor();assert(await $("#model-save").isHidden());
    assert(await $("#model-stream").isDisabled());
    await $("#model-reload").click();await $("#model-providers button").click();
    assert.equal(await $("#model-stream").isChecked(),false);assert.equal(writes,1);
    console.log("旧版、权限、只读挂载、环境变量及并发冲突保护通过");
  }finally{await ctx.close();}
}

(async()=>{
  const meta=await scope.fixture(process.argv[2],"model-settings");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const scheme of ["light","dark"])
      await exercise(browser,meta,{width,height},scheme);
    await protections(browser,meta);
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
