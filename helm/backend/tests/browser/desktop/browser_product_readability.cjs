"use strict";
// 在桌面窗口内以 1× 和 2× 测量。2× 同时调整 CSS 视口与像素密度，保持物理分辨率一致。
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const scope=require("../support/browser_fixture_scope.cjs");

function palette(view) {
  // 仅测不透明实色背景上的关键控件，渐变和图像不套用此计算。
  const rgb=s=>s.match(/[\d.]+/g).map(Number);
  const lum=values=>values.map(c=>c/255).map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4)
    .reduce((sum,c,i)=>sum+c*[.2126,.7152,.0722][i],0);
  const ratio=(foreground,background)=>{
    const a=lum(rgb(foreground).slice(0,3)), b=lum(rgb(background).slice(0,3));
    return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
  };
  const style=selector=>getComputedStyle(document.querySelector(selector));
  if(view==="preview"){
    const active=style(".wf-entry[aria-pressed=true]"),current=style("#workflow-views button[aria-pressed=true]");
    const marker=el=>el.boxShadow.match(/rgb\([^)]+\)/)?.[0];
    return {
      selected:ratio(active.color,active.backgroundColor),
      version:ratio(style(".wf-entry[aria-pressed=true] small").color,active.backgroundColor),
      itemMarker:ratio(marker(active),active.backgroundColor),
      outerMarker:ratio(marker(active),style(".wf-picker").backgroundColor),
      viewMarker:ratio(marker(current),current.backgroundColor)
    };
  }
  const bg=style("#workflow-dialog").backgroundColor,primary=style("#commit-workflow"),cancel=style("#cancel-dialog");
  const field=style("#workflow-name"), error=style("#dialog-error");
  const input=document.querySelector(".dir-create input");
  const hint=getComputedStyle(input,"::placeholder");
  return {name:ratio(style("#dialog-title").color,bg),cancel:ratio(cancel.color,cancel.backgroundColor),
    primary:ratio(primary.color,primary.backgroundColor),error:ratio(error.color,bg),
    placeholder:ratio(hint.color,getComputedStyle(input).backgroundColor),edge:ratio(field.borderTopColor,bg),
    idleEdge:ratio(getComputedStyle(input).borderTopColor,bg)};
}

// 保留当前页的真实列宽、配色和操作按钮，只在本次测量期间替换标题和副标题。
function typography(prefixes){
  const detail=document.querySelector(".wf-detail"),head=detail.querySelector("h3"),meta=detail.querySelector(".dir-meta"),
    group=detail.querySelector(".flow-card-top"),facts=detail.querySelector(".flow-meta"),map=detail.querySelector(".wf-map");
  const original=[head.textContent,meta.textContent],rect=el=>el.getBoundingClientRect();
  const sample="跨境商户企业级客户售后服务中心多语言智能助手支付与退款流程审核".repeat(5);
  const descriptions=["","未分类 · 普通工作流","企业服务 / 国内商户 / 华东大区 / 售后服务保障 / 合同争议与处理 / 售后受理登记单"];
  const result={count:0,wrapped:0,width:head.clientWidth,inner:5,outer:innerHeight<=780?10:16};
  try{
    for(const prefix of prefixes){
      for(let i=prefix?0:4;i<=120-prefix.length;i++){
        const text=prefix+sample.slice(0,i);
        head.textContent=text;
        meta.textContent=descriptions[result.count++%descriptions.length];
        const title=rect(head),sub=rect(meta),frame=rect(group),info=rect(facts);
        if(sub.top-title.bottom!==result.inner||info.top-frame.bottom!==result.outer||
            rect(map).top-info.bottom!==result.outer||sub.bottom>frame.bottom+1||
            detail.scrollWidth>detail.clientWidth+1||head.scrollWidth>head.clientWidth+1||
            head.scrollHeight>head.clientHeight+1||getComputedStyle(head).fontSize!=="20px")
          throw Error("标题、说明或相邻模块越界 "+text);
        const lineHeight=parseFloat(getComputedStyle(head).lineHeight);
        if(title.height<=lineHeight+1)continue;
        result.wrapped++;
        // 测试样本仅含基本汉字、英文字母和数字。按末两字的基线判断，避免把字体切换误当换行。
        const y=i=>{
          const r=new Range();
          r.setStart(head.firstChild,i);r.setEnd(head.firstChild,i+1);return r.getBoundingClientRect().y;
        };
        if(y(text.length-1)-y(text.length-2)>lineHeight/2)
          throw Error("标题末行孤字 "+text);
      }
    }
    return result;
  }finally{[head.textContent,meta.textContent]=original;}
}

// 查询 Chromium 暴露的语义，不能代替在真实读屏工具上听取播报。
async function accessible(cdp){
  const {nodes}=await cdp.send("Accessibility.getFullAXTree");
  return (role,name,property,value)=>{
    const node=nodes.find(n=>!n.ignored&&n.role?.value===role&&n.name?.value===name);
    assert(node,"缺少可访问名称 "+name);
    const prop=node.properties.find(x=>x.name===property);
    assert.equal(String(prop?.value.value),String(value),name+" "+property);
    return node;
  };
}

async function preview(p,cdp,width,scale,identifiers,numbers){
  const items=p.locator(".wf-entry"),heading=p.locator(".wf-detail h3");
  await p.locator('#workflow-views [data-view="preview"]').click();
  await items.first().press("Home");
  await p.mouse.move(0,0);
  const colors=await p.evaluate(palette,"preview");
  for(const [key,v] of Object.entries(colors))assert(v>=(key.endsWith("Marker")?3:4.5),key+" 对比度 "+v);
  const ax=await accessible(cdp);
  ax("button","上一页","disabled",true);ax("button","画布预览","pressed",true);
  const prev=p.getByRole("button",{name:"上一页",exact:true}),next=p.getByRole("button",{name:"下一页",exact:true});
  const opacity=el=>el.evaluate(n=>Number(getComputedStyle(n).opacity));
  assert(await prev.isDisabled()&&await next.isEnabled()&&await opacity(prev)<await opacity(next));
  ax("button","工作流00001 2 个节点 · 修订 1","pressed",true);
  const words=await p.evaluate(typography,["","2026Q4第1234567号"]);
  await items.nth(1).click();await items.nth(1).press("ArrowDown");
  assert.equal(await heading.textContent(),identifiers[0]+"跨境商户企业级客户");
  const after=await accessible(cdp);
  after("button","工作流00001 2 个节点 · 修订 1","pressed",false);
  after("button",await heading.textContent()+" 2 个节点 · 修订 1","pressed",true);
  const mixed=await p.evaluate(typography,identifiers);
  await items.nth(3).click();
  assert.notEqual(await heading.evaluate(n=>getComputedStyle(n).wordBreak),"break-all");
  assert(await items.nth(3).evaluate(n=>getComputedStyle(n).boxShadow!=="none"));
  assert.equal(await items.first().evaluate(n=>getComputedStyle(n).boxShadow),"none");
  await items.nth(4).click();
  assert.equal(await heading.textContent(),numbers[0]+"退款核实");
  const numeric=await p.evaluate(typography,numbers);
  console.log(width,scale,await p.locator("html").getAttribute("data-theme"),"标题、灰度与状态",JSON.stringify({colors,words,mixed,numeric}));
  await p.locator('#workflow-views [data-view="table"]').click();
}

async function zoom(p,m,width,scale,index){
  const base=m.origin+"/practice/model-ui/", $=s=>p.locator(s);
  const reachable=async el=>{
    await el.scrollIntoViewIfNeeded();
    const ok=await el.evaluate(n=>{
      const r=n.getBoundingClientRect();
      return r.width>0 && r.height>0 && n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    });
    assert(ok,"控件命中区被遮挡 "+el);
  };
  const nav=async()=>{
    const invalid=await p.evaluate(()=>[...document.querySelectorAll(".hn-group>a,.hn-trigger,.theme-button")].filter(n=>{
      const r=n.getBoundingClientRect();
      return !n.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }).map(el=>el.textContent||el.ariaLabel));
    assert.deepEqual(invalid,[]);
  };
  const identifiers=["HyperEnterpriseCustomerExperienceCloudCustomerSuccessWorkbench","CloudMerchantServiceBotVersion202612160921008520000005"];
  const serial="1234567890".repeat(5),numbers=[serial,"跨境商户第"+serial];
  // 仅改夹具目录响应中的三个展示名，保留真实列表、权限、选择和重新渲染过程。
  await p.route(m.origin+"/api/model-ui/v1/catalog/workflows/items?*",async rt=>{
    const response=await rt.fetch({maxRedirects:0}),data=await response.json();
    data.items[2].name=identifiers[0]+"跨境商户企业级客户";
    data.items[3].name="Customer Experience Support Workflow for International Commerce";
    data.items[4].name=numbers[0]+"退款核实";
    await rt.fulfill({response,json:data});
  },{times:1});
  await p.goto(base+"workflows.html?sort=name&type=ordinary&q=工作流");
  await $(".dir-status").filter({hasText:"12037"}).waitFor();
  await nav();
  assert((await $("#workflow-list").boundingBox()).height>=200);
  const first=$(".wf-title").first();
  await reachable(first);
  const cdp=await p.context().newCDPSession(p);
  await cdp.send("Emulation.setEmulatedVisionDeficiency",{type:"achromatopsia"});
  await preview(p,cdp,width,scale,identifiers,numbers);
  const opener=$("#new-workflow");
  await reachable(opener);
  await opener.click();await $("#workflow-name").waitFor();
  const dialog=$("#workflow-dialog");
  const before=()=>p.evaluate(()=>[scrollY,document.body.scrollTop,document.querySelector("#workflow-list").scrollTop]);
  const background=await before(),r=await dialog.boundingBox();
  // 即使滚轮落在遮罩上，或者弹层内容不足以滚动，背景也必须保持位置。
  assert(await dialog.evaluate(()=>[document.documentElement,document.body].every(el=>getComputedStyle(el).overflowY==="hidden")));
  await p.mouse.move(6,6);
  for(const delta of [540,-540]){
    await p.mouse.wheel(0,delta);
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
    assert.deepEqual(await before(),background);
  }
  await p.mouse.move(r.x+r.width/2,r.y+r.height/2);
  for(const delta of [540,-540]){
    await p.mouse.wheel(0,delta);await p.mouse.wheel(0,delta);
    await p.waitForFunction(direction=>{
      const d=document.querySelector("#workflow-dialog");
      return direction>0?d.scrollTop+d.clientHeight>=d.scrollHeight-1:d.scrollTop===0;
    },delta);
    assert.deepEqual(await before(),background);
  }
  await $("#workflow-name").fill("   ");await $("#commit-workflow").click();
  await $("#dialog-error").filter({hasText:"空格"}).waitFor();
  // 在 scrollIntoViewIfNeeded 之前取样，避免测试自身的滚动替产品显示错误。
  assert(await dialog.evaluate(d=>{
    const box=d.getBoundingClientRect();
    return ["#workflow-name","#dialog-error"].every(selector=>{
      const r=d.querySelector(selector).getBoundingClientRect();
      return r.height>0&&r.top>=Math.max(0,box.top)&&r.bottom<=Math.min(innerHeight,box.bottom);
    });
  }),"名称和错误应在提交后同时可见");
  const field=(await accessible(cdp))("textbox","工作流名称","invalid",true);
  assert(field.description?.value.includes("空格"));
  await cdp.send("Emulation.setEmulatedVisionDeficiency",{type:"none"});
  await cdp.detach();
  await reachable($("#dialog-error"));
  await $("#cancel-dialog").focus(); // 校验非焦点状态的名称输入框边界
  const measurements=await p.evaluate(palette);
  for(const [k,value] of Object.entries(measurements))assert(value>=(/edge/i.test(k)?3:4.5),k+" 对比度 "+value);
  const linked=await p.evaluate(()=>{
    const form=document.querySelector("#workflow-form"),msg=document.querySelector("#dialog-error");
    const heading=document.querySelector("#dialog-title");
    const before=[msg,heading].map(n=>getComputedStyle(n).color);
    form.style.setProperty("--error","rgb(4, 110, 100)");
    const after=[msg,heading].map(n=>getComputedStyle(n).color);
    form.style.removeProperty("--error");
    return before[0]!==after[0] && before[1]===after[1];
  });
  assert(linked);
  const escaped=await $("#workflow-dialog").ariaSnapshot();
  assert(escaped.includes("新建工作流")&&escaped.includes("工作流名称")&&escaped.includes("空格"));
  if(scale===1){
    p.once("dialog",d=>d.accept());
    await p.keyboard.press("Escape");await dialog.waitFor({state:"hidden"});
    assert.deepEqual(await before(),background);
  }else{
    const name="放大输入与提交 "+index;
    await $("#workflow-name").fill(name);
    await $("#commit-workflow").click();
    await p.waitForURL(u=>u.searchParams.has("workflow"));
    await p.waitForFunction(v=>document.querySelector("#flow-name")?.value===v,name);
    await p.reload();await p.waitForFunction(v=>document.querySelector("#flow-name")?.value===v,name);
    for(const [kind,list,item,control] of [
      ["agents","#agents",".ag-card","#new-agent"],
      ["knowledge","#libraries",".kb-lib","#new-library"],
      ["functions","#fn-list",".server-item","#open-function-test"]]){
      await p.goto(base+kind+".html");await $(list+" "+item).first().waitFor();
      await nav();assert((await $(list).boundingBox()).height>=120);
      await reachable($(list+" "+item).first());await reachable($(control));
    }
  }
  console.log(width,scale,await $("html").getAttribute("data-theme"),"放大和表单",JSON.stringify(measurements));
}
async function reduced(page,m,index){
  await page.goto(m.origin+"/practice/model-ui/?workflow="+m.diagrams[index]);
  const board=page.locator("#stage"),node=board.locator(".wf-node .node-main").first();
  await node.waitFor();
  await page.waitForFunction(()=>document.querySelector("#stage").fx.clock>0);
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.waitForFunction(()=>document.querySelector("#stage").fx.reduced.matches);
  const r=await node.boundingBox();
  await page.mouse.move(r.x+r.width/2,r.y+r.height/2);
  await page.mouse.down();await page.mouse.move(r.x+r.width/2,r.y+r.height/2+32,{steps:5});
  await page.mouse.up();
  const values=await board.evaluate(async el=>{
    const list=[];
    for(let i=0;i<16;i++){
      await new Promise(requestAnimationFrame);
      list.push([el.fx.clock,el.querySelector(".edge-visible").getAttribute("d")]);
    }
    return list;
  });
  assert.equal(new Set(values.map(v=>JSON.stringify(v))).size,1);
  assert(values[0][1].length>5);
  await page.emulateMedia({reducedMotion:"no-preference"});
  await page.waitForFunction(clock=>document.querySelector("#stage").fx.clock>clock,values[0][0]);
  // 无论连续拖动触发的延迟保存是否已结束，都等它完成再核查显式保存的次数。
  const save=page.locator("#save-definition");
  await save.click();
  await page.locator("#save-state").filter({hasText:"已保存"}).waitFor();
  const input=page.locator("#flow-name"),name="键盘确认保存 "+index;
  const writes=[];
  page.on("request",r=>{if(r.method()==="PUT"&&r.url().endsWith(m.diagrams[index]))writes.push(r);});
  await input.fill(name);
  const persisted=page.waitForResponse(r=>r.request().method()==="PUT"&&r.url().endsWith(m.diagrams[index]));
  await input.press(index%2?"Control+s":"Meta+s");
  assert.equal((await persisted).status(),200);
  await page.locator("#save-state").filter({hasText:"已保存"}).waitFor();
  await page.reload();await page.waitForFunction(v=>document.querySelector("#flow-name")?.value===v,name);
  assert.equal(writes.length,1);
}
(async()=>{
  const m=await scope.fixture(process.argv[2],"product-desktop"),browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
  try{
    let i=0;
    for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
      for(const scale of [1,2]){
        const ctx=await scope.context(browser,m,{viewport:{width:width/scale,height:height/scale},deviceScaleFactor:scale,colorScheme});
        const p=await ctx.newPage(),errors=[];p.setDefaultTimeout(9000);
        p.on("pageerror",e=>errors.push(e.message));
        try{
          await zoom(p,m,width,scale,i);
          if(scale===1)await reduced(p,m,i);
          assert.deepEqual(errors,[]);
        }finally{await ctx.close();}
      }
      i++;
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
