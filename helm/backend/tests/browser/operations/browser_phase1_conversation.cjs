const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const scope=require("../support/browser_fixture_scope.cjs");
const params=JSON.parse(process.argv[2]);
const base=scope.localOrigin(params.port)+"/practice/model-ui/";

async function mappings(page,tag) {
  await page.goto(base+"apis.html");
  const $=selector=>page.locator(selector);
  await $("#api-new").click();
  const title="字段映射检查"+tag;
  await $("#api-name").fill(title);
  await $("#api-url").fill(params.model+"/local");
  await $("#api-add-out").click();
  const name=$("#api-outputs [data-field=name]");
  await $("#api-outputs [data-field=type]").selectOption("object");
  await $("#api-outputs [data-field=path]").fill("$");
  for(const key of ["session","message","system","vars","nodes","_scopeWrites","approved"]){
    await name.fill(key);
    await $("#api-save").click();
    await $("#api-status").filter({hasText:"保留字段"}).waitFor();
    assert(await name.evaluate(e=>document.activeElement===e));
  }
  await name.fill("lookupInfo");
  await $("#api-save").click();
  await $("#api-version").filter({hasText:"修订 1"}).waitFor();
  await page.reload();
  await $("#api-list button").filter({hasText:title}).click();
  assert.equal(await name.inputValue(),"lookupInfo");
}

async function canvas(page,scope,workflow) {
  const path=scope==="workflow"?"vars.order":scope+".order";
  const $=selector=>page.locator(selector);
  await page.goto(base+"?workflow="+workflow);
  await $('#stage .wf-node[data-id=send]').waitFor();
  await $('#locate-node').selectOption('send');
  const input=$('.asset-binding input[placeholder=字段路径]');
  await input.waitFor();
  if(scope==="workflow")await input.fill(path);
  else await $('.asset-binding .asset-vars').selectOption(path);
  assert.equal(await input.inputValue(),path);
  await page.getByRole("button",{name:"应用输入映射",exact:true}).click();
  await $("#save-definition").click();
  await $("#save-state").filter({hasText:"已保存"}).waitFor();
  await page.reload();
  await $('#stage .wf-node[data-id=send]').waitFor();
  await $("#locate-node").selectOption("send");
  await input.waitFor();
  assert.equal(await input.inputValue(),path);
  await $("#close-panel").click();
  await $("#open-run").click();
  await $("#test-input").fill("请改为 B2048");
  await $("#run-button").click();
  await page.getByRole("button",{name:"确认本次调用",exact:true}).click();
  if (scope==="workflow") {
    const pending=$("#run-result .review-box");
    await pending.waitFor();
    assert.match(await pending.innerText(),/B2048[\s\S]*POST[\s\S]*"order":"B2048"/);
    await pending.getByRole("button",{name:"通过并继续",exact:true}).click();
  }
  await $(".result-box").first().filter({hasText:"accepted"}).waitFor();
}

async function localExecution(page) {
  const output=await page.evaluate(async()=>{
    const n=(id,type,config={})=>({id,name:id,type,config,x:1,y:1});
    const edge=(from,to)=>({id:from+"-"+to,from,to,port:"next"});
    const results=[];
    for(const reverse of [false,true])for(const both of [false,true]){
      const order=reverse?["right","left"]:["left","right"];
      const variable=(id,value)=>n(id,"variable",{key:"order",value});
      const graph={name:"订单更正",version:1,
        nodes:[n("s","start"),variable("original","A1024"),variable("left","B2048"),
          both?variable("right","C3072"):n("right","prompt",{template:"附加说明"}),
          n("join","merge"),n("end","end",{template:"{{vars.order}}"})],
        edges:[edge("s","original"),edge("original","left"),edge("original","right"),
          ...order.map(from=>edge(from,"join")),edge("join","end")]};
      const result=await window.FlowKit.runGraph(graph,"测试",{pace:0});
      results.push(result[0].text);
    }
    return results;
  });
  assert.deepEqual(output,["B2048","C3072","B2048","C3072"]);
}

(async()=>{
  const meta=await scope.fixture(params.port,"phase1-conversation");
  assert.equal(scope.localOrigin(params.model),meta.model);
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    for (const [i,context] of [{viewport:{width:1280,height:800},colorScheme:"light"},
                              {viewport:{width:1920,height:1080},colorScheme:"dark"}].entries()){
      const ctx=await scope.context(browser,meta,context);
      const page=await ctx.newPage();
      page.setDefaultTimeout(12000);
      const errors=[];
      page.on("pageerror",e=>errors.push(e.message));
      page.on("response",r=>{if(r.status()>=400)errors.push([r.status(),new URL(r.url()).pathname]);});
      await mappings(page,context.colorScheme);
      for (const [scope,wf] of Object.entries(params.runs[i]))await canvas(page,scope,wf);
      await localExecution(page);
      assert.deepEqual(errors,[]);
      await ctx.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
