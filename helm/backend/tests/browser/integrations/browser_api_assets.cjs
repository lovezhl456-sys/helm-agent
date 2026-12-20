async source=>{
  const origin=new URL(source.url()).origin;
  if(!(await source.request.get(origin+"/fixture/commits")).ok())throw Error("接口写入验收需要隔离服务。");
  const results=[];
  for(const [width,height,theme] of [[1280,720,"light"],[1440,900,"dark"]]){
    const ctx=await source.context().browser().newContext({viewport:{width,height},colorScheme:theme});
    const p=await ctx.newPage(),errors=[];p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
    try{
      await p.goto(origin+"/practice/model-ui/apis.html");
      const name="退款详情 "+width+" "+Date.now(),opener=p.locator("#open-api-debug"),dialog=p.locator("#api-debug-dialog");
      const sample=dialog.locator("#api-example"),send=dialog.locator("#api-send");
      await p.locator("#api-name").fill(name);
      await p.locator("#api-url").fill(origin+"/fixture/refund");
      await opener.click();
      if(await send.isEnabled()||!await sample.evaluate(n=>n===document.activeElement))throw Error("新草稿调试状态错误。");
      await p.keyboard.press("Escape");
      await p.waitForFunction(()=>document.activeElement.id==="api-url");
      await p.locator("#api-save").click();await p.locator("#api-status").filter({hasText:"修订 1"}).waitFor();
      await opener.click();await sample.fill("[1]");await send.click();
      await dialog.getByText("样例参数需要 JSON 对象。").waitFor();
      await sample.fill("{}");await send.click();await p.locator("#api-debug-status").filter({hasText:"成功"}).waitFor();
      const paths=await p.locator("#api-response-path option").allTextContents(),index=paths.findIndex(text=>text.startsWith("/name "));
      if(index<0)throw Error("调试响应缺少 name 字段。");
      await p.locator("#api-response-path").selectOption(String(index));await p.locator("#api-pick").click();
      await p.locator("#api-response-path").selectOption(String(paths.findIndex(path=>path.startsWith("/nodes "))));
      await p.locator("#api-pick").click();
      if(await send.isEnabled())throw Error("编辑映射时仍可发送旧定义。");
      await dialog.getByRole("button",{name:"返回编辑"}).click();
      await p.locator("#api-save").click();await p.locator("#api-status").filter({hasText:"修订 2"}).waitFor();
      await p.locator("#api-new").click();await p.locator("#api-search").fill(name);await p.locator("#api-list button").click();
      if(await p.locator("#api-name").inputValue()!==name)throw Error("未打开搜索命中的接口。");
      await opener.click();await send.click();await p.locator("#api-debug-status").filter({hasText:"成功"}).waitFor();
      const receipt=JSON.parse(await p.locator("#api-receipt").textContent());
      if(receipt.mapped.name!=="退款路径核对")throw Error("响应字段映射错误。");
      const mapped=p.locator("#api-mapped"),values=mapped.locator("dd");
      if(!await mapped.isVisible()||await values.first().innerText()!==receipt.mapped.name||!JSON.parse(await values.nth(1).innerText()).length)throw Error("映射结果没有显示字段值和数组。");
      if(!await mapped.locator("dl").evaluate(d=>d.scrollHeight>d.clientHeight)||await p.locator("#api-raw").evaluate(d=>d.open))throw Error("长映射未收纳或原回执未折叠。");
      await p.locator("#api-raw summary").click();if(!await p.locator("#api-receipt").isVisible())throw Error("无法展开完整回执。");
      await dialog.getByRole("button",{name:"返回编辑"}).click();await opener.click();
      if(await mapped.isVisible()||await p.locator("#api-raw").isVisible())throw Error("重新打开仍显示上次结果。");
      if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth)||errors.length)throw Error(JSON.stringify(errors));
      results.push({width,theme,status:receipt.status,mapped:receipt.mapped.name,arrayLength:receipt.mapped.nodesValue.length,preventStale:true,focusRestored:true,errors});
    }finally{await ctx.close();}
  }
  return results;
}
