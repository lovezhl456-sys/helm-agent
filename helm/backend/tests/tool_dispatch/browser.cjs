"use strict";
// 使用 model_settings 的隔离浏览器草稿。服务目录来自回环夹具，不向外部模型发请求。
const assert=require("node:assert/strict");
const path=require("node:path");

module.exports=async function checkRules(page,llm,saved,server,servers){
  const action=server+"/sample",query=server+"/lookup";
  const mock=route=>route.fulfill({json:{items:[{id:server,name:"订单服务",tools:[
    {name:"sample"},{name:"lookup",annotations:{readOnlyHint:true}},{name:"other"}
  ]}]}});
  await page.route(servers,mock);
  const reload=async()=>{await page.reload();await llm.click();};
  await reload();
  const $=s=>page.locator(s);
  const mode=$("#llm-tool-call-mode"),policy=$("#llm-tool-policy"),batch=$("#llm-tool-batch-size");
  const extras=$(".guard-options"),tools=$(".mcp-node-tools .tool-check input");
  const example=$("#llm-allowFencedExamples"),backup=$("#llm-backup-model");
  const open=$("#llm-tool-rules"),dialog=$("#tool-rules");
  const field=name=>dialog.locator('[name="'+name+'"]');
  const submit=dialog.getByRole("button",{name:"保存执行规则"});
  const alert=dialog.getByRole("alert");
  const shot=async name=>{
    if(!process.env.HELM_UI_PROOFS)return;
    const theme=await $("html").getAttribute("data-theme");
    await page.screenshot({path:path.join(process.env.HELM_UI_PROOFS,name+"-"+page.viewportSize().width+"-"+theme+".png")});
  };
  async function fits(){
    assert(await page.evaluate(()=>{
      const fields=["#panel-body","#tool-rules","#tool-rules .rule-body"].map(s=>document.querySelector(s));
      const footer=document.querySelector("#tool-rules footer")?.getBoundingClientRect();
      return document.documentElement.scrollWidth<=innerWidth&&fields.every(f=>!f||f.scrollWidth<=f.clientWidth+1)&&
        (!footer||footer.bottom<=innerHeight&&footer.top>0);
    }),"面板或规则弹窗横向溢出，或提交按钮被遮挡");
  }
  assert.equal(await mode.inputValue(),"compat");
  assert.equal(await extras.count(),0);
  await mode.selectOption("strict");
  assert(!await extras.evaluate(d=>d.open));
  await extras.locator("summary").press("Enter");await example.press("Space");
  assert.equal((await saved()).allowFencedExamples,true);
  assert(await example.evaluate(i=>i.checked&&i===document.activeElement));
  await reload();
  await extras.locator("summary").click();
  assert(await example.isChecked());
  await tools.first().click();
  assert(!await tools.first().isChecked());
  assert.match(await $("#toast").innerText(),/关闭此选项/);
  await example.uncheck();await tools.first().check();
  assert.equal((await saved()).allowFencedExamples,undefined);
  await backup.selectOption("qwen/sample-chat");
  await policy.selectOption("required");
  assert.equal(await example.count(),0);
  await extras.locator("summary").click();
  const triggers=["unavailable","missingCall","invalidArguments"];
  for(const name of triggers)await $("#llm-"+name).check();
  assert.deepEqual((await saved()).backupTriggers,triggers);
  await fits();await shot("triggers");

  await open.press("Enter");await dialog.waitFor();
  await field("match").press("Space");
  await submit.click();
  assert.match(await alert.innerText(),/参数路径/);
  await field("matchPath").fill("/requestId");await field("matchSource").fill("question");
  await dialog.getByRole("button",{name:"添加参数"}).click();
  await field("matchPath").last().fill("/requestId");
  await field("matchSource").last().fill("vars.amount");
  await submit.click();
  assert.match(await alert.innerText(),/重复绑定/);
  await field("matchPath").last().fill("/amount");
  await field("objects").check();
  await field("objectPath").fill("/amount");await field("objectSource").fill("nodes.order.structured.ids");
  await submit.click();
  assert.match(await alert.innerText(),/不能同时/);
  await field("objectPath").fill("/orderId");
  await field("authorization").check();
  await field("authSource").fill("vars.action");await field("authValue").fill("refund");
  await submit.click();
  assert.match(await alert.innerText(),/至少允许一个/);
  await field("authTool").check();
  await field("operation").check();
  assert.equal(await field("keyPath").locator("option").count(),2);
  await field("keyPath").selectOption("/orderId");await fits();await shot("rules");
  await field("status").check();
  assert.deepEqual(await field("statusTool").locator("option").evaluateAll(opts=>opts.map(o=>o.value)),["",query]);
  await field("statusTool").selectOption(query);
  const status={tool:query,argument:"requestId",keyPath:"/structuredContent/requestId",statePath:"/structuredContent/state",success:"done"};
  await field("statusArgument").fill(status.argument);
  await field("statusKeyPath").fill(status.keyPath);
  await field("statePath").fill(status.keyPath);
  await field("success").fill(status.success);
  await submit.click();assert.match(await alert.innerText(),/不同的回执字段/);
  await field("statePath").fill(status.statePath);
  await fits();await shot("lookup");
  await submit.click();await dialog.waitFor({state:"hidden"});
  const expected={mode:"required",match:{"/requestId":"question","/amount":"vars.amount"},
    objects:{path:"/orderId",source:"nodes.order.structured.ids"},
    authorization:{source:"vars.action",rules:[{value:"refund",tools:[action]}]},operation:{keyPath:"/orderId",status}};
  assert.deepEqual((await saved()).toolPolicy,expected);
  await batch.selectOption("3");expected.batchSize=3;
  await reload();await tools.first().waitFor();
  const binding=tools.nth(1);
  assert(await binding.isChecked()&&await binding.isDisabled());
  assert.deepEqual((await saved()).mcpTools,[action,query]);
  assert.deepEqual((await saved()).toolPolicy,expected);
  assert.deepEqual((await saved()).backupTriggers,triggers);
  assert(await policy.locator('option[value=receipt]').evaluate(option=>option.disabled));
  await open.click();await field("matchPath").last().fill("/changed");
  await page.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
  assert.deepEqual((await saved()).toolPolicy,expected);
  await batch.selectOption("");
  await open.click();
  await field("objects").uncheck();await field("keyPath").selectOption("/requestId");
  await submit.click();await dialog.waitFor({state:"hidden"});
  assert(await batch.locator("option[value='2']").evaluate(option=>option.disabled));
  assert(!await policy.locator("option[value=receipt]").evaluate(option=>option.disabled));
  await policy.selectOption("receipt");
  await $("#receipt-dialog [name=valuePath]").press("Enter");
  await open.click();await field("lockReply").check();await submit.click();
  await dialog.waitFor({state:"hidden"});
  const receipt={mode:"receipt",match:expected.match,authorization:expected.authorization,
    operation:{keyPath:"/requestId",status},valuePath:"/content/0/text",lockReply:true};
  assert.deepEqual((await saved()).toolPolicy,receipt);
  await page.getByRole("button",{name:"编辑回执规则"}).click();
  await $("#receipt-dialog [name=valuePath]").fill("/structuredContent/message");
  await $("#receipt-dialog [name=valuePath]").press("Enter");
  receipt.valuePath="/structuredContent/message";
  assert.deepEqual((await saved()).toolPolicy,receipt);
  await reload();await open.waitFor();
  assert.match(await $(".mcp-node-tools").innerText(),/锁定答复/);
  await mode.selectOption("compat");
  assert(!Object.hasOwn(await saved(),"backupTriggers"));
  assert.deepEqual((await saved()).toolPolicy,receipt);
  await validateExamples(page,receipt,action,query);
  page.once("dialog",d=>d.dismiss());
  await policy.selectOption("auto");assert.deepEqual((await saved()).toolPolicy,receipt);
  page.once("dialog",d=>d.accept());
  await policy.selectOption("auto");
  assert.deepEqual((await saved()).mcpTools,[action]);
  assert(!Object.hasOwn(await saved(),"toolPolicy"));
  await tools.first().uncheck();
  await page.unroute(servers,mock);
};

async function validateExamples(page,receipt,action,query){
  const result=await page.evaluate(({receipt,action,query})=>{
    const cfg={format:"plain",mcpTools:[action,query]};
    const valid=(policy)=>{
      try{FlowKit.normalizeToolPolicy(policy,cfg);return true;}catch{return false;}
    };
    const negative=[
      {match:{"/":"question"}},{match:{"/key":"nodes.in"}},{match:{"/key":"vars.__proto__"}},
      {objects:{path:"/id",source:"vars.keys"}},{lockReply:false},{operation:{keyPath:"/amount",extra:true}},
      {authorization:{source:"vars.action",rules:[{value:"a",tools:[query]}]}},
      {authorization:{source:"vars.action",rules:[{value:"a",tools:[action]},{value:"a",tools:[action]}]}},
      {operation:{...receipt.operation,status:{...receipt.operation.status,statePath:"/content/0/text"}}},
      {operation:{...receipt.operation,status:{...receipt.operation.status,argument:"a.b"}}}
    ];
    const bad=negative.filter(extra=>valid({...receipt,...extra})).length;
    const old={match:{"/a":"nodes.a.text","/b":"nodes.b.text"},objects:{source:"nodes.a.structured.ids"},
      authorization:{source:"nodes.a.text",rules:[{value:"nodes.a.text",tools:[action]}]}};
    ToolRules.remap(old,new Map([["a","copied"]]));
    const events=[{kind:"mcp.operation",data:{state:"verified",checked:true}}];
    const blocked={node:{state:"failed",error:{code:"MCP_OPERATION_CONFIRMED"}},toolPolicy:"required",
      hasOperation:true,toolEvents:events};
    const part=ModelEvidence.operationLabel({kind:"mcp.operation",data:{state:"verified",position:2,batchSize:3}});
    const guard={kind:"model.continued",data:{reason:"guardFallback",from:"a",to:"b",trigger:"missingCall",
      errorCode:"MCP_CALL_REQUIRED"}};
    const conflict={node:{state:"failed",error:{code:"MCP_REPLY_CONFLICT"}},modelCall:{responseText:"错误答复"}};
    return {valid:valid(receipt),bad,old,part,op:ModelEvidence.toolPolicy(blocked).textContent,
      fallback:ModelEvidence.guardFallback([guard]).textContent,
      draft:ModelEvidence.visibleCall(conflict).responseText};
  },{receipt,action,query});
  assert(result.valid&&result.bad===0);
  assert.deepEqual(result.old.match,{"/a":"nodes.copied.text","/b":"nodes.b.text"});
  assert.equal(result.old.objects.source,"nodes.copied.structured.ids");
  assert.equal(result.old.authorization.source,"nodes.copied.text");
  assert.equal(result.old.authorization.rules[0].value,"nodes.a.text");
  assert.match(result.op,/已确认派发 0 次.*只读查询.*未重复派发/);
  assert.match(result.part,/第 2\/3 笔.*只读查询/);
  assert.doesNotMatch(result.op,/已满足/);
  assert.match(result.fallback,/未按要求调用工具.*MCP_CALL_REQUIRED/);
  assert.doesNotMatch(result.fallback,/已阻断正文/);
  assert.equal(result.draft,null);
}
