"use strict";
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");

// R10 经由真实文件选择、预览与再次导入核对识别列和标签。
async function checkTable(page, origin) {
  await page.goto(origin+"/practice/model-ui/knowledge.html");
  const id = name=>page.locator("#"+name);
  const apply = async()=>{
    await id("apply-dialog").click();
    await id("kb-dialog").waitFor({state:"hidden"});
  };
  await id("new-library").click();
  await id("kb-name").fill("桌面识别列验收");
  await apply();
  await id("library-title").filter({hasText:"桌面识别列验收"}).waitFor();
  async function upload(content,replace) {
    await id("import-table").click();
    await id("kb-file").setInputFiles({name:"政策.csv",mimeType:"text/csv",
      buffer:Buffer.from("编号,内容\n"+content)});
    const identity=id("kb-identity");
    if(replace){
      assert.equal(await identity.inputValue(),"编号");
      await id("kb-replace").check();
      await id("apply-dialog").click();
      await page.getByRole("button",{name:"确认导入",exact:true}).waitFor();
      assert.match(await id("dialog-error").innerText(),/核对导入影响/);
    }else{
      await identity.selectOption("编号");
    }
    await apply();
  }
  await upload("A,退款旧政策\nB,物流信息",false);
  const row=page.locator(".kb-row").filter({hasText:"退款旧政策"});
  const original=await row.getAttribute("data-chunk-id");
  await row.click();
  await id("kb-chunk-tags").fill("售后专属");
  await apply();
  await row.filter({hasText:"售后专属"}).waitFor();
  await upload("B,物流信息\nA,退款新政策",true);
  const updated=page.locator(".kb-row").filter({hasText:"退款新政策"});
  assert.equal(await updated.getAttribute("data-chunk-id"),original);
  assert.match(await updated.innerText(),/售后专属/);
  assert.doesNotMatch(await page.locator(".kb-row").filter({hasText:"物流信息"}).innerText(),/售后专属/);
}

async function run() {
  const meta = await scope.fixture(process.argv[2],"model-ui-review-control");
  const browser = await chromium.launch({
    ...process.env.CHROME?{executablePath:process.env.CHROME}:{channel:process.env.QUALITY_BROWSER_CHANNEL||(process.platform==="darwin"?"chrome":undefined)},
    headless:true
  });
  try {
    const context = await scope.context(browser,meta,{viewport:{width:1366,height:768}, colorScheme:"dark"});
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", e=>errors.push(e.message));
    page.setDefaultTimeout(9000);
    const root=meta.origin+"/practice/model-ui/quality.html?agent="+meta.agentId+"&view=";
    const button = name=>page.getByRole("button",{name,exact:true});
    const field = name=>page.locator('#q-fields [name="'+name+'"]');
    async function submit(suffix,method="POST"){
      const saved=page.waitForResponse(r=>r.url().endsWith(suffix)&&r.request().method()===method);
      await page.locator("#q-submit").click();
      const response=await saved;
      assert.ok(response.ok(), suffix+" "+response.status()+" "+await response.text());
      await page.locator("#q-dialog").waitFor({state:"hidden"});
      return response.json();
    }
    await page.goto(root+"inspection");
    await button("巡检设置").click();
    await button("添加风险规则").click();
    await field("itemId").selectOption("refund");
    await field("evidenceType").selectOption("model");
    await field("action").selectOption("rollback");
    await field("keyword").fill("特殊词");
    await field("minCount").fill("12");
    assert.ok(await field("windowSec").isDisabled());
    await submit("/policy","PUT");
    await page.goto(root+"experiments&experimentId="+meta.experimentId);
    await button("撤销实验").waitFor();
    await button("申请放量至 1%").click();
    await submit("/approvals");
    await button("批准本次").click();
    await field("reason").fill("仅批准隔离实验首档");
    await submit("/decisions");
    await page.getByText(/没有有效决策门槛.*人工停流/).waitFor();
    await button("追加阶段").click();
    await field("target").fill("20");
    await field("reason").fill("登记后续阶段");
    const plan = await submit("/stages");
    assert.equal(plan.activeBps,100);
    assert.ok(!plan.pendingApproval && plan.nextStageId);
    await button("追加阶段").waitFor({state:"hidden"});
    assert.equal(await button("申请放量至 20%").count(),0);
    assert.equal(plan.recommendation.decision,"observe");
    assert.equal(plan.recommendation.hasDecisionThreshold,false);
    await button("人工停流").click();
    await field("reason").fill("终止隔离实验");
    const result=await submit("/stop");
    assert.equal(result.activeBps,0);
    await page.getByText("已人工停流",{exact:true}).first().waitFor();
    assert.equal(await button("人工停流").count(),0);
    await checkTable(page,meta.origin);
    assert.deepEqual(errors,[]);
  } finally {
    await browser.close();
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
