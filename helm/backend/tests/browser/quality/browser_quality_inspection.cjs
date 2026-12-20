"use strict";
module.exports=async({p,meta,go,button,link,$,assert,submit,close,first,capture})=>{
  await button("巡检设置").press("Enter");
  await $("#q-form [name=idleSec]").waitFor();
  await $("#q-expand").click();
  assert.ok(await $("#q-dialog.q-full").count());
  await close();
  assert.equal(await button("巡检设置").evaluate(n=>document.activeElement===n),true);
  if(!meta.runId)return;
  await button("巡检设置").click();
  await $("#q-form [name=idleSec]").fill(first?"901":"900");
  await submit();
  await link("查看详情").first().click();
  await p.getByText("第 1 轮",{exact:true}).waitFor();
  assert.match(await $("#q-main").innerText(),/深检 1 次/);
  await link("查看修复任务").waitFor();
  assert.match(await $("#q-main").innerText(),/答复把退款受理当作到账/);
  await go("inspection",{standards:1});
  assert.match(await $("#q-main").innerText(),/核对退款状态/);
  await button("新建草稿").click();
  if(first){
    await $("#q-form [name=generationMode]").selectOption("model");
    await $("#q-form [name=sop]").fill("查进度时按回执答复");
    await submit();
    await $(".q-details").first().waitFor();
  }else await close();
  await capture("standards");
};
