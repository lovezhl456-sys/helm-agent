"use strict";
// 真写入后阻断首个回执，确保重试不会复制业务对象。
const assert=require("node:assert/strict");
const path=require("node:path");
const fs=require("node:fs");
const {chromium}=require("playwright");
const scope=require("../support/browser_fixture_scope.cjs");

async function visit(browser,meta,width,height,colorScheme){
  const ctx=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
  const p=await ctx.newPage(), $=selector=>p.locator(selector), errors=[];
  const root=meta.origin+"/practice/model-ui/agents.html", base=meta.origin+"/api/model-ui/v1";
  const api=async(suffix,options={})=>{
    const r=await scope.api(ctx.request,meta,base+suffix,{...options,headers:{Origin:meta.origin,"Idempotency-Key":crypto.randomUUID()}});
    assert.equal(r.ok(),true,suffix+" "+r.status());
    return r.json();
  };
  const key=width+"-"+colorScheme, title="核对退款 "+key;
  const capture=async label=>{
    const dir=process.env.QUALITY_SCREENSHOTS;
    if(!dir)return;
    fs.mkdirSync(dir,{recursive:true});
    await p.screenshot({path:path.join(dir,"agent-"+key+"-"+label+".png")});
  };
  const focus=id=>p.waitForFunction(id=>document.activeElement.id===id,id);
  const loaded=async()=>{await $("#chat-input:enabled").waitFor();await $("#new-session:enabled").waitFor();};
  p.setDefaultTimeout(9000);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("response",r=>{if(r.status()>=400&&!(r.status()===503&&r.url().includes("/catalog/knowledge/items?ids=")))errors.push(r.status()+" "+new URL(r.url()).pathname);});
  p.on("console",e=>{if(e.type()==="error"&&!/Failed to load resource.*(503|net::ERR_FAILED)/.test(e.text()))errors.push(e.text());});
  try{
    const lib=await api("/knowledge-bases",{method:"POST",data:{name:"手册 "+key}});
    // 页面已加载时，权限可能还未返回。先验证此时不能新建，再用同样的按键测试授权后的焦点。
    let resumeHealth;
    const healthGate=new Promise(resolve=>{resumeHealth=resolve;});
    const holdHealth=async route=>{await healthGate;return route.fallback();};
    await p.route(base+"/health",holdHealth);
    try{
      await p.goto(root);
      assert.equal(await $("#new-agent").isDisabled(),true);
      await $("#new-agent").press("Enter");
      assert.equal(await $("#agent-create").isVisible(),false);
    }finally{resumeHealth();}
    await $("#new-agent:enabled").waitFor();
    await p.unroute(base+"/health",holdHealth);
    assert.equal(await $("#agent-create").isVisible(),false);
    await $("#new-agent").press("Enter");await focus("create-name");
    let signal,release;
    const accepted=new Promise(done=>signal=done),delay=new Promise(done=>release=done);
    const hold=async route=>{
      if(route.request().method()!=="POST")return route.fallback();
      const response=await route.fetch({maxRedirects:0});
      signal(response.status());await delay;await route.fulfill({response});
    };
    await p.route(base+"/agents",hold);
    await $("#create-name").fill("先提交 "+key);
    await $("#commit-create").press("Enter");assert.equal(await accepted,201);
    assert.equal(await $("#commit-create").isDisabled(),true);
    assert.equal(await $("#create-name").isEditable(),false);
    await p.keyboard.press("Escape");await $("#agent-create").waitFor({state:"hidden"});
    await $("#new-agent").click();await $("#create-name").fill(title);
    const refresh=p.waitForResponse(r=>r.url().includes("/catalog/agents/items?"));
    release();await refresh;
    await $(".ag-card strong").filter({hasText:"先提交 "+key}).waitFor({state:"attached"});
    assert.equal(await $("#create-name").inputValue(),title);
    assert.equal(await $("#agent-create").isVisible(),true);
    assert.equal(await $("#commit-create").isEnabled(),true);
    await p.unroute(base+"/agents",hold);
    await $("#commit-create").click();await p.waitForURL(/&session=/);await loaded();
    assert.equal(await $("html").getAttribute("data-theme"),colorScheme);
    assert.equal(await $("#ag-name").inputValue(),title);
    const agent="/agents/"+new URL(p.url()).searchParams.get("agent"), sessions=agent+"/sessions";
    const old=await $("#session-picker").inputValue(), ids=[];
    await $("#chat-input").fill("   ");await $("#send-turn").click();
    await focus("chat-input");assert.match(await $("#chat-status").innerText(),/请输入调试消息/);
    assert.equal((await api(sessions+"/"+old)).turns.length,0);
    await $("#chat-input").fill("老会话未发送草稿");
    const lose=async route=>{
      if(route.request().method()!=="POST")return route.fallback();
      ids.push(route.request().postDataJSON().id);
      const response=await route.fetch({maxRedirects:0});
      assert.equal(response.status(),201);
      if(ids.length===1)return route.abort("failed");
      await route.fulfill({response});
    };
    await p.route(base+sessions,lose);
    await $("#new-session").click();await $("#chat-status").filter({hasText:"重试新会话"}).waitFor();await loaded();
    assert.equal((await api(sessions)).items.length,2);
    assert.equal(await $("#chat-input").inputValue(),"老会话未发送草稿");
    await $("#new-session").press("Enter");await loaded();
    assert.deepEqual(ids,[ids[0],ids[0]]);
    assert.equal(await $("#session-picker").inputValue(),ids[0]);
    assert.equal((await api(sessions)).items.length,2);
    await $("#new-session").click();await loaded();
    assert.notEqual(ids[2],ids[1]);assert.equal((await api(sessions)).items.length,3);
    await p.unroute(base+sessions,lose);
    await $("#session-picker").selectOption(old);await loaded();
    assert.equal(await $("#chat-input").inputValue(),"老会话未发送草稿");
    const leave=p.waitForEvent("dialog");
    const move=$(".ag-title-group a").click({noWaitAfter:true});
    const dialog=await leave;assert.equal(dialog.type(),"beforeunload");await dialog.dismiss();await move;
    assert.equal(await $("#chat-input").inputValue(),"老会话未发送草稿");
    const turnURL=base+sessions+"/"+old+"/turns",turnKeys=[],runs=[];
    const dropTurn=async route=>{
      turnKeys.push(route.request().postDataJSON().id);
      const response=await route.fetch({maxRedirects:0});
      runs.push((await response.json()).runId);
      if(turnKeys.length===1)return route.abort("failed");
      await route.fulfill({response});
    };
    await p.route(turnURL,dropTurn);
    await $("#chat-input").press("Control+Enter");await $("#chat-status").filter({hasText:"无法连接"}).waitFor();
    assert.equal(await $("#chat-input").inputValue(),"老会话未发送草稿");
    await $("#send-turn").click();
    await $(".ag-trace summary").filter({hasText:"生成完成"}).waitFor();
    assert.equal(turnKeys.length,2);assert.equal(turnKeys[0],turnKeys[1]);assert.ok(runs[0]);assert.equal(runs[0],runs[1]);
    assert.equal((await api(sessions+"/"+old)).turns.length,1);
    assert.equal(await $("#chat-input").inputValue(),"");
    await p.unroute(turnURL,dropTurn);
    await $("#chat-input").fill("保留待发消息");
    await $("#ag-name").fill("   ");await $("#save-agent").press("Enter");
    await focus("ag-name");assert.equal(await $("#ag-name").getAttribute("aria-invalid"),"true");
    assert.equal((await api(agent)).revision,1);
    await $("#ag-name").fill(title);await $("#persona-expand").press("Enter");
    await $("#ag-persona").fill("先核对申请编号。");
    await $("#persona-templates").press("Enter");await focus("persona-template-list");
    await $("#persona-template-apply").press("Tab");await focus("persona-template-close");
    await p.keyboard.press("Shift+Tab");await focus("persona-template-apply");
    await p.keyboard.press("Escape");await focus("persona-templates");
    await p.keyboard.press("Escape");await focus("persona-expand");
    assert.equal(await $("#ag-persona").inputValue(),"先核对申请编号。");
    await $("#ag-opening").fill("请提供退款申请编号。");
    await $('[aria-controls="library-section"]').click();
    const choose=$("#lib-choices select[aria-label='选择知识库']");
    await choose.selectOption(lib.id);
    const save=async()=>{
      await $("#save-agent").press("Enter");await $("#config-status").filter({hasText:"已保存配置"}).waitFor();
      await focus("save-agent");
    };
    await save();assert.equal((await api(agent)).revision,2);
    assert.equal(await $("#chat-input").inputValue(),"保留待发消息");
    await $("#chat-input").fill("");
    await p.reload();await loaded();
    assert.equal(await $("#ag-persona").inputValue(),"先核对申请编号。");
    assert.equal(await $("#ag-opening").inputValue(),"请提供退款申请编号。");
    await $('[aria-controls="library-section"]').press("Enter");
    const picked=$("#lib-choices .ag-selected"), query=$("#lib-choices input").first();
    await picked.locator(".ag-edit").waitFor();
    const url="**/catalog/knowledge/items?ids=*";
    const fail=r=>r.fulfill({status:503,json:{error:{code:"OFFLINE",message:"暂时无法读取。"}}});
    await p.route(url,fail);
    await query.fill("手册");await query.press("Enter");
    const retry=$("#lib-choices button").filter({hasText:"重试"});
    await retry.waitFor();
    assert.match(await picked.innerText(),/暂无法核对/);
    assert.doesNotMatch(await picked.innerText(),/已失效|手册/);
    assert.equal(await picked.locator(".ag-remove").isDisabled(),true);
    await capture("unavailable");await p.unroute(url,fail);await retry.press("Enter");
    await picked.locator(".ag-edit").waitFor();assert.match(await picked.innerText(),/手册/);
    assert.equal(await picked.locator(".ag-remove").isEnabled(),true);
    // 第一轮只有已绑定项，焦点回搜索。另有候选时可以直接从选择框继续。
    const next=await choose.isDisabled()?query:choose;
    assert.equal(await next.evaluate(n=>document.activeElement===n),true);
    assert.deepEqual((await api(agent)).config.libraries,[lib.id]);
    await capture("recovered");
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    assert.deepEqual(errors,[]);
    console.log(key,"延迟创建、重试会话、调试重发、草稿、键盘循环、焦点、绑定读回及 503 恢复通过");
  }finally{await ctx.close();}
}

(async()=>{
  const meta=await scope.fixture(process.argv[2],"agent-editor-recovery");
  const browser=await chromium.launch({headless:true,...process.env.CHROME?{executablePath:process.env.CHROME}:{}});
  try{
    for(const [w,h] of [[1280,800],[1920,1080]])
      for(const theme of ["light","dark"])await visit(browser,meta,w,h,theme);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
