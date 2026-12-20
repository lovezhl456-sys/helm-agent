async page=>{
  const host=new URL(page.url()).origin,base=host+"/practice/model-ui/",api=host+"/api/model-ui/v1";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(host)||/:8080$|:8794$/.test(host)||!(await page.request.get(host+"/fixture/refund")).ok())throw Error("需要 --agent --directory 隔离站点");
  const errors=[],full=[],report=[],agent="20000000-0000-4000-8000-000000000001",book="30000000-0000-4000-8000-000000010001";
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{
    if(!r.url().startsWith(api))return;
    if(r.status()>=400)errors.push(r.status()+" "+r.url());
    if(/^\/(functions|knowledge-bases|workflows|agents)(\?|$)/.test(r.url().slice(api.length))&&r.request().method()==="GET")full.push(r.url());
  });
  const post=async(path,data,method="POST")=>{
    const r=await page.request.fetch(api+path,{method,data,headers:{Origin:host}});
    if(!r.ok())throw Error(await r.text());return r.json();
  };
  const scene=await post("/catalog/knowledge/scenes",{name:"问答"+Date.now()});
  const before=(await (await page.request.get(api+"/catalog/knowledge/items?ids="+book)).json()).items[0];
  await post("/catalog/knowledge/items/"+book+"/scenes",{scenes:[scene.id],expected:before.scenes},"PUT");
  page.setDefaultTimeout(7000);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await page.goto(base+"agents.html?agent="+agent);
    await page.locator("#preprocessor-choices input[type=checkbox]").first().waitFor();
    const flow=page.locator("#flow-choices"),lib=page.locator("#lib-choices");
    const pick=async(box,name,text)=>{
      const q=box.getByRole("searchbox",{name:"搜索"+name+"名称或 ID"});
      await q.fill(text);await q.press("Enter");
      await box.getByRole("combobox",{name:"选择"+name,exact:true}).selectOption({label:text});
      await q.fill("");await q.press("Enter");await box.getByText("下一页",{exact:true}).click();
      await box.getByText(/2 \/ \d+ 页/).waitFor();
      await box.getByRole("button",{name:"编辑"+text}).waitFor();
    };
    await pick(flow,"业务流程","工作流10001");
    await lib.locator("summary").click();
    await lib.getByRole("button",{name:scene.name}).click();
    await lib.getByText("1 项 · 1 / 1 页").waitFor();
    await lib.getByRole("combobox",{name:"选择知识库",exact:true}).selectOption(book);
    await lib.getByRole("button",{name:scene.name}).click();
    await lib.getByText("下一页",{exact:true}).waitFor();
    const del=lib.getByRole("button",{name:"删除知识库10001绑定"});await del.waitFor();
    const input=page.locator("#chat-input");await input.fill("待发送草稿");
    await lib.getByRole("button",{name:"编辑知识库10001"}).click();
    await page.frameLocator("#ag-resource-dialog iframe").locator("#library-title").filter({hasText:"知识库10001"}).waitFor();
    await page.locator("#ag-resource-return").click();await page.locator("#ag-resource-dialog").waitFor({state:"hidden"});
    if(await input.inputValue()!=="待发送草稿")throw Error("丢失未发送输入");
    await del.click();await flow.getByRole("button",{name:"删除工作流10001绑定"}).click();
    await page.locator("#save-agent").click();
    await page.locator("#config-status").filter({hasText:"已保存"}).waitFor();
    await page.goto(base+"functions.html?function=10000000-0000-4000-8000-000000010001");
    await page.locator("#editor-title").filter({hasText:"函数10001"}).waitFor();
    await page.locator("#search").fill("函数10001");
    await page.locator("#fn-list strong").filter({hasText:"函数10001"}).waitFor();
    report.push([width,colorScheme]);
  }
  if(full.length||errors.length)throw Error(JSON.stringify({full,errors}).slice(0,450));
  return {report,errors,full};
}
