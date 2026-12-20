"use strict";
const assert=require("node:assert/strict");
const scope=require("../support/browser_fixture_scope.cjs");

async function saveInFlight(page,data,endpoint){
  const name=page.locator("#flow-name"),save=page.locator("#save-definition");
  const read=async()=>(await scope.api(page.request,data,endpoint)).json();
  const base=(await read()).revision,attempts=[];
  const state=text=>page.waitForFunction(message=>document.querySelector("#save-state").textContent===message,text);
  const labels=["第一稿","第二稿","重试稿"];
  let unblock,committed;
  const gate=new Promise(resolve=>unblock=resolve);
  const firstWrite=new Promise((resolve,reject)=>{
    committed=resolve;
    AbortSignal.timeout(10000).addEventListener("abort",()=>reject(Error("第一稿未收到服务端响应")));
  });
  const respond=async route=>{
    const request=route.request();
    if(request.method()!=="PUT")return route.fallback();
    const {revision,graph}=request.postDataJSON(),index=attempts.length;
    const row={revision,name:graph.name};
    attempts.push(row);
    if(index===2){
      row.status=503;
      return route.fulfill({status:503,json:{error:{code:"STORE_UNAVAILABLE",message:"本机模拟暂不可用"}}});
    }
    const response=await route.fetch({maxRedirects:0});
    row.status=response.status();
    // 数据库已经写入第一稿，但页面尚未得到回执。
    if(index===0){committed();await gate;}
    return route.fulfill({response});
  };
  await page.route(endpoint,respond);
  try{
    await name.evaluate(input=>{
      input.keys=[];
      window.addEventListener("keydown",event=>{
        if(event.key.toLowerCase()==="s")input.keys.push([event.metaKey,event.ctrlKey,event.defaultPrevented]);
      });
    });
    await name.fill(labels[0]);await page.keyboard.press("Meta+s");
    await state("正在保存…");
    await firstWrite;
    await name.fill(labels[1]);await page.keyboard.press("Control+s");
    // 第二笔跨过 450 ms 自动保存窗口后也不能复用第一笔修订号。
    await page.waitForTimeout(510);
    assert.equal(await name.inputValue(),labels[1]);
    assert.equal(await page.locator("#stage").evaluate(b=>b.graph.name),labels[1]);
    assert.deepEqual(await name.evaluate(e=>e.keys),[[true,false,true],[false,true,true]]);
    assert.equal(attempts.length,1);
    assert.equal((await read()).graph.name,labels[0]);
    unblock();
    await state("已保存 · 修订 "+(base+2));
    assert.equal(await name.inputValue(),labels[1]);
    assert.equal((await read()).graph.name,labels[1]);
    await name.fill(labels[2]);await page.keyboard.press("Meta+s");
    await state("尚未保存");
    assert(await page.locator("#workspace-notice").isVisible());
    assert.equal(await name.inputValue(),labels[2]);
    assert.equal((await read()).revision,base+2);
    await save.click();await state("已保存 · 修订 "+(base+3));
    await page.reload();await state("已保存 · 修订 "+(base+3));
    assert.equal(await name.inputValue(),labels[2]);
    const final=await read();
    assert.equal(final.graph.name,labels[2]);assert.equal(final.revision,base+3);
    assert.deepEqual(attempts.map(a=>a.revision),[base,base+1,base+2,base+2]);
    assert.deepEqual(attempts.map(a=>a.status),[200,200,503,200]);
    assert.deepEqual(attempts.map(a=>a.name),[...labels,labels[2]]);
    return {attempts,final:final.revision};
  }finally{unblock();await page.unroute(endpoint,respond);}
}

async function navigate(page,id){
  await page.locator("a.app-name.work-nav").press("Enter");
  await page.waitForURL(u=>u.pathname.endsWith("/workflows.html"));
  const query=page.locator("#workflow-q");
  await page.locator(".wf-title").first().waitFor();
  await page.locator("body").press("/");
  assert(await query.evaluate(e=>document.activeElement===e));
  await query.fill(id);await query.press("Enter");
  await page.waitForFunction(id=>{
    const rows=document.querySelectorAll(".wf-title");
    return rows.length===1&&rows[0].dataset.catalogId===id&&rows[0].textContent==="重试稿";
  },id);
  await page.locator(".wf-title").press("Enter");
  await page.waitForURL(u=>u.searchParams.get("workflow")===id);
  await page.locator("#stage [data-id=step1]").waitFor();
  assert.equal(await page.locator("#flow-name").inputValue(),"重试稿");
}

async function toggleTools(page,profile){
  const drawer=page.locator("#stage .canvas-drawer"),summary=drawer.locator("summary");
  const rect=await summary.boundingBox(),toggles=[];
  for(let i=0;i<3;i++){
    await page.mouse.click(rect.x+rect.width/2,rect.y+rect.height/2);
    toggles.push(await drawer.evaluate(d=>d.open));
  }
  assert.deepEqual(toggles,[true,false,true]);
  const transitions=await drawer.evaluate(d=>d.getAnimations({subtree:true}).length);
  await drawer.locator("[data-tab=actions]").click();
  for(const cmd of ["pan","select"]){
    await drawer.locator("[data-cmd="+cmd+"]").click();
    assert.equal(await page.locator("#stage").evaluate(b=>b.mode),cmd);
  }
  if(profile==="whip"){
    await drawer.locator('[data-choice=interaction][data-value=spring]').click();
    await drawer.locator('[data-choice=profile][data-value=whip]').click();
  }
  await summary.click();assert.equal(await drawer.evaluate(d=>d.open),false);
  return {toggles,transitions};
}

async function interruptFlight(page,command){
  const board=page.locator("#stage");
  await board.locator(".canvas-drawer summary").click();
  await board.locator("[data-fly]").selectOption("end");
  // 在同一动画循环中复现，保证操作发生于飞行中而非等飞行结束才点击。
  const result=await board.evaluate(async(b,cmd)=>{
    const frame=()=>new Promise(requestAnimationFrame);
    const start={...b.view};
    b.querySelector("[data-do=fly]").click();
    do{await frame();}while(b.controls.scene.flight&&Math.abs(b.view.x-start.x)<1);
    const active=!!b.controls.scene.flight,before={...b.view};
    if(cmd==="arrow"){
      b.surface.focus();
      b.surface.dispatchEvent(new KeyboardEvent("keydown",{bubbles:true,cancelable:true,key:"ArrowRight"}));
    }else b.querySelector("[data-quick="+cmd+"]").click();
    const after={...b.view},cancelled=!b.controls.scene.flight;
    // 飞行动画结束后也不能再改回旧目标。
    do{await frame();}while(b.controls.scene.flight);
    return {cmd,start,before,after,final:{...b.view},active,cancelled};
  },command);
  assert(result.active&&result.cancelled,JSON.stringify(result));
  assert.deepEqual(result.final,result.after);
  if(command==="fit")assert.deepEqual(result.after,result.start);
  if(command==="plus")assert(result.after.k>result.before.k);
  if(command==="minus")assert(result.after.k<result.before.k);
  if(command==="arrow")assert.equal(result.after.x,result.before.x-50);
  await board.locator("[data-quick=fit]").click();
  return result;
}

// 追踪 SVG 的实际几何中点与端口。停稳时间只作观察值，不把动画超时保护当作设计预算。
async function cable(page,dy,reduced){
  const node=page.locator("#stage [data-id=step1] .node-main"),box=await node.boundingBox();
  const x=box.x+box.width/2,y=box.y+box.height/2;
  await page.mouse.move(x,y);await page.mouse.down();
  await page.mouse.move(x,y+dy,{steps:4});
  await page.evaluate(()=>{
    const board=document.querySelector("#stage");
    window.cableSample=new Promise((resolve,reject)=>{
      document.addEventListener("pointerup",()=>{
        const start=performance.now(),frames=[];
        let stable=0,previous;
        const sample=()=>{
          const path=board.edgeEls.get(board.graph.edges[0].id).querySelector(".edge-visible");
          const d=path.getAttribute("d"),length=path.getTotalLength(),mid=path.getPointAtLength(length/2);
          const endpoint=path.getPointAtLength(length),port=board.point("step1","in","input");
          const awake=board.fx.rope.awake,time=performance.now()-start;
          frames.push([+time.toFixed(2),+mid.x.toFixed(3),+mid.y.toFixed(3),awake,
            +Math.hypot(endpoint.x-port.x,endpoint.y-port.y).toFixed(3)]);
          stable=awake||d!==previous?0:stable+1;
          previous=d;
          if(stable>=14)return resolve({frames,profile:board.fx.options.profile,zoom:board.view.k});
          if(time>12000)return reject(Error("软线未停稳"));
          requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
      },{capture:true,once:true});
    });
  });
  await page.mouse.up();
  const {frames,profile,zoom}=await page.evaluate(()=>window.cableSample);
  const end=await node.boundingBox();
  assert(Math.abs(end.y-box.y-dy)<1,"节点应停在松手处");
  const moving=frames.filter(r=>r[3]);
  assert.equal(moving.length>0,!reduced);
  assert(frames.slice(-14).every(r=>!r[3]&&r[4]<0.1));
  const rest=frames.at(-1)[2];
  let sign=0,crossings=0,overshoot=0;
  for(const row of frames){
    const distance=(row[2]-rest)*zoom;
    if(Math.abs(distance)<=.1)continue;
    if(!sign)sign=Math.sign(distance);
    if(Math.sign(distance)!==sign){crossings++;sign=-sign;}
    if(crossings===1)overshoot=Math.max(overshoot,Math.abs(distance));
  }
  return {dy,profile,zoom,reduced,stable:frames.at(-15)[0],crossings,
    overshoot:+overshoot.toFixed(2),frameCount:frames.length,frames};
}

module.exports=async function timing(browser,data,id,width,height,colorScheme){
  const ctx=await scope.context(browser,data,{viewport:{width,height},colorScheme,reducedMotion:"no-preference"});
  try{
    const page=await ctx.newPage(),errors=[];
    page.setDefaultTimeout(10000);
    const endpoint=data.origin+"/api/model-ui/v1/workflows/"+id;
    page.on("pageerror",e=>errors.push(e.message));
    page.on("response",r=>{
      if(r.status()>=400&&!(r.url()===endpoint&&r.request().method()==="PUT"&&r.status()===503))
        errors.push([new URL(r.url()).pathname,r.status()]);
    });
    await page.goto(data.origin+"/practice/model-ui/?workflow="+id);
    await page.locator("#stage [data-id=step1]").waitFor();
    const revisions=await saveInFlight(page,data,endpoint);
    await navigate(page,id);
    const narrow=width===1280,light=colorScheme==="light";
    const profile=narrow===light?"rope":"whip";
    const drawer=await toggleTools(page,profile),samples=[];
    const flight=await interruptFlight(page,narrow?(light?"fit":"plus"):(light?"minus":"arrow"));
    for(const [dy,reduced] of [[24,false],[-90,false],[90,true],[-24,true]]){
      if(reduced&&!samples.at(-1).reduced){
        await page.emulateMedia({reducedMotion:"reduce"});
        await page.waitForFunction(()=>document.querySelector("#stage").fx.reduced.matches);
      }
      const sample=await cable(page,dy,reduced);
      assert.equal(sample.profile,profile);
      samples.push(sample);
    }
    await page.locator("#save-definition").click();
    await page.waitForFunction(()=>document.querySelector("#save-state").dataset.ok==="true");
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({width,height,colorScheme,revisions,drawer,flight,errors,
      samples:process.env.HELM_CANVAS_TRACE==="1"?samples:samples.map(({frames,...s})=>s)}));
  }finally{await ctx.close();}
};
