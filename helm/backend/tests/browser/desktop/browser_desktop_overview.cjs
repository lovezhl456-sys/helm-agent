async page=>{
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/";
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base)||/:8080$|:8794$/.test(base))throw Error("要求隔离站点");
  const fixture=await (await page.request.get(base+"/fixture/quality")).json(),j=fixture.journey,d=fixture.degraded;
  if(fixture.fixture!=="helm-013-execution"||fixture.origin!==base)throw Error("需要售后隔离夹具");
  const result=[],errors=[];
  const watch=r=>{if(r.url().startsWith(base)&&r.status()>=400)errors.push([r.status(),r.url()]);};
  const crash=e=>errors.push(e.message);
  const assert=(condition,message)=>{if(!condition)throw Error(message);};
  page.on("response",watch);page.on("pageerror",crash);page.setDefaultTimeout(4300);
  const $=s=>page.locator(s),visible=(s,t)=>$(s).filter({hasText:t}).first().waitFor();
  try{
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
      await page.evaluate(s=>localStorage.setItem("model-ui-theme",s),colorScheme);
      await page.goto(root+"overview.html");
      await visible("#numbers","线上请求");
      await page.waitForFunction(id=>Array.from(document.querySelector('[name="agentId"]').options).some(v=>v.value===id),j.agentId);
      await $('[name="agentId"]').selectOption(j.agentId);
      await visible("#numbers","成功 4 / 4");
      await visible("#numbers","问题 1 / 已评 1");
      await visible("#traffic","申请 1%");
      await visible("#traffic","已生效 0%");
      await $('#task-sort').selectOption("time");
      await $('#task-tabs button').filter({hasText:"待审批"}).click();
      const a=$('#tasks a[data-kind="approval"]');
      await a.waitFor();
      assert(await a.getAttribute("data-target")===j.approvalId,"待办指向了其他申请");
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"首页整体溢出");
      await a.press("Enter");
      await page.getByRole("button",{name:"核对待批改动",exact:true}).press("Enter");
      await visible("#q-dialog","请追加追问退款申请编号");
      assert(await $('[name="compareRight"]').inputValue()===j.oldGateId,"待批改动误指向最近离线通过的报告");
      assert(await $('[name="compareLeft"]').inputValue()==="","待批改动应与本次稳定版对照");
      await page.keyboard.press("Escape");
      await $("#q-dialog").waitFor({state:"hidden"});
      const open=page.getByRole("button",{name:"对比候选版本"});
      await open.focus();await open.press("Enter");
      await visible("#q-dialog","逐项差异");
      await visible("#q-dialog","业务只回传支付状态");
      const left=$('[name="compareLeft"]'),right=$('[name="compareRight"]');
      assert(await right.inputValue()===j.gateId,"默认未使用最近通过的 B");
      await right.selectOption(j.oldGateId);
      await visible("#q-dialog","请追加追问退款申请编号");
      await right.selectOption(j.gateId);await left.selectOption(j.oldGateId);
      await visible("#q-dialog","两批样本不同");
      const lines=await $("#q-dialog").innerText();
      for(const part of ["历史复用 3 次","重新执行 1 次","仅 1 条样本","请追加追问退款申请编号","业务只回传支付状态","1 / 1"])
        assert(lines.includes(part),"对照缺少 "+part);
      assert(await $("#q-dialog").evaluate(el=>el.scrollWidth<=el.clientWidth+1),"对照弹层溢出");
      await page.keyboard.press("Escape");
      await $("#q-dialog").waitFor({state:"hidden"});
      await page.waitForFunction(()=>document.activeElement?.textContent==="对比候选版本");
      await page.goBack();
      await a.waitFor();
      assert(await $('#task-sort').inputValue()==="time"&&await $('[name="agentId"]').inputValue()===j.agentId,"返回丢失条件");
      await page.waitForFunction(id=>document.activeElement?.dataset?.target===id,j.approvalId);
      await $('[name="agentId"]').selectOption(d.agentId);
      await visible("#numbers","其中降级 1");
      assert(!await $('#tasks').getByText(j.approvalId.slice(0,8),{exact:false}).count(),"切换后仍显示其他人的审批");
      await $('[name=start]').fill("2000-01-01");await $('[name=end]').fill("2000-01-02");await $("#refresh").click();
      await visible("#notice","没有线上请求");
      await visible("#tasks",d.approvalId.slice(0,8));
      await visible("#numbers","成功 0 / 0");
      assert(!((await $("#numbers").innerText()).includes("100%")),"无样本显示了 100%");
      await page.goto(root+"quality.html?view=traffic&agent="+j.agentId);
      const source=$('.q-filters [name="trafficSource"]'),phrase=$('.q-filters [name="q"]');
      const results={};
      for(const [key,expected] of [["",11],["debug",7],["online",3],["replay",1]]){
        await source.selectOption(key);await phrase.fill("A1024");await phrase.press("Enter");
        await visible("#q-main","已显示 "+expected+" 条");
        const ids=await $("#q-main tbody tr td:first-child a").allTextContents();
        assert(ids.length===expected,"请求证据来源计数错误 "+key+" "+JSON.stringify(ids));
        results[key||"all"]=ids.sort();
      }
      for(const [key,sourceIds] of Object.entries(results)){
        await page.goto(root+"logs.html?agentId="+j.agentId+"&q=A1024"+(key!=="all"?"&source="+key:""));
        await visible("#log-count","共 "+sourceIds.length+" 条");
        const ids=await $("#log-rows a.request-id").allTextContents();
        assert(JSON.stringify(sourceIds)===JSON.stringify(ids.sort()),"两入口没有返回相同记录 "+key);
      }
      result.push({width,height,colorScheme,matchingQueries:[11,7,3,1],stableVsOld:true,stableVsNew:true,oldVsNew:"不同样本不可推断",retained:true});
    }
    assert(!errors.length,JSON.stringify(errors));return {result,errors};
  }catch(e){
    const text=await $("body").innerText().catch(()=>"");
    throw Error(String(e)+" / "+text.slice(-1290)+" / "+JSON.stringify(errors));
  }finally{page.off("response",watch);page.off("pageerror",crash);}
}
