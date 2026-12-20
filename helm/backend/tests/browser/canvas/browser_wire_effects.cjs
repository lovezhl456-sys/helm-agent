async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  const response=await page.request.get(origin+"/fixture/refund");
  if(!response.ok())throw Error("需要隔离样例");
  const fixture=await response.json();
  const ctx=await page.context().browser().newContext({viewport:{width:1440,height:900}});
  const p=await ctx.newPage();p.setDefaultTimeout(4500);
  const assert=(v,msg)=>{if(!v)throw Error(msg);};
  const stage=p.locator("#stage"), report={combinations:[]};
  async function fit(){
    if(await p.locator("#close-panel").isVisible())await p.locator("#close-panel").click();
    await stage.evaluate(c=>c.fit());
  }
  const target=async id=>stage.locator('[data-edge="'+id+'"]').evaluate(path=>{
    const pt=path.getPointAtLength(path.getTotalLength()/2).matrixTransform(path.getScreenCTM());
    return {x:pt.x,y:pt.y};
  });
  try{
    await p.goto(base+"workflows.html");
    const wf=await p.evaluate(g=>ModelWorkspace.create(g),fixture);
    await p.goto(base+"?workflow="+wf.id);
    await stage.locator('[data-id="review"]').waitFor();await fit();
    const edge=stage.locator(".edge-hit[data-edge=refundYes]");
    const options=stage.locator(".canvas-drawer"),toggle=options.locator("summary"),arc=options.locator('[data-pref=arc]');
    for(const [c,a] of [[true,true],[false,true],[true,false],[false,false]]){
      await fit();await toggle.click();
      await options.locator('[data-choice=style][data-value='+(c?'comet':'off')+']').click();
      await arc.setChecked(a);await toggle.click();
      const particle=stage.locator(".comet-layer"),discharge=stage.locator(".arc-layer");
      await particle.waitFor({state:c?"visible":"hidden"});
      const aligned=await edge.evaluate(el=>el.getAttribute("d")===el.parentNode.querySelector(".edge-visible").getAttribute("d"));
      assert(aligned,"绘制与命中不是同一条曲线");
      if(c){
        const changed=await particle.evaluate(async layer=>{
          const ctx=layer.getContext("2d"),read=()=>ctx.getImageData(0,0,layer.width,layer.height).data;
          const previous=read();
          await new Promise(resolve=>setTimeout(resolve,140));
          const next=read();
          return next.some((v,i)=>i%4===3&&v>32&&Math.abs(v-previous[i])>15);
        });
        assert(changed,"可见彗尾没有移动");
      }
      const at=await target("refundYes");await p.mouse.click(at.x,at.y);
      if(a){
        await discharge.waitFor();
        const pixels=await discharge.evaluate(layer=>layer.getContext("2d").getImageData(0,0,layer.width,layer.height).data.filter((v,i)=>i%4===3&&v>35).length);
        assert(pixels>100,"电弧图层没有足够的可见像素");await discharge.waitFor({state:"hidden"});
      }else assert(!await discharge.isVisible(),"电弧未关闭");
      report.combinations.push([c,a]);
    }
    await fit();await toggle.click();await arc.check();await toggle.click();
    const moving=stage.locator('[data-id="review"] .node-main');
    const rect=await moving.boundingBox(), start={x:rect.x+rect.width/2,y:rect.y+rect.height/2};
    const mid=await target("consultNo");
    const prior=await stage.evaluate(c=>c.graph.edges);
    await p.mouse.move(start.x,start.y);await p.mouse.down();await p.mouse.move(mid.x,mid.y,{steps:7});
    await stage.locator(".arc-layer").waitFor();
    assert(await stage.evaluate(c=>c.fx.held.length)===2,"拖节点应仅有两条相邻电弧");
    await p.mouse.up();
    const recoil=await stage.evaluate(async c=>{
      const path=c.edgeEls.get("reviewed").querySelector(".edge-visible"),first=path.getAttribute("d");
      const coords=c.graph.nodes.map(n=>[n.x,n.y]);
      await new Promise(resolve=>setTimeout(resolve,120));
      return first!==path.getAttribute("d")&&JSON.stringify(coords)===JSON.stringify(c.graph.nodes.map(n=>[n.x,n.y]));
    });
    assert(recoil,"松手后软线没有在固定端点之间回摆");
    await stage.locator(".arc-layer").waitFor({state:"hidden"});
    assert(JSON.stringify(await stage.evaluate(c=>c.graph.edges))===JSON.stringify(prior),"拖已有节点改变连线");
    await stage.evaluate(c=>c.controls.openActions());await p.locator("#undo").click();await toggle.click();await fit();
    const port=stage.locator('[data-node=review][data-kind=out]'),box=await port.boundingBox();
    await p.mouse.move(box.x+box.width/2,box.y+box.height/2);await p.mouse.down();await p.mouse.move(mid.x,mid.y,{steps:6});
    await stage.locator(".arc-layer").waitFor();
    assert(await stage.evaluate(c=>c.fx.held.length)===1&&await stage.locator(".pending-wire").isVisible(),"预览线电弧");
    await p.mouse.up();await stage.locator(".arc-layer").waitFor({state:"hidden"});
    // 真实画布的拖放入口复查已消失的目标和不合格节点。
    const guards=await stage.evaluate(c=>{
      const path=c.edgeEls.get("refundYes").querySelector(".edge-hit");
      const pt=path.getPointAtLength(path.getTotalLength()/2).matrixTransform(path.getScreenCTM());
      const before=JSON.stringify(c.graph);c.dropNode("prompt",pt.x,pt.y,"missing");
      for(const type of ["branch","start","end"])c.dropNode(type,pt.x,pt.y);
      c.readOnly=true;c.dropNode("prompt",pt.x,pt.y);c.readOnly=false;
      return before===JSON.stringify(c.graph);
    });assert(guards,"失效落点或只读状态修改图");
    const surf=await stage.locator(".surface").boundingBox();
    const library=p.locator('#node-list [data-type="branch"]');await library.click({trial:true});
    const b=await library.boundingBox();
    await p.mouse.move(b.x+b.width/2,b.y+b.height/2);await p.mouse.down();
    await p.mouse.move(surf.x+50,surf.y+80,{steps:10});await p.mouse.up();
    await p.waitForFunction(()=>document.querySelectorAll("#stage .wf-node[data-type=branch]").length===2);
    assert(await stage.locator(".edge-hit").count()===6,"空白处拖分支影响其他线");
    const projection=await p.evaluate(()=>{
      const graph={edges:[{id:"a",from:"start",to:"left"},{id:"b",from:"start",to:"right"},
        {id:"c",from:"left",to:"merge"},{id:"d",from:"right",to:"merge"},{id:"never",from:"skipped",to:"merge"}]};
      const steps=["start","left","right","merge"], output=[];
      for(const cursor of [-1,0,1,3,null]){
        const path=ExecutionPath.project(graph,new Set(["a","b","c","d"]),steps,cursor);
        output.push([[...path.taken],[...path.current]]);
      }
      const absent=ExecutionPath.project(graph,new Set(),steps,3);
      return {output,missing:absent.missing,unknown:absent.taken.size};
    });
    assert(JSON.stringify(projection.output)===JSON.stringify([[[],[]],[[],[]],[["a"],["a"]],[["a","b","c","d"],["c","d"]],[["a","b","c","d"],[]]])&&projection.missing&&projection.unknown===0,"汇合或旧记录路径");
    return {...report,nodeArcs:2,previewArcs:1,recoil,guards,merge:projection};
  }finally{await ctx.close();}
}
