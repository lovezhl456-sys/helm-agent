async page=>{
  // 仅在 study_fixture.py --single 打印的 R 页面读取真实回归样本。反例只替换浏览器收到的副本。
  const url=new URL(page.url()),q=url.searchParams;
  if(url.protocol!=="http:"||url.hostname!=="127.0.0.1"||!url.port||["8080","8794"].includes(url.port)
    ||url.pathname!=="/practice/model-ui/quality.html"||q.get("view")!=="replay"
    ||!["agent","batchId","caseId"].every(key=>/^[0-9a-f-]{36}$/i.test(q.get(key))))throw Error("请打开隔离演练 R 链接");
  const endpoint=url.origin+"/api/model-ui/v1/quality/replays/"+q.get("batchId")+"/cases/"+q.get("caseId");
  const data=await (await page.request.get(endpoint)).json();
  const sides=[data.baseline,data.candidate];
  const assert=(ok,message)=>{if(!ok)throw Error(message);};
  const samplePath="/practice/model-ui/examples/orders/A1024.json";
  for(const {decisions:calls} of sides){
    const read=calls.find(c=>c.type==="api"),reply=calls.find(c=>c.type==="llm"&&c.resultSource==="executed");
    const u=new URL(read.result.request.url);
    assert(calls.length===4&&calls.filter(c=>c.resultSource==="history").length===3,"请使用三项复用的 R 夹具");
    assert(read.resultSource==="history"&&read.result.ok&&read.result.method==="GET"&&u.hostname==="127.0.0.1"&&u.pathname===samplePath,"需使用内置样例订单");
    assert(reply.result.receipt.returnedModel==="Helm 测试替身"&&reply.result.receipt.completionId,"缺少夹具模型回执");
  }
  const issues=[],results=[];
  const seen=r=>{if(r.url().startsWith(url.origin)&&r.status()>=400)issues.push([r.status(),new URL(r.url()).pathname]);};
  const failed=e=>issues.push(e.message);
  page.on("response",seen);page.on("pageerror",failed);
  const lists=page.locator("#q-main .q-calls");
  const card=(i,n)=>lists.nth(i).locator(":scope > details[data-source]").nth(n);
  const title=c=>c.locator(":scope > summary");
  const origin=c=>title(c).locator(".q-call-origin").innerText();
  const ready=async()=>{await page.reload();await lists.nth(1).waitFor({timeout:6000});};
  const previous=await page.evaluate(()=>localStorage.getItem("model-ui-theme"));
  const viewport=page.viewportSize();
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"]){
      await page.setViewportSize({width,height});
      await page.evaluate(t=>localStorage.setItem("model-ui-theme",t),theme);
      await ready();
      for(const [side,{decisions}] of sides.entries()){
        for(const [n,c] of decisions.entries()){
          const item=card(side,n),caption=await title(item).innerText();
          assert(caption.includes(c.resultSource==="history"?"历史复用":"重新执行"),"调用方式不明确");
          if(c.type==="api"){
            assert((await origin(item)).includes("内置样例订单"),"缺少样例标志");
            assert(!(await item.textContent()).includes(c.result.request.url),"样例地址泄露");
          }
          if(c.type!=="llm")continue;
          const receipt=c.result.receipt;
          assert((await origin(item)).includes(receipt.returnedModel),"摘要未显示回执模型");
          await title(item).press("Enter");
          const fields=await item.locator(".q-facts").allInnerTexts();
          assert(fields.some(s=>s.includes("回执编号")&&s.includes(receipt.completionId)&&s.includes(receipt.returnedModel)),"回执与请求未分列");
          await title(item).click();
        }
      }
      assert(await page.evaluate(t=>document.documentElement.dataset.theme===t&&document.documentElement.scrollWidth<=innerWidth+1,theme),"桌面主题或宽度不符");
      results.push({width,height,theme,history:6,executed:2,orderSamples:2,modelReceipts:4});
    }
    const masked=JSON.parse(JSON.stringify(data)),calls=masked.baseline.decisions;
    const api=calls.find(c=>c.type==="api"),model=calls.find(c=>c.type==="llm"&&c.resultSource==="executed");
    delete model.result.receipt;
    model.input.model="请求中声明的模型";
    const original=api.result.request.url;
    const fake=(changes,source="executed")=>({...api,resultSource:source,result:{...api.result,...changes}});
    const outside="https://elsewhere.invalid"+samplePath+"?privateDetail=hidden";
    const variants=[
      fake({request:{url:outside}}),fake({},"simulated"),fake({ok:false}),
      fake({method:"POST"}),fake({request:{}}),fake({request:{url:original+"/copy"}}),
      fake({request:{url:"http://127.1"+samplePath}})
    ];
    const injection="<img data-unsafe-receipt src=x>";
    const changed=masked.candidate.decisions.find(c=>c.type==="llm"&&c.resultSource==="executed");
    changed.result.receipt.returnedModel=injection;changed.result.receipt.completionId=injection;
    const start=calls.length;calls.push(...variants);
    await page.route(endpoint,r=>r.fulfill({json:masked}),{times:1});
    await ready();
    const missing=card(0,calls.indexOf(model));
    assert(await origin(missing)==="回执模型 · 未知","将请求模型当作已核实的回执");
    for(let n=0;n<variants.length;n++){
      const item=card(0,start+n),text=await origin(item);
      assert(text===(n===1?"模拟返回":"API 数据来源未知"),"伪造样例路径或模拟返回被当成实际读");
      assert(!(await item.textContent()).includes("elsewhere.invalid"),"展开判定暴露其他地址");
    }
    const injected=card(1,masked.candidate.decisions.indexOf(changed));
    await title(injected).click();
    assert((await origin(injected)).includes(injection)&&!await page.locator("[data-unsafe-receipt]").count(),"回执应作为文本处理");
    assert(!issues.length,JSON.stringify(issues));
    return {results,unknownReceipt:true,nonSampleCases:variants.length,textOnly:true,issues};
  }finally{
    page.off("response",seen);page.off("pageerror",failed);
    await page.evaluate(v=>v==null?localStorage.removeItem("model-ui-theme"):localStorage.setItem("model-ui-theme",v),previous);
    if(viewport)await page.setViewportSize(viewport);
    await page.reload();
  }
}
