async page=>{
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)||/:8080$|:8794$/.test(base))throw Error("要求隔离站点");
  const get=async path=>(await page.request.get(base+path)).json();
  const data=await get("/fixture/quality"),n=data.nested,j=data.journey;
  if(!n||data.fixture!=="helm-013-execution"||data.origin!==base)throw Error("需要隔离售后夹具");
  const $=s=>page.locator(s);
  const result=[],errors=[];
  const listener=r=>{if(r.url().startsWith(base)&&r.status()>=400)errors.push([r.status(),r.url()]);};
  const crash=e=>errors.push(e.message);
  const assert=(v,msg)=>{if(!v)throw Error(msg+" / "+page.url());};
  const quiet=await get("/fixture/count"),flow="/api/model-ui/v1/workflows/";
  const orig=await get(flow+j.workflowId);
  const visible=(s,t)=>$(s).filter({hasText:t}).first().waitFor();
  const measure=()=>page.evaluate(()=>{
    const stage=document.querySelector("#stage"),el=stage.querySelector('.wf-node[data-id="answer"]'),r=el.getBoundingClientRect(),b=stage.getBoundingClientRect();
    return {k:stage.view.k,text:parseFloat(getComputedStyle(el.querySelector("strong")).fontSize)*stage.view.k,
      inside:r.left>=b.left&&r.top>=b.top&&r.right<=b.right&&r.bottom<=b.bottom,selected:el.classList.contains("selected")};
  });
  const frame=()=>page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
  page.on("response",listener);page.on("pageerror",crash);page.setDefaultTimeout(4300);
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
      await page.evaluate(s=>localStorage.setItem("model-ui-theme",s),colorScheme);
      const v=data.versions;
      await page.goto(root+"workflows.html?kind=business&q="+encodeURIComponent("公告字数检查"));
      const oldCard=$('.flow-card[data-workflow-id="'+v.workflowId+'"]');
      await oldCard.filter({hasText:"历史修订 28"}).waitFor();
      const oldText=await oldCard.innerText();
      assert(oldText.includes("修订 43")&&oldText.includes("本版未见运行"),oldText);
      await oldCard.locator(".flow-record").press("Enter");
      await visible("#trace-name","答复人工审核");
      await visible("#trace-meta","公告字数检查 · 修订 43");
      await $("#trace-canvas").click();
      await visible("#graph-count","运行快照 · 只读 · 修订 28 · 当前修订 43");
      assert(await $("#flow-name").inputValue()==="答复人工审核","历史标题被当前画布名称替换");
      await $("#back-draft").click();
      await page.waitForFunction(()=>document.getElementById("flow-name").value==="公告字数检查");
      assert((new URL(page.url())).searchParams.get("workflow")===v.workflowId,"打开了错误的当前图");
      await page.goto(root+"workflows.html?kind=sample");
      await visible("#workflow-list","从售后示例新建");
      await visible("#workflow-list","示例 · ");
      await $("#workflow-kind-filter").selectOption("main");
      await visible("#workflow-list","售后服务助手");
      await page.goto(root+"agents.html");
      const card=$('[data-catalog-id="'+j.agentId+'"].ag-card');
      await card.filter({hasText:"待批"}).waitFor();
      const receipt=await card.innerText();
      assert(receipt.includes("申请 1%")&&receipt.includes("生效 0%")&&receipt.includes(j.oldCandidateId.slice(0,8))&&receipt.includes(j.candidateId.slice(0,8)),receipt);
      await page.goto(root+"?workflow="+j.workflowId);
      await $('#stage .wf-node[data-id="answer"]').waitFor();
      await frame();
      await $('#stage [data-quick="fit"]').click();
      const wires=await $("#stage .wire-group .edge-visible").evaluateAll(edges=>edges.map(edge=>getComputedStyle(edge).stroke));
      assert(wires.length===orig.graph.edges.length&&wires.every(stroke=>stroke&&stroke!=="none"),"存在不可见的未选连线 "+JSON.stringify(wires));
      const fitted=await measure();
      await $("#locate-node").selectOption("answer");await $("#inspector").waitFor();await frame();
      const focused=await measure();
      assert(focused.text>=12&&focused.inside&&focused.selected,"初始聚焦失败 "+JSON.stringify(focused));
      await $('#stage [data-quick="plus"]').click();
      const zoom=(await measure()).k;
      for(let i=0;i<3;i++){
        await $("#collapse-library").click();await frame();await $("#expand-library").click();await frame();
        const a=await measure();
        assert(a.k===zoom&&a.inside&&a.selected,"侧栏改变焦点或缩放 "+JSON.stringify(a));
        await $("#close-panel").click();
        await $("#open-run").click();
        await $("#close-panel").click();
        await frame();
        const b=await measure();
        assert(b.k===zoom&&b.inside,"试运行改变缩放或可见位置 "+JSON.stringify(b));
        await $('#stage .wf-node[data-id=answer] .node-main').click();await frame();
      }
      await $('#stage [data-quick="minus"]').click();
      assert((await measure()).k<zoom,"手动缩放不可用");
      assert((await get(flow+j.workflowId)).revision===orig.revision,"视图操作修改了业务修订");
      await page.goto(root+"logs.html?runId="+n.runId);
      await visible("#trace-result","业务待核实");
      await $("#replay-toggle").click();
      await $("#replay-canvas .instance-all").waitFor();
      const entry=i=>$('#replay-canvas .wf-node[data-id="'+n.inputs[i]+'"] .instance-toggle');
      const worker=id=>$('#replay-canvas .wf-node[data-id="'+id+'"]');
      await $("#replay-canvas [data-cmd=fit]").click();
      for(const index of [0,1])await entry(index).press("Enter");
      assert(await worker(n.first).isHidden()&&await worker(n.second).isHidden(),"折叠影响了其他实例");
      assert((await entry(1).textContent()).includes("异常")&&(await entry(1).textContent()).includes("v1"),"未标记异常或版本");
      await $("#trace-result").getByText("定位降级节点",{exact:true}).click();
      await worker(n.second).waitFor();
      assert(await worker(n.first).isHidden(),"定位第二处时展开了第一处");
      await $("#replay-canvas .instance-back").click();
      assert(await worker(n.second).isHidden()&&await worker(n.first).isHidden(),"无法恢复折叠");
      await $("#replay-canvas .instance-all").click();
      await $("#replay-follow").check();
      await $("#replay-reset").click();await $("#replay-next").click();
      const cursor=await $("#replay-position").textContent();
      const surface=$("#replay-canvas .surface");await surface.focus();await surface.press("ArrowLeft");
      assert(!await $("#replay-follow").isChecked(),"键盘平移没有暂停跟随");
      await $("#replay-follow").check();
      assert((await $("#replay-position").textContent())===cursor,"恢复跟随改变了回放位置");
      await $("#replay-speed").selectOption("650");await $("#replay-overview").click();
      await page.goto(root+"logs.html?agentId="+j.agentId+"&libraryId="+j.libraryId+"&source=online&q=退款一直没来");
      await visible("#log-rows",j.runId);
      await $('#log-rows a.request-id').first().click();
      await $("#back-requests").click();
      await visible("#log-rows",j.runId);
      assert(await $('[name="libraryId"]').inputValue()===j.libraryId,"未保留实际命中知识库");
      const after=await get("/fixture/count");
      assert(JSON.stringify(quiet)===JSON.stringify(after),"查看或回放触发额外调用");
      assert(!errors.length,JSON.stringify(errors));
      result.push({width,height,colorScheme,versions:[v.old,v.revision],focused,wires:wires.length,fitted:fitted.k,userZoom:zoom,folded:2,opened:1,restored:true});
    }
    return {result,errors};
  }catch(e){
    const text=await $("body").innerText().catch(()=>"");
    throw Error(String(e)+" / "+text.slice(0,930)+" / "+text.slice(-300)+" / "+JSON.stringify(errors));
  }finally{page.off("response",listener);page.off("pageerror",crash);}
}
