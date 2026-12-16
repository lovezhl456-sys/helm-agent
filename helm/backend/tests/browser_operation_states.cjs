async page=>{
  const origin=new URL(page.url()).origin,root=origin+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin))throw Error("要求隔离站点");
  const fixture=await (await page.request.get(origin+"/fixture/quality")).json(),j=fixture.journey;
  if(fixture.fixture!=="helm-010-states"||fixture.origin!==origin)throw Error("请使用独立桌面夹具");
  const check=(value,msg)=>{if(!value)throw Error(msg);};
  const errors=[],screen=[];
  const watching=r=>{if(r.url().startsWith(origin)&&r.status()>=400&&!r.url().includes("/overview?"))errors.push([r.status(),r.url()]);};
  const failure=e=>errors.push(e.message);
  const $=s=>page.locator(s),shown=(s,t)=>$(s).filter({hasText:t}).first().waitFor();
  const count=async()=>(await page.request.get(origin+"/fixture/count")).json();
  const firstScreen=async selector=>{
    const state=await $(selector).first().evaluate(e=>{
      const r=e.getBoundingClientRect(),p=e.closest("#panel-body,#chat-messages")?.getBoundingClientRect();
      return r.top>=0&&r.left>=0&&r.top<Math.min(innerHeight,p?.bottom||innerHeight)-16&&r.right<=innerWidth+1;
    });
    check(state,"初始视口不可见 "+selector);
  };
  const trace=async (run,node="")=>page.goto(root+"logs.html?runId="+run+(node?"&nodeId="+node:""));
  page.on("response",watching);page.on("pageerror",failure);
  page.setDefaultTimeout(4700);
  try{
    const before=await count();check(before.write===1,"写入替身没有收到预定的一笔请求");
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
      await page.evaluate(v=>localStorage.setItem("model-ui-theme",v),colorScheme);
      for(const [key,word] of [["intent","意图 · 优先级 20"],["rule","规则 · 优先级 100"],["default","兜底"]]){
        await trace(j.selected[key],"join");await shown(".trace-decisions",word);
        const lines=await $(".trace-decisions li").allTextContents();
        check(lines.some(line=>line.includes(word)&&line.includes("已选中")),"选边错误 "+JSON.stringify(lines));
        if(key==="rule")check(lines.some(line=>line.includes("意图 · 优先级 20 · 未检查")),"短路误标为失败");
        await firstScreen("#trace-result .trace-answer");
      }
      await $("#trace-result").getByRole("button",{name:"展开全文"}).click();
      await $("#trace-result.expanded").waitFor();
      await page.goto(root+"?run="+j.selected.intent);
      await shown("#run-result","账号支持组");await firstScreen("#run-result .result-box");
      await page.getByRole("button",{name:"展开完整答复"}).first().click();
      await page.goto(root+"agents.html?agent="+j.agentId+"&session="+j.session);
      await shown("#chat-messages","账号支持组");
      await firstScreen("#chat-messages .ag-bubble.short-answer:last-of-type");
      for(const [name,label] of [["waiting","等待人工确认"],["cancelled","已取消"],["breakpoint","连线断点"],["unknown","结果待核实"]]){
        await trace(j[name]);await shown("#trace-result",label);await firstScreen("#trace-result");
        if(name==="breakpoint")await shown("#trace-result","在运行画布查看断点");
        if(name==="unknown")await shown("#trace-result","避免重复提交");
      }
      screen.push({width,height,colorScheme,visible:true,decisions:3,interruptionStates:4});
    }
    await trace(j.sample,"answer");
    await shown("#trace-result","样例订单");
    await shown("#trace-result","后端模型调用");
    await $("#record-body .model-evidence").waitFor();
    const service=await page.evaluate(()=>{
      const req={model:"验收替身",service_tier:"priority"};
      return [ModelEvidence.summary(req,{}).textContent,ModelEvidence.summary(req,{serviceTier:"default"}).textContent];
    });
    check(service[0].includes("实际生效情况未知")&&!service[0].includes("回执服务层级")&&service[1].includes("回执服务层级 · default"),"混淆请求和回执");
    await page.goto(root+"quality.html?agent="+j.sampleAgent+"&view=traffic&runId="+j.sample);
    await shown("#q-main","本机样例订单");
    const after=await count();
    check(JSON.stringify(before)===JSON.stringify(after),"只读页面产生额外调用");
    await page.goto(root+"overview.html?agentId="+j.agentId);
    await shown("#notice","没有线上请求");await shown("#traffic","无实验曝光");
    const pattern="**/api/model-ui/v1/overview?**";
    for(const [fault,label] of [["empty","还没有 Agent"],["expired","已超过 5 分钟"],["error","无法读取工作台"],["denied","访问权限已变化"]]){
      const handler=async route=>{
        if(fault==="error"||fault==="denied")return route.fulfill({status:fault==="denied"?403:503,json:{error:{code:"FIXTURE",message:"模拟来源不可读"}}});
        const response=await route.fetch(),data=await response.json();
        if(fault==="empty")data.recent=[];
        else data.asOf=Date.now()-310000;
        return route.fulfill({response,json:data});
      };
      await page.route(pattern,handler);
      await $("#refresh").click();await shown("#notice",label);
      if(fault==="denied")check(!(await $("#numbers article").count()),"失权后保留旧的指标");
      await page.unroute(pattern,handler);
      const retry=$("#notice").getByRole("button",{name:"重新读取"});
      if(await retry.count())await retry.click();else await $("#refresh").click();
      await shown("#numbers","线上请求");
    }
    await page.goto(root+"agents.html?agent="+j.dialogAgent);
    await page.waitForURL(/&session=/);
    const original=page.url(),draft="下一条消息暂不发送",opening="自定义的开场白草稿";
    await $("#chat-input").fill(draft);await $("#ag-opening").fill(opening);
    const edit=page.getByRole("button",{name:"编辑查单服务",exact:true});
    await edit.scrollIntoViewIfNeeded();
    const scroll=()=>$("#config-side").evaluate(el=>el.scrollTop);
    const position=await scroll();
    await edit.click();
    const frame=$("#ag-resource-dialog").frameLocator("iframe");
    await frame.locator("#stage .edge-hit").first().waitFor({state:"attached"});
    await $("#ag-resource-return").click();await $("#ag-resource-dialog").waitFor({state:"hidden"});
    check(Math.abs(position-await scroll())<=2&&page.url()===original,"编辑返回丢失位置");
    check((await $("#chat-input").inputValue())===draft&&(await $("#ag-opening").inputValue())===opening,"草稿丢失");
    await $("#save-agent").click();await shown("#config-status","已保存");
    const turns="**/api/model-ui/v1/agents/*/sessions/*/turns";
    let resume;
    const hold=new Promise(resolve=>resume=resolve);
    const handler=async route=>{const receipt=await route.fetch();await hold;return route.fulfill({response:receipt});};
    await page.route(turns,handler);
    const posted=page.waitForRequest(r=>r.method()==="POST"&&r.url().endsWith("/turns"));
    await $("#send-turn").click();await posted;
    await $("#chat-input").fill("已开始输入的下一条");
    resume();
    await shown("#chat-messages",draft);
    check(await $("#chat-input").inputValue()==="已开始输入的下一条","迟到回执清空了下一条");
    await page.unroute(turns,handler);
    check(!errors.length,JSON.stringify(errors));
    return {screen,firstVisit:true,noExposure:true,stale:true,failure:true,revoked:true,retried:true,
      dateHits:j.dateHits,sampleOrder:true,missingTier:"unknown",unconfirmedWrites:j.writes,viewingAddedCalls:0,draft:true,delayedReceipt:true,errors};
  }catch(e){
    const body=await $("body").innerText().catch(()=>"");
    throw Error(String(e)+" / "+body.slice(0,370)+" / "+body.slice(-350)+" / "+JSON.stringify(errors));
  }finally{page.off("response",watching);page.off("pageerror",failure);}
}
