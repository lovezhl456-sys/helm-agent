// 仅在隔离验收服务运行。使用真实鼠标或触控完成编辑，服务端回读保存结果。
async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/",rows=[];
  if(!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要隔离运行库");
  const sample={version:1,name:"连线编辑验收",nodes:[
    {id:"s",type:"start",name:"客户消息",x:0,y:120},
    {id:"p",type:"prompt",name:"生成回执",x:470,y:120,config:{template:"已收到 {{text}}"}},
    {id:"z",type:"end",name:"结束",x:850,y:120,config:{template:"{{text}}"}},
    {id:"alt",type:"end",name:"备用结束",x:850,y:340,config:{template:"{{text}}"}}],
    edges:[{id:"a",from:"s",port:"next",to:"p"},{id:"b",from:"p",port:"next",to:"z"}]};
  for(const [width,color] of [[1440,"dark"],[375,"light"]]){
    const touch=width===375;
    const ctx=await page.context().browser().newContext({viewport:{width,height:touch?812:900},hasTouch:touch,isMobile:touch,colorScheme:color});
    const p=await ctx.newPage(),stage=p.locator("#stage"),errors=[];
    p.setDefaultTimeout(7000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+new URL(r.url()).pathname);});
    const cdp=touch?await ctx.newCDPSession(p):null;
    const press=async({x,y})=>{if(touch)await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[{x,y}]});else{await p.mouse.move(x,y);await p.mouse.down();}};
    const move=({x,y})=>touch?cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[{x,y}]}):p.mouse.move(x,y);
    const up=()=>touch?cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]}):p.mouse.up();
    const tap=async loc=>{
      const command=await loc.evaluate(el=>el.closest(".canvas-drawer")&&(el.dataset.cmd||el.dataset.action));
      if(command)await stage.evaluate(b=>b.controls.openActions());
      if(touch)await loc.tap();else await loc.click();
      if(command)await stage.evaluate(b=>b.controls.close());
    };
    const graph=()=>stage.evaluate(c=>c.graph);
    const frame=(point,k=touch?.65:.83)=>stage.evaluate((c,[pt,scale])=>{c.zoom(scale);c.centerAt(pt);},[point,k]);
    const at=async(id,f=.5)=>stage.locator('.edge-hit[data-edge="'+id+'"]').evaluate((e,f)=>{const pt=e.getPointAtLength(e.getTotalLength()*f).matrixTransform(e.getScreenCTM());return {x:pt.x,y:pt.y};},f);
    const pick=async(id,f=.5)=>{const pt=await at(id,f);if(touch)await p.touchscreen.tap(pt.x,pt.y);else await p.mouse.click(pt.x,pt.y);};
    const center=async l=>{const r=await l.boundingBox();if(!r)throw Error("控件未显示 "+l);return {x:r.x+r.width/2,y:r.y+r.height/2};};
    const act=name=>stage.locator('.wire-context [data-action="'+name+'"]');
    const assert=(ok,msg)=>{if(!ok)throw Error(width+" "+msg);};
    const first=async()=> (await graph()).edges.find(e=>e.id==="a");
    const undo=()=>tap(stage.locator("[data-cmd=undo]"));
    const wait=fn=>p.waitForFunction(fn);
    try{
      await p.goto(base+"workflows.html");const wf=await p.evaluate(g=>ModelWorkspace.create(g),sample);
      await p.goto(base+"?workflow="+wf.id);await stage.locator(".wf-node").first().waitFor();
      await frame({x:80,y:156});
      const node=stage.locator('[data-id=s]'),start=await center(node.locator(".node-main"));
      await press(start);
      assert(await node.evaluate(n=>n.classList.contains("selected")&&n.classList.contains("dragging")),"按下即选中并抓取");
      if(!touch){
        await move({x:start.x+2,y:start.y});assert(!await stage.evaluate(c=>c.transient),"阈值内移动");
        await move({x:start.x+4,y:start.y});
        assert(await stage.evaluate(c=>c.transient!==null),"超过 3px 开始移动");
      }
      const step={x:start.x+34,y:start.y+23};
      await move(step);await up();
      const endAt=await center(node.locator(".node-main"));
      const dragError=Math.hypot(endAt.x-start.x-34,endAt.y-start.y-23);
      assert(dragError<1.5,"拖动偏差 "+dragError);
      await undo();assert((await graph()).nodes[0].x===0,"单次撤销节点拖动");
      await frame({x:304,y:152});await pick("a");
      if(await stage.locator("[data-knob]").count()!==2){
        const hit=await at("a");throw Error(width+" 独立端点手柄 "+JSON.stringify(await stage.evaluate((c,h)=>({sel:c.selection,at:document.elementFromPoint(h.x,h.y)?.outerHTML.slice(0,135),menu:c.edit.bar.innerText,view:c.view,locked:c.readOnly}),hit)));
      }
      await tap(act("bend"));await stage.locator('[data-knob="0"]').waitFor();
      const before=(await first()).points[0],knob=stage.locator('[data-knob="0"]');
      const k=await center(knob);await press(k);await move({x:k.x-12,y:k.y+38});await up();
      const bent=(await first()).points[0];
      assert(bent.y-before.y>30,"拖动菱形更新世界坐标");
      await tap(act("delete"));assert(!(await first()).points,"只删除转向点");
      await undo();assert((await first()).points[0].y===bent.y,"撤销还原弯点");
      await frame({x:310,y:179});await pick("a",.25);
      const dbl=await at("a",.73);
      if(touch){await p.touchscreen.tap(dbl.x,dbl.y);await p.touchscreen.tap(dbl.x,dbl.y);}
      else await p.mouse.dblclick(dbl.x,dbl.y);
      assert((await first()).points.length===2,"双击或双触添加第二个转向点");
      await frame({x:900,y:255},touch?.62:.95);await pick("b");
      const handle=await center(stage.locator('[data-knob=to]')),dest=await center(stage.locator('[data-node=alt][data-kind=in]'));
      await press(handle);await move(dest);await up();
      assert((await graph()).edges.find(e=>e.id==="b").to==="alt","拖线内手柄改接终点");await undo();
      await frame({x:424,y:154},touch?.43:.88);await pick("b",.34);
      const sourceKnob=await center(stage.locator('[data-knob=from]')),out=await center(stage.locator('[data-node=s][data-kind=out]'));
      await press(sourceKnob);await move(out);await up();
      assert((await graph()).edges.find(e=>e.id==="b").from==="s","拖线内手柄改接起点");await undo();
      await frame({x:304,y:182});await pick("a",.3);await tap(act("break"));
      const d=p.locator("#edge-break-dialog");await d.locator('[name=mode]').selectOption("condition");
      await d.locator('[name=field]').fill("question");await d.locator('[name=op]').selectOption("eq");
      await d.locator('[name=value]').fill("验收断点");await tap(d.getByText("保存断点"));
      await p.waitForFunction(async id=>(await ModelWorkspace.get(id)).graph.edges[0].breakpoint?.value==="验收断点",wf.id);
      const savedPoints=(await first()).points;
      const mid=await stage.evaluate(c=>{
        const span=c.fx.anchors.get("a").spans[1],path=document.createElementNS("http://www.w3.org/2000/svg","path");
        path.setAttribute("d",span.shape);const p=path.getPointAtLength(path.getTotalLength()/2);return {x:p.x,y:p.y};
      });
      await frame(mid);
      const destPt=await stage.evaluate((c,pt)=>{const r=c.surface.getBoundingClientRect();return {x:r.x+c.view.x+pt.x*c.view.k,y:r.y+c.view.y+pt.y*c.view.k};},mid);
      if(touch)await tap(p.locator("#open-library"));
      const item=p.locator('#node-list [data-type="prompt"]'),grip=touch?item.locator(".drag-grip"):item;
      await grip.scrollIntoViewIfNeeded();const src=await center(grip);await press(src);
      for(let i=1;i<=8;i++)await move({x:src.x+(destPt.x-src.x)*i/8,y:src.y+(destPt.y-src.y)*i/8});
      assert(await stage.locator(".wire-group.drop-target").count()===1,"弯曲线段拖入命中");
      await up();
      const split=(await graph()).edges,upstream=split.find(e=>e.from==="s"),downstream=split.find(e=>e.to==="p");
      assert(upstream.to===downstream.from&&upstream.points.length===1&&downstream.points.length===1&&
        JSON.stringify([upstream.points[0],downstream.points[0]])===JSON.stringify(savedPoints)&&upstream.breakpoint.value==="验收断点","拆线保留两侧弯点和原上游的数据断点");
      if(await p.locator("#close-panel").isVisible())await tap(p.locator("#close-panel"));
      await undo();await p.waitForFunction(async id=>(await ModelWorkspace.get(id)).graph.edges[0].id==="a",wf.id);
      await p.reload();await stage.locator(".break-dot").waitFor();
      assert((await first()).points.length===2,"保存重开丢失弯点");
      await frame({x:304,y:182});await pick("a",.3);await tap(act("break"));
      await d.locator('[name=field]').fill("vars..amount");await tap(d.getByText("保存断点"));
      assert(!!await d.locator(".break-error").innerText(),"条件校验");
      await tap(d.locator("[data-remove]"));assert(!(await first()).breakpoint,"移除断点");await undo();
      await tap(p.locator("#open-run"));await p.locator("#test-input").fill("验收断点");await tap(p.locator("#run-button"));
      await p.locator(".edge-pause").waitFor();const runId=new URL(p.url()).searchParams.get("run");
      const snap=await p.evaluate(id=>ModelWorkspace.snapshot(id),runId);
      assert(snap.pendingBreakpoint.edgeId==="a"&&snap.nodes.find(n=>n.nodeId==="p").state==="pending"&&snap.pendingBreakpoint.payload.text==="验收断点","真实暂停位置及数据");
      await p.reload();await p.locator(".edge-pause").waitFor();
      assert((await p.locator(".edge-pause pre").innerText()).includes("验收断点"),"右栏断点数据");
      assert(await stage.locator("[data-knob]").count()===0,"历史与运行画布误显示编辑手柄");
      await tap(p.getByRole("button",{name:"放行并继续"}));await wait(()=>document.querySelector("#run-state").dataset.state==="done");
      const done=await p.evaluate(id=>ModelWorkspace.snapshot(id),runId);
      assert(done.outputs.some(o=>o.text==="已收到 验收断点"),"结束节点输出");
      assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"页面横向溢出");
      await p.goto(base+"logs.html?runId="+runId);
      await tap(p.locator("#trace-events summary"));
      await p.locator("#event-list").getByText("命中连线断点",{exact:false}).waitFor();
      await p.locator("#event-list").getByText("断点已放行",{exact:false}).waitFor();
      assert(!errors.length,"浏览器错误 "+errors.join(" / "));
      rows.push({width,color,dragErrorPx:Math.round(dragError*100)/100,pointsAfterReload:2,split:"1+1",reconnected:true,pausedBefore:"p",payload:snap.pendingBreakpoint.payload.text,output:done.outputs[0].text});
    }finally{await ctx.close();}
  }
  return rows;
}
