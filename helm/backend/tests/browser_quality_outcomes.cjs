"use strict";
module.exports=async({p,meta,go,button,$,assert,close,capture})=>{
  await button("配置结果来源").click();
  await $("#q-dialog[open]").waitFor();
  if(meta.runId)assert.equal(await $("#q-form [name=actionType]").first().inputValue(),"refund");
  if(meta.runId&&await $("#q-form [name=queryApiId] option").count()>1){
    const check=$("#q-form [name=query]").first();
    await check.focus();await p.keyboard.press("Space");
    await $("#q-form [name=queryApiId]").first().selectOption({index:1});
    const source=$("#q-form [name=binding0]").first();
    await source.selectOption("operationId");
    const returned=$("#q-form [name=queryOperationIdField]").first();
    assert.equal(await returned.inputValue(),"operationId");
    await $("#q-form [name=queryStatusField]").first().selectOption("state");
    await capture("query-binding");
    assert.ok(await $("#q-dialog").evaluate(d=>d.scrollWidth<=d.clientWidth+1));
    p.once("dialog",d=>d.accept());
  }
  await close();
  if(!meta.outcomeId)return;
  await go("outcomes",{outcomeId:meta.outcomeId});
  const body=await $("#q-main").innerText();
  assert.match(body,/业务时间线/);
  assert.match(body,/节点返回/);
  assert.match(body,/业务系统回传/);
  assert.equal(await $("#q-main tbody tr").count(),2);
  await p.getByRole("link",{name:"返回请求"}).click();
  await $("details[data-node-id]").first().waitFor();
};
