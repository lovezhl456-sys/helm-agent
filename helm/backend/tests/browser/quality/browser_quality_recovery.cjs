"use strict";
const {randomUUID}=require("node:crypto");

// 在正常浏览验收结束后单独制造断线与编辑冲突。允许的错误只限当前步骤对应的失败请求。
module.exports=async({p,meta,go,root,button,$,get,assert,submit,close,capture,errors})=>{
  const path="/agents/"+meta.otherAgentId+"/policy";
  const endpoint=meta.origin+"/api/model-ui/v1/quality"+path;
  const results=[];
  const clearExpected=(method,pathname,consolePattern)=>{
    const actual=errors.splice(0);
    const signal=method+" "+pathname;
    assert.equal(actual.filter(t=>t===signal).length,1,JSON.stringify(actual));
    assert.deepEqual(actual.filter(t=>t!==signal&&!consolePattern.test(t)),[]);
  };
  await go("inspection",{agent:meta.otherAgentId});
  await button("巡检设置").click();
  const field=$("#q-form [name=idleSec]");
  await field.fill("953");
  const sent=await field.evaluate(input=>{
    input.dispatchEvent(new CompositionEvent("compositionstart",{bubbles:true}));
    const submit=new SubmitEvent("submit",{bubbles:true,cancelable:true});
    const result=input.form.dispatchEvent(submit);
    input.dispatchEvent(new CompositionEvent("compositionend",{bubbles:true}));
    return result;
  });
  assert.equal(sent,false,"中文输入期间不应提交表单");
  results.push("输入法选词");

  const old=await get(path);
  const mode=old.policy.repairMode==="confirm"?"auto":"confirm";
  const concurrent=await require("../support/browser_fixture_scope.cjs").api(p.request,meta,endpoint,{
    method:"PUT",
    headers:{"Idempotency-Key":randomUUID(),"Origin":meta.origin},
    data:{expectedRevision:old.revision,sections:{repairMode:mode}}
  });
  assert.ok(concurrent.ok(),await concurrent.text());
  await $("#q-submit").click();
  await $("#q-form-error").filter({hasText:"保留了当前输入"}).waitFor();
  assert.equal(await field.inputValue(),"953");
  assert.equal(await $("#q-form-error a[target=_blank]").count(),1);
  await capture("conflict");
  p.once("dialog",d=>d.accept());
  await close();
  clearExpected("409",new URL(endpoint).pathname,/^控制台 .*409/);
  results.push("并行修改冲突保留输入");

  await go("inspection",{agent:meta.otherAgentId});
  const prior=await get(path), keys=[];
  await button("巡检设置").click();
  await field.fill(String((prior.policy.inspection?.idleSec||900)+1));
  const loseFirstReply=async route=>{
    if(route.request().method()!=="PUT")return route.continue();
    keys.push(route.request().headers()["idempotency-key"]);
    if(keys.length===1){
      const response=await route.fetch({maxRedirects:0});
      if(!response.ok())return route.fulfill({response});
      return route.abort("internetdisconnected");
    }
    return route.continue();
  };
  await p.route(endpoint,loseFirstReply);
  await $("#q-submit").click();
  await $("#q-form-error").filter({hasText:"未收到处理结果"}).waitFor();
  await submit();
  await p.unroute(endpoint,loseFirstReply);
  assert.ok(keys[0]&&keys.length===2&&keys[0]===keys[1],"断线重试须沿用原幂等键");
  assert.equal((await get(path)).revision,prior.revision+1,"实际写入应只有一次");
  clearExpected("网络",new URL(endpoint).pathname,/^控制台 .*ERR_INTERNET_DISCONNECTED/);
  results.push("丢失写入回执后重试一次");

  if(meta.chunkId){
    await p.goto(root+"knowledge.html?library="+meta.libraryId);
    await $('[data-chunk-id="'+meta.chunkId+'"]').click();
    await $("#kb-answer").fill("待确认的退款说明 · 浏览器隔离验收");
    await $("#apply-dialog").click();
    await button("转入候选修复").waitFor();
    assert.equal(await $("#kb-answer").inputValue(),"待确认的退款说明 · 浏览器隔离验收");
    assert.ok(await $("#dialog-error a[target=_blank]").count());
    clearExpected("409","/api/model-ui/v1/knowledge-bases/"+meta.libraryId+"/chunks/"+meta.chunkId,/^控制台 .*409/);
    await p.keyboard.press("Escape");
    results.push("共享 FAQ 拦截保留草稿");
  }
  return results;
};
