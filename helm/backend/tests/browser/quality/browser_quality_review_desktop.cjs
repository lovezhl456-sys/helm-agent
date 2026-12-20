"use strict";
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");

const byButton = (page, name) => page.getByRole("button", {name, exact:true});
const byLink = (page, name) => page.getByRole("link", {name, exact:true});
const ready = (page, view) => page.locator('#q-main[data-ready="'+view+'"]').waitFor();

async function checkRetry(page, root, meta) {
  await page.goto(root+"quality.html?agent="+meta.agentId+"&view=inspection&standards=1");
  await ready(page, "inspection");
  const start = byButton(page, "新建草稿");
  const submit = async () => {
    const sent = page.waitForRequest(r => r.method()==="POST" && r.url().endsWith("/standards/drafts"));
    await page.locator("#q-submit").click();
    return sent;
  };
  for (const fault of ["截断正文","无效 JSON","连接中断"]) {
    await start.click();
    await page.locator("#q-fields [name=sop]").fill("核实退款状态 "+fault);
    if(fault==="连接中断"){
      await page.route(meta.origin+"/api/model-ui/v1/quality/agents/*/standards/drafts",async route=>{
        const response=await route.fetch({maxRedirects:0});
        assert.equal(response.status(),202);
        await route.abort("internetdisconnected");
      },{times:1});
    }
    const first = await submit();
    await page.waitForFunction(()=>!document.querySelector("#q-submit").disabled);
    const message=await page.locator("#q-form-error").textContent();
    assert.match(message,/未收到处理结果/,fault+"后应提示同编号重试，实际为 "+message);
    const second = await submit();
    assert.equal(first.postData(),second.postData());
    const key = first.headers()["idempotency-key"];
    assert.ok(key);
    assert.equal(key, second.headers()["idempotency-key"], fault+"后重试须使用原提交编号");
    await page.locator("#q-dialog").waitFor({state:"hidden"});
    await ready(page, "inspection");
  }

  // 服务端明确拒绝的参数错误允许修正后重新提交。
  const rejected = [];
  const url = "/agents/"+meta.agentId+"/policy";
  const trace = req => {
    if (req.method()==="PUT" && req.url().endsWith(url)) rejected.push(req.headers()["idempotency-key"]);
  };
  page.on("request",trace);
  const replies = await page.evaluate(async path => {
    const {revision} = await QualityApi.get(path);
    const codes = [];
    for (let i=0;i<2;i++) {
      try {
        await QualityApi.write(path,{expectedRevision:revision,sections:{repairMode:"invalid"}},"PUT");
      } catch (e) {
        codes.push([e.status,e.rejected]);
      }
    }
    return codes;
  },url);
  page.off("request",trace);
  assert.deepEqual(replies,[[400,true],[400,true]]);
  assert.equal(rejected.length,2);
  assert.notEqual(rejected[0],rejected[1]);
}

async function checkIdentifiers(page) {
  const raw = '{"order":9007199254740993,"reference":"9007199254740993"}';
  // 只读证据保持原始十进制文本，编辑和导入须明确拒绝有精度损失的数字。
  for (const path of ["/request-logs/precision","/workflows/precision"]) {
    await page.route("**/api/model-ui/v1"+path,route=>route.fulfill({
      status:200,contentType:"application/json",body:raw
    }));
  }
  const parsed = await page.evaluate(async payload => {
    const results = [ModelUIParse('{"id":"9007199254740993"}').id];
    for(const read of [()=>ModelUIParse(payload),()=>ModelUIRequest("/workflows/precision"),
                       ()=>ModelUIRequest("/request-logs/precision")]) {
      try {results.push(await read());} catch (e) {results.push(e.code);}
    }
    return results;
  },raw);
  assert.deepEqual(parsed,["9007199254740993","UNSAFE_INTEGER","UNSAFE_INTEGER",
    {order:"9007199254740993",reference:"9007199254740993"}]);
}

async function checkSamples(page, root, meta) {
  const report = root+"quality.html?agent="+meta.agentId+"&view=replay&batchId=";
  for (const {batchId,cases} of meta.batches) {
    await page.goto(report+batchId);
    await ready(page,"replay");
    const main = page.locator("#q-main");
    const summary = main.locator(".q-stat").filter({hasText:"样本数"});
    assert.equal(await summary.locator(".q-value").innerText(),String(cases.length));
    assert.match(await summary.innerText(),new RegExp("已完成 "+cases.length+" 条"));
    const more = byButton(page,"加载更多");
    const links = byLink(main,"对照两版");
    assert.equal(await links.count(),30);
    for (let count=30;count<cases.length;count+=30) {
      await more.press("Enter");
      await links.nth(Math.min(count+30,cases.length)-1).waitFor();
    }
    assert.equal(await more.isVisible(),false);
    assert.deepEqual(await links.evaluateAll(all=>all.map(link=>new URL(link.href).searchParams.get("caseId"))),cases);
    assert.equal(await main.getByText("未通过",{exact:true}).count(),1);
    assert.match(await main.locator("tbody tr").last().innerText(),/未通过/);
    if (cases.length===30) continue;
    await links.last().click();
    await page.locator(".q-map-scroll").first().waitFor();
    assert.equal(new URL(page.url()).searchParams.get("caseId"),cases.at(-1));
    await byButton(page,"返回").click();
    await links.last().waitFor();
    assert.equal(await links.count(),cases.length,"详情返回时应保留已加载样本");
    await byLink(page,"查看准入").click();
    await ready(page,"gates");
    const blocked = byLink(main,"对照两版");
    assert.equal(await blocked.count(),1);
    await blocked.click();
    await page.locator(".q-map-scroll").first().waitFor();
    assert.equal(new URL(page.url()).searchParams.get("caseId"),cases.at(-1));
  }
}

async function checkDrafts(page, root, meta) {
  await page.goto(root+"agents.html?agent="+meta.agentId);
  await page.waitForFunction(()=>new URL(location.href).searchParams.has("session")&&
    !document.querySelector("#chat-input").disabled);
  const url = page.url();
  const name = page.locator("#ag-name");
  const persona = page.locator("#ag-persona");
  await name.fill("未提交的售后助手草稿");
  await persona.fill("核对订单状态并告知核查方式。");
  await page.locator("#lib-choices").getByRole("combobox",{name:"选择知识库",exact:true}).selectOption(meta.libraryId);
  await page.locator("#config-status").filter({hasText:"尚未保存"}).waitFor();
  for (const selector of ["#agent-canvas","#template-canvas"]) {
    const opened = page.context().waitForEvent("page");
    await page.locator(selector).click();
    const child = await opened;
    await child.waitForURL(/workflow=/);
    await child.locator("#stage").waitFor();
    assert.equal(await child.evaluate(()=>window.opener===null),true);
    await child.close();
    assert.equal(page.url(),url);
    assert.equal(await name.inputValue(),"未提交的售后助手草稿");
    assert.equal(await persona.inputValue(),"核对订单状态并告知核查方式。");
    assert.equal(await page.locator('#lib-choices [data-resource-id="'+meta.libraryId+'"]').count(),1);
  }
  const leave = page.waitForEvent("dialog");
  const navigate = page.getByRole("link",{name:"返回 Agent 列表"}).click({noWaitAfter:true});
  const confirmation = await leave;
  assert.equal(confirmation.type(),"beforeunload");
  await confirmation.dismiss();
  await navigate;
  assert.equal(page.url(),url);
  await page.locator("#save-agent").click();
  const changes=page.getByRole("button",{name:"确认并生成",exact:true});
  await page.locator("#config-status").filter({hasText:"已保存配置"}).or(changes).waitFor();
  if(await changes.isVisible())await changes.click();
  await page.locator("#config-status").filter({hasText:"已保存配置"}).waitFor();
}

async function checkChat(page, meta) {
  const chat=page.locator("#chat-input"),send=page.locator("#send-turn");
  const picker=page.locator("#session-picker");
  const firstSession=await picker.inputValue();
  const url=meta.origin+"/api/model-ui/v1/agents/*/sessions/*/turns";
  let accept, release;
  const sent=new Promise(resolve=>{accept=resolve;}), gate=new Promise(resolve=>{release=resolve;});
  const slow=async route=>{
    const response=await route.fetch({maxRedirects:0});
    accept(response.status());
    await gate;
    await route.fulfill({response});
  };
  await page.route(url,slow);
  await chat.fill("查询第一笔退款");
  await send.click();
  assert.equal(await sent,202);
  await chat.fill("另一个订单问题还没写完");
  release();
  await page.locator("#send-turn:enabled").waitFor();
  assert.equal(await chat.inputValue(),"另一个订单问题还没写完");
  await page.unroute(url,slow);

  const ids=[];
  const drop = async route => {
    ids.push(route.request().postDataJSON().id);
    if(ids.length===1) return route.abort("internetdisconnected");
    return route.continue();
  };
  await page.route(url,drop);
  await send.click();
  await page.locator("#chat-status").filter({hasText:"无法连接"}).waitFor();
  assert.equal(await chat.inputValue(),"另一个订单问题还没写完");
  await send.click();
  await page.waitForFunction(()=>document.querySelector("#chat-input").value==="");
  assert.equal(ids.length,2);
  assert.equal(ids[0],ids[1],"相同草稿重试应保持消息编号");
  await page.unroute(url,drop);

  await page.locator("#send-turn:enabled").waitFor();
  await chat.fill("原会话未发送");
  await page.locator("#new-session").click();
  await page.waitForFunction(id=>document.querySelector("#session-picker").value!==id &&
    !document.querySelector("#chat-input").disabled,firstSession);
  const otherSession=await picker.inputValue();
  assert.equal(await chat.inputValue(),"");
  await chat.fill("第二场会话的未发送消息");
  await picker.selectOption(firstSession);
  await page.locator("#chat-input:enabled").waitFor();
  assert.equal(await chat.inputValue(),"原会话未发送");
  await picker.selectOption(otherSession);
  await page.locator("#chat-input:enabled").waitFor();
  assert.equal(await chat.inputValue(),"第二场会话的未发送消息");
}

(async()=>{
  const meta = await scope.fixture(process.argv[2],"model-ui-review-desktop");
  const browser = await chromium.launch({
    ...process.env.CHROME?{executablePath:process.env.CHROME}:{channel:process.env.QUALITY_BROWSER_CHANNEL||(process.platform==="darwin"?"chrome":undefined)},
    headless:true
  });
  try {
    const context = await scope.context(browser,meta,{viewport:{width:1280,height:800},colorScheme:"light"});
    const errors = [];
    context.on("page",p=>p.on("pageerror",err=>errors.push(err.message)));
    const page = await context.newPage();
    page.setDefaultTimeout(9000);
    const root=meta.origin+"/practice/model-ui/";
    await checkRetry(page,root,meta);
    await checkIdentifiers(page);
    await checkSamples(page,root,meta);
    await page.setViewportSize({width:1920,height:1080});
    await page.emulateMedia({colorScheme:"dark"});
    await checkDrafts(page,root,meta);
    await checkChat(page,meta);
    assert.deepEqual(errors,[]);
  } finally {
    await browser.close();
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
