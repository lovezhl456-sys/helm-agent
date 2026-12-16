async page=>{
  const origin=new URL(page.url()).origin;
  const probe=await page.request.get(origin+"/fixture/commits");
  if(!(probe.headers()["content-type"]||"").startsWith("text/plain"))throw Error("需要隔离的浏览器服务");
  const ctx=await page.context().browser().newContext({viewport:{width:1440,height:900}});
  const results=[];
  try{
    let p=await ctx.newPage();await p.goto(origin+"/practice/model-ui/?draft=1");
    const fetchRun=async id=>(await ctx.request.get(origin+"/api/model-ui/v1/runs/"+id)).json();
    for(const [scenario,input,active,skipped] of [["order","查订单 A1024 的进度","order","docs"],["refund","退货申请","docs","order"]]){
      await p.locator("#open-run").click();
      await p.locator("#test-input").fill(input);
      const submitted=p.waitForResponse(r=>r.url().endsWith("/runs")&&r.request().method()==="POST");
      await p.locator("#run-button").click();const {runId}=await(await submitted).json();
      await p.waitForFunction(()=>document.querySelector("#flow-name").readOnly);
      if(scenario==="order"){
        await p.close();p=await ctx.newPage();await p.goto(origin+"/practice/model-ui/?draft=1");
      }else{
        await p.getByRole("button",{name:"回到草稿"}).click();
        await p.locator("#flow-name").fill("独立的草稿");await p.locator("#flow-name").press("Tab");
      }
      let snap;
      for(let n=0;n<150;n++){snap=await fetchRun(runId);if(snap.run.status==="succeeded")break;await new Promise(resolve=>setTimeout(resolve,20));}
      if(snap.run.status!=="succeeded")throw Error(JSON.stringify(snap.error));
      if(scenario==="refund"&&await p.locator("#flow-name").inputValue()!=="独立的草稿")throw Error("旧订阅覆盖草稿");
      await p.locator("#open-run").click();await p.locator(".history-box summary").click();
      await p.locator(".history-box .link-row").first().click();
      await p.waitForFunction(id=>sessionStorage.getItem("model-ui.backend.view.v1")===id,runId);
      await p.locator(".result-box").waitFor();
      const nodes=Object.fromEntries(await p.locator(".wf-node").evaluateAll(rows=>rows.map(n=>[n.dataset.id,n.dataset.state])));
      const edges=await p.locator(".wire-group.taken [data-edge]").evaluateAll(rows=>[...new Set(rows.map(n=>n.dataset.edge))]);
      if(nodes[active]!=="done"||nodes[skipped]!=="skipped"||snap.takenEdges.some(id=>!edges.includes(id))||edges.length!==snap.takenEdges.length)throw Error(JSON.stringify({nodes,edges,expected:snap.takenEdges}));
      await p.locator('#run-log button').filter({hasText:'生成答复'}).click();
      await p.getByText("实际模型请求",{exact:true}).waitFor();
      const details=await p.locator("#node-data").innerText();
      if(!details.includes("fixture-completion")||!details.includes("替身正文"))throw Error("模型回执详情缺失");
      results.push({scenario,runId,active,skipped,edges,output:snap.outputs[0].text});
      await p.getByRole("button",{name:"返回试运行"}).click();await p.getByRole("button",{name:"回到草稿"}).click();
    }
    const button=(tab,name)=>tab.getByRole("button",{name,exact:true});
    const human={version:1,name:"双页复核",nodes:[{id:"s",type:"start",x:0,y:0},{id:"h",type:"human",x:200,y:0},{id:"z",type:"end",x:400,y:0}],edges:[{id:"e1",from:"s",port:"next",to:"h"},{id:"e2",from:"h",port:"next",to:"z"}]};
    await p.locator("#import-file").setInputFiles({name:"human.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(human))});
    await p.waitForFunction(()=>document.querySelector("#flow-name").value==="双页复核");
    await p.locator("#open-run").click();await p.locator("#run-button").click();await button(p,"通过并继续").waitFor();
    const h=await p.evaluate(()=>sessionStorage.getItem("model-ui.backend.view.v1"));
    const trace=await ctx.newPage();
    await trace.goto(origin+"/practice/model-ui/logs.html?runId="+h+"&nodeId=h");
    await trace.waitForFunction(()=>document.querySelector("#trace-status .ws-badge")?.dataset.state==="waiting_approval" && document.querySelectorAll("#request-path a").length===2);
    const approval=trace.locator("#record-body details").filter({has:trace.getByText("人工审批",{exact:true})});
    await approval.locator("summary").click();
    if(!(await approval.locator("pre").innerText()).includes("pending"))throw Error("缺少待审批记录");
    await trace.locator("#node-type").selectOption("human");
    const other=await ctx.newPage();await other.goto(origin+"/practice/model-ui/?draft=1");await other.locator("#open-run").click();await other.locator(".history-box summary").click();
    await other.locator(".history-box .link-row").first().click();await button(other,"通过并继续").waitFor();
    await Promise.all([button(other,"通过并继续").evaluate(b=>b.click()),button(p,"通过并继续").evaluate(b=>b.click())]);
    await Promise.all([other.locator(".result-box").waitFor(),p.locator(".result-box").waitFor()]);await other.close();
    await trace.waitForFunction(()=>document.querySelector("#trace-status .ws-badge")?.dataset.state==="succeeded" &&
      document.querySelectorAll("#request-path a").length===3 && document.querySelector("#node-count").textContent==="匹配 1 / 3");
    await trace.waitForFunction(()=>[...document.querySelectorAll("#record-body details[open]")].some(d=>d.textContent.includes("approved")));
    await trace.close();
    results.push({twoPagesApproved:h,status:(await fetchRun(h)).run.status,liveTrace:[2,3],scopedMatches:1});
    await button(p,"回到草稿").click();await p.locator("#run-button").click();await button(p,"拒绝").click();
    await p.waitForFunction(()=>document.querySelector("#run-state")?.dataset.state==="failed");
    await button(p,"回到草稿").click();
    await p.route("**/api/model-ui/v1/**",r=>r.abort());
    await p.reload();await p.locator("#open-run").click();
    await p.locator("#run-button").click();
    await p.getByText(/无法连接工作流后端/).first().waitFor();
    if(await p.locator(".result-box").count())throw Error("离线时后端产生了输出");
    await p.getByLabel("执行方式").selectOption("local");
    await p.locator("#run-button").click();await button(p,"通过并继续").click();await p.locator(".result-box").waitFor();
    results.push({offline:true,manualLocalReplay:true,output:(await p.locator(".result-box").innerText()).slice(0,90)});
    return results;
  }finally{await ctx.close();}
}
