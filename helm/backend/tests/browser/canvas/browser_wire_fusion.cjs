async page => {
  const origin=new URL(page.url()).origin, base=origin+"/practice/model-ui/";
  const fixture=await page.request.get(origin+"/fixture/refund");
  if(!fixture.ok())throw Error("需要退款隔离服务");
  const sample=await fixture.json();
  const reports=[];
  const startsRun=path=>path.endsWith("/runs")||path.endsWith("/template-check/run");
  for(const width of [1280,1920])for(const theme of ["light","dark"]){
    const mobile=width===375;
    const ctx=await page.context().browser().newContext({viewport:{width,height:width===1280?800:1080},hasTouch:mobile,isMobile:mobile,colorScheme:theme});
    const p=await ctx.newPage();
    p.setDefaultTimeout(5500);
    const errors=[],writes=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
    p.on("request",r=>{if(!["GET","HEAD"].includes(r.method()))writes.push([r.method(),new URL(r.url()).pathname]);});
    const cdp=mobile?await ctx.newCDPSession(p):null;
    const graph=()=>p.locator("#stage").evaluate(c=>c.graph);
    const assert=(ok,msg)=>{if(!ok)throw Error(width+"/"+theme+" "+msg);};
    const canonical=value=>Array.isArray(value)?value.map(canonical):
      value&&typeof value==="object"?Object.fromEntries(Object.keys(value).sort().map(k=>[k,canonical(value[k])])):value;
    const equal=(a,b)=>JSON.stringify(canonical(a))===JSON.stringify(canonical(b));
    async function api(path,method="GET",data){
      const res=await p.request.fetch(origin+"/api/model-ui/v1"+path,{method,data,headers:{Origin:origin,"Idempotency-Key":await p.evaluate(()=>crypto.randomUUID())}});
      if(!res.ok())throw Error(path+" "+await res.text());
      return res.json();
    }
    async function waitRun(id,state){
      for(let n=0;n<140;n++){
        const s=await api("/runs/"+id);
        if(s.run.status===state)return s;
        if(["succeeded","failed","cancelled"].includes(s.run.status))throw Error("意外终态 "+JSON.stringify(s.run));
        await p.waitForTimeout(40);
      }
      throw Error("超时 "+state);
    }
    async function submit(wf,input){
      return (await api("/runs","POST",{workflowId:wf.id,workflowRevision:wf.revision,graph:wf.graph,input})).runId;
    }
    async function pointOn(id){
      return p.locator('#stage .edge-hit[data-edge="'+id+'"]').evaluate(path=>{
        const pt=path.getPointAtLength(path.getTotalLength()*.5).matrixTransform(path.getScreenCTM());
        return {x:pt.x,y:pt.y};
      });
    }
    async function drag(type,dest,beforeRelease){
      if(mobile)await p.locator("#open-library").click();
      const item=p.locator('#node-list [data-type="'+type+'"]');
      const handle=mobile?item.locator(".drag-grip"):item;
      await handle.scrollIntoViewIfNeeded();
      await handle.click({trial:true});
      const box=await handle.boundingBox(),from={x:box.x+box.width/2,y:box.y+box.height/2};
      assert(await p.evaluate(pt=>Boolean(document.elementFromPoint(pt.x,pt.y)?.closest(".library-item")),from),"拖动起点");
      if(mobile)await cdp.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[from]});
      else{await p.mouse.move(from.x,from.y);await p.mouse.down();}
      for(let i=1;i<=9;i++){
        const pos={x:from.x+(dest.x-from.x)*i/9,y:from.y+(dest.y-from.y)*i/9};
        if(mobile)await cdp.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[pos]});
        else await p.mouse.move(pos.x,pos.y);
      }
      // 触摸移动与合成后的悬停反馈可到下一帧才派发。
      await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      if(beforeRelease)await beforeRelease();
      if(mobile)await cdp.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]});
      else await p.mouse.up();
    }
    try{
      await p.goto(base+"workflows.html");
      const wf=await api("/workflows","POST",{graph:{...sample,name:"退款验收 "+width+" "+theme+" "+Date.now()}});
      const old=await submit(wf,"查询进度");await waitRun(old,"succeeded");
      await p.reload();await p.locator('a[href*="'+wf.id+'"]').first().click();
      const stage=p.locator("#stage");await stage.locator('[data-id="review"]').waitFor();
      async function command(selector){
        await stage.evaluate(c=>c.controls.openActions());await stage.locator(selector).click();await stage.evaluate(c=>c.controls.close());
      }
      await command('[data-cmd="fit"]');
      const before=await graph();
      await stage.locator(".wire-options summary").click();
      await stage.locator("[data-tab=effects]").click();await stage.locator("[data-choice=style][data-value=off]").click();await stage.locator("[data-pref=arc]").uncheck();
      await stage.locator(".wire-options summary").click();
      for(const scale of [.65,.9]){
        await stage.evaluate((c,k)=>{c.zoom(k);c.centerAt({x:680,y:98});},scale);
        const pos=await pointOn("refundYes");
        assert(await stage.evaluate((c,p)=>c.edgeAt(p.x,p.y),pos)==="refundYes","曲线命中");
      }
      await drag("prompt",await pointOn("refundYes"),async()=>{
        await stage.locator(".drop-target .edge-hit[data-edge=refundYes]").waitFor({state:"attached"});
        assert(await stage.locator(".drop-target .edge-visible").evaluate(el=>parseFloat(getComputedStyle(el).strokeWidth)>=5),"关闭特效后目标线不可辨");
        assert(equal(await graph(),before),"预览期间修改图");
      });
      await p.waitForFunction(()=>document.querySelector("#stage").graph.nodes.length===7);
      const inserted=await graph(), node=inserted.nodes.find(n=>!before.nodes.some(o=>o.id===n.id));
      const ends=inserted.edges.filter(e=>e.to===node.id||e.from===node.id);
      assert(ends.some(e=>e.from==="route"&&e.port==="yes")&&ends.some(e=>e.to==="review"&&e.port==="next"),"端口被改变");
      assert(inserted.edges.length===7&&before.edges.filter(e=>e.id!=="refundYes").every(e=>inserted.edges.some(v=>equal(v,e))),"其他边变化");
      await p.locator("#close-panel").click();await command("#undo");assert(equal(await graph(),before),"一次撤销");
      await command("#redo");assert(equal(await graph(),inserted),"重做");
      await stage.locator('[data-id="'+node.id+'"] .node-main').click();
      const field=p.locator("#panel-body textarea").first();
      await field.fill("已插入核验 · {{text}}");await field.press("Tab");await p.locator("#close-panel").click();
      await p.locator("#save-definition").click();
      let saved;
      for(let n=0;n<70;n++){
        saved=await api("/workflows/"+wf.id);
        if(saved.graph.nodes.find(v=>v.id===node.id)?.config.template.includes("已插入核验"))break;
        await p.waitForTimeout(60);
      }
      assert(saved.graph.nodes.length===7,"保存未提交 "+p.url());
      await p.reload();await stage.locator('[data-id="'+node.id+'"]').waitFor();
      const reopened=await graph(),normalized=await p.evaluate(raw=>FlowKit.validateGraph(raw),saved.graph);
      assert(equal(reopened,normalized),"保存重开 "+JSON.stringify(Object.keys(normalized).filter(k=>!equal(reopened[k],normalized[k])).map(k=>[k,reopened[k],normalized[k]])));
      await p.locator("#open-run").click();
      await p.locator("#test-input").fill("申请退款");
      const createResponse=p.waitForResponse(r=>r.request().method()==="POST"&&startsRun(r.url()));
      await p.locator("#run-button").click();
      const {runId:refund}=await (await createResponse).json();
      const waiting=await waitRun(refund,"waiting_approval");
      const intake=ends.find(e=>e.to==="review").id;
      const current=()=>stage.locator(".current-edge .edge-hit").evaluateAll(nodes=>nodes.map(n=>n.dataset.edge));
      await p.locator(".debug-view #replay-position").filter({hasText:"人工核对"}).waitFor();
      assert(equal(await current(),[intake]),"等待审批的实际入线");
      const states=await stage.evaluate(c=>{
        const style=id=>getComputedStyle(c.edgeEls.get(id).querySelector(".edge-visible"));
        const current=c.querySelector(".current-edge .edge-hit").dataset.edge;
        return {past:style("entry").stroke,current:style(current).stroke,unvisited:style("consultNo").strokeDasharray,
          comet:getComputedStyle(c.querySelector(".comet-layer")).display};
      });
      assert(states.past!==states.current&&states.unvisited!=="none"&&states.comet==="none","全关时静态路径失真");
      assert(await p.locator(".debug-request").innerText()===refund,"请求编号");
      const layout=await p.evaluate(()=>{
        const stage=document.querySelector("#stage").getBoundingClientRect(),panel=document.querySelector("#inspector").getBoundingClientRect();
        return {canvasRight:stage.right,panelLeft:panel.left,overflow:document.documentElement.scrollWidth>innerWidth};
      });
      assert(!layout.overflow&&(mobile||layout.canvasRight<=layout.panelLeft+2),"调试布局 "+JSON.stringify(layout));
      await p.locator("#close-panel").click();await p.locator("#open-run").click();
      await p.getByRole("button",{name:"通过并继续"}).click();
      const done=await waitRun(refund,"succeeded");
      await p.locator(".debug-mode").filter({hasText:"执行回放"}).waitFor();
      await p.locator(".debug-record").getByText(/已插入核验/).first().waitFor({state:"attached"});
      const sequence=["start","route",node.id,"review","refund","end"];
      const checkSteps=async(host,selector)=>{
        const result=[];
        await host.locator("#replay-reset").click();
        for(const id of sequence){
          await host.locator("#replay-next").click();
          const view=host.locator(selector);
          const step=await view.evaluate(c=>({
            node:c.querySelector(".wf-node.selected")?.dataset.id,
            current:[...c.edgeEls].filter(([,el])=>el.classList.contains("current-edge")).map(([id])=>id),
            taken:[...c.edgeEls].filter(([,el])=>el.classList.contains("taken")).map(([id])=>id)
          }));
          assert(step.node===id,"游标 "+JSON.stringify(step));
          if(mobile && selector==="#stage"){
            const visible=await host.evaluate(node=>{
              const el=document.querySelector('#stage .wf-node[data-id="'+node+'"]').getBoundingClientRect(),
                top=document.querySelector("#stage").getBoundingClientRect().top, bottom=document.querySelector("#inspector").getBoundingClientRect().top;
              return el.top>=top-1&&el.bottom<=bottom+1;
            },id);
            assert(visible,"跟随节点被调试面板遮住 "+id);
          }
          const wanted=saved.graph.edges.filter(e=>e.to===id&&done.takenEdges.includes(e.id)).map(e=>e.id);
          assert(equal(step.current,wanted),"回放入线");
          result.push(step);
        }
        await host.locator("#replay-prev").click();
        assert(!(await host.locator(selector+" .wire-group.taken [data-edge=refunded]").count()),"回退显示未来线");
        return result;
      };
      const editorSteps=await checkSteps(p,"#stage");
      const logs=await ctx.newPage();await logs.goto(base+"logs.html?runId="+refund);
      await logs.locator("#replay-toggle").click();
      await logs.locator("#replay-canvas").waitFor();
      const logSteps=await checkSteps(logs,"#replay-canvas");assert(equal(logSteps,editorSteps),"日志与编辑器路径不同");
      await logs.close();
      assert(writes.filter(([m,path])=>m==="POST"&&startsRun(path)).length===1,"重复创建请求");
      const consult=await submit(saved,"查询进度"),other=await waitRun(consult,"succeeded");
      assert(done.outputs[0].text.includes("已插入核验")&&!other.outputs[0].text.includes("已插入核验"),"执行路径");
      assert((await api("/runs/"+old)).graph.nodes.length===6,"旧快照被改变");
      assert(!errors.length,errors.join(","));
      reports.push({width,theme,revision:saved.revision,refund,consult,oldSnapshot:old,output:done.outputs[0].text,steps:editorSteps.length,createRequests:1,approval:waiting.pendingApproval.nodeId,layout});
    }finally{await ctx.close();}
  }
  return reports;
}
