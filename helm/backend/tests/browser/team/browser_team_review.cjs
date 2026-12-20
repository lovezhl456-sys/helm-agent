async page=>{
  const base=new URL(page.url()).origin,site=base+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)||/:8080$|:8794$/.test(base))throw Error("仅供隔离夹具");
  const req=page.request;
  const fixture=await req.get(base+"/fixture/team-experiment");
  if(!fixture.ok())throw Error("需要 --team --team-experiment");
  const {experimentId:exp,agentId:agent}=await fixture.json();
  const path="/quality/experiments/"+exp,errors=[],results=[];
  const detail=site+"quality.html?agent="+agent+"&view=experiments&experimentId="+exp;
  const watch=p=>{
    p.on("pageerror",err=>errors.push(err.message));
    p.on("response",r=>{if(r.url().startsWith(base)&&r.status()>=400)errors.push([r.url().slice(base.length).split("?")[0],r.status()]);});
    p.setDefaultTimeout(5000);
  };
  watch(page);
  async function api(url,data){
    const result=await req.fetch(base+"/api/model-ui/v1"+url,{method:data?"POST":"GET",
      headers:{Origin:base,"Content-Type":"application/json","Idempotency-Key":await page.evaluate(()=>crypto.randomUUID())},data});
    if(!result.ok())throw Error("夹具 "+url+" "+result.status());
    return result.json();
  }
  const login=accessKey=>api("/team/session",{accessKey});
  const admin=()=>login("fixture-only-local-team-browser-013-abcdef");
  const member=(name,actions)=>api("/team/members",{name,actions,resources:{agents:[agent]},active:true});
  await admin();
  const applicant=await member("申请人",["view","apply","approve"]);
  await login(applicant.accessKey);
  const e=await api(path);
  const a=await api(path+"/approvals",{stageId:e.nextStageId,expectedRevision:e.revision,fromBps:0,targetBps:100,reportDigest:e.reportDigest});
  await page.goto(detail);
  await page.getByText(/暂无合格审核人/).first().waitFor();
  const approve=p=>p.getByRole("button",{name:"批准本次",exact:true});
  if(await approve(page).count())throw Error("申请人可自行审批");
  await admin();
  const reviewer=await member("受理审核",["view","approve"]);
  await login(applicant.accessKey);
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await page.goto(detail);
    await page.getByText(/申请人不能审批自己的申请/).first().waitFor();
    if(await approve(page).count())throw Error("申请人不应具有批准入口");
    const send=page.getByRole("link",{name:"交接申请"});
    await send.focus();
    const [other]=await Promise.all([page.waitForEvent("popup"),send.press("Enter")]);
    watch(other);await other.setViewportSize({width,height});
    try{
      await other.locator("#task-modal").waitFor();
      if((await other.locator("#task-id").inputValue())!==a.approvalId||
          Number(await other.locator("#task-revision").inputValue())!==a.revision)throw Error("交接没有定位原审批修订");
      await other.getByText(/可审批的成员有 受理审核/).waitFor();
      if(!page.url().includes(exp))throw Error("原审批页丢失");
      for(const current of [page,other]){
        if(await current.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error("页面横向溢出");
      }
      if(width===1920&&colorScheme==="dark"){
        await other.locator("#task-owner").fill(reviewer.id);
        await other.locator("#handover-note").fill("复核退款实验原报告");
        await other.locator('#task-form .ws-primary').click();
        await other.getByText("复核退款实验原报告",{exact:true}).waitFor();
      }else await other.keyboard.press("Escape");
    }finally{await other.close();}
    results.push([width,colorScheme]);
  }
  await login(reviewer.accessKey);
  await page.goto(site+"team.html?view=tasks");
  const target=page.getByRole("link",{name:"查看申请"});
  await target.waitFor();
  const [decision]=await Promise.all([page.waitForEvent("popup"),target.click()]);
  watch(decision);
  try{
    await approve(decision).waitFor();
    await approve(decision).click();
    await decision.getByRole("heading",{name:"批准本次流量调整"}).waitFor();
    await decision.keyboard.press("Escape");
  }finally{await decision.close();}
  const final=await api(path);
  if(final.activeBps!==0||final.pendingApproval.approvalId!==a.approvalId||final.pendingApproval.status!=="pending")throw Error("交接错误地改变了审批状态");
  if(errors.length)throw Error(JSON.stringify(errors).slice(0,330));
  return {results,noApproverBlocked:true,assignment:true,activeBps:final.activeBps,approval:final.pendingApproval.status};
}
