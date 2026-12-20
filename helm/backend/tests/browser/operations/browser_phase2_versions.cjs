"use strict";
// 由 phase2_desktop.py 启动。所有视口操作同一套临时数据，用于核对重复创建与返回定位。
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {chromium}=require("playwright");
const scope=require("../support/browser_fixture_scope.cjs");

async function visit(browser,m,width,height,colorScheme){
  const ctx=await scope.context(browser,m,{viewport:{width,height},colorScheme});
  ctx.setDefaultTimeout(10000);
  const errors=[],key=width+"-"+colorScheme;
  ctx.on("page",tab=>{
    tab.on("pageerror",err=>errors.push(err.message));
    tab.on("console",entry=>{if(entry.type()==="error")errors.push(entry.text().slice(0,180));});
    tab.on("response",r=>{if(r.status()>=400)errors.push([r.status(),new URL(r.url()).pathname]);});
    tab.on("requestfailed",req=>{
      if(!req.failure()?.errorText?.includes("ABORTED"))errors.push(new URL(req.url()).pathname);
    });
  });
  const editor=await ctx.newPage();
  let page=editor;
  const $=s=>page.locator(s);
  const query=k=>new URL(page.url()).searchParams.get(k);
  const selected=id=>$('[data-version-id="'+id+'"]');
  const capture=async tag=>{
    const folder=process.env.QUALITY_SCREENSHOTS;
    if(!folder)return;
    fs.mkdirSync(folder,{recursive:true});
    await page.screenshot({path:path.join(folder,"versions-"+key+"-"+tag+".png")});
  };
  async function layout(){
    const overflows=await page.evaluate(()=>[document.documentElement,
      ...document.querySelectorAll("#versions-center,.vr-history,#versions-detail,.vr-record,.vr-approval")]
      .filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>n.id||n.className||n.tagName));
    assert.deepEqual(overflows,[]);
  }
  async function ready(view="versions"){
    await $('#q-main[data-ready="'+view+'"]').waitFor();
    assert.equal(query("agent"),m.agentId);
    assert.equal(await $("#q-notice:visible").count(),0);
    if(view==="versions"){
      await $("#versions-center").waitFor();
      assert.match(await $("#versions-live").innerText(),/已生效 1%[\s\S]*待生效 100%/);
      assert((await $("#versions-stable").innerText()).includes(m.stable.slice(0,8)));
    }
    await layout();
  }
  async function detail(id){
    await ready();
    assert.equal(query("releaseId"),id);
    assert((await $("#versions-detail").innerText()).includes(id));
    assert.equal(await $("#versions-experiment").count(),0,"有活动实验时不得再次申请");
  }
  async function create(kind){
    const restore=kind==="restore";
    const trigger=$(restore?"#versions-restore":"#versions-create");
    await trigger.press("Enter");
    await $("#q-dialog[open]").waitFor();
    assert((await $("#q-fields").innerText()).includes(m.stable));
    if(restore)assert((await $("#q-fields").innerText()).includes(m.previous));
    await page.keyboard.press("Escape");
    await $("#q-dialog").waitFor({state:"hidden"});
    await trigger.click();
    await $("#versions-reason").fill(restore?"在新候选核对历史配置":"核对新开场白与退款答复");
    const route=restore?"/versions/"+m.previous+"/restore-candidates":"/draft-candidates";
    const response=page.waitForResponse(r=>r.url().endsWith(route)&&r.request().method()==="POST");
    await $("#q-submit").press("Enter");
    const result=await response;
    assert.equal(result.status(),201);
    const item=await result.json();
    assert.equal(item.sourceKind,kind);
    assert.equal(item.baseReleaseId,m.stable);
    if(restore)assert.equal(item.restoreFromReleaseId,m.previous);
    await page.waitForURL(url=>url.searchParams.get("releaseId")===item.releaseId);
    await detail(item.releaseId);
    await page.reload();
    await detail(item.releaseId);
    await $("#versions-replay").click();
    await ready("replay");
    assert.equal(await $('select[name="candidateId"]').inputValue(),item.candidateId);
    assert.equal(await $('select[name="baselineReleaseId"]').inputValue(),m.stable);
    const changed=$('.q-node[data-node-id="answer"] input');
    assert(await changed.isChecked()&&await changed.isDisabled());
    await $("#q-tools .q-back").click();
    await detail(item.releaseId);
    return item.releaseId;
  }
  try{
    await editor.goto(m.origin+"/practice/model-ui/agents.html?agent="+m.agentId);
    const open=editor.locator("#agent-versions[href]");
    await open.waitFor();
    const opening=editor.locator("#ag-opening");
    assert.equal(await opening.inputValue(),"请提供退款申请时间。");
    await opening.fill("留在原页的未保存文案");
    const tab=ctx.waitForEvent("page");
    await open.press("Enter");
    page=await tab;
    await ready();
    assert.equal(await $("html").getAttribute("data-theme"),colorScheme);
    const saved=await $("#versions-detail").innerText();
    assert.match(saved,/请提供退款申请时间。/);
    assert.doesNotMatch(saved,/留在原页/);
    assert.match(saved,/核对支付凭证后说明退款进度/);
    await capture("draft");
    assert.equal(await $("[data-version-id]").count(),12);
    await $("#versions-next").click();
    await selected(m.previous).waitFor();
    assert(await $("#versions-next").isDisabled());
    await $("#versions-prev").press("Enter");
    await selected(m.previous).waitFor({state:"detached"});
    assert(await $("#versions-prev").isDisabled());
    await $("#versions-source").selectOption("repair");
    await page.waitForFunction(()=>document.querySelectorAll("[data-version-id]").length===2);
    await $("#versions-query").fill(m.active.slice(0,16));
    await $("#versions-query").press("Enter");
    await selected(m.stable).waitFor({state:"detached"});
    await selected(m.active).click();
    await detail(m.active);
    await $("#versions-compare").selectOption("custom");
    await $("#versions-compare-id").fill(m.previous);
    await $("#versions-compare-id").press("Enter");
    await detail(m.active);
    assert.equal(query("compareTo"),m.previous);
    assert((await $("#versions-tab-content").innerText()).includes(m.previous.slice(0,8)));
    await $("#versions-compare").selectOption("stable");
    await detail(m.active);
    assert.match(await $(".vr-value.before").first().innerText(),/第一代/);
    assert.match(await $(".vr-value.after").first().innerText(),/第二代/);
    await $("#versions-tab-changes").press("ArrowRight");
    const latest=$("[data-version-batch]").first();
    assert.equal(await latest.getAttribute("data-version-batch"),m.latest);
    assert.equal(await $("[data-version-batch]").count(),2);
    assert.equal(await latest.locator('a[href*="gateId='+m.latestGate+'"]').count(),1);
    await latest.getByText("逐项评测结果",{exact:true}).click();
    await latest.locator("details[open] table tbody tr").first().waitFor();
    await layout();
    await latest.getByText("查看样本",{exact:true}).click();
    await ready("replay");
    assert.equal(query("batchId"),m.latest);
    await $("#q-tools .q-back").press("Enter");
    await detail(m.active);
    assert.equal(query("tab"),"batches");
    await $("#versions-tab-batches").press("ArrowRight");
    const live=$('[data-version-experiment="'+m.second+'"]');
    assert.match(await live.innerText(),/当前实验[\s\S]*已生效 1%[\s\S]*待生效 100%/);
    assert.equal(await live.locator('a[href*="gateId='+m.oldGate+'"]').count(),1);
    const frozen=await $('[data-version-approval="'+m.frozen.approvalId+'"]').innerText();
    assert.match(frozen,/审批时冻结的报告[\s\S]*摘要已核实/);
    assert(frozen.includes(m.frozen.reportId)&&frozen.includes(m.frozen.reportDigest));
    await layout();
    await capture("traffic");
    await $('[data-version-approval="'+m.approval+'"]').getByText("查看审批",{exact:true}).click();
    await ready("experiments");
    assert.equal(query("experimentId"),m.second);
    assert.equal(query("approvalId"),m.approval);
    assert((await $('details[open] [data-q-target="approval"]').innerText()).includes(m.approval.slice(0,8)));
    await $("#q-tools .q-back").click();
    await detail(m.active);
    assert.equal(query("tab"),"traffic");
    await $("#versions-tab-traffic").press("End");
    const deps=await $("#versions-tab-content").innerText();
    assert(deps.includes(m.libraryId)&&deps.includes("共享最新"));
    await $("#versions-stable").click();
    await detail(m.stable);
    assert.equal(await $("#versions-restore").count(),0);
    await $("#versions-tab-traffic").click();
    const past=await $('[data-version-experiment="'+m.first+'"]').innerText();
    assert.match(past,/历史实验[\s\S]*最后生效 100%/);
    assert.doesNotMatch(past,/当前实验/);
    await $("#versions-draft").click();
    await ready();
    const candidate=await create("draft");
    await $("#versions-query").fill(m.previous);
    await $("#versions-search").click();
    await selected(m.previous).click();
    await detail(m.previous);
    const restore=await create("restore");
    assert.equal(new Set([candidate,restore,m.active,m.stable,m.previous]).size,5);
    assert.equal(await opening.inputValue(),"留在原页的未保存文案");
    assert.deepEqual(errors,[]);
    console.log(key,"版本检索、对照、回归、审批、冻结报告、恢复与原编辑页保留通过。");
  }catch(error){
    await capture("failure");
    const text=await $("body").innerText().catch(()=>"");
    throw Error([key,page.url(),...errors,text.slice(-580),error.stack].join("\n"));
  }finally{await ctx.close();}
}

(async()=>{
  const meta=await scope.fixture(process.argv[2],"phase2-versions");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"])
      await visit(browser,meta,width,height,theme);
  }finally{await browser.close();}
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
