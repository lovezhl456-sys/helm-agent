"use strict";
// 真实入口验证服务发现、画布持久化、回执锁定及跨运行防重。
const assert=require("node:assert/strict");
const path=require("node:path");
const {chromium}=require("playwright");
const scope=require("../../support/browser_fixture_scope.cjs");

async function exercise(browser,meta,workflow,width,height) {
  const colorScheme=meta.colorScheme;
  const context=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
  const page=await context.newPage(),errors=[];
  page.setDefaultTimeout(8500);
  page.on("pageerror",e=>errors.push(e.name));
  page.on("console",m=>{if(m.type()==="error")errors.push("console");});
  page.on("response",r=>{if(r.status()>=400)errors.push([r.status(),new URL(r.url()).pathname]);});
  const base=meta.origin+"/practice/model-ui/",canvas=base+"?workflow="+workflow;
  const api=async suffix=>{
    const url=meta.origin+"/api/model-ui/v1/"+suffix;
    const res=await scope.api(page.request,meta,url,{method:"GET"});
    assert(res.ok(),res.status());
    return res.json();
  };
  const $=s=>page.locator(s),service="查证服务 "+width;
  const proof=async name=>{
    if(process.env.HELM_UI_PROOFS)await page.screenshot({
      path:path.join(process.env.HELM_UI_PROOFS,name+"-"+width+"-"+colorScheme+".png")
    });
  };
  try{
    await page.goto(base+"mcp.html");await $("#new-server").click();
    await $("#server-name").fill(service);await $("#server-url").fill(scope.localOrigin(meta.mcp)+"/mcp");
    await $("#discover").click();
    const readonly=$("#definitions details").filter({hasText:"服务声明只读"});
    await readonly.waitFor();
    await $("#save-server").click();await page.getByText("服务已保存。",{exact:true}).waitFor();
    await page.reload();await page.getByRole("button",{name:new RegExp(service)}).click();
    await readonly.waitFor();
    const server=(await api("mcp/servers")).items.find(s=>s.name===service);
    assert.deepEqual(server.tools.filter(t=>t.annotations?.readOnlyHint===true).map(t=>t.name),["lookup"]);
    const issue=server.id+"/issue",lookup=server.id+"/lookup";
    await page.goto(canvas);
    const node=$('#stage .wf-node[data-id="p"]');
    await node.click();
    await $(".mcp-node-tools").getByLabel(service+" / issue",{exact:true}).check();
    await $("#llm-tool-call-mode").selectOption("strict");
    await $("#llm-tool-policy").selectOption("receipt");
    await $("#receipt-dialog [name=valuePath]").press("Enter");
    if(!meta.fault){
      await $("#llm-backup-model").selectOption("deepseek/deepseek-v4-pro");
      await $(".guard-options summary").press("Enter");await $("#llm-missingCall").check();
    }
    await $("#llm-tool-rules").click();
    const modal=$("#tool-rules"),field=name=>modal.locator('[name="'+name+'"]');
    await proof("start");
    await field("match").check();
    await field("matchPath").fill("/requestId");await field("matchSource").fill("question");
    await field("authorization").check();await field("authSource").fill("nodes.scope.vars.action");
    await field("authValue").fill("issue");await field("authTool").check();
    await field("operation").check();await field("keyPath").selectOption("/requestId");
    await field("status").check();await field("statusTool").selectOption(lookup);
    await field("statusArgument").fill("key");await field("statusKeyPath").fill("/structuredContent/key");
    await field("statePath").fill("/structuredContent/state");await field("success").fill("issued");
    await field("lockReply").check();
    await modal.getByRole("button",{name:"保存执行规则"}).click();
    await modal.waitFor({state:"hidden"});await $("#save-definition").click();
    await page.waitForFunction(()=>document.querySelector("#save-state")?.dataset.ok==="true");
    const graph=(await api("workflows/"+workflow)).graph;
    const config=graph.nodes.find(n=>n.id==="p").config;
    assert.deepEqual(config.mcpTools,[issue,lookup]);
    assert.equal(config.toolCallMode,"strict");
    if(!meta.fault)assert.deepEqual(config.backupTriggers,["missingCall"]);
    assert.equal(config.toolPolicy.lockReply,true);
    assert.equal(config.toolPolicy.operation.status.tool,lookup);
    assert.equal(config.toolPolicy.authorization.source,"nodes.scope.vars.action");
    assert.equal(graph.nodes.find(n=>n.id==="z").config.template,"不能改写已核验的结果");
    await page.reload();await node.click();
    assert.match(await $(".mcp-node-tools").innerText(),/锁定答复/);
    assert(await $(".mcp-node-tools").getByLabel(service+" / lookup · 仅查状态",{exact:true}).isDisabled());

    async function run(question,code){
      await page.goto(canvas);await node.waitFor();
      await $("#open-run").click();await $("#test-input").fill(question);
      await $("#run-button").click();
      const consent=$(".tc-confirm");
      await consent.waitFor();
      assert.match(await consent.innerText(),/按上游来源核对参数.*业务键跨运行去重.*锁定最终答复/);
      if(!meta.fault)assert.match(await consent.innerText(),/工具漏调.*备用模型/);
      const posted=page.waitForResponse(r=>r.url().endsWith("/template-check/run")&&r.request().method()==="POST");
      await consent.getByRole("button",{name:"确认本次调用"}).click();
      const response=await posted;assert.equal(response.status(),202);
      const {runId}=await response.json();
      await $("#run-state[data-state="+(code?"failed":"done")+"]").waitFor();
      const detail=await api("runs/"+runId+"/nodes/p");
      assert.equal(detail.node?.error?.code,code);
      assert(detail.lockReply&&detail.hasOperation&&detail.hasAuthorization&&detail.matchCount===1);
      const changes=detail.toolEvents.filter(e=>e.data?.reason==="guardFallback");
      assert.deepEqual(changes.map(e=>e.data.trigger),meta.fault?[]:["missingCall"]);
      assert(!JSON.stringify(detail).includes("跳过工具的直接答复"));
      const snapshot=await api("runs/"+runId);
      if(code)assert.equal(snapshot.outputs.length,0);
      else assert.deepEqual(snapshot.outputs.map(o=>o.text),["T123"]);
      await page.goto(base+"logs.html?runId="+runId+"&nodeId=p");
      const panel=$("#record-body [aria-label='工具执行要求']");
      await panel.waitFor();
      if(!meta.fault)assert.match(await $("#record-body [aria-label='备用模型切换']").innerText(),/漏调|未按要求调用工具/);
      const summary=await panel.innerText();
      assert.match(summary,/锁定最终答复/);
      if(code)assert(summary.includes(code),summary);
      else assert.match(summary,/回执校验通过/);
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      return summary;
    }
    assert.match(await run("different","MCP_SOURCE_MISMATCH"),/已确认派发 0 次/);
    const initial=await run("request-07",meta.fault?"MCP_HTTP":undefined);
    if(meta.fault)assert.match(initial,/结果待核对/);
    await proof("execution");
    const repeat=await run("request-07","MCP_OPERATION_CONFIRMED");
    assert.match(repeat,/已确认派发 0 次/);
    assert.match(repeat,meta.fault?/只读查询确认/:/原操作已有工具回执/);
    await proof("repeat");
    assert.deepEqual(errors,[]);
    console.log(width,colorScheme,"真实画布重开，来源不符未派发，"+
      (meta.fault?"写入后故障仅查证":"成功回执锁定")+"，同键重提未重复写入。");
  }catch(error){
    await proof("failed");
    console.error("状态",await $("#save-state,#run-result,#server-status,.rule-error").allTextContents());
    throw error;
  }finally{await context.close();}
}

(async()=>{
  const meta=await scope.fixture(process.argv[2],"tool-dispatch");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    await exercise(browser,meta,meta.workflows[0],1280,800);
    await exercise(browser,meta,meta.workflows[1],1920,1080);
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
