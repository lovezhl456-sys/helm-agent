"use strict";
module.exports=async({p,meta,go,button,$,assert,close,submit,capture,get})=>{
  await button("创建实验").click();
  await $("#q-dialog[open]").waitFor();
  if(!meta.gateId){await close();return;}
  const experiments=await get("/experiments?agentId="+meta.agentId);
  const live=experiments.items.find(e=>["created","active"].includes(e.status));
  let experimentId=live?.experimentId;
  if(!live){
    assert.equal(await $("#q-form [name=routingMode] option").count(),2);
    await $("#q-form [name=routingMode]").selectOption("upstream");
    await $("#q-form [name=groupA]").waitFor();
    await $("#q-form [name=routingMode]").selectOption("user_hash");
    await button("检查阶段条件").click();
    await p.getByText("阶段设置可用",{exact:true}).waitFor();
    const ready=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/experiments"));
    await submit();
    experimentId=(await (await ready).json()).experimentId;
    assert.ok(experimentId);
  }else{
    // 同一测试库切换主题、尺寸后，首轮创建的实验仍在生效，禁止再次创建。
    assert.match(await $("#q-dialog").innerText(),/已有实验占用/);
    assert.equal(await $("#q-form [name=routingMode]").count(),0);
    const existing=$("#q-dialog").getByRole("link",{name:/查看原实验/});
    assert.equal(new URL(await existing.getAttribute("href"),p.url()).searchParams.get("experimentId"),experimentId);
    await close();
    await go("experiments",{experimentId});
  }
  await p.getByRole("heading",{name:"实验详情"}).waitFor();
  let item=await get("/experiments/"+experimentId);
  if(!item.activeBps){
    if(!item.pendingApproval){
      await button("申请放量至 5%").click();
      await submit();
    }
    await button("批准本次").first().waitFor();
    assert.equal(await p.getByText("待申请",{exact:true}).count(),0);
    assert.ok(await p.getByText("待审批",{exact:true}).count()>=2);
    assert.equal(await button("申请放量至 5%").count(),0);
    await button("批准本次").first().click();
    await $("#q-fields [name=reason]").fill("隔离验收 · 首次 5% 放量");
    await submit();
    await p.getByText("5%",{exact:true}).first().waitFor();
    item=await get("/experiments/"+experimentId);
  }
  assert.equal(item.activeBps,500);
  assert.equal(item.recommendation.decision,"observe");
  assert.equal(await button("申请放量至 20%").count(),0);
  await p.getByText("请求成功率 · 有效样本不足",{exact:true}).waitFor();
  assert.equal(item.approvals.filter(a=>a.decision==="approve").length,1);
  meta.experimentId=experimentId;
  await capture("experiment-detail");
};
