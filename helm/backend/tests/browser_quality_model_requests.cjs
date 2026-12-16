"use strict";

// 仅替换隔离站点返回的节点证据，不向任何模型服务发送这些样例。
module.exports=async({p,meta,root,go,$,assert,capture,debug})=>{
  assert.equal(meta.fixture,"model-ui-quality-009");
  const path=meta.origin+"/api/model-ui/v1/";
  const request={model:"gpt-6.2-sol",reasoning:{effort:"high"},service_tier:"priority",instructions:"只依据回执回答",
    tools:[{type:"function",name:"lookup_refund",parameters:{type:"object"}}],include:["reasoning.encrypted_content"],
    input:[{type:"message",role:"user",content:[{type:"input_text",text:"退款到账了吗"}]},
      {type:"reasoning",encrypted_content:"SENSITIVE_MODEL_CANARY"},
      {type:"function_call",name:"lookup_refund",arguments:'{"order":"ORDER-17"}'},
      {type:"function_call_output",call_id:"lookup",output:'{"status":"已受理","encrypted_content":"SENSITIVE_TOOL_CANARY"}'}]};
  const old={model:"历史模型",reasoning_effort:"high",service_tier:"priority",
    tools:[{type:"function",function:{name:"lookup_refund"}}],
    messages:[{role:"system",content:"只依据回执回答"},{role:"user",content:"退款到账了吗"},
      {role:"assistant",reasoning_content:"SENSITIVE_REASONING_CANARY",content:null,tool_calls:[{function:{name:"lookup_refund",arguments:"{}"}}]},
      {role:"tool",content:"已受理"}]};
  const nodePath=path+"runs/"+meta.runId+"/nodes/answer",debugPath=path+"runs/"+debug.runId+"/nodes/answer";
  const evidencePath=path+"quality/requests/"+meta.runId;
  const reportPath=path+"quality/replays/"+meta.batchId+"/cases/"+meta.caseId;
  const node=async route=>{
    const raw=await route.fetch({maxRedirects:0}),detail=await raw.json();
    detail.modelCall={...detail.modelCall,request,serviceTier:"priority"};
    await route.fulfill({response:raw,json:detail});
  };
  const replace=call=>{
    if(call.type==="llm"&&call.nodeId==="answer"){
      call.input=request;
      call.result={receipt:{serviceTier:"priority"},message:{type:"reasoning",encrypted_content:"SENSITIVE_RESULT_CANARY"}};
    }
  };
  const changeCalls=async route=>{
    const raw=await route.fetch({maxRedirects:0}),data=await raw.json();
    for(const call of [...(data.calls||[]),...(data.candidate?.decisions||[])])replace(call);
    await route.fulfill({response:raw,json:data});
  };
  const verify=async locator=>{
    const section=locator.filter({hasText:"gpt-6.2-sol"}).first();
    await section.waitFor();
    const tags=await section.innerText();
    assert.match(tags,/推理强度 高 · high/);
    assert.match(tags,/请求 Fast · priority/);
    assert.match(tags,/回执服务层级 · priority/);
    assert.match(tags,/可用工具 · lookup_refund/);
    await section.locator("summary").click();
    assert.match(await section.innerText(),/只依据回执回答[\s\S]+退款到账了吗[\s\S]+ORDER-17[\s\S]+已受理/);
    assert.doesNotMatch(await $("body").textContent(),/SENSITIVE_\w+_CANARY|encrypted_content|reasoning_content/);
  };
  await p.route(nodePath,node);
  await p.route(debugPath,node);
  await p.route(evidencePath,changeCalls);
  await p.route(reportPath,changeCalls);
  try{
    await p.goto(root+"logs.html?runId="+meta.runId+"&nodeId=answer");
    await verify($("#record-body .model-evidence"));
    await capture("model-request-log");
    await p.goto(root+"?run="+meta.runId+"&node=answer");
    await verify($("#node-data .model-evidence"));
    await capture("model-request-canvas");
    await p.goto(root+"agents.html?agent="+meta.agentId);
    await $('.ag-trace[data-id="'+debug.runId+'"] > summary').click();
    await verify($(".ag-trace-body .model-evidence"));
    await go("traffic",{runId:meta.runId,nodeId:"answer"});
    await $('details[data-node-id="answer"] details > summary').filter({hasText:"已采用"}).first().click();
    await verify($("#q-main .model-evidence"));
    await go("replay",{batchId:meta.batchId,caseId:meta.caseId});
    await $(".q-calls > details").filter({hasText:"gpt-6.2-sol"}).first().locator(":scope > summary").click();
    await verify($("#q-main .model-evidence"));
    const rendered=await p.evaluate(req=>[req,{...req,input:"直接输入"}].map(x=>({
      summary:ModelEvidence.summary(x).textContent,raw:ModelEvidence.stringify(x)
    })),old);
    assert.match(rendered[0].summary,/推理强度 高 · high.*lookup_refund.*只依据回执回答.*退款到账了吗.*已受理/);
    assert.match(rendered[1].summary,/直接输入/);
    assert.doesNotMatch(JSON.stringify(rendered),/SENSITIVE_|reasoning_content/);
  }finally{
    await p.unroute(nodePath,node);
    await p.unroute(debugPath,node);
    await p.unroute(evidencePath,changeCalls);
    await p.unroute(reportPath,changeCalls);
  }
};
