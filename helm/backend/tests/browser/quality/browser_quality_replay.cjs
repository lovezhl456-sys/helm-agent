"use strict";
module.exports=async({p,meta,go,button,$,assert,first,capture})=>{
  if(!meta.batchId)return;
  await go("replay",{batchId:meta.batchId,caseId:meta.caseId});
  assert.equal(await $(".q-map-scroll").count(),2);
  await p.waitForFunction(()=>[...document.querySelectorAll(".q-map-scroll")].every(x=>x.scrollWidth<=x.clientWidth+1));
  assert.equal(await $(".q-reply").count(),2);
  assert.deepEqual(await $(".q-reply").allTextContents(),["已到账","已受理"]);
  assert.deepEqual(await $("#q-main .q-table tbody .q-badge").allTextContents(),["未通过","通过"]);
  assert.equal(await $(".q-reply + details:not([open])").count(),2);
  await capture("replay-fit");
  await button("原始大小").press("Enter");
  await $(".q-map-scroll").first().evaluate(n=>n.scrollLeft=n.scrollWidth);
  await p.waitForFunction(()=>[...document.querySelectorAll(".q-map-scroll")].every(x=>x.scrollLeft>0));
  await button("适应全图").click();
  await p.waitForFunction(()=>[...document.querySelectorAll(".q-map-scroll")].every(x=>x.scrollWidth<=x.clientWidth+1));
  assert.match(await $("#q-main").innerText(),/历史复用/);
  assert.match(await $("#q-main").innerText(),/选中重跑/);
  await p.getByLabel("按结果来源筛选").selectOption("history");
  assert.equal(await $(".q-calls details[data-source]:not([hidden]):not([data-source=history])").count(),0);
  await $(".q-calls details[data-source=history] summary").first().press("Enter");
  assert.match(await $("#q-main").innerText(),/历史 MD5/);
  await capture("replay-detail");
  await go("replay",{new:1,candidateId:meta.candidateId,runId:meta.runId});
  const option=$(".q-node[data-node-id=answer] input");
  await option.press("Space");
  assert.equal(await option.isChecked(),true);
  if(first){
    const ready=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/replays"));
    await button("开始回归").click();
    const response=await ready;
    const batch=await response.json();
    assert.ok(batch.batchId,JSON.stringify(batch.error));
    await p.getByRole("heading",{name:"回归报告"}).waitFor();
  }
};
