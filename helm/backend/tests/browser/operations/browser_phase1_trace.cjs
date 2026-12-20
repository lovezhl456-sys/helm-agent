"use strict";
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const scope = require("../support/browser_fixture_scope.cjs");
const story = require("node:vm").runInThisContext(require("node:fs").readFileSync(require.resolve("../logs/browser_request_trace.cjs"),"utf8"));
const port=Number(process.argv[2]);
(async()=>{
  const meta=await scope.fixture(port,"phase1-trace");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try {
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      const errors=[];
      const ctx=await scope.context(browser,meta,{viewport:{width,height},colorScheme});
      const page=await ctx.newPage();
      page.on("pageerror",e=>errors.push(e.message));
      page.setDefaultTimeout(6000);
      await page.goto("http://127.0.0.1:"+port+"/");
      const result=await story(page);
      assert.deepEqual(errors,[]);
      console.log(JSON.stringify({width,height,colorScheme,documentHeight:result.height,restored:result.restored}));
      await ctx.close();
    }
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
