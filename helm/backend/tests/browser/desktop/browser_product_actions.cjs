"use strict";
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const scope = require("../support/browser_fixture_scope.cjs");

async function modal(page, opener) {
  const button = page.locator(opener);
  await page.locator(opener+":enabled").waitFor();
  await button.press("Enter");
  const dialog = page.locator("dialog[open]");
  await dialog.waitFor();
  assert(await dialog.evaluate(d => d.contains(document.activeElement)));
  const items = dialog.locator(":is(button,input,select,textarea):visible:enabled");
  for (const [start, key, end] of [[items.first(),"Shift+Tab",items.last()], [items.last(),"Tab",items.first()]]) {
    await start.focus();
    await page.keyboard.press(key);
    assert(await end.evaluate(el => el === document.activeElement), opener+" "+key);
  }
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  assert(await button.evaluate(b => b === document.activeElement), opener);
}

async function versions(page, url, m) {
  const $ = selector => page.locator(selector);
  async function rows(n) {
    await page.waitForFunction(count => document.querySelector(".vr-list:not([aria-busy])") &&
      document.querySelectorAll("[data-version-id]").length === count, n);
  }
  await page.goto(url);
  await rows(12);
  await modal(page, "#versions-create");
  await $("#versions-next").click();
  await rows(1);
  const previous = $('[data-version-id="'+m.previous+'"]');
  assert(await previous.evaluate(el => el === document.activeElement));
  await previous.press("Enter");
  await $("#versions-restore").waitFor();
  await page.reload();
  await rows(1);
  await $("#versions-restore").waitFor();
  assert.equal(await previous.getAttribute("aria-current"),"page");
  await $("#versions-query").fill("ffffffff-ffff-ffff-ffff-ffffffffffff");
  await $("#versions-search").click();
  await rows(0);
  assert.equal(await $("#versions-restore").count(),0);
  assert.match(await $(".vr-list").innerText(), /未找到/);
  await page.goto(url);
  await rows(12);
  await $("#versions-source").selectOption("repair");
  await rows(2);
  const first = $("[data-version-id]").first(), id = await first.getAttribute("data-version-id");
  await first.press("Enter");
  await $("#versions-replay").waitFor();
  await page.reload();
  await rows(2);
  assert.equal(await $("#versions-source").inputValue(),"repair");
  assert.equal(await $(".vr-list [aria-current]").getAttribute("data-version-id"),id);
  let fail = true;
  await page.route("**/versions?*", route => {
    if (fail && route.request().url().includes("sourceKind=draft")) {
      fail = false;
      return route.fulfill({status:503,json:{error:{message:"隔离读取失败"}}});
    }
    return route.fallback();
  });
  await $("#versions-source").selectOption("draft");
  await $(".vr-list button").waitFor();
  assert.equal(await $("#versions-replay").count(),0);
  await $(".vr-list button").click();
  await rows(10);
  await page.waitForFunction(() => document.activeElement.id === "versions-query");
  assert.equal(await $("#versions-source").inputValue(),"draft");
  assert.equal(await $("#versions-replay").count(),0);
}

async function mcp(page, m, name) {
  const $ = selector => page.locator(selector);
  await page.goto(m.origin+"/practice/model-ui/mcp.html");
  await $("#new-server").click();
  await $("#server-name").fill(name);
  await $("#server-url").fill(m.origin+"/mcp");
  await $("#add-tool").click();
  await $("[data-key=name]").last().fill("lookup");
  const receipts = [];
  await page.route("**/mcp/servers",async route => {
    if(route.request().method() !== "POST") return route.fallback();
    const response = await route.fetch({maxRedirects:0});
    receipts.push([response.status(),(await response.json()).id]);
    if(receipts.length === 1) return route.abort();
    return route.fulfill({response});
  });
  await $("#save-server").click();
  await $("#server-status").filter({hasText:"无法连接"}).waitFor();
  await $("#save-server").click();
  await $("#server-status").filter({hasText:"服务已保存"}).waitFor();
  assert.equal(receipts.length,2);
  assert.equal(receipts[0][0],200);
  assert(receipts[0][1]);
  assert.deepEqual(receipts[0],receipts[1]);
  await page.reload();
  const copies = $("#servers .server-item").filter({hasText:name});
  await copies.first().waitFor();
  assert.equal(await copies.count(),1);
}

async function generated(page, base) {
  const $ = selector => page.locator(selector);
  await page.goto(base+"functions.html");
  await modal(page, "#open-function-test");
  const details=await page.request.get(new URL("/api/model-ui/v1/functions/runtime?describe=true",base).href);
  assert.equal(details.status(),200);
  const {available}=await details.json();
  assert.equal(await $("#test-function").isEnabled(),available);
  if(!available){
    assert.match(await $("#runtime").innerText(),/运行环境未就绪/);
    assert.match(await $("#fn-test-hint").innerText(),/恢复后/);
    assert(await $("#publish").isDisabled());
  }
  await $("#new-function").click();
  await $("#generate-panel summary").click();
  const schema = {type:"object", properties:{n:{type:"integer"}}};
  const draft = {name:"示例",code:"def main(inputs):\n    return inputs",inputSchema:schema,outputSchema:schema};
  await page.route("**/functions/generate",route => route.fulfill({json:{draft}}));
  const original = await $("#output-schema").inputValue();
  await $("#fn-prompt").fill("测试合成结果");
  await $("#generate").click();
  await $("#apply-preview").waitFor();
  assert.equal(await $("[data-preview]").count(),4);
  await $("#fn-code").fill("# 手改内容");
  assert.equal(await $('[data-preview="fn-code"]').isChecked(),false);
  await $('[data-preview="input-schema"]').uncheck();
  await $("#fn-prompt").fill("新的需求");
  await $("#apply-preview").click();
  assert.match(await $("#preview-note").innerText(), /重新生成/);
  await $("#fn-prompt").fill("测试合成结果");
  await $("#apply-preview").click();
  assert.equal(await $("#fn-code").inputValue(),"# 手改内容");
  assert.equal(await $("#fn-name").inputValue(),draft.name);
  assert.equal(await $("#input-schema").inputValue(),original);
  assert.deepEqual(JSON.parse(await $("#output-schema").inputValue()),schema);
  await $("#fn-name").fill("应用后新编辑");
  await $("#undo-preview").click();
  assert.equal(await $("#fn-name").inputValue(),"应用后新编辑");
  assert.equal(await $("#output-schema").inputValue(),original);
  assert.equal(await $("#fn-code").inputValue(),"# 手改内容");
}

async function visit(browser,m,width,height,colorScheme) {
  const ctx = await scope.context(browser,m,{viewport:{width,height},colorScheme});
  const page = await ctx.newPage(), base = m.origin+"/practice/model-ui/", errors = [];
  page.setDefaultTimeout(10000);
  page.on("pageerror",e=>errors.push(e.message));
  try {
    await versions(page,base+"quality.html?view=versions&agent="+m.agentId,m);
    assert.equal(await page.locator("html").getAttribute("data-theme"),colorScheme);
    await mcp(page,m,"隔离回执"+width+colorScheme);
    await page.goto(base+"apis.html");
    await modal(page,"#open-api-debug");
    await generated(page,base);
    assert.deepEqual(errors,[]);
    console.log(width,height,colorScheme,"版本历史、MCP、弹窗与函数差异应用通过");
  } finally {await ctx.close();}
}

(async()=>{
  const m = await scope.fixture(process.argv[2],"product-actions");
  const browser = await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try {
    for(const [width,height] of [[1280,800],[1920,1080]])
      for(const theme of ["light","dark"]) await visit(browser,m,width,height,theme);
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
