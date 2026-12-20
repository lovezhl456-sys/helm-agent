async source => {
  const origin=new URL(source.url()).origin;
  if(!(await source.request.get(origin+"/fixture/commits")).ok())throw Error("函数写入验收需要隔离服务。");
  const results=[];
  for(const [width,height,theme] of [[1280,720,"light"],[1440,900,"dark"]]){
    const ctx=await source.context().browser().newContext({viewport:{width,height},colorScheme:theme});
    const p=await ctx.newPage(),errors=[];p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
    try{
      await p.goto(origin+"/practice/model-ui/functions.html");
      await p.locator("#runtime").filter({hasText:"2.2.3"}).waitFor();
      await p.locator("#new-function").click();
      await p.locator("#generate-panel summary").click();
      await p.getByLabel("函数需求").fill("计算可退订单金额");
      await p.locator("#generate").click();
      await p.locator("#preview-value").filter({hasText:"pandas"}).waitFor();
      await p.locator("#apply-preview").click();
      const name="退款求和 "+width+" "+Date.now();
      await p.locator("#fn-name").fill(name);
      const opener=p.locator("#open-function-test"), code=p.locator("#fn-code");
      await code.focus();
      await opener.click();
      const dialog=p.locator("#fn-test-dialog"),sample=dialog.locator("#sample");
      if(!await sample.evaluate(n=>n===document.activeElement)||!(JSON.parse(await sample.inputValue()).rows[0].amount===0))throw Error("试算未定位当前函数的入参。");
      await sample.fill("错误 JSON");await p.locator("#test-function").click();
      await dialog.getByText("输入样例需要有效 JSON。").waitFor();
      const data={rows:[{amount:20,eligible:true},{amount:30,eligible:true},{amount:10,eligible:false}]};
      await sample.fill(JSON.stringify(data));await p.locator("#test-function").click();
      await p.locator("#test-result").filter({hasText:"50"}).waitFor();
      await p.keyboard.press("Escape");
      await p.waitForFunction(()=>document.activeElement.id==="fn-code");
      await p.getByRole("button",{name:"保存草稿"}).click();
      await p.locator("#status").filter({hasText:"已保存"}).waitFor();
      await p.locator("#publish").click();await p.locator("#status").filter({hasText:"v1"}).waitFor();
      await code.fill((await code.inputValue()).replace("int(total)","int(total)+5"));
      await opener.click();
      if(await sample.inputValue()!==JSON.stringify(data)||await p.locator("#test-result").isVisible())throw Error("试算样例或草稿回执过期。");
      await p.locator("#test-function").click();await p.locator("#test-result").filter({hasText:"55"}).waitFor();
      await dialog.getByRole("button",{name:"返回编辑"}).click();
      await p.locator("#publish").click();await p.locator("#status").filter({hasText:"v2"}).waitFor();
      await p.locator("#versions summary").click();await p.getByRole("button",{name:"v1",exact:true}).click();
      await p.locator("#version-detail").filter({hasText:"int(total)"}).waitFor();
      if((await p.locator("#version-detail").textContent()).includes("+5"))throw Error("v1 被覆盖");
      await p.locator("#new-function").click();await p.locator("#search").fill(name);
      // 目录按服务端分页检索，等待本次关键词的响应渲染，避免在旧结果上计数。
      await p.waitForFunction(key=>{
        const list=document.getElementById("fn-list");
        return !list.hasAttribute("aria-busy")&&
          (!document.querySelector(".dir-status")||new URLSearchParams(location.search).get("q")===key)&&
          [...list.querySelectorAll("button strong")].some(title=>title.textContent===key);
      },name);
      if(await p.locator("#fn-list button").count()!==1)throw Error("搜索结果异常");
      await p.locator("#fn-list button").click();
      await p.waitForFunction(n=>document.getElementById("fn-name").value===n,name);
      if(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth)||errors.length)throw Error(JSON.stringify(errors));
      results.push({width,theme,generated:true,results:[50,55],history:[1,2],focusRestored:true,errors});
    }finally{await ctx.close();}
  }
  return results;
}
