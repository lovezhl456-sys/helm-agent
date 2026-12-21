"use strict";
// 只在 product_forms.py 验明身份的临时站点操作。四类编辑页使用同一批 Java 数据。
const assert=require("node:assert/strict");
const {chromium}=require("playwright");
const scope=require("../support/browser_fixture_scope.cjs");

const focused=async (page,selector)=>page.waitForFunction(s=>document.activeElement?.matches(s),selector);

// 读几何位置前不能用滚动或截取局部元素，防止测试替产品滚到提示位置。
async function inlineError(page,selector,what){
  await focused(page,selector);
  const result=await page.locator(selector).evaluate(input=>{
    const hint=input.nextElementSibling,status=document.getElementById(input.getAttribute("aria-errormessage"));
    const visible=n=>{
      const r=n.getBoundingClientRect();
      return r.width>0&&r.height>0&&r.top>=0&&r.bottom<=innerHeight+1&&r.left>=0&&r.right<=innerWidth+1&&
        n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    };
    return {field:visible(input),shown:visible(hint),text:hint.innerText,linked:status?.textContent,
      gap:Math.round(hint.getBoundingClientRect().top-input.getBoundingClientRect().bottom)};
  });
  assert(result.field&&result.shown&&result.gap>=0&&result.gap<=16,JSON.stringify(result));
  assert.equal(result.text,result.linked);
  assert.match(result.text,what);
}

async function longForm(browser,m,width,height,colorScheme){
  const ctx=await scope.context(browser,m,{viewport:{width:width/2,height:height/2},colorScheme,deviceScaleFactor:2});
  try{
    const page=await ctx.newPage(),$=s=>page.locator(s),errors=[],writes=[];
    page.on("pageerror",e=>errors.push(e.message));
    page.on("request",r=>{if(r.method()!=="GET")writes.push(r.method());});
    await page.goto(m.origin+"/practice/model-ui/apis.html");
    await $("#api-new").click();
    await $("#api-url").fill(m.endpoint);
    await $("#api-name").fill("   ");
    for(let i=0;i<14;i++){
      await $("#api-add-out").click();
      const row=$("#api-outputs .api-field").last();
      await row.locator("[data-field=name]").fill(i?"valid"+i:"message");
      await row.locator("[data-field=path]").fill("/response"+i);
    }
    await $("#api-save").click();
    await inlineError(page,"#api-name",/接口名称/);
    await $("#api-name").fill("长表单输入");
    await $("#api-save").click();
    const first="#api-outputs .api-field:first-child [data-field=name]";
    await inlineError(page,first,/保留字段/);
    await $("#api-save").press("Enter");
    await inlineError(page,first,/保留字段/);
    assert.equal(await $(".ws-field-error").count(),1);
    await $("#api-outputs [aria-label=移除字段]").first().click();
    assert.equal(await $(".ws-field-error,[aria-invalid=true]").count(),0);
    assert.equal(await $("#api-status").innerText(),"");
    assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);
  }finally{await ctx.close();}
}

async function reader(page,m,limited) {
  const $=selector=>page.locator(selector);
  const writes=[];
  page.on("request",r=>{if(r.method()!=="GET")writes.push(r.url());});
  const views=[
    ["apis","#api-list .server-item","api-name api-new api-save open-api-debug"],
    ["knowledge","#chunks .kb-row","new-library rename-library delete-library new-faq import-table search-tab"],
    ["functions","#fn-list .server-item","new-function fn-name fn-code open-function-test publish"],
    ["mcp","#servers .server-item","server-name new-server save-server add-tool discover"]
  ];
  for(const [kind,anchor,buttons] of views){
    await page.goto(m.origin+"/practice/model-ui/"+kind+".html");
    await $(anchor).first().waitFor();
    if(limited){
      assert.equal(await $("#api-list .server-item").count(),1);
      await $("#open-api-debug:enabled").waitFor();
      await $("#open-api-debug").click();
      await $("#api-send").click();
      await $("#api-debug-status").filter({hasText:"成功"}).waitFor();
      assert(await $("#api-pick").isDisabled());
      await page.keyboard.press("Escape");
      assert(await $("#api-name").isDisabled());
      assert(await $("#api-save").isDisabled());
      assert.equal(writes.length,1);
      assert(writes[0].endsWith("/http-apis/"+m.api+"/debug"));
      return;
    }
    await $("#resource-access").filter({hasText:"只读"}).waitFor();
    for(const id of buttons.split(" "))assert(await $("#"+id).isDisabled(),id+" 对观察员应禁用");
    if(kind==="knowledge"){
      await $(anchor).filter({hasText:"退款进度"}).first().click();
      await $("#dialog-title").filter({hasText:"只读"}).waitFor();
      assert.equal(await $("#kb-answer").isEditable(),false);
      assert(await $("#apply-dialog").isHidden());
      await page.keyboard.press("Escape");
    }
    if(kind==="mcp"){
      await $("#definitions summary").first().click();
      assert(await $("#definitions [data-key=name]").first().isDisabled());
    }
  }
  assert.deepEqual(writes,[]);
}

async function apiEditor(page,m,tag) {
  const $=selector=>page.locator(selector);
  const prefix=m.origin+"/api/model-ui/v1/http-apis",url=m.origin+"/practice/model-ui/apis.html";
  const endpoint=new URL(m.endpoint);
  assert.equal(scope.localOrigin(endpoint.origin)+"/refund",m.endpoint);
  await page.goto(url);
  await $("#api-new").click();
  const name="接口 "+tag;
  await $("#api-url").fill(m.endpoint);
  await $("#api-name").pressSequentially("   ");
  assert.equal(await $("#api-status").innerText(),"");
  await $("#api-save").click();
  await focused(page,"#api-name[aria-invalid=true]");
  assert.match(await $("#api-status").innerText(),/接口名称/);
  await $("#api-name").fill("  "+name+"  ");
  assert.equal(await $("#api-name").getAttribute("aria-invalid"),null);
  await $("#api-add-in").click();
  const field=key=>$('#api-inputs [data-field="'+key+'"]');
  await field("name").fill("Order");
  await field("name").press("Tab");
  assert.equal(await field("target").inputValue(),"Order");
  await field("name").fill("OrderCode");
  await field("name").press("Tab");
  assert.equal(await field("target").inputValue(),"OrderCode");
  await field("target").fill("order");
  await field("name").fill("OrderID");
  await field("name").press("Tab");
  assert.equal(await field("target").inputValue(),"order");
  await $("#api-timeout").fill("4200");
  await $("#open-api-debug").click();
  assert(await $("#api-send").isDisabled());
  assert.deepEqual(JSON.parse(await $("#api-example").inputValue()),{OrderID:""});
  await page.keyboard.press("Escape");
  await $("#api-auth").selectOption("bearer");
  await $("#api-secret").fill(" InvalidExample ");
  await $("#api-save").click();
  await $("#api-status").filter({hasText:"凭据"}).waitFor();
  assert.equal(await $("#api-secret").inputValue()," InvalidExample ");
  await $("#api-secret").fill("");
  await $("#api-auth").selectOption("none");
  await $("#api-save").click();
  await $("#api-status").filter({hasText:"已保存修订 1"}).waitFor();
  assert.equal(await $("#api-name").inputValue(),name);
  assert.equal(await $("#api-timeout").inputValue(),"4200");
  await $("#api-search").fill(" "+name.toUpperCase()+" ");
  assert.equal(await $("#api-count").innerText(),"1");
  await $("#open-api-debug").click();
  await $("#api-example").fill('{"OrderID":"T-01"}');
  await $("#api-send").click();
  await $("#api-debug-status").filter({hasText:"成功"}).waitFor();
  const paths=await $("#api-response-path option").allTextContents();
  const path=paths.findIndex(p=>p.startsWith("/status "));
  assert(path>=0);
  await $("#api-response-path").selectOption(String(path));
  await $("#api-pick").click();
  assert(await $("#api-send").isDisabled());
  await page.keyboard.press("Escape");
  assert.equal(await $('#api-outputs [data-field="path"]').inputValue(),"/status");
  await $('#api-outputs [data-field="name"]').fill("payment");
  await $("#api-save").click();
  await $("#api-status").filter({hasText:"已保存修订 2"}).waitFor();
  await $("#open-api-debug").click();
  assert.deepEqual(JSON.parse(await $("#api-example").inputValue()),{OrderID:"T-01"});
  await page.keyboard.press("Escape");
  const beta=await page.context().newPage();
  try {
    const saved=async()=> (await (await scope.api(page.request,m,prefix)).json()).items.find(item=>item.name===name);
    const original=await saved();
    assert.equal(original.revision,2);
    assert.equal(original.outputs[0].name,"payment");
    await beta.goto(url);
    await beta.locator("#api-list .server-item").filter({hasText:name}).first().click();
    assert.equal(await beta.locator("#api-timeout").inputValue(),"4200");
    await beta.locator("#api-timeout").fill("4500");
    await beta.locator("#api-save").click();
    await beta.locator("#api-status").filter({hasText:"已保存修订 3"}).waitFor();
    await $("#api-timeout").fill("4700");
    await $("#api-save").click();
    await $("#api-status button").filter({hasText:"重新载入接口"}).waitFor();
    assert.equal(await $("#api-timeout").inputValue(),"4700");
    assert.equal((await saved()).timeoutMs,4500);
    page.once("dialog",d=>d.dismiss());
    await $("#api-status button").click();
    assert.equal(await $("#api-timeout").inputValue(),"4700");
    page.once("dialog",d=>d.accept());
    await $("#api-status button").click();
    await page.waitForFunction(()=>document.querySelector("#api-timeout").value==="4500");
    await $("#api-name").fill("本地草稿 "+tag);
    await page.route(prefix+"/"+original.id,route=>route.abort("internetdisconnected"));
    await $("#api-save").click();
    await $("#api-status").filter({hasText:"无法连接"}).waitFor();
    assert.equal(await $("#api-name").inputValue(),"本地草稿 "+tag);
    assert.equal(await $("#api-list .server-item strong").innerText(),name);
    assert.equal((await saved()).revision,3);
    await page.unroute(prefix+"/"+original.id);
    await $("#api-save").click();
    await $("#api-status").filter({hasText:"已保存修订 4"}).waitFor();
    assert.equal(await $("#api-count").innerText(),"0");
    await $("#api-show-all").click();
    await $("#api-list .server-item").filter({hasText:"本地草稿 "+tag}).waitFor();
  } finally {await beta.close();}
}

async function resources(page,m,tag) {
  const base=m.origin+"/practice/model-ui/", $=selector=>page.locator(selector);
  const id="K"+tag.replace(/-/g,"").toUpperCase();
  await page.goto(base+"knowledge.html?library="+m.kb);
  await $("#new-faq:enabled").click();
  await $("#kb-question").fill("  ");
  await $("#kb-answer").fill("保留答复");
  await $("#apply-dialog").click();
  await focused(page,"#kb-question[aria-invalid=true]");
  await $("#kb-question").fill("查询 "+tag);
  assert.equal(await $("#dialog-error").innerText(),"");
  assert.equal(await $("#kb-answer").inputValue(),"保留答复");
  await $("#kb-chunk-tags").fill(" 售后、退款,售后， 退款 ");
  await $("#apply-dialog").click();
  await $("#kb-dialog").waitFor({state:"hidden"});
  await $("#chunks .kb-row").filter({hasText:"查询 "+tag}).first().click();
  await $("#kb-dialog[open] #kb-question").waitFor();
  assert.equal(await $("#kb-chunk-tags").inputValue(),"售后，退款");
  await page.keyboard.press("Escape");
  await $("#import-table").click();
  // 公式拒绝后可原地更换文件，不应残留旧映射或误写切片。
  const rejected=page.waitForResponse(r=>r.url().endsWith("/knowledge-bases/"+m.kb+"/preview"));
  await $("#kb-file").setInputFiles({name:m.formulaWorkbook.filename,
    mimeType:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    buffer:Buffer.from(m.formulaWorkbook.data,"base64")});
  assert.equal((await rejected).status(),422);
  await $("#dialog-error").filter({hasText:/规则.*B2.*公式.*纯值/}).waitFor();
  assert.equal(await $("#apply-dialog").isDisabled(),true);
  assert.equal(await $("#kb-identity").count(),0);
  const file={name:tag+".csv",mimeType:"text/csv",buffer:Buffer.from("订单,说明,区域\n"+id+",七天内,东区\n")};
  await $("#kb-file").setInputFiles(file);
  await $("#kb-identity").waitFor();
  await $("#kb-import-tags").fill(" 政策 ， 售后");
  const box=label=>page.getByLabel(label,{exact:true});
  await box("区域 元数据").check();
  await box("区域 检索").uncheck();
  await box("区域 展示").uncheck();
  await box("订单 精确标识").check();
  await $("#kb-identity").selectOption("订单");
  await box("订单 检索").uncheck();
  assert.equal(await box("订单 精确标识").isChecked(),false);
  await box("订单 精确标识").check();
  assert(await box("订单 检索").isChecked());
  assert(await box("区域 元数据").isChecked());
  assert.equal(await $("#kb-identity").inputValue(),"订单");
  assert((await $("#dialog-fields").innerText()).includes(id));
  await $("#kb-file").setInputFiles({...file,buffer:Buffer.from("说明,订单,区域,备注\n修正内容,"+id+",东区,不予展示\n")});
  await $("#dialog-fields").filter({hasText:"修正内容"}).waitFor();
  assert.equal(await $("#kb-identity").inputValue(),"订单");
  assert(await box("区域 元数据").isChecked());
  for(const key of ["区域 检索","区域 展示","备注 检索","备注 展示"])assert.equal(await box(key).isChecked(),false);
  assert(await box("订单 精确标识").isChecked());
  assert.match(await $("#dialog-fields").innerText(),/新增 1 列未勾选/);
  await $("#apply-dialog").click();
  await $("#kb-dialog").waitFor({state:"hidden"});
  await $("#chunks .kb-row").filter({hasText:tag+".csv"}).first().click();
  await $("#kb-dialog[open] #kb-index").waitFor();
  assert.deepEqual((await $("#kb-chunk-tags").inputValue()).split("，").sort(),["政策","售后"].sort());
  assert((await $("#kb-index").inputValue()).includes(id));
  assert(!(await $("#kb-text").inputValue()).includes("东区"));
  assert(!(await $("#kb-text").inputValue()).includes("不予展示"));
  assert((await $("#kb-text").inputValue()).includes("修正内容"));
  await page.keyboard.press("Escape");
  await $("#search-tab").click();
  await $("#test-query").fill(id.toLowerCase());
  await $("#test-query").press("Enter");
  await $(".kb-hit").filter({hasText:tag+".csv"}).first().waitFor();
  await page.goto(base+"functions.html?function="+m.fn);
  await $("#fn-fields:enabled").waitFor();
  const valid=await $("#input-schema").inputValue();
  await $("#input-schema").fill("{");
  await $("#fn-form [type=submit]").click();
  await focused(page,"#input-schema[aria-invalid=true]");
  await $("#input-schema").fill(valid);
  assert.equal(await $("#status").innerText(),"");
  await $("#fn-name").fill("已核验 "+tag);
  await $("#fn-form [type=submit]").click();
  await $("#status").filter({hasText:"草稿已保存"}).waitFor();
  await $("#fn-list .server-item").filter({hasText:"已核验 "+tag}).waitFor();
  await $("#search").fill("已核验 "+tag);
  await $("#search").press("Enter");
  await page.waitForFunction(key=>new URLSearchParams(location.search).get("q")===key&&
    !document.querySelector("#fn-list").hasAttribute("aria-busy"),"已核验 "+tag);
  assert.equal(await $("#fn-list .server-item").count(),1);
  assert.equal(await $("#fn-list .server-item strong").innerText(),"已核验 "+tag);
}

async function mcpEditor(page,m,tag) {
  const $=selector=>page.locator(selector);
  await page.goto(m.origin+"/practice/model-ui/mcp.html");
  await $("#new-server").click();
  await $("#server-name").fill("文档 "+tag);
  await $("#server-url").fill(m.origin+"/mcp");
  await page.route("**/mcp/discover",route=>route.fulfill({status:503,json:{error:{message:"模拟发现不可用"}}}));
  await $("#discover").click();
  await $("#server-status").filter({hasText:"模拟发现不可用"}).waitFor();
  assert.equal(await $("#server-name").inputValue(),"文档 "+tag);
  await $("#add-tool").click();
  await $('[data-key=name]').fill("lookup");
  await $('[data-key=schema]').fill('{"type":"array"}');
  await $("#definitions summary").click();
  await $("#save-server").click();
  await focused(page,"[data-key=schema][aria-invalid=true]");
  assert.equal(await $("#definitions details[open]").count(),1);
  const schema={type:"object",properties:{code:{type:"string"}}};
  await $('[data-key=schema]').fill(JSON.stringify(schema));
  await $("#definitions summary").click();
  assert.match(await $("#definitions summary").innerText(),/1 个参数/);
  await $("#save-server").click();
  await $("#server-status").filter({hasText:"服务已保存"}).waitFor();
  await page.reload();
  await $("#servers .server-item").filter({hasText:"文档 "+tag}).click();
  assert.match(await $("#definitions summary").innerText(),/1 个参数/);
  await $("#definitions summary").click();
  assert.deepEqual(JSON.parse(await $('[data-key=schema]').inputValue()),schema);
  // 模拟工具发现能力恢复，同一已保存服务接续，不重复创建。
  const before=await $("#server-count").innerText();
  await page.unroute("**/mcp/discover");
  await page.route("**/mcp/discover",route=>route.fulfill({json:{tools:[{name:"lookup",description:"",inputSchema:schema}]}}));
  await $("#discover").click();
  await $("#server-status").filter({hasText:"已读取 1 个工具"}).waitFor();
  assert.equal(await $("#server-name").inputValue(),"文档 "+tag);
  await $("#save-server").click();
  await $("#server-status").filter({hasText:"服务已保存"}).waitFor();
  assert.equal(await $("#server-count").innerText(),before);
  await $("#definitions summary").click();
  assert.deepEqual(JSON.parse(await $('[data-key=schema]').inputValue()),schema);
}

async function revoked(page,m){
  const $=s=>page.locator(s), path=m.origin+"/api/model-ui/v1/mcp/servers/"+m.mcp;
  await page.goto(m.origin+"/practice/model-ui/mcp.html?server="+m.mcp);
  const saved=await (await scope.api(page.request,m,m.origin+"/api/model-ui/v1/mcp/servers")).json();
  const current=saved.items.find(x=>x.id===m.mcp);
  await $("#server-name:enabled").waitFor();
  assert.equal(await $("#server-name").inputValue(),current.name);
  for(const [status,code] of [[403,"TEAM_DENIED"],[401,"TEAM_LOGIN"]]){
    await page.route(path,route=>route.fulfill({status,json:{error:{code,message:"模拟授权变化"}}}));
    await $("#server-name").fill("尚未提交");
    await $("#save-server").click();
    if(status===401){
      await page.waitForURL(u=>u.pathname.endsWith("team.html")&&u.searchParams.get("changed")==="1");
      await $("#account-changed").waitFor();
    }else{
      await $("#resource-access").filter({hasText:"未获授权"}).waitFor();
      assert(await $("#save-server").isDisabled());
      assert(await $("#new-server").isDisabled());
      page.once("dialog",d=>d.accept());
      await $("#resource-access button").click();
      await $("#server-name:enabled").waitFor();
      assert.equal(await $("#server-name").inputValue(),current.name);
    }
    await page.unroute(path);
  }
  const next=await (await scope.api(page.request,m,m.origin+"/api/model-ui/v1/mcp/servers")).json();
  assert.deepEqual(next.items.find(x=>x.id===m.mcp),current);
}

async function uncertain(page,m){
  const url=m.origin+"/practice/model-ui/apis.html";
  const $=s=>page.locator(s);
  let release;
  const delayed=new Promise(resolve=>{release=resolve;});
  const permissions=async route=>{await delayed;return route.fallback();};
  await page.route("**/resource-permissions.js*",permissions);
  await page.route("**/team/session",route=>route.fulfill({status:503,json:{error:{message:"模拟暂不可读"}}}));
  await page.goto(url,{waitUntil:"commit"});
  try{
    for(const id of ["api-new","api-save","open-api-debug"])assert(await $("#"+id).isDisabled());
  }finally{release();}
  await $("#resource-access").filter({hasText:"无法核对权限"}).waitFor();
  await page.unroute("**/resource-permissions.js*",permissions);
  await $("#api-list .server-item").first().waitFor();
  for(const id of ["api-new","api-save","api-send","open-api-debug"])assert(await $("#"+id).isDisabled());
  await page.unroute("**/team/session");
  await $("#resource-access button").click();
  await $("#api-new:enabled").waitFor();
}

async function authoring(page,m,role,tag) {
  const $=s=>page.locator(s),base=m.origin+"/practice/model-ui/";
  const writes=[];
  const track=r=>{if(r.method()!=="GET")writes.push([r.method(),new URL(r.url()).pathname]);};
  page.on("request",track);
  const editing=role==="editor",debug=role==="limited",observer=role==="reader";
  await page.goto(base+"workflows.html");
  await $("#workflow-list [data-catalog-id]").first().waitFor();
  assert(await $("#new-workflow").isDisabled());
  assert.equal(await $("#agent-template").isEnabled(),observer);
  if(observer){
    for(const view of ["table","cards","preview"]){
      await $('#workflow-views button[data-view="'+view+'"]').click();
      assert.equal(await $(".flow-actions button:enabled").count(),0);
    }
  }else if(editing){
    const row=$('[data-workflow-id="'+m.workflow+'"]');
    assert.equal(await row.locator(".flow-actions button:enabled").count(),2);
    await row.locator('[aria-label^="改名"]').click();
    assert(await $("#commit-workflow").isEnabled());
    await page.keyboard.press("Escape");
  }
  await page.goto(base+"agents.html");
  await $(".ag-card").first().waitFor();
  assert(await $("#new-agent").isDisabled());
  assert.equal(await $("#open-template").isEnabled(),observer);
  await $('.ag-card[data-catalog-id="'+m.agent+'"]').click();
  await $("#ag-name").waitFor();
  await page.waitForFunction(()=>document.querySelector("#session-picker")?.value&&
    document.querySelector("#chat-load").hidden);
  assert.equal(await $("#template-canvas").isVisible(),observer);
  assert.equal(await $("#save-agent").isEnabled(),editing);
  assert.equal(await $("#sync-agent").isEnabled(),editing);
  assert.equal(await $("#persona-templates").isEnabled(),editing);
  assert.equal(await $("#ag-name").isEditable(),editing);
  assert.equal(await $("#ag-opening").isEditable(),editing);
  assert.equal(await $("#new-session").isEnabled(),debug);
  assert.equal(await $("#chat-input").isEditable(),debug);
  assert.equal(await $("#send-turn").isEnabled(),debug);
  await $("#persona-expand").click();
  assert.equal(await $("#persona-fullscreen #ag-persona").isEditable(),editing);
  await page.keyboard.press("Escape");
  await $("#lib-choices .ag-edit").first().waitFor({state:"attached"});
  assert.equal(await $("#lib-choices .ag-remove:enabled").count(),editing?1:0);
  if(observer){
    await page.goto(base+"agents.html?agent="+m.empty);
    await $("#chat-load").filter({hasText:"需要调试权限"}).waitFor();
    assert(await $("#new-session").isDisabled());
    assert.equal(await $("#message-form").isVisible(),false);
    assert.deepEqual(writes,[]);
  }else if(editing){
    await $("#ag-opening").fill("开场白 "+tag);
    await $("#save-agent").click();
    await $("#config-status").filter({hasText:"已保存配置"}).waitFor();
    await page.reload();
    await $("#ag-opening").waitFor();
    assert.equal(await $("#ag-opening").inputValue(),"开场白 "+tag);
    assert.equal(writes.filter(([method])=>method==="PUT").length,1);
    assert(!writes.some(([,path])=>path.includes("/sessions")));
  }else{
    const original=await $("#session-picker").inputValue();
    await $("#new-session").click();
    await page.waitForFunction(old=>{
      const picker=document.querySelector("#session-picker");
      return picker.value&&picker.value!==old&&!document.querySelector("#chat-input").disabled;
    },original);
    assert.equal(writes.length,1);
    assert(writes[0][1].endsWith("/sessions"));
  }
  page.off("request",track);
}

async function visit(browser,meta,width,height,colorScheme) {
  const tag=width+"-"+colorScheme;
  await longForm(browser,meta.writer,width,height,colorScheme);
  for(const [role,m] of Object.entries(meta)){
    const ctx=await scope.context(browser,m,{viewport:{width,height},colorScheme});
    try {
      const page=await ctx.newPage(),errors=[];
      page.setDefaultTimeout(10000);
      page.on("pageerror",e=>errors.push(e.message));
      if(role==="writer"){
        await uncertain(page,m);
        await apiEditor(page,m,tag);
        await resources(page,m,tag);
        await mcpEditor(page,m,tag);
        await revoked(page,m);
      }else{
        if(role!=="editor")await reader(page,m,role==="limited");
        await authoring(page,m,role,tag);
      }
      assert.equal(await page.locator("html").getAttribute("data-theme"),colorScheme);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      assert.deepEqual(errors,[]);
    } finally {await ctx.close();}
  }
  console.log(tag,"编辑、观察、限域调试、冲突、故障恢复、知识导入与检索通过");
}
(async()=>{
  const meta={};
  for(const [i,role] of ["reader","writer","limited","editor"].entries())meta[role]=await scope.fixture(process.argv[i+2],"product-forms-"+role);
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try {
    for(const [width,height] of [[1280,800],[1920,1080]])
      for(const theme of ["light","dark"])await visit(browser,meta,width,height,theme);
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
