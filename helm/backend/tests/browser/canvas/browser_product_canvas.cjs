"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const scope=require("../support/browser_fixture_scope.cjs");
const timing=require("./canvas_timing.cjs");

async function visit(browser,data,id,width,height,colorScheme){
  const ctx=await scope.context(browser,data,{viewport:{width,height},colorScheme,reducedMotion:"reduce"});
  const page=await ctx.newPage(),errors=[];
  const endpoint=data.origin+"/api/model-ui/v1/workflows/"+id;
  let denied=0,outage=false,failedReads=0,writes=0;
  page.setDefaultTimeout(7500);
  page.on("pageerror",err=>errors.push(err.message));
  page.on("response",r=>{
    if(r.status()>=400&&!([503,401,403].includes(r.status())&&r.url()===endpoint))errors.push([new URL(r.url()).pathname,r.status()]);
  });
  await page.route(endpoint,route=>{
    const method=route.request().method();
    if(method==="PUT")writes++;
    if(denied)return route.fulfill({status:denied,json:{error:{code:"ACCESS_DENIED",message:"无权查看"}}});
    if(!outage)return route.fallback();
    if(method==="GET")failedReads++;
    return route.fulfill({status:503,json:{error:{code:"STORE_UNAVAILABLE",message:"模拟服务暂时不可用"}}});
  });
  const board=page.locator("#stage"),el=s=>page.locator(s).first();
  const state=()=>board.evaluate(b=>({graph:b.graph,selected:b.selection,group:b.edit.nodes.size,mode:b.mode,
    zoom:b.view.k,scroll:[b.surface.scrollLeft,b.surface.scrollTop]}));
  const next=()=>page.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
  const frame=async key=>{
    const dir=process.env.QUALITY_SCREENSHOTS;
    if(dir){fs.mkdirSync(dir,{recursive:true});await page.screenshot({path:path.join(dir,"canvas-"+width+"-"+colorScheme+"-"+key+".png")});}
  };
  const open=async key=>{
    await page.goto(data.origin+"/practice/model-ui/?workflow="+key);
    await el('#stage [data-id="start"]').waitFor();
    await next();
  };
  const command=async cmd=>{
    const toggler=el(".canvas-drawer summary");
    if(!await el(".canvas-drawer").evaluate(d=>d.open))await toggler.click();
    await el("#stage [data-tab=actions]").click();
    await el("#stage [data-cmd="+cmd+"]").click();
    if(await el(".canvas-drawer").evaluate(d=>d.open))await toggler.click();
    await next();
  };
  const center=async selector=>{
    const rect=await el(selector).boundingBox();
    return {x:rect.x+rect.width/2,y:rect.y+rect.height/2};
  };
  const saved=()=>page.waitForFunction(()=>document.querySelector("#save-state").dataset.ok==="true");
  const read=async()=>(await scope.api(page.request,data,endpoint)).json();
  const save=async()=>{await el("#save-definition").click();await saved();};
  try{
    await open(data.large);
    assert.equal(await page.locator("html").getAttribute("data-theme"),colorScheme);
    await frame("entry");
    await el("a.skip").press("Enter");
    await page.keyboard.press("Tab");
    assert.equal(await page.locator(".canvas-skip:focus").count(),1);
    await page.keyboard.press("Enter");
    assert.equal(await page.locator(".quick-view button:focus").count(),1);
    await el("a.skip").press("Enter");
    for(let n=0;n<9;n++)await page.keyboard.press("Tab");
    assert.equal(await page.locator(".edge-hit:focus").count(),1);
    assert.deepEqual((await state()).scroll,[0,0]);
    const pos=await el("#stage .edge-hit:focus").evaluate(line=>{
      const p=line.getPointAtLength(line.getTotalLength()/2).matrixTransform(line.getScreenCTM());
      const r=line.closest(".surface").getBoundingClientRect();
      return r.left<=p.x&&p.x<=r.right&&r.top<=p.y&&p.y<=r.bottom;
    });
    assert(pos);
    const step6="#stage [data-id=step6] .node-main";
    const anchor=await center(step6),zoom=(await state()).zoom;
    await page.mouse.move(anchor.x,anchor.y);await page.mouse.wheel(0,-150);
    await page.waitForFunction(k=>document.querySelector("#stage").view.k>k,zoom);
    const target=await center(step6),drift=Math.hypot(target.x-anchor.x,target.y-anchor.y);
    assert(drift<=1,"滚轮中心漂移 "+drift);
    await frame("focus");
    await el("[data-quick=fit]").click();
    const complete=await board.evaluate(b=>{
      const frame=b.surface.getBoundingClientRect();
      return [...b.nodeEls.values()].filter(el=>{
        const r=el.getBoundingClientRect();
        return r.left>=frame.left&&r.right<=frame.right&&r.top>=frame.top&&r.bottom<=frame.bottom;
      }).length;
    });
    assert.equal(complete,24);
    await el("#locate-node").focus();await page.keyboard.press("ArrowDown");await page.keyboard.press("Enter");
    assert.equal(await el("#panel-title:focus").count(),1);
    await page.keyboard.press("Escape");assert.equal(await el("#locate-node:focus").count(),1);
    for(const [open,first,last] of [
      ["#open-generate","#generate-close","#generate-submit"],
      ["#open-templates","#close-templates","#create-scene"]
    ]){
      await el(open).press("Enter");
      await el(last+":enabled").waitFor();
      await el(last).press("Tab");
      assert.equal(await el(first+":focus").count(),1);
      await page.keyboard.press("Shift+Tab");
      assert.equal(await el(last+":focus").count(),1);
      await page.keyboard.press("Escape");
      await el("dialog:modal").waitFor({state:"hidden"});
      assert.equal(await el(open+":focus").count(),1);
    }
    await open(id);
    const original=await state();
    const node="#stage [data-id=step1] .node-main";
    await el(node).click();await command("pan");
    await page.keyboard.press("Delete");
    assert.deepEqual((await state()).graph,original.graph);
    await command("box");await el(node).click();
    assert.equal((await state()).group,1);
    await command("pan");await page.keyboard.press("Backspace");
    const pan=await state();
    assert.equal(pan.mode,"pan");assert.equal(pan.group,0);
    assert.deepEqual(pan.graph,original.graph);
    await command("select");
    const at=await center(node);
    await page.mouse.move(at.x,at.y);await page.mouse.down();
    await page.mouse.move(at.x+44,at.y+55,{steps:4});await page.keyboard.press("Escape");await page.mouse.up();
    assert.deepEqual((await state()).graph,original.graph);
    assert.equal(await page.locator(".wf-node.dragging").count(),0);
    await save();assert.equal(writes,0);
    const wire=await el("#stage .edge-hit").evaluate(line=>{
      const p=line.getPointAtLength(line.getTotalLength()/2).matrixTransform(line.getScreenCTM());
      return {x:p.x,y:p.y};
    });
    const entry=await center("#node-list [data-type=prompt]");
    await page.mouse.move(entry.x,entry.y);await page.mouse.down();
    await page.mouse.move(wire.x,wire.y,{steps:8});await next();
    assert.equal(await page.locator("#stage .insert-preview:not([hidden]) path").count(),2);
    assert.deepEqual((await state()).graph,original.graph);
    await page.mouse.up();await next();
    const inserted=(await state()).graph;
    assert.equal(inserted.nodes.length,5);assert.equal(inserted.edges.length,4);
    await el("#stage .surface").focus();
    await page.keyboard.press("Control+z");assert.deepEqual((await state()).graph,original.graph);
    await el("#stage [data-id=start] .port.out").click();
    assert(await board.evaluate(b=>Boolean(b.pending)));
    await page.keyboard.press("Escape");assert(await board.evaluate(b=>!b.pending));
    assert.deepEqual((await state()).graph,original.graph);
    // 正常删除与撤销仍恢复原位置及两侧连线。
    await el(node).click();await page.keyboard.press("Delete");
    assert.equal((await state()).graph.nodes.length,3);
    await page.keyboard.press("Control+z");assert.deepEqual((await state()).graph,original.graph);
    await save();
    const savedBeforeFailure=await read(),priorWrites=writes;
    outage=true;
    await open(id);
    const offline=el("#save-state");
    assert.equal(await offline.innerText(),"离线草稿");
    const button=await center("#save-definition");
    await page.mouse.move(button.x,button.y);await page.mouse.down();
    await page.mouse.move(button.x-150,button.y+80);await page.mouse.up();await next();
    assert.equal(failedReads,1);
    await el("#save-definition").click();
    await page.waitForFunction(()=>document.querySelector("#save-state").textContent==="离线草稿");
    assert.equal(failedReads,2);
    assert.equal(writes,priorWrites);
    await frame("offline");
    outage=false;
    await save();
    assert.equal(writes,priorWrites);
    assert.equal((await read()).revision,savedBeforeFailure.revision);
    // 保存失败后重开仍可恢复草稿。恢复服务后只提交一次，不重复新建。
    outage=true;
    const name="画布草稿-"+width+"-"+colorScheme;
    await el("#flow-name").fill(name);await el("#save-definition").click();
    await page.waitForFunction(()=>document.querySelector("#save-state").textContent==="尚未保存");
    await open(id);assert.equal(await el("#flow-name").inputValue(),name);
    outage=false;await save();
    await open(id);assert.equal(await el("#flow-name").inputValue(),name);
    assert.equal((await read()).revision,savedBeforeFailure.revision+1);
    // 缓存与服务器版本分叉，不能把旧版当作刚保存的版本。
    outage=true;await open(id);
    const latest=await read(),renamed="另一位编排人";
    const req=await scope.api(page.request,data,endpoint,{method:"PATCH",headers:{Origin:data.origin},
      data:{name:renamed,revision:latest.revision}});
    assert.equal(req.status(),200);
    outage=false;await el("#save-definition").click();
    await el("#copy-definition").waitFor();
    assert.equal(await offline.innerText(),"版本冲突");
    assert.equal(await el("#flow-name").inputValue(),name);
    assert.equal((await read()).graph.name,renamed);
    await frame("conflict");
    // 服务器明确拒绝时，不能把上次打开的本机副本当离线草稿显示。
    for(denied of [403,401,503]){
      await page.reload();
      await page.waitForFunction(()=>["离线草稿","载入失败"].includes(document.querySelector("#save-state").textContent));
      assert.equal(await offline.innerText(),"载入失败");
      assert.equal(await page.locator("#stage [data-id=start]").count(),0);
    }
    denied=0;
    await el("#reload-definition").click();
    await el("#copy-definition").waitFor();
    assert.equal(await offline.innerText(),"版本冲突");
    assert.equal(await el("#flow-name").inputValue(),name);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({width,height,colorScheme,complete,drift,preserved:pan.graph.nodes.length,failedReads,
      retryRevision:savedBeforeFailure.revision+1,conflict:true,errors}));
  }finally{await ctx.close();}
}

(async()=>{
  const data=await scope.fixture(process.argv[2],"canvas-product");
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    let n=0;
    for(const [width,height] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"]){
      await timing(browser,data,data.timing[n],width,height,theme);
      await visit(browser,data,data.examples[n++],width,height,theme);
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
