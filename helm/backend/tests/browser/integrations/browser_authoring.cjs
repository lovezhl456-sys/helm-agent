async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  const fixture=await page.request.get(origin+"/fixture/authoring");
  if(!(fixture.headers()["content-type"]||"").startsWith("application/json"))throw Error("需要隔离的 authoring fixture");
  const {endpoint}=await fixture.json(),reports=[];
  for (const [width,theme] of [[1440,"light"],[375,"dark"]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height:width===375?812:900},hasTouch:width===375,colorScheme:theme});
    const p=await ctx.newPage();p.setDefaultTimeout(6500);const errors=[];p.on("pageerror",e=>errors.push(e.message));
    const service="接入验收 "+width;
    try{
      await p.goto(base+"mcp.html");await p.locator("#new-server").click();await p.locator("#server-name").fill(service);
      await p.locator("#server-url").fill(endpoint);await p.locator("#server-token").fill("test-mcp-credential");
      await p.locator("#discover").click();await p.waitForFunction(()=>document.querySelectorAll("#definitions details").length===2);
      await p.locator("#add-tool").click();const local=p.locator("#definitions details").last();
      await local.locator('[data-key="name"]').fill("manual");await local.locator('[data-key="description"]').fill("手动定义测试");
      await p.locator("#save-server").click();await p.getByText("服务已保存。",{exact:true}).waitFor();
      await p.reload();await p.getByRole("button",{name:new RegExp(service)}).click();
      if(await p.locator("#definitions details").count()!==3 || await p.locator("#server-token").inputValue())throw Error("定义或凭据回显异常");
      if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error("服务配置溢出");
      await p.goto(base+"workflows.html");await p.locator("#new-workflow").click();await p.locator("#workflow-name").fill("画布生成验收 "+width);await p.locator("#commit-workflow").click();
      await p.waitForURL(/workflow=/);await p.locator("#stage .wf-node").waitFor();
      await p.locator("#open-generate").click();await p.locator("#generate-prompt").fill("接收输入，使用 echo 工具，然后输出");
      await p.locator("#generate-tools summary").click();await p.locator("#generate-choices").getByLabel(service+" / echo",{exact:true}).check();
      await p.locator("#generate-submit").click();await p.locator("#generate-apply").waitFor();
      if(await p.locator("#preview-host .wf-node").count()!==3||await p.locator("#stage .wf-node").count()!==1)throw Error("预览影响当前图");
      if(await p.locator("#generate-dialog").evaluate(n=>n.scrollWidth>n.clientWidth+1))throw Error("生成窗口溢出");
      await p.locator("#generate-apply").click();await p.waitForFunction(()=>document.querySelectorAll("#stage .wf-node").length===3);
      await p.locator("#stage .surface").focus();await p.keyboard.press("Control+z");await p.waitForFunction(()=>document.querySelectorAll("#stage .wf-node").length===1);
      await p.locator("#stage .surface").focus();await p.keyboard.press("Control+Shift+z");await p.locator("#save-definition").click();await p.waitForFunction(()=>document.querySelector("#save-state").textContent.includes("已保存"));await p.reload();
      const model=p.locator('#stage .wf-node[data-id="p"]');await model.click();
      const selected=p.locator(".mcp-node-tools").getByLabel(service+" / echo",{exact:true});await selected.waitFor();
      if(!await selected.isChecked())throw Error("工具未随画布保存");
      await selected.uncheck();await p.waitForFunction(()=>!document.querySelector(".mcp-node-tools input:checked"));await selected.check();
      await p.locator("#close-panel").click();await p.locator("#open-run").click();
      const pending=p.waitForResponse(r=>r.url().endsWith("/runs") && r.request().method()==="POST");await p.locator("#run-button").click();const {runId}=await(await pending).json();
      await p.locator(".result-box").waitFor();await p.goto(base+"logs.html?runId="+runId+"&nodeId=p");
      const record=p.locator("#record-body details").filter({has:p.getByText("MCP 工具调用记录",{exact:true})});
      await record.waitFor();const events=JSON.parse(await record.locator("pre").innerText());
      if(events[1].data.result.content[0].text!=="工具已收到 验收标记"||await p.locator("#request-path li").count()!==3||errors.length)throw Error("调用链异常 "+errors);
      reports.push({width,theme,persistedDefinitions:3,generatedNodes:3,previewIsolated:true,undoRedo:true,nodeToolsPersisted:true,toolEvents:events.map(e=>e.kind),errors});
    }catch(e){throw Error(p.url()+" "+(await p.locator('[role="status"]').allTextContents()).join(" ")+" "+e.stack);}
    finally{await ctx.close();}
  }
  return reports;
}
