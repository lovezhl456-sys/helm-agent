"use strict";
// 仅运行于 product_governance.py 创建的临时同源站点。
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");

async function visit(browser,meta,run) {
  const {width,height,theme,agentId,experimentId,sourceAgent} = run;
  const ctx = await scope.context(browser,meta,{viewport:{width,height},colorScheme:theme});
  const page = await ctx.newPage(), base = meta.origin+"/practice/model-ui/quality.html?agent=";
  const $ = s=>page.locator(s);
  const button = name=>page.getByRole("button",{name,exact:true});
  const field = name=>$('#q-fields [name="'+name+'"]');
  const errors = [];
  page.setDefaultTimeout(10000);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(new URL(r.url()).pathname+" "+r.status());});
  const read = async path=>{
    const r = await scope.api(ctx.request,meta,meta.origin+"/api/model-ui/v1/quality"+path);
    assert(r.ok(),path+" "+r.status());
    return r.json();
  };
  const status = ()=>read("/experiments/"+experimentId);
  const close = () => $("#q-dialog").waitFor({state:"hidden"});
  const submit = async()=>{
    await $("#q-submit:enabled").click();
    await close();
  };
  const sent = [];
  const cut = async route=>{
    const key = route.request().headers()["idempotency-key"];
    assert(key);
    if(!sent.length){
      sent.push({key,status:0});
      return route.abort("timedout");
    }
    const response = await route.fetch({maxRedirects:0});
    const saved = await response.json();
    sent.push({key,status:response.status(),effectId:saved.effectId,revision:saved.revision});
    if(sent.length===2)return route.abort("connectionreset");
    return route.fulfill({response});
  };
  const dropped = async()=>{
    await $("#q-submit:enabled").click();
    await $("#q-form-error").filter({hasText:"未收到处理结果"}).waitFor();
    await $("#q-submit:enabled").waitFor();
  };
  try {
    await page.goto(base+agentId+"&view=experiments&experimentId="+experimentId);
    const ask = button("申请放量至 1%");
    await ask.click();
    assert.match(await $("#q-dialog").innerText(),/申请目标\s*1%/);
    assert.equal(await $("html").getAttribute("data-theme"),theme);
    await $("#q-cancel").click();
    await close();
    assert.equal((await status()).approvals.length,0);
    await ask.click();
    await submit();
    await button("驳回").click();
    await field("reason").fill("驳回首个申请");
    await submit();
    await ask.waitFor();
    assert.equal((await status()).activeBps,0);
    await ask.click();
    await submit();
    await button("批准本次").click();
    const approval = (await status()).pendingApproval;
    const dialog = await $("#q-dialog").innerText();
    for(const expected of ["0% → 1%",approval.candidateId,approval.reportDigest,experimentId])assert(dialog.includes(expected));
    await $("#q-cancel").click();
    await close();
    assert.equal((await status()).pendingApproval.approvalId,approval.approvalId);
    await button("批准本次").click();
    const pattern = "**/approvals/"+approval.approvalId+"/decisions";
    await page.route(pattern,cut);
    await field("reason").fill("   ");
    await $("#q-submit").click();
    await $("#q-form-error").filter({hasText:"请填写处理说明"}).waitFor();
    assert.equal(sent.length,0);
    await field("reason").fill("仅同意隔离测试首档");
    await dropped();
    assert.equal((await status()).activeBps,0);
    await dropped();
    assert.equal((await status()).activeBps,100);
    await field("reason").fill("换说明不能重取原回执");
    await $("#q-submit").click();
    await $("#q-form-error").filter({hasText:"申请已变化"}).waitFor();
    assert.equal(sent.length,2);
    await field("reason").fill("仅同意隔离测试首档");
    await submit();
    assert.equal(sent.length,3);
    assert.equal(new Set(sent.map(r=>r.key)).size,1);
    assert(sent[1].effectId);
    assert.deepEqual(sent[1],sent[2]);
    assert.equal((await status()).effects.length,1);
    await page.unroute(pattern,cut);

    await page.goto(base+sourceAgent+"&view=inspection&standards=1");
    await button("新建草稿").click();
    await field("sop").fill(String(width)+theme);
    await submit();
    await button("编辑草稿").waitFor();
    const sources = $("#q-main summary").filter({hasText:"模型起草来源"});
    await sources.click();
    const summary = await $("#q-main").innerText();
    for(const text of ["受理手册A","受理手册B","内容标签 · 售后","1 条有效内容"])assert(summary.includes(text));
    await button("编辑草稿").click();
    await field("title").fill("");
    await $("#q-submit").click();
    assert(await field("title").evaluate(n=>n.validity.valueMissing&&n===document.activeElement));
    await field("title").fill("经人工核实的退单标准");
    await submit();
    await button("审核发布").click();
    assert((await $("#q-dialog").innerText()).includes("经人工核实的退单标准"));
    await field("reason").fill("复核证据后采用");
    sent.length=0;
    await page.route("**/standards/drafts/*/decisions",cut);
    await dropped();
    assert.equal((await read("/agents/"+sourceAgent+"/policy")).versions.length,0);
    await dropped();
    await submit();
    assert.equal(sent.length,3);
    assert.equal(new Set(sent.map(r=>r.key)).size,1);
    assert.deepEqual(sent[1],sent[2]);
    await page.reload();
    await sources.waitFor();
    assert((await $("#q-main").innerText()).includes("经人工核实的退单标准"));
    // 生成结果无法通过校验时，旧版应继续生效，兼容输入可转为手动草稿。
    await button("新建草稿").click();
    await field("sop").fill("QA_INVALID_CONTROL");
    await submit();
    await button("编辑草稿").waitFor();
    assert((await $("#q-main").innerText()).includes("起草错误"));
    assert.equal(await button("审核发布").count(),0);
    await button("编辑草稿").click();
    assert.equal(await field("title").inputValue(),"经人工核实的退单标准");
    await field("title").fill("手动修正后的可选草稿");
    await submit();
    await button("审核发布").waitFor();
    assert((await $("#q-main").innerText()).includes("经人工核实的退单标准"));
    assert.equal(await page.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith("helm.quality.pending.")).length),0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
    assert.deepEqual(errors,[]);
    console.log(width,height,theme,"审批取消、驳回、空白纠错、超时、回执中断重试与标准起草审核通过");
  }finally{await ctx.close();}
}

(async()=>{
  const meta = await scope.fixture(process.argv[2],"product-governance");
  const browser = await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{for(const row of meta.rows)await visit(browser,meta,row);}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
