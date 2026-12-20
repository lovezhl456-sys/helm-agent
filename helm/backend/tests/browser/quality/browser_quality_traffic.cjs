"use strict";
const {randomUUID}=require("node:crypto");
module.exports=async({p,meta,root,go,button,link,$,assert,capture})=>{
  assert.equal(meta.fixture,"model-ui-quality-009");
  await p.goto(root+"agents.html?agent="+meta.agentId);
  await p.waitForFunction(()=>new URL(location.href).searchParams.has("session")&&!document.querySelector("#chat-input").disabled);
  const pending=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/turns"));
  await $("#chat-input").fill("隔离调试 · 请求日志入口");
  await $("#send-turn").click();
  const debug=await (await pending).json();
  assert.ok(debug.runId);
  await $('.ag-trace[data-id="'+debug.runId+'"] summary').filter({hasText:"生成完成"}).waitFor();
  await $("#ag-persona").fill("验收中的未保存人设");
  await $("#chat-input").fill("未发送的退款问题");
  const here=p.url();
  const [tab]=await Promise.all([p.waitForEvent("popup"),$("#agent-quality").click()]);
  await tab.locator('#q-main[data-ready="inspection"]').waitFor({timeout:10000});
  assert.equal(new URL(tab.url()).searchParams.get("agent"),meta.agentId);
  await tab.close();
  assert.equal(p.url(),here);
  assert.equal(await $("#ag-persona").inputValue(),"验收中的未保存人设");
  assert.equal(await $("#chat-input").inputValue(),"未发送的退款问题");
  await p.goto(root+"logs.html?runId="+debug.runId);
  await link("查看该 Agent 的巡检首页 ↗").waitFor();
  const [inspection]=await Promise.all([p.waitForEvent("popup"),$("#trace-quality").click()]);
  await inspection.locator('#q-main[data-ready="inspection"]').waitFor({timeout:10000});
  const args=new URL(inspection.url()).searchParams;
  assert.equal(args.get("agent"),meta.agentId);
  assert.equal(args.has("runId"),false);
  await inspection.close();
  const ordinary=await require("../support/browser_fixture_scope.cjs").api(p.request,meta,meta.origin+"/api/model-ui/v1/runs",{
    method:"POST",
    headers:{"Idempotency-Key":randomUUID(),"Origin":meta.origin},
    data:{input:"普通请求",graph:{name:"普通工作流入口验证",version:1,nodes:[
      {id:"in",name:"输入",type:"start",x:0,y:0,config:{}},
      {id:"out",name:"答复",type:"end",x:220,y:0,config:{template:"已完成"}}
    ],edges:[{id:"a",from:"in",port:"next",to:"out"}]}}
  });
  assert.ok(ordinary.ok(),await ordinary.text());
  await p.goto(root+"logs.html?runId="+(await ordinary.json()).runId);
  await $("#trace-content").waitFor();
  assert.equal(await $("#trace-quality").isHidden(),true);
  assert.equal(await $("#trace-quality").getAttribute("href"),null);
  assert.equal(await $("#trace-canvas").isVisible(),true);
  await go("traffic");
  await link(meta.runId||"稳定版本").first().waitFor();
  if(!meta.runId)return;
  await p.getByLabel("请求 ID",{exact:true}).fill(meta.runId);
  await p.getByLabel("请求 ID",{exact:true}).press("Enter");
  await link(meta.runId).press("Enter");
  const step=$("details[data-node-id='answer'] > summary").first();
  await $(".q-map-canvas button[data-node-id='answer']").press("Enter");
  assert.equal(await step.evaluate(n=>document.activeElement===n&&n.parentElement.open),true);
  assert.ok(await $(".q-map-canvas path[data-taken=true]").count()>=2);
  assert.match(await $("#q-main").innerText(),/运行时修订/);
  await $("[data-node-id='answer'] details > summary").filter({hasText:"已采用"}).first().press("Enter");
  assert.match(await $("#q-main").innerText(),/入参 MD5/);
  assert.match(await link("当时运行 ↗").first().getAttribute("href"),/run=/);
  assert.match(await link("当前画布 ↗").first().getAttribute("href"),/workflow=/);
  await capture("traffic-detail");
  await button("返回").click();
  await link(meta.runId).waitFor();
  assert.equal(await p.getByLabel("请求 ID",{exact:true}).inputValue(),meta.runId);
  await p.goto(root+"logs.html?runId="+meta.runId);
  await link("查看巡检证据 ↗").waitFor();
  const [evidence]=await Promise.all([p.waitForEvent("popup"),$("#trace-quality").click()]);
  await evidence.locator('#q-main[data-ready="traffic"]').waitFor({timeout:10000});
  assert.equal(new URL(evidence.url()).searchParams.get("runId"),meta.runId);
  assert.equal(new URL(evidence.url()).searchParams.get("agent"),meta.agentId);
  await evidence.close();
  await require("./browser_quality_model_requests.cjs")({p,meta,root,go,$,assert,capture,debug});
};
