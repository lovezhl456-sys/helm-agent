async page=>{
  // 与 gateway_journey.py --browser 的独立测试容器配合，仅核对重建后的对象和深链，不做审批或改写。
  const start=new URL(page.url()),root=start.origin+"/practice/model-ui/",params=start.searchParams;
  const check=(v,msg)=>{if(!v)throw Error(msg);};
  check(/^http:\/\/127\.0\.0\.1:\d+$/.test(start.origin)&&!["8080","8794"].includes(start.port),"仅允许临时网关");
  check(await(await page.request.get(start.origin+"/neighbor/")).text()==="neighbor-ok","外层验收入口不可用");
  const run=params.get("runId"),old=params.get("old"),exp=params.get("exp");
  for(const key of [run,old,exp])check(/^[a-f0-9-]{36}$/.test(key),"应从脚本给出的请求深链打开");
  const get=async path=>{
    const r=await page.request.get(start.origin+"/api/model-ui/v1"+path);
    check(r.ok(),path+" "+r.status());return r.json();
  };
  const hit=(await get("/runs/"+run+"/nodes/recall")).output.hits[0];
  const state=await get("/quality/experiments/"+exp);
  check(state.activeBps===0&&state.targetBps===100&&state.pendingApproval,"审批状态不符");
  const log=await get("/runs/"+run);
  check(log.run.status==="succeeded"&&log.outputs[0].text==="收到","输出异常");
  const errors=[],pages=[];
  page.setDefaultTimeout(6500);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+r.url());});
  const $=q=>page.locator(q);
  async function fit(){
    check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"页面溢出");
    pages.push(await page.title());
  }
  async function directory(kind,text){
    await page.goto(root+"resources.html?kind="+kind);
    await page.getByRole("button",{name:"展开 客服",exact:true}).click();
    await $(".tree-label").filter({hasText:"售后"}).first().click();
    if(kind==="workflows"){
      await $("#type").selectOption("ordinary");
      await $("#purpose").selectOption("scenario");
    }
    await $("#term").fill(text);
    await $("#term").press("Enter");
    const link=$("#results a[data-id]").filter({hasText:text}).first();
    await link.waitFor();
    await fit();
    return link.getAttribute("data-id");
  }
  await page.setViewportSize({width:1280,height:800});
  const aid=await directory("agents","换货客服");
  const child=await directory("workflows","换货核验");
  const agent=await get("/agents/"+aid);
  await page.goto(root+"?workflow="+agent.workflowId);
  await page.waitForFunction(()=>document.title.includes("换货客服"));
  await fit();
  const form=(await get("/workflows/"+agent.workflowId)).graph;
  const fn=form.nodes.find(n=>n.type==="function").config;
  check(fn.origin.workflowId===child&&String(fn.functionVersion)==="1","流程与函数固定版本不符");
  const session=(await get("/agents/"+aid+"/sessions")).items[0];
  await page.goto(root+"agents.html?agent="+aid+"&session="+session.id);
  const trace=$('.ag-trace[data-id="'+run+'"]');
  await trace.locator("summary").click();
  await trace.locator('a[href*="nodeId=recall"]').waitFor();
  const recallDetail=await trace.locator('a[href*="nodeId=recall"]').getAttribute("href");
  await page.goto(new URL(recallDetail,root).href);
  const href=await $('a[href*="knowledge.html"][href*="'+hit.id+'"]').first().getAttribute("href");
  check(href.includes(hit.libraryId)&&href.includes(hit.id),"来源身份不符");
  await fit();
  await page.setViewportSize({width:1920,height:1080});
  await page.goto(new URL(href,root).href);
  await $("#kb-dialog .kb-note").filter({hasText:"来源已更新"}).waitFor();
  check((await $("#kb-text").inputValue()).includes("原订单所属门店"),"当前来源未生效");
  await $("#cancel-dialog").click();
  await $(".theme-button").press("Enter");
  await $("#chunk-jump").fill("201");
  await $("#chunk-go").click();
  const row=$('#chunks [data-chunk-id="'+hit.id+'"]');
  await row.waitFor();
  await row.click();
  await $("#kb-dialog").filter({hasText:hit.source}).waitFor();
  await $("#cancel-dialog").click();
  await page.waitForFunction(id=>document.activeElement?.dataset.chunkId===id,hit.id);
  check(await $("#chunk-jump").inputValue()==="201","页码丢失");
  await fit();
  await page.goto(root+"quality.html?agent="+state.agentId+"&view=traffic&runId="+old);
  await $("#q-main").filter({hasText:old}).waitFor();
  await fit();
  await page.goto(root+"logs.html?runId="+run);
  await $("#trace-status").filter({hasText:"成功"}).waitFor();
  check((await $("body").innerText()).includes("收到"),"最终答案缺失");
  await fit();
  check(!errors.length,JSON.stringify(errors.slice(0,4)));
  return{pages,hit:hit.id,source:hit.source,line:hit.line,pressReturnTo:201,old,run,flow:child,version:fn.functionVersion,
    targetBps:state.targetBps,activeBps:state.activeBps,pagesVerified:pages.length,errors};
}
