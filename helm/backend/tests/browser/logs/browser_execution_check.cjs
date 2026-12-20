"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const scope=require("../support/browser_fixture_scope.cjs");
const file=require.resolve("./browser_execution_journey.cjs");
const journey=require("node:vm").runInThisContext(fs.readFileSync(file,"utf8"),{filename:file});

async function verify(){
  const meta=await scope.fixture(process.argv[2],"helm-013-execution");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    const ctx=await scope.context(browser,meta,{});
    const page=await ctx.newPage();
    page.setDefaultTimeout(12000);
    await page.goto(meta.origin+"/");
    const {results,errors}=await journey(page);
    assert.deepEqual(errors,[]);
    assert.equal(results.length,4);
    for(const row of results){
      assert.deepEqual([row.before,row.cancelled,row.adopted,row.historical],[1,1,2,1]);
      assert.deepEqual([row.approvalBps,row.activeBps,row.additionalCalls],[100,0,0]);
      console.log(row.width,row.colorScheme,"原请求、巡检、归因、双侧回放、待批 1% 与当前 0%、历史修订 1 通过");
    }
    await ctx.close();
  }finally{await browser.close();}
}
verify().catch(e=>{console.error(e);process.exitCode=1;});
