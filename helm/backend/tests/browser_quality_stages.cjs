"use strict";
module.exports=async({p,meta,go,button,link,$,assert,close,capture,get})=>{
  await button("设置默认指标").click();
  await $("#q-dialog[open]").waitFor();
  if(meta.runId){
    assert.equal(await $("#q-fields [name=absoluteLimit]").first().inputValue(),"95");
    assert.equal(await $("#q-fields [name=coverage]").first().inputValue(),"100");
    assert.match(await $("#q-fields").innerText(),/只供展示/);
  }
  await close();
  if(!meta.experimentId)return;
  await go("stages",{experimentId:meta.experimentId});
  assert.match(await $("#q-main").innerText(),/样本缺口/);
  assert.match(await $("#q-main").innerText(),/继续观察/);
  assert.match(await $("#q-main").innerText(),/覆盖率 A \/ B/);
  assert.match(await $("#q-main").innerText(),/必过项/);
  assert.match(await $("#q-main").innerText(),/请求成功率 · 有效样本不足/);
  await capture("stage-detail");
  await p.getByText("放量建议",{exact:true}).scrollIntoViewIfNeeded();
  await capture("stage-recommendation");
  await link("20%").click();
  await p.getByText(/本阶段尚未生效/).waitFor();
  const r=await get("/experiments/"+meta.experimentId);
  assert.equal(r.activeBps,500);
};
