/* 仅连接 quality_browser_fixture.py 的同源隔离站点。 */
"use strict";
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const scope = require("../support/browser_fixture_scope.cjs");
const stories = {
  traffic: require("./browser_quality_traffic.cjs"),
  inspection: require("./browser_quality_inspection.cjs"),
  outcomes: require("./browser_quality_outcomes.cjs"),
  repairs: require("./browser_quality_repairs.cjs"),
  replay: require("./browser_quality_replay.cjs"),
  gates: require("./browser_quality_gates.cjs"),
  experiments: require("./browser_quality_experiments.cjs"),
  stages: require("./browser_quality_stages.cjs")
};

async function run(browser, origin, options={}) {
  const meta = await scope.fixture(origin,"model-ui-quality-009");
  const root = meta.origin+"/practice/model-ui/";
  const matrices = options.matrix || [[1280,800,"light"],[1280,800,"dark"],[1920,1080,"light"],[1920,1080,"dark"]];
  const results = [];
  for(const [width,height,colorScheme] of matrices){
    const context = await scope.context(browser,meta,{viewport:{width,height},colorScheme});
    const errors = [];
    const key = width+"-"+colorScheme;
    context.on("page",tab=>{
      tab.on("pageerror",err=>errors.push("脚本 "+err.message));
      tab.on("console",msg=>{if(msg.type()==="error")errors.push("控制台 "+msg.text().slice(0,180));});
      tab.on("response",res=>{if(res.status()>=400)errors.push(res.status()+" "+new URL(res.url()).pathname);});
      tab.on("requestfailed",req=>{
        if(!req.failure()?.errorText?.includes("ABORTED"))errors.push("网络 "+new URL(req.url()).pathname);
      });
    });
    const p = await context.newPage();
    p.setDefaultTimeout(10000);
    const url=(view,opts={})=>root+"quality.html?"+new URLSearchParams({agent:meta.agentId,view,...opts});
    const $=s=>p.locator(s);
    const button=name=>p.getByRole("button",{name,exact:true});
    const link=name=>p.getByRole("link",{name,exact:true});
    const ready=async view=>{
      await $("#q-main[data-ready]").waitFor();
      assert.equal(await $("#q-main").getAttribute("data-ready"),view,(await $("#q-main").innerText()).slice(0,460));
      assert.equal(await $("#q-notice:visible").count(),0,"质量工作台顶部错误");
      const overflow=await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
      assert.ok(overflow<=1,view+" 超出视口 "+overflow);
    };
    const go=async(view,opts={})=>{await p.goto(url(view,opts));await ready(view);};
    const close=async()=>{await p.keyboard.press("Escape");await $("#q-dialog").waitFor({state:"hidden"});};
    const submit=async()=>{
      await $("#q-submit").click();
      await p.waitForFunction(()=>!document.querySelector("#q-dialog").open||
        (!document.querySelector("#q-submit").disabled&&document.querySelector("#q-form-error").textContent));
      assert.equal(await $("#q-dialog[open]").count(),0,await $("#q-form-error").textContent());
    };
    const capture=async name=>{
      if(!options.dir)return;
      fs.mkdirSync(options.dir,{recursive:true});
      await p.screenshot({path:path.join(options.dir,key+"-"+name+".png")});
    };
    const get=async path=>{
      const res=await scope.api(context.request,meta,meta.origin+"/api/model-ui/v1/quality"+path);
      assert.ok(res.ok(),res.status()+" "+path);
      return res.json();
    };
    const ctx={p,meta,assert,root,go,ready,button,link,$,capture,submit,close,get,first:results.length===0};
    let story="";
    try{
      await go("inspection");
      assert.equal(await p.locator("html").getAttribute("data-theme"),colorScheme);
      await $("#q-agent").selectOption(meta.otherAgentId);
      await p.waitForFunction(id=>document.querySelector("#q-agent").value===id&&document.querySelector("#q-main").dataset.ready==="inspection",meta.otherAgentId);
      assert.equal(await $("#q-main table tbody tr").count(),0);
      await $("#q-agent").selectOption(meta.agentId);await ready("inspection");
      await $(".theme-button").click();await $(".theme-button").click();
      const tested=[];
      for(story of Object.keys(stories)){
        if(options.story&&options.story!==story)continue;
        await go(story);
        await capture(story);
        await stories[story](ctx);
        assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,story+" 详情超出视口");
        tested.push(story);
      }
      assert.deepEqual(errors,[]);
      let recovery=[];
      if(!options.story){
        story="recovery";
        recovery=await require("./browser_quality_recovery.cjs")({...ctx,errors});
        assert.deepEqual(errors,[]);
      }
      results.push({width,height,colorScheme,stories:tested,seeded:!!meta.runId,recovery,errors});
    }catch(error){
      await capture(story+"-failure");
      const body=await p.locator("body").innerText().catch(()=>"");
      throw Error([key,story,p.url(),...errors,body.slice(-550),error.stack].join("\n"));
    }finally{await context.close();}
  }
  return results;
}

module.exports=run;
if(require.main===module){
  (async()=>{
    const {chromium}=require("playwright");
    const browser=await chromium.launch({...process.env.CHROME?{executablePath:process.env.CHROME}:{channel:process.env.QUALITY_BROWSER_CHANNEL||(process.platform==="darwin"?"chrome":undefined)},headless:true});
    try{
      const results=await run(browser,process.argv[2],{dir:process.env.QUALITY_SCREENSHOTS,story:process.argv[3]});
      const output=JSON.stringify(results,null,2);
      if(process.env.QUALITY_SCREENSHOTS&&!process.argv[3])fs.writeFileSync(path.join(process.env.QUALITY_SCREENSHOTS,"matrix.json"),output+"\n");
      console.log(output);
    }finally{await browser.close();}
  })().catch(e=>{console.error(e.stack);process.exitCode=1;});
}
