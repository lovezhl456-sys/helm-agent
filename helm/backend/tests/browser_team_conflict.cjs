async page=>{
  const origin=new URL(page.url()).origin;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin)||
      !(await page.request.get(origin+"/fixture/refund")).ok())throw Error("仅限隔离团队夹具");
  const endpoint=origin+"/api/model-ui/v1/team",url=origin+"/practice/model-ui/team.html";
  const post=async (path,data,method="POST")=>{
    const r=await page.request.fetch(endpoint+path,{method,data,headers:{Origin:origin}});
    if(!r.ok())throw Error(path+" "+r.status());
    return r.json();
  };
  const info=async id=>(await (await page.request.get(endpoint+"/members")).json()).items.find(i=>i.id===id);
  const result=[],errors=[];
  const login=await post("/session",{accessKey:"fixture-only-local-team-browser-013-abcdef"});
  if(!login.member.actions.includes("manage"))throw Error("需要独立管理员");
  const uuid=()=>page.evaluate(()=>crypto.randomUUID());
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    const suffix=width+"-"+colorScheme+"-"+Date.now();
    const original=await uuid(),mine=await uuid(),other=await uuid();
    const member=await post("/members",{active:true,actions:["view"],name:"协作-"+suffix,resources:{agents:[original]}});
    const manager={active:true,actions:["manage"],resources:{},name:"复核人-"+suffix};
    const second=await post("/members",manager);
    const ctx=await page.context().browser().newContext({viewport:{width,height},colorScheme});
    try{
      const peer=await ctx.newPage();
      peer.on("pageerror",e=>errors.push(e.name));
      const both=[page,peer];
      await Promise.all(both.map(async p=>{
        p.setDefaultTimeout(6500);await p.goto(url);
        if(p===peer){
          await p.locator("#access-key").fill(second.accessKey);
          await p.locator("#access-key").press("Enter");
        }
        await p.locator('#member-list [data-id="'+member.id+'"]').click();
      }));
      const edit=async (p,id,label)=>{
        await p.locator("#ids-agents").fill(id);await p.locator("#reason").fill(label);
      };
      await edit(peer,mine,"保留复核意见");
      await edit(page,other,"第一位已调整可见范围");
      await page.locator("#commit").click();await page.locator("#member-modal").waitFor({state:"hidden"});
      const conflict=peer.waitForResponse(r=>r.url()===endpoint+"/members/"+member.id&&r.status()===409);
      await peer.locator("#commit").click();await conflict;
      const diff=await peer.locator(".tm-differences").innerText();
      if(!diff.includes(mine)||!diff.includes(other))throw Error("相同数量的范围变更未展示");
      if(await peer.locator("#reason").inputValue()!=="保留复核意见")throw Error("输入丢失");
      if(await peer.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error("出现横向溢出");
      await peer.getByRole("button",{name:"保留我的输入，按最新修订重新核对"}).press("Enter");
      if((await info(member.id)).revision!==2)throw Error("复核前自动覆盖");
      await peer.locator("#commit").click();await peer.locator("#member-modal").waitFor({state:"hidden"});
      const reread=await info(member.id);
      if(reread.revision!==3||reread.resources.agents[0]!==mine)throw Error("未保存复核范围");
      await peer.locator('#member-list [data-id="'+member.id+'"]').click();
      await edit(peer,original,"撤权后禁止此修改");
      await post("/members/"+second.id,{...manager,revision:1,active:false,reason:"终止演练"},"PUT");
      const expired=peer.waitForResponse(r=>r.url()===endpoint+"/members/"+member.id&&r.status()===401);
      await peer.locator("#commit").click();await expired;
      await peer.locator("#signin").waitFor();
      if((await info(member.id)).revision!==3||await peer.locator("#member-list").isVisible())throw Error("撤权未生效");
      result.push({width,colorScheme,conflict:409,stale:401,revision:reread.revision});
    }finally{await ctx.close();}
  }
  if(errors.length)throw Error(JSON.stringify(errors));
  return result;
}
