// 使用 browser_fixture.py --authoring 提供的独立运行库和本机测试模型。
async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  const fixture=await page.request.get(origin+"/fixture/authoring");
  if(!fixture.ok())throw Error("需要隔离的模型和 MCP 服务");
  const endpoint=(await fixture.json()).endpoint.replace(/\/mcp$/,"/documents-mcp");
  const scenarios=["refund-intake","pickup-guide","it-routing","meeting-actions","notice-length","channel-copy","doc-title"];
  const reports=[],errors=[];
  const ctx=await page.context().browser().newContext({viewport:{width:1280,height:880},colorScheme:"light"});
  const p=await ctx.newPage();p.setDefaultTimeout(7500);p.on("pageerror",e=>errors.push(e.message));
  const assert=(ok,message)=>{if(!ok)throw Error(message);};
  async function api(path,method="GET",data){
    const result=await p.request.fetch(origin+"/api/model-ui/v1"+path,{method,data,headers:{Origin:origin,"Idempotency-Key":crypto.randomUUID()}});
    if(!result.ok())throw Error(path+" "+result.status()+" "+await result.text());return result.json();
  }
  async function poll(id,test){
    for(let i=0;i<140;i++){
      const snap=await api("/runs/"+id);
      if(test(snap))return snap;
      if(["failed","cancelled"].includes(snap.run.status))throw Error(JSON.stringify(snap.error));
      await p.waitForTimeout(45);
    }
    throw Error("请求未达到预期状态 "+id);
  }
  async function chooseEditor(id){
    await p.locator("#open-templates").click();await p.locator('#template-list [data-scene="'+id+'"]').click();
  }
  async function newFromEditor(id){
    const old=p.url();
    await chooseEditor(id);await p.locator("#create-scene").click();
    await p.waitForURL(url=>url.href!==old&&url.searchParams.has("workflow"));
    await p.locator("#stage .wf-node").first().waitFor();
    return new URL(p.url()).searchParams.get("workflow");
  }
  function verify(id,index,snap,text){
    const out=snap.outputs[0],visited=snap.nodes.filter(n=>n.state==="succeeded").map(n=>n.nodeId);
    assert(snap.outputs.length===1,id+" 结束节点数");
    switch(id){
      case "refund-intake":
        assert(index?out.id==="missing-order"&&!visited.includes("refund-review"):out.text.includes("A1024 · 已发货")&&out.id==="refund-note"&&visited.includes("refund-review"),"退款核验两条路径");break;
      case "pickup-guide":
        assert(snap.takenEdges.filter(e=>e.endsWith("-pickup-list")).length===3&&out.text.includes("10:00–18:00")&&out.text.includes("出示订单取件码")&&out.text.includes(index?"请提供订单号":"B2048 待自提"),"自提清单三路汇合");break;
      case "it-routing":
        assert(out.id===["account-desk","network-desk","general-desk"][index]&&out.text.includes(text),"工单分派");break;
      case "meeting-actions":{
        const actions=index?"整理新版报价单｜待确认｜本周五前\n回访试用客户｜小周｜待确认":"补齐上手指南｜林晓｜周三前\n汇总首批反馈｜客服组｜周五";
        assert(out.text==="会议行动清单\n"+actions&&visited.includes("action-writer"),"会议原文与指令传入模型，结束节点收到对应的待办清单");break;
      }
      case "notice-length":
        assert(out.text==="正文字数："+[...text].length+"\n"+text,"公告正文及字数");break;
      case "channel-copy":
        assert(out.text==="站内通知\n通知稿 · "+text+"\n\n门店海报\n海报稿 · "+text,"同一简报交给不同的模型指令，两份不同的稿件按渠道合并");break;
      case "doc-title":
        assert(out.text==="隔离验收文档标题","结束节点取得工具返回的标题");break;
    }
  }
  try{
    await p.goto(base+"workflows.html?scene=doc-title");
    const manager=p.locator("#workflow-dialog");
    await manager.getByText(/请先接入提供/).waitFor();
    assert(await p.locator("#commit-workflow").isDisabled(),"未绑定工具应显示配置入口");
    const spec={name:"场景验收文档服务",endpoint,token:"test-mcp-credential",tools:[]};
    spec.tools=(await api("/mcp/discover","POST",spec)).tools;
    const server=await api("/mcp/servers","POST",spec);
    await manager.getByRole("button",{name:"重新读取"}).click();
    await p.waitForFunction(()=>document.querySelector("#workflow-scene-preview [data-part=tool]").value.endsWith("/microsoft_docs_fetch"));
    await p.locator("#workflow-template").selectOption("pickup-guide");
    await p.locator("#workflow-name").fill("独立到店样例");
    await p.locator("#workflow-template").selectOption("refund-intake");
    assert(await p.locator("#workflow-name").inputValue()==="独立到店样例","保留自定义名称");
    await p.locator("#workflow-template").selectOption("pickup-guide");await p.locator("#commit-workflow").click();
    await p.waitForURL(url=>url.searchParams.has("workflow"));const startId=new URL(p.url()).searchParams.get("workflow");
    const original=await api("/workflows/"+startId);
    await chooseEditor("it-routing");await p.locator("#close-templates").click();
    assert(JSON.stringify(await api("/workflows/"+startId))===JSON.stringify(original),"浏览或取消时修改了原工作流");
    await chooseEditor("it-routing");await p.locator("#load-scene").click();await p.locator('#stage [data-id=ticket-input]').waitFor();
    await p.locator("#stage .surface").focus();await p.keyboard.press("Control+z");
    await p.locator('#stage [data-id=pickup-input]').waitFor();
    assert(await p.locator("#stage").evaluate(c=>c.graph.name)==="独立到店样例","载入当前与撤销");
    await p.waitForFunction(()=>document.querySelector("#save-state").textContent.includes("已保存"));
    const before=await api("/workflows/"+startId);
    for(const id of scenarios){
      await p.goto(base+"?workflow="+startId);await p.locator("#stage .wf-node").first().waitFor();
      const wfId=id==="pickup-guide"?startId:await newFromEditor(id);
      const wf=await api("/workflows/"+wfId);
      if(id!=="pickup-guide")assert(wfId!==startId,"未创建独立工作流");
      await p.reload();await p.locator("#stage .wf-node").first().waitFor();await p.locator("#open-run").click();
      const inputs=await p.evaluate(id=>FlowKit.scenes.find(s=>s.id===id).inputs,id);
      assert(await p.locator("#test-input").inputValue()===inputs[0].text,id+" 默认输入");
      assert(JSON.stringify(await p.locator(".example-inputs button").allTextContents())===JSON.stringify(inputs.map(i=>i.label)),id+" 快捷输入");
      if(inputs.length>1){await p.getByRole("button",{name:inputs[1].label,exact:true}).click();assert(await p.locator("#test-input").inputValue()===inputs[1].text,"切换测试输入");await p.getByRole("button",{name:inputs[0].label,exact:true}).click();}
      await p.locator("#run-button").click();await p.waitForURL(url=>url.searchParams.has("run"));
      let first=new URL(p.url()).searchParams.get("run");
      if(id==="refund-intake"){await p.getByRole("button",{name:"通过并继续"}).click();}
      if(id==="notice-length"){await p.getByRole("button",{name:"放行并继续"}).click();}
      const steps=[];
      for(let i=0;i<inputs.length;i++){
        const rid=i?(await api("/runs","POST",{graph:wf.graph,input:inputs[i].text,workflowId:wfId,workflowRevision:wf.revision})).runId:first;
        const snap=await poll(rid,s=>s.run.status==="succeeded");
        verify(id,i,snap,inputs[i].text);steps.push(snap.outputs[0].id);
        const trace=await api("/request-logs/"+rid);
        assert(trace.nodes.some(n=>n.nodeId===snap.outputs[0].id&&n.visited),id+" 流水没有结束节点");
        if(id==="notice-length"){
          const timeline=await api("/runs/"+rid+"/timeline?limit=100");
          const kinds=timeline.items.map(e=>e.kind);
          assert(kinds.includes("edge.breakpoint_hit")===(i===0)&&kinds.includes("edge.breakpoint_released")===(i===0),"字数阈值");
        }
        if(id==="doc-title"){
          const detail=await api("/runs/"+rid+"/nodes/read-document");
          const events=detail.toolEvents;
          assert(wf.graph.nodes.find(n=>n.type==="llm").config.mcpTools[0]===server.id+"/microsoft_docs_fetch","工具绑定");
          assert(events.some(e=>e.kind==="mcp.started"&&JSON.stringify(e.data.arguments).includes(inputs[i].text))&&events.some(e=>e.kind==="mcp.succeeded"&&JSON.stringify(e.data.result).includes("示例文档正文")),"请求流水缺少实际参数或结果");
        }
      }
      reports.push({id,inputs:inputs.length,endpoints:steps});
    }
    const after=await api("/workflows/"+startId);
    assert(after.revision===before.revision&&JSON.stringify(after.graph)===JSON.stringify(before.graph),"新建独立画布修改了原修订");
    const duplicate=await api("/mcp/servers","POST",{...spec,name:"备用文档服务"});
    await p.goto(base+"workflows.html?scene=doc-title");
    const tool=p.locator("#workflow-scene-preview [data-part=tool]");
    await p.waitForFunction(()=>document.querySelector("#workflow-scene-preview [data-part=tool]").options.length>=3);
    assert((await tool.inputValue())===""&&await p.locator("#commit-workflow").isDisabled(),"多服务需显式选择");
    await tool.selectOption(duplicate.id+"/microsoft_docs_fetch");
    assert(!await p.locator("#commit-workflow").isDisabled(),"多服务选择");
    assert(!errors.length,errors.join(" / "));
    return {scenarios:reports,independent:true,binding:"missing, single, multiple",errors};
  }finally{await ctx.close();}
}
