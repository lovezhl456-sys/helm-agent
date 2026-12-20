"use strict";
const {chromium}=require("playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const os=require("node:os");
const path=require("node:path");
const scope=require("../support/browser_fixture_scope.cjs");
const launch={headless:true,executablePath:process.env.CHROME};
const [, ,origin,mode,profiles]=process.argv;

async function verify(browser,data,ids,width,height,colorScheme){
  const opts={viewport:{width,height},colorScheme,reducedMotion:"reduce"},errors=[];
  const context=()=>scope.context(browser,data,opts);
  const profile=path.resolve(profiles,width+"-"+colorScheme);
  const persistent=()=>scope.context({
    newContext:options=>chromium.launchPersistentContext(profile,{...launch,...options})
  },data,opts);
  const base=data.origin+"/practice/model-ui/",api=data.origin+"/api/model-ui/v1/";
  const meta={width,height,colorScheme,mode};
  async function tab(ctx,id) {
    const p=await ctx.newPage(),route=api+"workflows/"+id,url=base+"?workflow="+id;
    const board=p.locator("#stage"),name=p.locator("#flow-name");
    const status=p.locator("#save-state"),save=p.locator("#save-definition");
    const step=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    const key=s=>p.keyboard.press(s);
    p.setDefaultTimeout(9500);
    p.on("pageerror",err=>errors.push(err.message));
    const network={block:0,delay:null,reads:0,writes:0,lost:false,accepted:[]};
    await p.route(route,async r=>{
      const method=r.request().method();
      if(method==="GET"){network.reads++;if(network.delay)await network.delay;}
      if(network.block)return r.fulfill({status:network.block,json:{error:{code:"SIMULATED",message:"临时读取失败"}}});
      if(method==="PUT"){
        network.writes++;
        const response=await r.fetch({maxRedirects:0});
        network.accepted.push(response.status());
        if(network.lost){network.lost=false;return r.abort();}
        return r.fulfill({response});
      }
      return r.fallback();
    });
    const read=async()=>{
      const response=await scope.api(p.request,data,route);
      assert.equal(response.status(),200);
      return response.json();
    };
    const wait=text=>status.filter({hasText:text}).waitFor();
    const open=async(text="已保存",node="")=>{
      await p.goto(url+(node?"&node="+encodeURIComponent(node):""));
      await wait(text);
      if(!["载入失败","请重新载入"].includes(text)){
        await p.locator('[data-id="start"]').waitFor();
        assert.equal(await p.locator("html").getAttribute("data-theme"),colorScheme);
        await step();
      }
    };
    const state=()=>board.evaluate(b=>structuredClone(b.graph));
    const center=async s=>{
      const box=await p.locator(s).first().boundingBox();
      return {x:box.x+box.width/2,y:box.y+box.height/2};
    };
    const point=async(s,phase)=>{
      const {x,y}=typeof s==="string"?await center(s):s;
      if(phase==="down"){await p.mouse.move(x,y);await p.mouse.down();}
      else{await p.mouse.move(x,y,{steps:6});if(phase==="drop")await p.mouse.up();}
    };
    return {p,board,name,save,wait,step,key,network,open,read,state,point,center,url,route};
  }
  async function drag(){
    const ctx=await context();
    const {p,board,open,step,key,point,center,state}=await tab(ctx,ids.drag);
    try{
      await open();
      const original=await state(), item="#node-list [data-type=prompt]",node='[data-id="step1"] .node-main';
      const originalEntry=await center(item);
      await p.locator(item).click();
      await p.locator(item).click({delay:560});
      await point(item,"down");
      await p.mouse.move(originalEntry.x+4,originalEntry.y+1);await p.mouse.up();
      assert.deepEqual(await state(),original);
      await point(item,"down");await point({x:90,y:95},"drop");await step();
      assert.equal(await p.locator(".palette-ghost").count(),0);
      await point(node,"down");await point({x:90,y:95},"drop");await step();
      assert.deepEqual(await state(),original);
      assert.equal(await p.locator(".wf-node.dragging").count(),0);
      const wire=await p.locator("#stage .edge-hit").first().evaluate(path=>{
        const pt=path.getPointAtLength(path.getTotalLength()/2).matrixTransform(path.getScreenCTM());
        return {x:pt.x,y:pt.y};
      });
      const preview=p.locator(".insert-preview:not([hidden]) path");
      // 不允许插入的结束节点，不能偷偷变成一个悬空节点。
      await point("#node-list [data-type=end]","down");await point(wire);
      assert.match(await p.locator(".palette-ghost").innerText(),/仅单出口/);
      await p.mouse.up();assert.deepEqual(await state(),original);
      for(const side of [1,-1]){
        await point(item,"down");
        const states=[];
        for(const offset of [42,33,31,33,31,33,40,31,33]){
          await p.mouse.move(wire.x,wire.y+side*offset);
          states.push(await preview.count());
        }
        assert.deepEqual(states,[0,0,2,2,2,2,0,2,2]);
        await p.mouse.up();await step();
        assert.equal((await state()).nodes.length,5);
        assert.equal((await state()).edges.length,4);
        await p.locator("#stage .surface").focus();await key("Control+z");
        assert.deepEqual(await state(),original);
      }
      await p.locator(".quick-view [data-quick=fit]").click();
      await step();
      const end=await board.evaluate(b=>{
        const t=b.point("end","in","input"),box=b.surface.getBoundingClientRect();
        return {x:box.left+b.view.x+b.view.k*t.x,y:box.top+b.view.y+b.view.k*t.y};
      });
      for(const side of [1,-1]){
        await point('[data-id="step1"] .port.out',"down");
        const states=[];
        for(const offset of [54,46,42,46,42,46,54,42]){
          await p.mouse.move(end.x,end.y+side*offset);
          states.push(await board.evaluate(b=>b.snapPort?.node||null));
        }
        assert.deepEqual(states,[null,null,"end","end","end","end",null,"end"],JSON.stringify(await board.evaluate(b=>({from:b.pending,view:b.view,active:b.gesture?.kind,p:b.wirePointer,target:b.point("end","in","input")}))));
        await key("Escape");await p.mouse.up();assert.deepEqual(await state(),original);
      }
      // 图标内侧、图标外的预留区域、按钮最外沿都只触发对应动作。
      const fit=p.locator(".quick-view [data-quick=fit]"),map=p.locator(".quick-view [data-quick=map]");
      const mapBox=await map.boundingBox(),icon=await map.locator("svg").boundingBox();
      const fitBox=await fit.boundingBox();
      const y=mapBox.y+mapBox.height/2;
      let visible=false;
      for(const x of [icon.x+1,icon.x-2,mapBox.x+1,fitBox.x+fitBox.width-1,mapBox.x+1]){
        await p.mouse.click(x,y);
        if(x>=mapBox.x)visible=!visible;
        assert.equal(await p.locator("#stage .map-box").isVisible(),visible);
      }
      await p.locator(".canvas-drawer summary").click();
      const speed=p.locator("input[data-pref=speed]"),box=await speed.boundingBox();
      const dragSpeed=async(x,y)=>{await p.mouse.move(box.x+box.width*x,box.y+y,{steps:5});return Number(await speed.inputValue());};
      await point("input[data-pref=speed]","down");
      const high=await dragSpeed(.86,-47),low=await dragSpeed(.21,52);
      await p.mouse.up();
      assert(high>low&&low===await dragSpeed(.72,0));
      meta.slider=[high,low];
      await p.locator(".canvas-drawer summary").click();
      await p.locator(node).click();await key("Delete");assert.equal((await state()).nodes.length,3);
      await key("Control+z");assert.deepEqual(await state(),original);
      await key("Control+Shift+z");assert.equal((await state()).nodes.length,3);
      if(width===1280&&colorScheme==="light"){
        const name=p.locator("#flow-name");
        for(let i=1;i<=60;i++){await name.fill("历史 "+i);await name.press("Enter");}
        await p.locator("#stage .surface").focus();
        for(let i=0;i<61;i++)await key("Control+z");
        assert(await p.locator("#undo").isDisabled());
        assert.equal((await state()).nodes.length,3);
        meta.historyLimit=60;
      }
      meta.insert=[31,33,40];meta.snap=[42,46,54];meta.outsideUnchanged=true;
    } finally {await ctx.close();}
  }
  async function offline(){
    let ctx=await persistent();
    try{
      const editor=await tab(ctx,ids.offline);
      await editor.open();
      const {p,network,save,wait,name,point}=editor;
      network.block=503;
      // 在服务端不可用时删、加、改，当前图仅在独立模式内跨浏览器保留。
      await p.locator('[data-id="step2"] .node-main').click();
      await p.keyboard.press("Delete");
      const before=await editor.state();
      assert.equal(before.nodes.length,3);
      const drop=await editor.board.evaluate(b=>{
        const box=b.surface.getBoundingClientRect();
        return {x:box.left+box.width*.35,y:box.top+box.height*.67};
      });
      await point('#node-list [data-type=prompt]',"down");await point(drop,"drop");
      const mark="离线重启 "+width+colorScheme;
      await p.locator("#locate-node").selectOption("step1");
      const title=p.getByLabel("节点名称",{exact:true});
      await title.fill("离线修改的步骤");
      await title.press("ArrowLeft");
      await p.locator(".panel-tabs button").last().click();
      await name.fill(mark);await save.click();await wait("尚未保存");
      const pending=await editor.state();
      assert.equal(pending.nodes.length,4);
      assert(!pending.nodes.some(n=>n.id==="step2"));
      assert.equal((await editor.read()).revision,1);
      await ctx.close();
      ctx=await persistent();
      const reopened=await tab(ctx,ids.offline);
      reopened.network.block=503;
      await reopened.open("离线草稿","step1");
      assert.deepEqual(await reopened.state(),pending);
      assert.equal(await reopened.p.getByLabel("节点名称",{exact:true}).inputValue(),"离线修改的步骤");
      meta.restoredNode=true;
      reopened.network.block=0;
      await reopened.save.click();await reopened.wait("已保存");
      assert.deepEqual(reopened.network.accepted,[200]);
      const head=await reopened.read();
      assert.equal(head.revision,2);assert.equal(head.graph.name,mark);
      await reopened.open();
      assert.deepEqual(await reopened.state(),pending);
      assert.deepEqual(reopened.network.accepted,[200]);
      meta.restartRevision=head.revision;
      // 旧副本先呈现，远端延迟时仍能编辑；关页时无须等待 450 毫秒防抖。
      let allow;
      reopened.network.delay=new Promise(resolve=>{allow=resolve;});
      await reopened.open("正在核对");
      assert.equal(await reopened.name.inputValue(),mark);
      await reopened.name.fill("立即关页");
      await reopened.p.close();allow();
      const local=await tab(ctx,ids.offline);
      local.network.block=503;
      await local.open("离线草稿");
      assert.equal(await local.name.inputValue(),"立即关页");
      local.network.block=0;
      local.network.lost=true;
      await local.save.click();await local.wait("尚未保存");
      assert.equal((await local.read()).revision,3);
      await local.save.click();await local.wait("已保存");
      assert.equal((await local.read()).revision,3);
      assert.deepEqual(local.network.accepted,[200,409]);
      meta.retried=local.network.accepted;
      // 独立客户端变更已提交版本，本机先看到缓存，复核返回时更新。
      const other=await context();
      try{
        const peer=await tab(other,ids.offline);
        await peer.open();
        assert.equal(await peer.name.inputValue(),"立即关页");
        await peer.name.fill("来自另一端的更新");
        await peer.save.click();await peer.wait("已保存");
        local.network.delay=new Promise(resolve=>{allow=resolve;});
        await local.open("正在核对");
        assert.equal(await local.name.inputValue(),"立即关页");
        allow();await local.wait("已保存");
        assert.equal(await local.name.inputValue(),"来自另一端的更新");
        meta.revalidated=(await local.read()).revision;
      }finally{await other.close();}
    }finally{await ctx.close();}
  }
  async function conflict(){
    const first=await context(),second=await context();
    try{
      const a=await tab(first,ids.conflict),b=await tab(second,ids.conflict);
      for(const [i,writer] of [a,b].entries()){
        await writer.open();writer.network.block=503;
        await writer.name.fill("端 "+i);
        await writer.save.click();await writer.wait("尚未保存");
      }
      a.network.block=0;b.network.block=0;
      await a.save.click();await a.wait("已保存");
      await b.save.click();await b.wait("版本冲突");
      assert.equal((await b.read()).graph.name,"端 0");
      assert.equal(await b.name.inputValue(),"端 1");
      const copies=[];
      await b.p.route(api+"workflows",async r=>{
        const resp=await r.fetch({maxRedirects:0});
        copies.push({status:resp.status(),id:(await resp.json()).id});
        if(copies.length===1)return r.abort();
        return r.fulfill({response:resp});
      });
      await b.p.locator("#copy-definition").click();
      await b.p.locator("#toast").filter({hasText:"无法连接"}).waitFor();
      await b.open("版本冲突");
      await b.p.locator("#copy-definition").click();
      await b.p.waitForURL(url=>url.searchParams.get("workflow")!==ids.conflict);
      await b.wait("已保存");assert.equal(await b.name.inputValue(),"端 1 · 副本");
      assert.deepEqual(copies.map(c=>c.status),[201,200]);assert.equal(copies[0].id,copies[1].id);
      meta.copyReceipts=copies.map(c=>c.status);
      const copy=await (await scope.api(b.p.request,data,api+"workflows/"+new URL(b.p.url()).searchParams.get("workflow"))).json();
      assert.equal(copy.graph.name,"端 1 · 副本");
      await b.open();await a.open();
      assert.deepEqual(await a.state(),await b.state());
      assert.equal(await b.name.inputValue(),"端 0");
      assert.equal((await b.read()).revision,2);
      meta.conflictToCopy=true;
      // 同一浏览器里两个标签隔离写入，已关闭标签的草稿不会被仍在编辑的页面覆盖。
      const x=await tab(first,ids.other),y=await tab(first,ids.other);
      await x.open();x.network.block=503;
      await x.name.fill("先改的标签");await x.save.click();await x.wait("尚未保存");
      await y.open();y.network.block=503;
      assert.notEqual(await y.name.inputValue(),"先改的标签");
      await y.name.fill("后改的标签");await y.save.click();await y.wait("尚未保存");
      await x.p.close();
      const z=await tab(first,ids.other);
      z.network.block=503;await z.open("离线草稿");
      assert.equal(await z.name.inputValue(),"先改的标签");
      assert.equal(await y.name.inputValue(),"后改的标签");
      y.network.block=0;await y.save.click();await y.wait("已保存");
      z.network.block=0;await z.save.click();await z.wait("版本冲突");
      z.p.once("dialog",d=>d.accept());
      await z.p.locator("#reload-definition").click();await z.wait("已保存");
      assert.equal(await z.name.inputValue(),"后改的标签");
      assert.equal((await z.read()).revision,2);
      meta.twoTabs=true;
      // 模拟独立模式写本机存储时配额耗尽。同一标签重载后应恢复最新会话稿。
      z.network.block=503;
      await z.name.fill("较早本机稿");await z.save.click();await z.wait("尚未保存");
      await z.p.evaluate(()=>{
        const set=Storage.prototype.setItem;
        Storage.prototype.setItem=function(k,v){
          if(this===localStorage&&k.includes(".managed.")&&k.includes(".edit."))throw new DOMException("配额不足","QuotaExceededError");
          return set.call(this,k,v);
        };
      });
      await z.name.fill("更新会话稿");await z.save.click();await z.wait("尚未保存");
      await z.p.locator("#workspace-message").filter({hasText:"仅在当前页"}).waitFor();
      z.p.once("dialog",d=>d.accept());
      await z.open("离线草稿");
      assert.equal(await z.name.inputValue(),"更新会话稿");
      meta.quotaFallback=true;
    }finally{await first.close();await second.close();}
  }
  async function legacy(ctx,team){
    const page=await ctx.newPage(),entry=base+"?draft=1",label="隔离的旧草稿";
    page.setDefaultTimeout(9000);
    page.on("pageerror",e=>errors.push(e.message));
    try{
      if(team){
        await page.goto(data.origin+"/");
        const prior=(await (await scope.api(page.request,data,api+"workflows/"+ids.team)).json()).graph;
        await page.evaluate(v=>localStorage.setItem("model-ui.workflow.v1",JSON.stringify(v)),{...prior,name:label});
      }
      await page.goto(entry);
      if(team){
        await page.locator("#workspace-message").filter({hasText:"团队模式"}).waitFor();
        assert.equal(await page.locator("#stage .wf-node").count(),0);
        assert.equal(await page.locator("#flow-name").inputValue(),"");
      }else{
        await page.locator("#stage .wf-node").first().waitFor();
        await page.locator("#flow-name").fill(label);
        await page.locator("#flow-name").press("Enter");
        await page.route(api+"health",r=>r.fulfill({status:503,json:{error:{message:"服务不可用"}}}));
        await page.reload();
        await page.locator("#stage .wf-node").first().waitFor();
        assert.equal(await page.locator("#flow-name").inputValue(),label);
        await page.unroute(api+"health");
      }
      await page.goto(base+"workflows.html");
      await page.locator("#new-workflow:enabled").waitFor();
      const button=page.locator("#import-legacy");
      if(team){
        assert(await page.locator(".draft-links").isHidden());
        assert(await button.isHidden());
      }else{
        await button.click();
        assert.equal(await page.locator("#workflow-name").inputValue(),label);
      }
      meta.legacyIsolated=true;
    }finally{await page.close();}
  }
  async function team(){
    const ctx=await context();
    try{
      const x=await tab(ctx,ids.team),{p,open,read,name,network,save,wait}=x;
      await p.goto(data.origin+"/");
      const assume=async code=>assert.equal(await p.evaluate(async code=>(await fetch("/fixture/member/"+code,{method:"POST"})).status,code),200);
      await assume("a");await legacy(ctx,true);await open();
      const original=await read();
      assert(original.editorScope);
      const prompt="甲团队未同步的内容"+width+colorScheme;
      const hasDraft=()=>p.evaluate(q=>[sessionStorage,localStorage].some(store=>
        Object.keys(store).some(key=>store.getItem(key).includes(q))),prompt);
      let attempts=0;
      await p.route(/\/(template-check\/run|runs)$/,r=>{
        if(r.request().method()!=="POST")return r.fallback();
        attempts++;
        return r.abort();
      });
      await p.locator("#open-run").click();
      await p.locator("#test-input").fill(prompt);
      await p.locator("#run-button").click();
      const again=p.getByRole("button",{name:"重试同一次提交"});
      await again.waitFor();
      const leaked=await hasDraft();
      await again.click();await again.waitFor();
      assert.equal(attempts,2);
      await assume("b");
      await again.click();await wait("请重新载入");
      assert.equal(attempts,2);
      await open();await p.locator("#open-run").click();
      await p.locator("#test-input").waitFor();
      meta.privateRetry=!leaked&&await again.count()===0;
      assert.equal(leaked,false);assert.equal(await again.count(),0);
      await assume("a");await open();
      network.block=503;
      await name.fill(prompt);await save.click();await wait("尚未保存");
      assert.equal(await hasDraft(),false);
      await assume("b");
      await open("载入失败");
      assert.equal(await p.locator("#stage [data-id]").count(),0);
      network.block=0;await open();
      assert.equal(await name.inputValue(),original.graph.name);
      const other=await read();
      assert.notEqual(original.editorScope,other.editorScope);
      assert.equal(other.revision,1);
      assert.equal(network.writes,0);
      // 在保存前更换浏览器已登录成员，旧页即使仍开着也不能以新成员身份写入。
      await name.fill("乙的编辑");
      await assume("a");await save.click();await wait("请重新载入");
      assert.deepEqual(network.accepted,[403]);
      assert.equal(await p.locator("#flow-name").count(),0);
      assert.equal((await read()).revision,1);
      await open();await name.fill("甲提交");await save.click();await wait("已保存");
      assert.equal((await read()).revision,2);
      meta.staleWrites=network.accepted;
      // 同源团队页面退出登录，已打开画布移除图、标题与未提交的调试内容。
      await p.locator("#open-run").click();
      await p.locator("#test-input").fill(prompt);
      const profile=await ctx.newPage();
      await profile.goto(base+"team.html");
      await profile.locator("#logout").click();await wait("请重新载入");
      assert.equal(await p.locator("#test-input,#flow-name,.wf-node").count(),0);
      assert(!(await p.title()).includes("甲提交"));
      assert.equal(await hasDraft(),false);
      meta.identityLocked=true;
    }finally{await ctx.close();}
  }
  if(mode==="personal"){
    const ctx=await context();
    try{await legacy(ctx,false);}finally{await ctx.close();}
    await drag();await offline();await conflict();
  }else await team();
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify(meta));
}
(async()=>{
  const data=await scope.fixture(origin,"canvas-continuity");
  const root=fs.realpathSync(profiles);
  assert.equal(path.dirname(root),fs.realpathSync(os.tmpdir()));
  assert(path.basename(root).startsWith("helm-canvas-profile-"));
  if(mode==="personal")assert.deepEqual(fs.readdirSync(root),[]);
  else assert.equal(mode,"team");
  const browser=await chromium.launch(launch);
  try{
    let idx=0;
    for(const [w,h] of [[1280,800],[1920,1080]])for(const theme of ["light","dark"]){
      await verify(browser,data,data.cases[idx++],w,h,theme);
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
