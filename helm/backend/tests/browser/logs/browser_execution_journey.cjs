async page=>{
  // 只允许使用 browser_execution_journey.py 启动的独立临时站点。
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)||/:8080$|:8794$/.test(base))throw Error("要求隔离站点");
  const get=async path=>{
    const response=await page.request.get(base+path);
    if(!response.ok())throw Error(path+" "+response.status());
    return response.json();
  };
  const meta=await get("/fixture/quality"),j=meta.journey;
  if(meta.fixture!=="helm-013-execution"||meta.origin!==base)throw Error("需要售后隔离夹具");
  const api=path=>get("/api/model-ui/v1"+path);
  const assert=(v,n)=>{if(!v)throw Error(n+"，位置 "+page.url());};
  const stats=()=>get("/fixture/count");
  const count=await stats(),errors=[],results=[];
  const error=e=>errors.push(e.message);
  const response=r=>{if(r.status()>=400&&r.url().startsWith(base))errors.push([r.url(),r.status()]);};
  page.on("response",response);page.on("pageerror",error);
  page.setDefaultTimeout(4000);
  const dimensions=[[1280,800,"light"],[1280,800,"dark"],[1920,1080,"light"],[1920,1080,"dark"]];
  const index=new URL(page.url()).searchParams.get("combination");
  const $=s=>page.locator(s);
  const visible=async (s,text)=>$(s).filter({hasText:text}).first().waitFor();
  const link=(s,text)=>$(s).getByRole("link",{name:text,exact:typeof text==="string"}).first();
  const noOverflow=async stage=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),stage+" 页面横向溢出");
  const quiet=async m=>{
    const status=await api("/quality/experiments?agentId="+m.agentId+"&overview=1"),e=status.occupying;
    assert(status.stableReleaseId===m.releaseId&&e.candidateId===m.oldCandidateId&&e.gateId===m.oldGateId&&
      e.pendingApproval.approvalId===m.approvalId&&e.pendingApproval.targetBps===100&&e.pendingApproval.status==="pending"&&
      e.activeBps===0&&!e.exposureTotal,"历史查看影响了稳定版或审批状态");
  };
  const search=async m=>{
    await page.goto(root+"logs.html?agentId="+m.agentId);
    await $("#log-q").fill("退款一直没来");
    await $("[name=source]").selectOption("online");
    await $("#log-q").press("Enter");
    const row=$('#log-rows tr[data-run-id="'+m.runId+'"]');
    await row.filter({hasText:"匹配输入"}).waitFor();
    const line=await row.innerText();
    assert(line.includes(m.releaseId.slice(0,8))&&line.includes("成功")&&line.includes("修订 "+m.onlineRevision),line);
    if(m===j)assert(line.includes("11 个节点")&&line.includes("巡检发现问题"),line);
    else assert(line.includes("降级结束")&&line.includes("业务待核实"),line);
    await noOverflow("检索");
    const a=row.locator(".request-id");
    await a.focus();await a.press("Enter");
    await $("#trace-quality").waitFor();
    await $("#replay-reset").waitFor();
    await $("#replay-reset").click();await $("#replay-next").click();
    await $("#replay-prev").click();await $("#replay-overview").click();
    await visible("#replay-position","全程概览");
    await $("#node-type").selectOption("api");
    await $("#node-q").fill("查询订单支付状态");await $("#node-q").press("Enter");
    await $("#matching-nodes .node-choice").filter({hasText:"查询订单支付状态"}).click();
    await visible("#record-title","查询订单支付状态");
    await page.waitForFunction(()=>document.getElementById("record-body").textContent.includes("支付成功"));
    const receipt=await $("#record-body").textContent();
    assert(receipt.includes("A1024")&&receipt.includes("PAY-A1024"),"查询回执不完整");
    await noOverflow("路径");
    const target=await $("#trace-quality").getAttribute("href");
    assert(target.includes(m.runId),"未链接到原请求");
    await page.goto(new URL(target,page.url()).href);
    await visible("#q-main",m.runId);
    await noOverflow("请求证据");
    return line;
  };
  try{
    for(let k=0;k<dimensions.length;k++){
      if(index!==null&&Number(index)!==k)continue;
      const [width,height,colorScheme]=dimensions[k],d=meta.samples[k];
      await page.setViewportSize({width,height});
      await page.emulateMedia({colorScheme});
      await page.evaluate(s=>localStorage.setItem("model-ui-theme",s),colorScheme);
      const summary=await search(j);
      assert(await page.evaluate(()=>document.documentElement.dataset.theme)===colorScheme,"主题未生效");
      await visible("#q-main","已执行 11 步");
      await link("#q-main","会话巡检").click();
      await link("#q-main","查看详情").click();
      await visible("#q-main","漏问退款申请编号或申请时间");
      await $('#q-main a[href*="'+j.repairId+'"]').first().click();
      await visible("#q-main","首错与归因");
      await visible("#q-main","业务只回传支付状态");
      await link("#q-main",/^回归报告 /).click();
      await link("#q-main","对照两版").click();
      await visible("#q-main","请提供退款申请编号或申请时间");
      await visible("#q-main","未通过");
      assert(await $('.q-calls [data-source="history"]').count()===6,"两侧共应复用 6 次");
      assert(await $('.q-calls [data-source="executed"]').count()===2,"两侧共应重跑 2 次");
      await noOverflow("双侧回归");
      await link("#q-tools","查看准入").click();
      await visible("#q-main","1/1");
      await visible("#q-main","仅 1 条样本");
      const gate=await $("#q-main").innerText();
      for(const phrase of [j.candidateId.slice(0,8),j.oldCandidateId.slice(0,8),"待批候选","申请 1%","已生效 0%","曝光 0 次"])
        assert(gate.includes(phrase),phrase+" 未标明");
      await link("#q-tools","创建实验").click();
      await visible("#q-dialog","已有实验占用");
      await visible("#q-dialog",j.oldCandidateId);
      await $("#q-dialog").press("Escape");
      await $("#q-dialog").waitFor({state:"hidden"});
      await link("#q-main",/^实验 /).click();
      await visible("#q-main","逐次审批");
      await visible("#q-main","等待人工批准");
      await noOverflow("申请复核");
      await quiet(j);
      const fault=await search(d);
      await visible("#q-main","运行时修订 1 · 当前修订 2");
      await visible("#q-main","请提供退款申请编号或申请时间");
      await page.goto(root+"quality.html?agent="+d.agentId+"&view=replay&batchId="+d.batchId+"&caseId="+d.caseId);
      await visible("#q-main","MODEL_OUTCOME_UNKNOWN");
      await visible("#q-main","无法验证");
      await visible("#q-main","核对动作 · refund");
      const detail=()=>api("/agents/"+d.agentId);
      const pinned=async()=>(await detail()).sources.find(s=>s.id===d.sourceId).revision;
      await page.goto(root+"agents.html?agent="+d.agentId);
      const change=$("#agent-sources input[type=checkbox]");
      await change.waitFor();
      await $("#ag-opening").fill("这里是售后，请提供订单号。");
      await $("#save-agent").click();
      await visible("#config-status","已保存");
      assert(await pinned()===1,"开场白带入新版");
      await change.check();
      const box=$("dialog.ag-preview");
      await $("#save-agent").click();
      await box.getByText(/采用 .*v1 → v2/).waitFor();
      await box.getByRole("button",{name:"取消"}).click();
      assert(await change.isChecked()&&await pinned()===1,"取消预览仍改变绑定");
      await $("#save-agent").click();
      await box.getByRole("button",{name:"确认并生成"}).click();
      await visible("#config-status","已保存");
      await page.reload();await $("#agent-sources summary").waitFor();
      assert(await pinned()===2,"未持久化显式采用");
      const historical=(await api("/quality/requests/"+d.runId)).request;
      assert(historical.workflowRevision===1&&historical.releaseId===d.releaseId,"原请求版本误变");
      await quiet(d);
      const after=await stats();
      assert(JSON.stringify(after)===JSON.stringify(count),"查看或保存触发外部调用");
      assert(!errors.length,JSON.stringify(errors));
      results.push({width,height,colorScheme,summary,fault,caseId:j.caseId,gateId:j.gateId,
        approvalId:j.approvalId,approvalBps:100,activeBps:0,sourceId:d.sourceId,
        before:1,cancelled:1,adopted:2,historical:1,additionalCalls:0});
    }
  }catch(e){
    const sample=await $("body").innerText().catch(()=>"");
    throw Error(String(e)+" / "+sample.slice(0,680)+" / "+sample.slice(-255)+" / "+JSON.stringify(errors));
  }finally{
    page.off("response",response);page.off("pageerror",error);
  }
  return {results,errors};
}
