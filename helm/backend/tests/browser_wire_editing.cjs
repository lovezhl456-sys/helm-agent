async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  const fixture=await page.request.get(origin+"/fixture/refund");
  if(!fixture.ok())throw Error("需要隔离的退款样例");
  const sample=await fixture.json(),results=[];
  for(const [width,theme] of [[1280,"dark"],[1920,"light"]]){
    const mobile=width===375;
    const ctx=await page.context().browser().newContext({viewport:{width,height:width===1280?800:1080},hasTouch:mobile,isMobile:mobile,colorScheme:theme});
    const p=await ctx.newPage(),errors=[];let step="";
    p.setDefaultTimeout(5500);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
    const stage=p.locator("#stage"), dock=stage.locator(".canvas-tools"), bar=stage.locator(".wire-context");
    const input=mobile?await ctx.newCDPSession(p):null;
    const assert=(ok,msg)=>{if(!ok)throw Error(width+" "+msg);};
    const graph=()=>stage.evaluate(c=>c.graph);
    const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
    const tap=async loc=>{
      const command=await loc.evaluate(el=>el.closest(".canvas-drawer")&&(el.dataset.cmd||el.dataset.action));
      if(command)await stage.evaluate(b=>b.controls.openActions());
      if(mobile)await loc.tap();else await loc.click();
      if(command)await stage.evaluate(b=>b.controls.close());
    };
    const press=async(pt)=>{if(mobile)await input.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[pt]});else{await p.mouse.move(pt.x,pt.y);await p.mouse.down();}};
    const move=async(pt)=>{if(mobile)await input.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[pt]});else await p.mouse.move(pt.x,pt.y,{steps:5});};
    const release=()=>mobile?input.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]}):p.mouse.up();
    const frames=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    const point=async selector=>{const box=await stage.locator(selector).boundingBox();return {x:box.x+box.width/2,y:box.y+box.height/2};};
    const world=pos=>stage.evaluate((c,p)=>{const r=c.surface.getBoundingClientRect();return {x:r.left+c.view.x+p.x*c.view.k,y:r.top+c.view.y+p.y*c.view.k};},pos);
    const frame=async(center,k)=>{await stage.evaluate((c,{center,k})=>{c.zoom(k);c.centerAt(center);},{center,k});await frames();};
    const edge=async id=>stage.locator('[data-edge="'+id+'"]').evaluate(path=>{
      const length=path.getTotalLength(),m=path.getScreenCTM();
      const a=path.getPointAtLength(length*.5).matrixTransform(m),b=path.getPointAtLength(length*.5+1).matrixTransform(m);
      const dx=b.x-a.x,dy=b.y-a.y,n=Math.hypot(dx,dy);
      return {x:a.x,y:a.y,nx:-dy/n,ny:dx/n};
    });
    async function chooseEdge(id){
      const at=await edge(id);
      const hit=await p.evaluate(pt=>document.elementFromPoint(pt.x,pt.y)?.outerHTML.slice(0,125),at);
      step="选线 "+id+" "+JSON.stringify(at)+" "+hit;
      if(mobile)await p.touchscreen.tap(at.x,at.y);else await p.mouse.click(at.x,at.y);
      await bar.locator('[data-action=target]').waitFor({state:'attached'});
    }
    try{
      await p.goto(base+"workflows.html");
      const wf=await p.evaluate(g=>ModelWorkspace.create(g),sample);
      await p.goto(base+"?workflow="+wf.id);
      await stage.locator('[data-id=review]').waitFor();
      const first=await graph(), dims=await stage.locator('[data-id=route]').evaluate(n=>[n.offsetWidth,n.offsetHeight]);
      assert(same(dims,mobile?[132,57]:[154,68]),"卡片尺寸");
      const mid={x:705,y:100},scale=mobile ? .42 : .93;
      await frame(mid,scale);
      // 改接保持边编号，松手在端口外仍按磁吸候选接线。
      await chooseEdge("refundYes");
      assert(!await p.locator("#inspector").isVisible(),"选线挤动画布");
      const oldInput=await point('[data-node=review][data-kind=in]');
      const dest=await point('[data-node=refund][data-kind=in]');
      const snapPoint={x:dest.x-17,y:dest.y-9};
      await press(oldInput);await move(snapPoint);await frames();
      assert(await stage.locator('.port.matched[data-node=refund]').count()===1,"兼容端口没有吸附");
      assert(await stage.locator(".port-hands").isVisible(),"握手反馈未出现");
      await release();await frames();
      assert((await graph()).edges.find(e=>e.id==="refundYes").to==="refund","改接终点或保留边 ID 失败");
      await tap(dock.locator('[data-cmd=undo]'));assert(same((await graph()).edges,first.edges),"改接撤销");
      await chooseEdge("refundYes");await tap(bar.locator('[data-action=source]'));
      await frame({x:1205,y:40},mobile ? .9 : 1);
      await tap(stage.locator('[data-node=refund][data-kind=out]'));
      assert(same(await graph(),first)&&await stage.locator(".wiring-note").isVisible(),"回接下游节点形成环路");
      await p.keyboard.press("Escape");
      assert(same((await graph()).edges,first.edges)&&!await stage.locator(".wiring-note").isVisible(),"取消改接");
      // 框住同一行的两个节点，松手后一起移动，一次撤销回到原图。
      await frame({x:1062,y:75},mobile ? .57 : .91);
      await tap(dock.locator('[data-cmd=box]'));
      await tap(stage.locator('[data-id=review] .node-main'));await tap(stage.locator('[data-id=refund] .node-main'));
      assert(await stage.locator(".wf-node.grouped").count()===2,"多选工具不能连续点选");
      await tap(bar.locator('[data-action=clear]'));
      const tl=await world({x:812,y:-12}),br=await world({x:1150+dims[0]+8,y:dims[1]+12});
      await press(tl);await move(br);await release();
      const picks=await stage.locator(".wf-node.grouped").evaluateAll(ns=>ns.map(n=>n.dataset.id).sort());
      assert(same(picks,["refund","review"]),"框选范围 "+picks);
      const nd=await point('[data-id=review] .node-main');
      await press(nd);await move({x:nd.x+28,y:nd.y+37});await release();
      const moved=await graph(),review=moved.nodes.find(n=>n.id==="review"),refund=moved.nodes.find(n=>n.id==="refund");
      assert(review.x!==820&&review.y!==0&&refund.x-review.x===330&&refund.y===review.y&&same(moved.edges,first.edges),"框选移动");
      await tap(dock.locator('[data-cmd=undo]'));assert(same(await graph(),first),"整组撤销");
      await tap(dock.locator('[data-cmd=select]'));if(await bar.locator('[data-action=clear]').count())await tap(bar.locator('[data-action=clear]'));
      // 以真实软线的切线作法线剪切，剪断只在松手时发生。
      await frame({x:250,y:198},mobile ? .92 : 1.08);
      await tap(dock.locator('[data-cmd=cut]'));
      const at=await edge("entry");
      await press({x:at.x-22*at.nx,y:at.y-22*at.ny});
      await move({x:at.x+22*at.nx,y:at.y+22*at.ny});await frames();
      assert(await stage.locator('.cut-target [data-edge=entry]').count()===1&&same(await graph(),first),"剪线预览");
      await release();assert((await graph()).edges.length===first.edges.length-1,"剪线提交");
      await tap(dock.locator('[data-cmd=undo]'));assert(same(await graph(),first),"剪线撤销");
      await tap(dock.locator('[data-cmd=select]'));
      await frame({x:884,y:40},mobile?1:1.1);
      await tap(stage.locator('[data-id=review] .node-main'));
      await tap(bar.locator('[data-action=copy]'));
      const copy=(await graph()).nodes.find(n=>!first.nodes.some(o=>o.id===n.id));
      assert(copy&&same(copy.config,first.nodes.find(n=>n.id==="review").config),"复制配置");
      await tap(dock.locator('[data-cmd=undo]'));
      if(await p.locator("#close-panel").isVisible())await tap(p.locator("#close-panel"));
      await frame({x:884,y:40},mobile?1:1.1);
      await tap(stage.locator('[data-id=review] .node-main'));await tap(bar.locator('[data-action=detach]'));
      assert((await graph()).nodes.length===first.nodes.length&&(await graph()).edges.length===first.edges.length-2,"断开节点");
      await tap(dock.locator('[data-cmd=undo]'));
      assert(same(await graph(),first),"断开撤销");
      const compact=await p.evaluate(()=>ModelWorkspace.create({version:1,name:"短连线让位",nodes:[
        {id:"s",type:"start",x:0,y:0},{id:"z",type:"end",x:210,y:0}
      ],edges:[{id:"short",from:"s",port:"next",to:"z"}]}));
      await p.goto(base+"?workflow="+compact.id);
      await stage.locator('[data-id=z]').waitFor();await tap(stage.locator('[data-cmd=fit]'));
      const original=await graph(),drop=await edge("short");
      if(mobile)await tap(p.locator("#open-library"));
      const item=p.locator('#node-list [data-type=prompt]'),handle=mobile?item.locator(".drag-grip"):item;
      await handle.scrollIntoViewIfNeeded();await handle.click({trial:true});
      const grip=await handle.boundingBox(),gx=grip.x+grip.width/2,gy=grip.y+grip.height/2;
      await press({x:gx,y:gy});await move({x:gx+14,y:gy});await move({x:drop.x,y:drop.y});await frames();
      assert(await stage.locator(".insert-preview:not([hidden]) path").count()===2&&same(await graph(),original),"两段插线预览");
      await release();await p.waitForFunction(()=>document.querySelector("#stage").graph.nodes.length===3);
      const inserted=await graph(),a=inserted.nodes[0],z=inserted.nodes[1],newNode=inserted.nodes[2],gap=mobile?14:22;
      assert(newNode.x-a.x>=dims[0]+gap && z.x-newNode.x>=dims[0]+gap,"插入后卡片重叠");
      await tap(dock.locator('[data-cmd=undo]'));assert(same(await graph(),original),"让位坐标与接线没有一并撤销");
      assert(!await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),"画布溢出");assert(!errors.length,errors.join(" / "));
      results.push({width,theme,card:dims,snappedOutsidePort:true,reconnected:"refundYes",cycleRejected:true,tapMulti:true,selected:picks,cut:"entry",copy:true,detach:true,insertGap:gap,undo:true});
    }catch(e){
      const state=await stage.evaluate(c=>({selection:c.selection,mode:c.mode,pending:c.pending,view:c.view}));
      throw Error(width+" "+step+" "+JSON.stringify(state)+" "+e.message);
    }finally{await ctx.close();}
  }return results;
}
