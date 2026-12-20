/* R03 真实阶段编辑器。只连接 phase1_quality.py 创建的临时回环实例。 */
"use strict";
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");

async function run() {
  const port = Number(process.argv[2]), agent = process.argv[3];
  const meta = await scope.fixture(port, "phase1-quality");
  assert.equal(agent, meta.agentId);
  assert.match(agent, /^[0-9a-f-]{36}$/);
  const url = "http://127.0.0.1:" + port + "/practice/model-ui/quality.html?agent=" + agent + "&view=stages";
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME});
  try {
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      const context = await scope.context(browser,meta,{viewport:{width,height}, colorScheme});
      const page = await context.newPage(), errors = [];
      page.setDefaultTimeout(9000);
      page.on("pageerror", e=>errors.push(e.message));
      page.on("response", r=>{if(!r.ok() && r.status()!==304)errors.push([r.status(),r.url()]);});
      const $ = s=>page.locator(s);
      const ready = async()=>{
        await page.goto(url);
        await $('#q-main[data-ready="stages"]').waitFor();
        assert.equal(await $("html").getAttribute("data-theme"), colorScheme);
        await $("#q-tools button").press("Enter");
        await $("#q-dialog[open]").waitFor();
      };
      await ready();
      const metric = $('#q-fields select[name="metricId"]'), unit = $('#q-fields select[name="sampleUnit"]');
      const direction = $('#q-fields select[name="direction"]');
      const units = ()=>unit.locator("option").evaluateAll(rows=>rows.map(r=>r.value).filter(Boolean));
      for(const key of ["successRate","errorRate","failureRate","latencyMs","resolutionRate","resolvedRate",
                         "businessSuccessRate","complaintRate","transferRate","passRate","refund"]){
        assert.deepEqual(await metric.selectOption(key), [key]);
        const business = ["resolutionRate","resolvedRate","businessSuccessRate","complaintRate","transferRate"].includes(key);
        assert.deepEqual((await units()).sort(), (business?["request","session","user","operation"]:["request","session","user"]).sort());
        const lower = ["errorRate","failureRate","latencyMs","transferRate","complaintRate"].includes(key);
        assert.equal(await direction.inputValue(), lower?"lower":"higher");
        assert(await direction.isDisabled());
      }
      await metric.selectOption("resolutionRate");
      await unit.selectOption("operation");
      await metric.selectOption("latencyMs");
      assert.equal(await unit.inputValue(),"");
      assert(!(await unit.evaluate(n=>n.validity.valid)));
      assert.match(await $("#q-fields").innerText(), /绝对门槛（毫秒）/);
      await unit.selectOption("request");
      await $('#q-fields [name="absoluteLimit"]').fill("750");
      await $("#q-submit").click();
      await $("#q-dialog").waitFor({state:"hidden"});
      await ready();
      assert.equal(await metric.inputValue(),"latencyMs");
      assert.equal(await unit.inputValue(),"request");
      assert.equal(await direction.inputValue(),"lower");
      assert((await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)) <= 1);
      await page.keyboard.press("Escape");
      await page.goto(url.replace("view=stages","view=inspection"));
      await $('#q-main[data-ready="inspection"]').waitFor();
      assert.match(await $("#q-main").innerText(), /隔离验收 · 纳入统计 1 场 · 其他来源 0 场/);
      assert.match(await $("#q-main").innerText(), /desktop-acceptance/);
      assert((await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)) <= 1);
      assert.deepEqual(errors,[]);
      await context.close();
    }
  } finally {await browser.close();}
}
run().catch(error=>{console.error(error);process.exitCode=1;});
