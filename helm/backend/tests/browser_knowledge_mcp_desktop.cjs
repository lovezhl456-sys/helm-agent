// 在 --authoring 隔离服务上验证知识来源回查、工具发现及草稿保护。
async page => {
  const origin=new URL(page.url()).origin, root=origin+"/practice/model-ui/";
  const fixture=await page.request.get(origin+"/fixture/authoring");
  if(!fixture.ok() || !fixture.headers()["content-type"]?.startsWith("application/json")) throw Error("请使用隔离的 authoring fixture");
  const {endpoint}=await fixture.json(), results=[];
  const check=(ok,message)=>{if(!ok)throw Error(message);};
  for(const [width,height,theme] of [[1280,720,"light"],[1440,900,"dark"]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height},colorScheme:theme});
    const p=await ctx.newPage(), id=name=>p.locator("#"+name), suffix=width+"-"+Date.now(), errors=[];
    p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+new URL(r.url()).pathname);});
    try{
      await p.goto(root+"knowledge.html");
      await id("new-library").click();await id("kb-name").fill("桌面知识 "+suffix);await id("apply-dialog").click();
      await id("new-faq").click();await id("kb-question").fill("退款到账时间");await id("kb-answer").fill("三个工作日。");
      await id("kb-chunk-tags").fill("退款政策");await id("apply-dialog").click();
      await p.locator(".kb-row").filter({hasText:"三个工作日。"}).waitFor();
      const rows=Array.from({length:58},(_,i)=>"订单"+i+",桌面政策"+i);
      await id("import-table").click();
      await id("kb-file").setInputFiles({name:"桌面政策.csv",mimeType:"text/csv",buffer:Buffer.from(["名称,政策",...rows].join("\n"))});
      await p.getByRole("heading",{name:"列映射"}).waitFor();await id("apply-dialog").click();
      await id("kb-dialog").waitFor({state:"hidden"});
      await id("chunk-filter").fill("桌面政策");await p.locator("#kb-count").filter({hasText:"共 58 条"}).waitFor();await id("chunk-next").click();await p.locator("#kb-count").filter({hasText:"2 / 2"}).waitFor();
      const row=p.locator(".kb-row").first();await row.click();await id("kb-text").fill("桌面政策修订内容");await id("apply-dialog").click();
      await id("kb-dialog").waitFor({state:"hidden"});
      check(await id("chunk-filter").inputValue()==="桌面政策" && (await id("kb-pages").innerText()).includes("2 / 2"),"切片编辑后筛选或页码丢失");
      check(await p.locator(".kb-row:focus").count()===1,"保存切片后焦点未回到原行");
      await id("search-tab").click();await id("test-query").fill("退款");await id("test-tags").fill("退款政策");
      await p.getByRole("button",{name:"运行检索"}).click();
      const source=p.getByRole("button",{name:"查看来源"}).first();await source.waitFor({timeout:30000});
      await id("test-query").fill("尚未提交的草稿");
      await source.click();await id("kb-answer").fill("更新后五个工作日。");await id("apply-dialog").click();
      await p.locator(".kb-hit").filter({hasText:"更新后五个工作日。"}).waitFor({timeout:30000});
      check(await id("test-query").inputValue()==="尚未提交的草稿" && (await id("hits").innerText()).includes("「退款」"),"回查使用了未提交的问题");
      check(await source.evaluate(b=>b===document.activeElement),"重检结束后焦点未回到来源");
      await source.click();await id("kb-active").uncheck();await id("apply-dialog").click();
      await id("hits").getByText(/没有命中相关切片/).waitFor({timeout:30000});
      check(!await p.locator(".kb-hit").count(),"停用切片后继续显示历史命中");
      await id("chunks-tab").click();
      check(await id("chunk-filter").inputValue()==="桌面政策" && (await id("kb-pages").innerText()).includes("2 / 2"),"检索编辑后切片列表位置变化");
      await p.goto(root+"mcp.html");
      const service="接入服务 "+suffix;
      await id("new-server").click();await id("server-name").fill(service);await id("server-url").fill(endpoint);
      await id("server-token").fill("test-mcp-credential");await id("discover").click();
      await p.waitForFunction(()=>document.querySelectorAll("#definitions details").length===2);
      const echo=p.locator("#definitions details").filter({has:p.locator("summary",{hasText:"echo"})});
      await echo.locator("summary").click();await echo.locator('[data-key="description"]').fill("结果可供 upper 使用");
      const upper=p.locator("#definitions details").filter({has:p.locator("summary",{hasText:"upper"})});
      await upper.locator("summary").click();await upper.locator('[data-key="description"]').fill(suffix+" 大写转换");await id("save-server").click();
      await p.getByText("服务已保存。",{exact:true}).waitFor();
      await id("server-search").fill("upper");
      check(await p.locator(".mcp-tool-result").first().innerText()==="upper","工具名称精确命中应优先于用途命中");
      await id("server-search").fill(suffix+" 大写");await p.getByRole("button",{name:service+" / upper",exact:true}).click();
      check(await upper.locator("summary").evaluate(n=>n===document.activeElement),"搜索未定位到定义");
      await upper.locator('[data-key="description"]').fill(suffix+" 尚未保存");
      check(!await p.getByText("服务已保存。",{exact:true}).count(),"再次编辑时仍显示上次保存回执");
      await id("server-search").fill("echo");
      await p.getByRole("button",{name:service+" / echo",exact:true}).click();
      check(await upper.locator('[data-key="description"]').inputValue()===suffix+" 尚未保存","同服务内定位丢失其他工具草稿");
      await id("server-search").fill("找不到的工具 "+suffix);await p.getByText("没有匹配的服务或工具。").waitFor();
      await id("server-search").fill("");await id("save-server").click();await p.getByText("服务已保存。",{exact:true}).waitFor();
      await p.reload();await id("server-search").fill(suffix+" 尚未保存");await p.getByRole("button",{name:service+" / upper",exact:true}).click();
      check(await upper.locator('[data-key="description"]').inputValue()===suffix+" 尚未保存","工具修改未持久化");
      check(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"桌面横向溢出");
      check(!errors.length,errors.join("\n"));
      results.push({width,height,theme,knowledge:"分页、编辑、重检、停用、焦点",mcp:"发现、跨服务定位、草稿、保存重开",errors});
    }finally{await ctx.close();}
  }
  return results;
}
