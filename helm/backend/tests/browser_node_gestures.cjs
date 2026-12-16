async page => {
  const base = new URL("/practice/model-ui/",page.url()).href, results=[];
  for (const [width,theme] of [[1440,"light"],[375,"dark"],[1440,"dark"],[375,"light"]]) {
    const touch=width===375;
    const ctx=await page.context().browser().newContext({viewport:{width,height:touch?812:900},hasTouch:touch,isMobile:touch,colorScheme:theme});
    const p=await ctx.newPage(), errors=[];
    p.setDefaultTimeout(5000);
    p.on("pageerror",e=>errors.push(e.message));p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+new URL(r.url()).pathname);});
    const cdp=touch?await ctx.newCDPSession(p):null;
    const rawTouch=(type,point)=>cdp.send("Input.dispatchTouchEvent",{type,touchPoints:point?[point]:[]});
    const graph=()=>p.locator("#stage").evaluate(c=>c.graph);
    const surface=p.locator("#stage .surface"),item=p.locator('#node-list [data-type="prompt"]');
    async function library(){
      if(touch&&!await p.locator("#library").evaluate(l=>l.classList.contains("open")))await p.locator("#open-library").tap();
      await item.scrollIntoViewIfNeeded();
    }
    async function drag(dest,cancel){
      await library();
      const handle=touch?item.locator(".drag-grip"):item, b=await handle.boundingBox();
      const from={x:b.x+b.width/2,y:b.y+b.height/2};
      if(touch)await rawTouch("touchStart",from);else{await p.mouse.move(from.x,from.y);await p.mouse.down();}
      for(let i=1;i<=8;i++){
        const pos={x:from.x+(dest.x-from.x)*i/8,y:from.y+(dest.y-from.y)*i/8};
        if(touch)await rawTouch("touchMove",pos);else await p.mouse.move(pos.x,pos.y);
      }
      if(touch)await rawTouch(cancel?"touchCancel":"touchEnd");
      else{if(cancel)await p.keyboard.press("Escape");await p.mouse.up();}
    }
    try{
      await p.goto(base+"?draft=1");await p.locator('#stage .wf-node[data-id="start"]').waitFor();
      const orig=await graph(), count=orig.nodes.length;await library();
      const eligibility=await p.evaluate(()=>["prompt","start","end","branch"].map(t=>FlowKit.canInsertOnEdge(t)));
      if(String(eligibility)!=="true,false,false,false")throw Error("插线端口资格错误");
      if(touch)await item.tap();else await item.click();
      if((await graph()).nodes.length!==count||await p.locator(".palette-ghost").count())throw Error("轻点改变了画布");
      const b=await surface.boundingBox(), dest={x:Math.round(b.x+b.width*.73),y:Math.round(b.y+b.height*.39)};
      await drag(dest,true);
      if((await graph()).nodes.length!==count||await p.locator(".palette-ghost").count())throw Error("取消后仍有拖放状态");
      await drag({x:24,y:18},false);
      if((await graph()).nodes.length!==count)throw Error("画布外松手添加了节点");
      const world=await p.locator("#stage").evaluate((c,pt)=>c.fromClient(pt.x,pt.y),dest);
      await drag(dest,false);
      await p.waitForFunction(n=>document.querySelector("#stage").graph.nodes.length===n,count+1);
      const added=(await graph()).nodes.find(n=>!orig.nodes.some(o=>o.id===n.id));
      if(added.type!=="prompt"||Math.abs(added.x-(world.x-(touch?66:77)))>2||Math.abs(added.y-(world.y-(touch?28.5:34)))>2)throw Error("落点坐标错误 "+JSON.stringify({added,world}));
      await p.locator("#close-panel").click();
      if(touch){await p.locator("#stage").evaluate(b=>b.controls.openActions());await p.locator('#stage [data-cmd="fit"]').tap();await p.locator("#stage").evaluate(b=>b.controls.close());}
      const cross=p.locator('#stage [data-id="order"] .node-remove');
      if(touch)await cross.tap();else await cross.click();
      const after=await graph();
      if(after.nodes.some(n=>n.id==="order")||after.edges.some(e=>e.from==="order"||e.to==="order")||!after.nodes.some(n=>n.id===added.id))throw Error("叉号删除目标不符");
      await p.locator("#stage .surface").focus();await p.keyboard.press("Control+z");const undo=await graph();
      if(!undo.nodes.some(n=>n.id==="order")||undo.edges.length!==orig.edges.length)throw Error("撤销未恢复连线");
      if(await p.locator('#stage [data-id="start"] .node-remove').count())throw Error("开始节点出现删除按钮");
      if(!touch){
        await item.focus();await p.keyboard.press("Enter");await p.locator(".palette-ghost").waitFor();
        await p.keyboard.press("ArrowRight");await p.keyboard.press("Enter");
        if((await graph()).nodes.length!==count+2)throw Error("键盘放置失败");
      }
      await p.reload();await p.locator('#stage [data-id="'+added.id+'"]').waitFor();
      if(errors.length)throw Error(errors.join(" / "));
      results.push({width,theme,clickAdded:0,dragAdded:1,dropCoordinates:true,cancelAdded:0,outsideAdded:0,deleteAndUndoEdges:true,persisted:true});
    } catch(e){throw Error(width+" "+theme+" "+e.stack);} finally {await ctx.close();}
  }
  return results;
}
