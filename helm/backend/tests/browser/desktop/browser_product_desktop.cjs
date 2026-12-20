"use strict";
// 管理台从真实入口操作。大目录及两名成员均由 product_desktop.py 隔离创建。
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");
const [, , origin, mode, profiles] = process.argv;
const launch = {headless:true, executablePath:process.env.CHROME};
const viewports = [[1280,800],[1920,1080]].flatMap(([width,height]) =>
  ["light","dark"].map(colorScheme=>({viewport:{width,height}, colorScheme})));
const focus = locator => locator.evaluate(el=>el===document.activeElement);
const visibleFocus = locator => locator.evaluate(el=>{
  const rect=el.getBoundingClientRect(),style=getComputedStyle(el);
  const hit=document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2);
  return el===document.activeElement && el.contains(hit) && style.outlineStyle!=="none";
});
const active = (p,selector) => p.waitForFunction(s=>document.activeElement?.matches(s),selector);
const once = () => {
  let resolve;
  const promise = new Promise(r=>resolve=r);
  return {promise,resolve};
};
const loaded = async (page,n) => {
  await page.waitForFunction(n=>document.querySelectorAll("#workflow-list [data-catalog-id]").length===n &&
    !document.querySelector("#workflow-list").inert && document.querySelector(".dir-status").textContent.includes("项"),n);
};

async function workflowNavigation(p,ctx,base) {
  const $=s=>p.locator(s);
  const url=base+"workflows.html?type=ordinary&sort=name&q=工作流&size=20&page=501";
  await p.goto(url);
  await loaded(p,20);
  const title=$(".wf-title").first(), id=await title.getAttribute("data-catalog-id");
  assert.equal(await title.innerText(),"工作流10001");
  const copy=await ctx.newPage();
  await copy.goto(p.url());
  await loaded(copy,20);
  for(const tab of [p,copy]){
    assert.equal(await tab.locator(".wf-title").first().getAttribute("data-catalog-id"),id);
    assert.equal(await tab.locator("#workflow-type-filter").inputValue(),"ordinary");
    assert.equal(await tab.getByLabel("列表排序").inputValue(),"name");
    assert.equal(await tab.getByLabel("列表页码").inputValue(),"501");
  }
  await copy.close();
  await p.reload();await loaded(p,20);
  await title.press("Enter");
  await p.waitForURL(u=>u.searchParams.get("workflow")===id);
  await $("#stage .wf-node").first().waitFor();
  await p.goBack();await loaded(p,20);await active(p,".wf-title");
  assert(await focus(title));
  await p.goForward();await p.waitForURL(u=>u.searchParams.get("workflow")===id);
  await p.goBack();await loaded(p,20);
  assert.equal(await title.innerText(),"工作流10001");
  const onPage=number=>p.waitForFunction(n=>document.querySelector(".dir-pager input").value===String(n),number);
  const next=p.getByRole("button",{name:"下一页",exact:true});
  await next.press("Enter");await onPage(502);
  assert(await visibleFocus(next));
  await p.getByRole("button",{name:"末页",exact:true}).press("Enter");
  await onPage(602);await active(p,".dir-pager input");
  assert.equal(await $(".wf-title").count(),17);
  await p.goto(base+"workflows.html?page=-3&size=-6&sort=missing&type=missing");
  await loaded(p,50);await onPage(1);
  const query=new URL(p.url()).searchParams;
  for(const key of ["page","size","sort","type"])assert(!query.has(key),key);
  await p.keyboard.press("/");assert(await focus($("#workflow-q")));
  await $("#workflow-q").fill("工作流000");
  await $("#workflow-q").press("Enter");
  await $(".dir-status").filter({hasText:"共 99 项"}).waitFor();
  await p.getByLabel("列表排序").selectOption("name");
  await loaded(p,50);
  const switchMode=kind=>$('#workflow-views button[data-view="'+kind+'"]').click();
  await switchMode("preview");
  const choice=$(".wf-entry").nth(3),selected=await choice.getAttribute("data-catalog-id");
  await choice.click();
  for(const kind of ["cards","table","preview"]){
    await switchMode(kind);
    const same=$('[data-catalog-id="'+selected+'"]');
    assert(await same.isVisible(),kind);
    assert((await same.innerText()).includes("工作流00004"));
  }
  await p.getByLabel("列表排序").selectOption("id");await loaded(p,50);
  assert.equal(await $(".wf-entry[aria-pressed=true]").getAttribute("data-catalog-id"),selected);
  assert.equal(await $(".wf-detail").getAttribute("data-workflow-id"),selected);
  await p.getByRole("button",{name:"下一页",exact:true}).click();await onPage(2);
  await $(".wf-entry").nth(3).click();
  await p.getByLabel("列表排序").selectOption("name");await onPage(1);
  await $(".wf-detail [role=status]").filter({hasText:"不在本页"}).waitFor();
  assert.equal(await $(".wf-detail a,.wf-detail button,.wf-entry[aria-pressed=true]").count(),0);
  await $(".wf-entry").first().press("Enter");
  assert.equal(await $(".wf-detail h3").innerText(),"工作流00001");
  await switchMode("table");
  await title.focus();
  for(const key of ["Tab","Shift+Tab"]){
    for(let i=0;i<65;i++){
      await p.keyboard.press(key);
      assert(await visibleFocus($(":focus")),key+" "+i);
    }
  }
}

async function directoryFeedback(p,base,checkTimeout) {
  const endpoint="/api/model-ui/v1/catalog/workflows/items";
  const initial=p.waitForResponse(r=>new URL(r.url()).pathname===endpoint);
  await p.goto(base+"workflows.html?type=ordinary&sort=name&q=工作流000");
  await loaded(p,50);
  const body=await (await initial).text();
  // 同一份真实目录响应，只控制交付时机。记录每一次状态变化，防止漏掉一闪而过的旧提示。
  const result=await p.evaluate(async ({endpoint,body,checkTimeout})=>{
    const input=document.querySelector("#workflow-q"),stat=document.querySelector(".dir-status"),
      list=document.querySelector("#workflow-list"),jump=document.querySelector(".dir-pager input");
    const fetch=window.fetch,states=[];
    let hold=false,aborts=0,reply;
    const watch=new MutationObserver(()=>states.push(stat.textContent));
    watch.observe(stat,{childList:true,subtree:true});
    const pause=ms=>new Promise(r=>setTimeout(r,ms));
    const submit=()=>input.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter"}));
    window.fetch=(uri,options)=>{
      if(new URL(uri,location.href).pathname!==endpoint)return fetch(uri,options);
      if(!hold)return Promise.resolve(new Response(body));
      return new Promise((resolve,reject)=>{
        reply=resolve;
        options.signal.addEventListener("abort",()=>{aborts++;reject(options.signal.reason);},{once:true});
      });
    };
    try{
      submit();await pause(250);
      const fast=states.splice(0);
      hold=true;submit();await pause(270);
      const waiting=[stat.textContent,list.inert];
      reply(new Response(JSON.stringify({error:{message:"模拟检索失败"}}),{status:503}));
      await pause(20);
      const failed=[stat.textContent,list.inert];
      document.querySelector(".dir-notice button").click();
      hold=false;submit();await pause(260);
      const after=[stat.textContent,list.inert,aborts];
      jump.focus();
      const toasts=["已同步","刷新成功","已重新核对，当前名称与提交一致。"].map(message=>{
        WorkspaceUI.toast(message);
        const a=jump.getBoundingClientRect(),b=document.querySelector("#ws-toast").getBoundingClientRect();
        return document.activeElement===jump&&
          (a.right<=b.left||a.left>=b.right||a.top>=b.bottom||a.bottom<=b.top);
      });
      if(checkTimeout){
        hold=true;submit();
        const start=performance.now();
        while(list.inert&&performance.now()-start<15000)await pause(50);
      }
      return {fast,waiting,failed,after,toasts,aborts};
    }finally{window.fetch=fetch;watch.disconnect();}
  },{endpoint,body,checkTimeout});
  assert.deepEqual(result.fast,["共 99 项"]);
  assert.deepEqual(result.waiting,["检索中…",true]);
  assert.deepEqual(result.failed,["检索未完成",false]);
  assert.deepEqual(result.after,["共 99 项",false,1]);
  assert(result.toasts.every(Boolean));
  if(checkTimeout){
    assert.equal(result.aborts,2);
    const retry=p.locator(".dir-notice").filter({hasText:"检索超时"}).getByRole("button",{name:"重试"});
    await retry.press("Enter");await loaded(p,50);
    assert(await focus(p.locator(".dir-pager input")));
    assert.equal(await p.locator("#workflow-q").inputValue(),"工作流000");
    assert.equal(await p.locator(".dir-status").innerText(),"共 99 项");
  }
}

async function delayedCards(p,base,fail) {
  const $=s=>p.locator(s);
  const arrived=once(),go=once();
  const summary=async r=>{
    arrived.resolve();
    await go.promise;
    if(fail)return r.fulfill({status:503,json:{error:{message:"延迟摘要不可用"}}});
    return r.fallback();
  };
  await p.route("**/overview/agents?*",summary);
  await p.goto(base+"agents.html?sort=id&q=助手");
  const card=$(".ag-card").nth(8);
  await card.waitFor();await arrived.promise;
  const pos=await card.boundingBox();
  await $("#agent-q").focus();
  await $("#agent-q").evaluate(e=>e.setSelectionRange(1,1));
  go.resolve();
  if(fail)await card.filter({hasText:"暂不可查"}).waitFor();
  else await $(".ag-card-info").nth(8).waitFor({state:"attached"});
  await p.unroute("**/overview/agents?*",summary);
  const changed=await card.boundingBox();
  assert(Math.abs(pos.y-changed.y)<=1,JSON.stringify({pos,changed}));
  assert(await focus($("#agent-q")));
  assert.equal(await $("#agent-q").evaluate(e=>e.selectionStart),1);
  if(fail){
    await card.click();await $("#ag-name:enabled").waitFor();
    assert.equal(await $("#ag-name").inputValue(),"助手00009");
  }
}

async function workflowForm(p,base,index) {
  const $=s=>p.locator(s),name=$("#workflow-name"),ok=$("#commit-workflow"),dlg=$("#workflow-dialog");
  await p.goto(base+"workflows.html?type=ordinary&sort=name&q=键盘验收");
  await loaded(p,4);
  const change=$('[aria-label^="改名 "]').nth(index),current=await $(".wf-title").nth(index).getAttribute("data-catalog-id");
  await change.press("Enter");await dlg.waitFor();assert(await focus(name));
  await ok.press("Tab");assert(await visibleFocus($("#dismiss")));
  await p.keyboard.press("Shift+Tab");assert(await visibleFocus(ok));
  await p.keyboard.press("Escape");assert(await focus(change));
  await change.press("Enter");
  const receiver=once(),unblock=once();
  let count=0;
  await p.route("**/workflows/"+current,async rt=>{
    if(rt.request().method()!=="PATCH")return rt.fallback();
    count++;
    if(count===1){
      receiver.resolve();await unblock.promise;
      return rt.fulfill({status:503,json:{error:{message:"模拟保存失败"}}});
    }
    return rt.fallback();
  });
  await name.fill("   ");await ok.click();assert(await focus(name));
  assert.equal(await name.getAttribute("aria-invalid"),"true");
  assert.equal(count,0);
  const target="键盘验收 "+(4+index)+" · 核对";
  await name.fill(target);
  await ok.press("Enter");await receiver.promise;
  assert.equal(await dlg.getAttribute("aria-busy"),"true");
  assert(await ok.isDisabled());assert.match(await ok.innerText(),/保存中/);
  await p.keyboard.press("Enter");await p.keyboard.press("Escape");
  assert(await dlg.isVisible());unblock.resolve();
  await $("#dialog-error").filter({hasText:"模拟保存失败"}).waitFor();
  await active(p,"#workflow-name");assert.equal(await name.inputValue(),target);
  assert.equal(count,1);
  await ok.press("Enter");await dlg.waitFor({state:"hidden"});
  await active(p,".wf-title");assert.equal(count,2);
  assert.equal(await p.locator(".wf-title:focus").innerText(),target);
  await p.reload();await loaded(p,4);
  assert.equal(await $('[data-catalog-id="'+current+'"]').innerText(),target);
}

// 用独立对象确认目录 → 请求 → 节点的返回位置，并丢弃已成功的改名和删除回执。
async function receipts(page,ctx,meta,index) {
  const base=meta.origin+"/practice/model-ui/";
  const $=s=>page.locator(s);
  const api=async(endpoint,data)=>{
    const r=await scope.api(ctx.request,meta,meta.origin+"/api/model-ui/v1"+endpoint,{
      method:"POST",headers:{Origin:meta.origin,"Idempotency-Key":crypto.randomUUID()},data});
    assert(r.ok(),endpoint+" "+r.status());
    return r.json();
  };
  const name="独立回执验证 "+index;
  const item=await api("/workflows",{graph:{version:1,name,nodes:[
    {id:"s",type:"start",name:"收件",config:{},x:0,y:0},
    {id:"check",type:"prompt",name:"复核",config:{template:"复核完成"},x:225,y:0},
    {id:"e",type:"end",name:"回复",config:{template:"已登记"},x:450,y:0}],
    edges:[{id:"one",from:"s",to:"check",port:"next"},{id:"two",from:"check",to:"e",port:"next"}]}});
  const {runId}=await api("/runs",{workflowId:item.id,workflowRevision:1,graph:item.graph,input:"回执核对"});
  const url=base+"workflows.html?q="+encodeURIComponent(name),record=$(".request-id").first();
  await page.goto(url);await loaded(page,1);
  await $(".wf-table .flow-card-bottom a").filter({hasText:"执行日志"}).click();
  await record.waitFor();
  assert.equal(await record.innerText(),runId);
  await record.press("Enter");await $("#matching-nodes a").filter({hasText:"复核"}).press("Enter");
  await $("#request-overview").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("nodeId"),"check");
  assert.equal(await $(".hn-group>a[aria-current]").innerText(),"运行监控");
  await $("#request-overview").press("Enter");await $("#back-requests").press("Enter");
  await active(page,"#log-rows a:focus");
  assert.equal(await record.innerText(),runId);
  assert.equal(await $("#log-filters [name=workflowId]").inputValue(),item.id);
  await page.goto(url);await loaded(page,1);
  const writes=[];
  await page.route("**/workflows/"+item.id,async route=>{
    const method=route.request().method();
    if(!["PATCH","DELETE"].includes(method))return route.fallback();
    const r=await route.fetch({maxRedirects:0});
    writes.push([method,r.status()]);
    return route.abort();
  });
  for(const action of ["改名","删除"]){
    const opener=$('[aria-label^="'+action+' "]').first();
    await opener.press("Enter");
    if(action==="改名")await $("#workflow-name").fill(name+" 新");
    else{
      await $("#cancel-dialog").press("Enter");assert(await focus(opener));
      assert.equal(writes.length,1);await opener.press("Enter");
    }
    await $("#commit-workflow").click();
    await $("#workflow-dialog").waitFor({state:"hidden"});
    await $("#ws-toast").filter({hasText:action==="改名"?"当前名称与提交一致":"已不在列表中"}).waitFor();
    if(action==="改名")await $(".wf-title").filter({hasText:name+" 新"}).waitFor();
    else await $(".ws-empty").waitFor();
  }
  assert.deepEqual(writes,[["PATCH",200],["DELETE",200]]);
}

async function resourceDialogs(p,m,base){
  const $=selector=>p.locator(selector),back=$("#ag-resource-return");
  await p.goto(base+"agents.html?agent="+m.agentId);
  const draft="保留未发送的调试消息";
  await $("#chat-input:enabled").fill(draft);
  for(const [area,name,target,ready] of [
    ["lib","知识库","知识库00004","#library-title"],
    ["flow","业务流程","工作流00003","#stage .wf-node"]
  ]){
    const section=$("#"+area+"-choices"),query=section.locator('input[type=search]').first();
    await query.fill(target);await query.press("Enter");
    const picker=section.getByRole("combobox",{name:"选择"+name,exact:true});
    await picker.locator("option").filter({hasText:target}).first().waitFor({state:"attached"});
    await picker.selectOption({index:1});
    const edit=section.locator(".ag-edit").first();
    await edit.press("Enter");
    const modal=$("#ag-resource-dialog"),frame=modal.frameLocator("iframe");
    await frame.locator(ready).first().waitFor();
    await $("#ag-resource-status").waitFor({state:"hidden"});
    assert(await focus(back));
    await back.press("Shift+Tab");
    assert(await modal.locator("iframe").evaluate(e=>e===document.activeElement&&
      e.contentDocument.activeElement!==e.contentDocument.body));
    await p.keyboard.press("Tab");assert(await focus(back));
    await back.press("Tab");assert(await focus(modal.locator("iframe")));
    await p.keyboard.press("Shift+Tab");assert(await focus(back));
    if(area==="lib"){
      await frame.locator("#rename-library").click();
      await frame.locator("#apply-dialog").press("Tab");
      assert(await focus(frame.locator("#close-dialog")));
      await p.keyboard.press("Escape");
      await frame.locator("#kb-dialog").waitFor({state:"hidden"});
      assert(await modal.isVisible());
    }
    await back.press("Escape");
    await modal.waitFor({state:"hidden"});
    await active(p,"#"+area+"-choices .ag-edit");
    assert.equal(await $("#chat-input").inputValue(),draft);
  }
}

async function accountAndPreferences(meta,base,opts,index) {
  const profile=path.resolve(profiles,"account-"+index);
  const persistent=()=>scope.context({
    newContext: config=>chromium.launchPersistentContext(profile,{...launch,...config})
  },meta,opts);
  const other=opts.colorScheme==="light"?"dark":"light";
  const selectMember=async(tab,role)=>{
    await tab.goto(base+"team.html"); // 只在本次隔离服务中切换已登录的临时成员。
    await tab.evaluate(async id=>{
      const result=await fetch("/fixture/member/"+id,{method:"POST"});
      if(!result.ok)throw Error("临时成员未加载");
      localStorage.setItem("model-ui.team.changed",JSON.stringify(crypto.randomUUID()));
    },role);
  };
  const pre=await persistent();
  try{
    const p=await pre.newPage();await selectMember(p,"a");
    await p.goto(base+"workflows.html?type=ordinary&sort=name&size=20");
    await loaded(p,20);
    await p.locator(".theme-button").click();
    await p.locator(".dir-toggle").click();
    await p.locator('#workflow-views [data-view="preview"]').click();
    await p.reload();await loaded(p,20);assert(await p.locator("#dir-sidebar").isHidden());
    await p.goto(base+"agents.html?agent="+meta.agentId);
    await p.locator("#ag-name:enabled").waitFor();
    await p.locator("#ag-name").fill("成员甲的临时修改");
    const tab=await pre.newPage();
    await selectMember(tab,"b");
    await p.locator("#account-changed").waitFor();
    await p.locator("#team-context").filter({hasText:"桌面验收b"}).waitFor();
    assert.equal(await p.locator("#ag-name").count(),0);
    assert.equal(await p.locator("body").filter({hasText:"成员甲的临时修改"}).count(),0);
  }finally{await pre.close();}
  for(const reset of [false,true]){
    const ctx=await persistent();
    try{
      const p=await ctx.newPage();
      await p.goto(base+"workflows.html?type=ordinary&sort=name&size=20");
      await loaded(p,20);
      assert.equal(await p.locator("html").getAttribute("data-theme"),reset?opts.colorScheme:other);
      assert.equal(await p.locator("#dir-sidebar").isHidden(),!reset);
      assert.equal(await p.locator("#workflow-list").getAttribute("data-view"),reset?"table":"preview");
      if(!reset){
        await p.locator(".theme-button").click();
        await p.locator(".dir-toggle").click();
        await p.locator('#workflow-views [data-view="table"]').click();
      }
    }finally{await ctx.close();}
  }
}

async function main(){
  const m=await scope.fixture(origin,"product-desktop"),base=m.origin+"/practice/model-ui/";
  if(mode==="team"){
    for(const [idx,options] of viewports.entries()){
      await accountAndPreferences(m,base,options,idx);
      console.log(options.viewport.width,options.colorScheme,"成员切换、偏好和浏览器重启通过");
    }
    return;
  }
  assert.equal(mode,"personal");
  const browser=await chromium.launch(launch);
  try{
    for(const [index,options] of viewports.entries()){
      const ctx=await scope.context(browser,m,options),p=await ctx.newPage(),errors=[];
      ctx.setDefaultTimeout(9000);
      ctx.on("weberror",e=>errors.push(e.error().message));
      try{
        await workflowNavigation(p,ctx,base);
        await directoryFeedback(p,base,index===0);
        await workflowForm(p,base,index);
        await receipts(p,ctx,m,index);
        await delayedCards(p,base,false);
        await delayedCards(p,base,true);
        await resourceDialogs(p,m,base);
        assert.deepEqual(errors,[]);
        console.log(options.viewport.width,options.colorScheme,"地址、键盘、改名及发布摘要通过");
      }finally{await ctx.close();}
    }
  }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
