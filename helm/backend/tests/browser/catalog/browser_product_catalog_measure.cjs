"use strict";
// 仅装载仓库内三个固定步骤，入口与所有实际浏览器会话均限定在本次临时站点。
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const scope=require("../support/browser_fixture_scope.cjs");
const tests = new Map([
  ["native", require.resolve("./browser_native_latency.cjs")],
  ["picker", require.resolve("./browser_picker_latency.cjs")],
  ["catalog", require.resolve("./browser_catalog_latency.cjs")]
].map(([group, filename]) => [
  group, vm.runInThisContext(fs.readFileSync(filename, "utf8"), {filename})
]));

async function main(){
  const [, ,origin,output,plan]=process.argv;
  const meta=await scope.fixture(origin,"catalog-measure");
  const jobs=JSON.parse(plan);
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    const setup=await scope.context(browser,meta,{}),page=await setup.newPage();
    const scoped={newContext:opts=>scope.context(browser,meta,opts)};
    for(const [index,[group,entry,width,theme]] of jobs.entries()){
      assert(tests.has(group));
      const query=new URLSearchParams({[group==="catalog"?"test":"entry"]:entry,width,theme});
      await page.goto(meta.origin+"/fixture/refund?"+query);
      const result=await tests.get(group)(page,scoped);
      fs.writeFileSync(path.join(output,index+".json"),JSON.stringify(result),{flag:"wx"});
      console.log(index+1,group,entry,width,theme,result.p95,"未完成",result.failed);
    }
    await setup.close();
  }finally{await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
