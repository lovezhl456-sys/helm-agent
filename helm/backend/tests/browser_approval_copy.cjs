async page=>{
  const origin=new URL(page.url()).origin;
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||/:8080$|:8794$/.test(origin))throw Error("仅运行于独立验收站点");
  const f=await (await page.request.get(origin+"/fixture/quality")).json(),j=f.journey;
  if(f.fixture!=="helm-010-approval-copy"||f.origin!==origin)throw Error("此操作仅在可丢弃的审批副本中执行");
  const api=origin+"/api/model-ui/v1/quality",base=origin+"/practice/model-ui/quality.html?view=experiments&agent="+j.agentId;
  const url=base+"&experimentId="+j.experimentId;
  const get=async path=>(await page.request.get(api+path)).json();
  const state=()=>get("/experiments?overview=1&agentId="+j.agentId);
  const assert=(ok,n)=>{if(!ok)throw Error(n);};
  const button=(p,text)=>p.getByRole("button",{name:text,exact:true}).first();
  const box=(p,text)=>p.locator("#q-dialog").filter({hasText:text}).waitFor();
  const submit=p=>p.locator("#q-submit").click();
  const close=p=>p.locator("#q-dialog").waitFor({state:"hidden"});
  const notices=[],failures=[];
  const error=e=>failures.push(e.message),response=r=>{if(r.status()>=400&&r.url().startsWith(origin))failures.push([r.status(),r.url()]);};
  page.on("response",response);page.on("pageerror",error);
  page.setDefaultTimeout(5000);
  let peer;
  const decision="/approvals/"+j.approvalId+"/decisions";
  let submitted,receipt;
  async function cut(route){
    const req=route.request();
    if(req.method()!=="POST"||req.postDataJSON().decision!=="reject")return route.abort();
    notices.push(req.headers()["idempotency-key"]);
    if(submitted)return route.continue();
    submitted=req.postDataJSON();
    const r=await route.fetch();
    receipt=await r.json();
    return route.abort("connectionreset");
  }
  async function choose(p){
    await p.goto(url);
    await button(p,"沿用阶段计划新建").click();
    await box(p,"复制阶段目标和指标");
    assert(await p.locator('#q-dialog [name="target"]').inputValue()==="1","未复制首档 1%");
    const search=p.locator('#q-dialog [name="searchreplays"]');
    await search.fill(j.candidateId);await search.press("Enter");
    await box(p,"共 1 条");
    await p.locator('#q-dialog [name="gateId"]').selectOption(j.gateId);
    await box(p,"实验创建后流量为零");
  }
  try{
    const reports=await get("/replays?selection=1&limit=100&agentId="+j.agentId);
    const end=await get("/replays?selection=1&limit=100&agentId="+j.agentId+"&cursor="+encodeURIComponent(reports.nextCursor));
    assert(reports.items.length===100&&!reports.items.some(i=>i.gateId===j.gateId)&&end.items[0].gateId===j.gateId,"目标报告没有位于第 101 份");
    await page.setViewportSize({width:1280,height:800});await page.goto(url);
    await page.route(api+decision,cut);
    await button(page,"驳回").click();
    await box(page,"驳回申请");
    const reason="保留当前稳定版本，改用已通过回归的追问候选";
    await page.locator('#q-dialog [name="reason"]').fill(reason);
    await submit(page);
    await box(page,"未收到处理结果");
    assert(receipt?.status==="rejected"&&notices.length===1,"未触发预设的答复中断");
    const saved=await page.evaluate(()=>Object.keys(sessionStorage).filter(k=>k.startsWith("helm.quality.pending.")).map(k=>[k,sessionStorage[k]]));
    assert(saved.some(v=>v[1]===notices[0])&&!JSON.stringify(saved).includes(reason),"待确认回执缺失或含明文");
    // 先关闭仍保留输入的原生弹层，再刷新同一标签页，避免测试工具中断待确认的离页提示。
    await page.locator("#q-dialog").evaluate(dialog=>dialog.close());await page.reload();
    await button(page,"撤销实验").waitFor();
    const retry=await page.evaluate(([path,body])=>window.QualityApi.write(path,body),[decision,submitted]);
    assert(retry.approvalId===receipt.approvalId&&retry.revision===receipt.revision&&notices.length===2&&notices[0]===notices[1],"刷新后没有复用原幂等回执");
    const afterReject=await state();
    assert(afterReject.occupying?.experimentId===j.experimentId&&!afterReject.occupying.pendingApproval&&!afterReject.occupying.activeBps,"驳回错误改变了实验");
    await page.unroute(api+decision,cut);
    await button(page,"撤销实验").click();
    await box(page,"将关闭本实验");
    await page.locator('#q-dialog [name="reason"]').fill("撤销零流量实验，沿用原有的 1% 阶段");
    await submit(page);await close(page);await button(page,"沿用阶段计划新建").waitFor();
    assert(!(await state()).occupying,"原实验未退出");
    await choose(page);
    peer=await page.context().newPage();peer.setDefaultTimeout(5000);
    peer.on("response",response);peer.on("pageerror",error);
    await peer.setViewportSize({width:1920,height:1080});
    await choose(peer);
    await submit(peer);await close(peer);
    await button(peer,"申请放量至 1%").waitFor();
    await submit(page);await box(page,"已有实验");
    assert(await page.locator('#q-dialog [name="gateId"]').inputValue()===j.gateId,"冲突后丢失草稿");
    const final=await state(),active=final.occupying;
    assert(active.candidateId===j.candidateId&&active.gateId===j.gateId&&!active.pendingApproval&&active.activeBps===0,"新候选错误继承审批或流量");
    const all=await get("/experiments?agentId="+j.agentId);
    assert(all.items.length===2&&!failures.length,"重复新建或界面错误 "+JSON.stringify(failures));
    return {issue:"仅在测试副本驳回和撤销",agentId:j.agentId,first:j.experimentId,approvalId:j.approvalId,
      rejected:true,interrupted:true,sameKeyAfterRefresh:true,oldStatus:"cancelled",targetReport:101,
      targetBps:100,concurrentForms:2,newExperiments:1,retained:true,newCandidate:active.candidateId,newApprovals:0,activeBps:active.activeBps,failures};
  }catch(e){
    const txt=await page.locator("body").innerText().catch(()=>"");
    const aside=peer?await peer.locator("body").innerText().catch(()=>""):"";
    throw Error(String(e)+" / "+txt.slice(-750)+" / "+aside.slice(-340)+" / "+JSON.stringify(failures));
  }finally{
    if(peer)await peer.close();
    await page.unroute(api+decision,cut);
    page.off("response",response);page.off("pageerror",error);
  }
}
