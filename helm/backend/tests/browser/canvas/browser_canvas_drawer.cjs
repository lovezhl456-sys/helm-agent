// 在 browser_fixture.py 的隔离入口运行，操作真实页面控件并检查实际画布和保存结果。
async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/";
  if(!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("需要独立验收运行库");
  const fixture={version:1,name:"画布操作验证",nodes:[
    {id:"s",type:"start",name:"输入",x:0,y:0},{id:"p",type:"prompt",name:"处理",x:460,y:0},
    {id:"z",type:"end",name:"输出",x:860,y:80},{id:"free",type:"variable",name:"变量",x:220,y:170}
  ],edges:[{id:"entry",from:"s",port:"next",to:"p"},{id:"out",from:"p",port:"next",to:"z"}]};
  const reports=[];
  for(const [width,theme] of [[1440,"dark"],[375,"light"]]){
    const mobile=width===375,ctx=await page.context().browser().newContext({viewport:{width,height:mobile?812:900},isMobile:mobile,hasTouch:mobile,colorScheme:theme});
    const p=await ctx.newPage(),errors=[];
    const touch=mobile?await ctx.newCDPSession(p):null;
    p.on("pageerror",e=>errors.push(e.message));p.on("response",r=>{if(r.status()>=400)errors.push(r.status()+" "+new URL(r.url()).pathname);});
    p.setDefaultTimeout(6000);
    const stage=p.locator("#stage"),drawer=stage.locator(".canvas-drawer"),head=drawer.locator("summary");
    const click=loc=>mobile?loc.tap():loc.click();
    const frames=()=>p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    const check=(v,msg)=>{if(!v)throw Error(width+" "+msg);};
    const select=async tab=>{if(!await drawer.evaluate(d=>d.open))await click(head);await click(drawer.locator('[data-tab="'+tab+'"]'));};
    const close=async()=>{if(await drawer.evaluate(d=>d.open))await click(head);};
    const choose=(key,value)=>click(drawer.locator('[data-choice="'+key+'"][data-value="'+value+'"]'));
    const act=k=>click(drawer.locator('[data-do="'+k+'"]'));
    const pref=k=>drawer.locator('[data-pref="'+k+'"]');
    const change=async(k,v)=>{await pref(k).fill(String(v));await frames();};
    const graph=()=>stage.evaluate(b=>JSON.stringify(b.graph));
    const frame=async(x,y,k=mobile?.6:1)=>{await stage.evaluate((b,a)=>{b.zoom(a.k);b.centerAt(a);},{x,y,k});await frames();};
    const point=async loc=>{const r=await loc.boundingBox();if(!r)throw Error("没有可见坐标 "+loc);return {x:r.x+r.width/2,y:r.y+r.height/2};};
    const screen=(x,y)=>stage.evaluate((b,a)=>{const r=b.surface.getBoundingClientRect();return {x:r.x+b.view.x+a.x*b.view.k,y:r.y+b.view.y+a.y*b.view.k};},{x,y});
    const press=async pos=>{if(touch)await touch.send("Input.dispatchTouchEvent",{type:"touchStart",touchPoints:[pos]});else{await p.mouse.move(pos.x,pos.y);await p.mouse.down();}};
    const move=pos=>touch?touch.send("Input.dispatchTouchEvent",{type:"touchMove",touchPoints:[pos]}):p.mouse.move(pos.x,pos.y,{steps:3});
    const up=()=>touch?touch.send("Input.dispatchTouchEvent",{type:"touchEnd",touchPoints:[]}):p.mouse.up();
    const drawing=()=>stage.locator(".comet-layer").evaluate(el=>{const a=el.getContext("2d").getImageData(0,0,el.width,el.height).data;return !el.hidden&&a.some((v,i)=>i%4===3&&v>20);});
    const chip=stage.locator('[data-id=s] .node-main');
    try{
      await p.goto(base+"workflows.html");const wf=await p.evaluate(g=>ModelWorkspace.create(g),fixture);
      await p.goto(base+"?workflow="+wf.id);await chip.waitFor();
      const original=await graph();
      check(!await drawer.evaluate(d=>d.open)&&!await stage.locator(".canvas-tools").isVisible(),"初始收起");
      for(let i=0;i<2;i++){await click(head);check(await drawer.evaluate(d=>d.open),"展开");await click(head);check(!await drawer.evaluate(d=>d.open),"再次点击收回");}
      await select("effects");await frame(320,30,mobile?.52:.9);
      const styles=[];
      for(const style of ["off","particles","crystal","comet"]){
        await choose("style",style);await frames();
        check(style==="off"?await stage.locator(".comet-layer").isHidden():await drawing(),style+" 粒子层");
        styles.push(style);
      }
      await stage.evaluate(b=>{
        window.arcArguments=[];
        const original=WireLabRenderers.createArcPainter;
        WireLabRenderers.createArcPainter=(...args)=>{const draw=original(...args);return (...a)=>{window.arcArguments.push([a[6],a[7]]);draw(...a);};};
      });
      await change("speed",1.75);await change("strength",65);await change("branches",2);
      await p.waitForFunction(()=>arcArguments.some(([strength,branches])=>strength===.65&&branches===2));
      const routes=[];
      for(const route of ["soft","right","metro"]){await choose("routing",route);await frames();routes.push(await stage.locator('[data-edge=out]').getAttribute("d"));}
      check(new Set(routes).size===3,"三种路由生成不同实际线形");
      await choose("routing","soft");await pref("trace").check();await pref("plus").check();await pref("dash").check();
      await act("flow");await close();await frames();
      check(await stage.locator(".flow-indicator").count()===2,"流向箭头");check(await stage.evaluate(b=>b.classList.contains("dash-wire")),"虚线");
      await select("effects");await act("flow");
      await select("actions");await choose("interaction","spring");await choose("profile","gel");await change("amount",1.6);
      await choose("interaction","snap");await change("radius",65);await choose("snapKind","node");await change("nearRadius",90);
      await choose("interaction","insert");await change("insertRadius",50);
      await close();await p.reload();await chip.waitFor();
      check(await stage.evaluate(b=>{const o=b.fx.options;return o.speed===1.75&&o.profile==="gel"&&o.strength===65&&o.branches===2&&o.amount===1.6&&o.nearRadius===90&&o.insertRadius===50&&o.radius===65;}),"偏好重开");
      await select("actions");
      const view=await stage.evaluate(b=>({...b.view}));await drawer.locator("[data-mark-name]").fill("全图");await act("save-mark");
      await click(drawer.locator('[data-cmd=plus]'));await act("recall");await frames();
      check(await stage.evaluate((b,v)=>Math.abs(b.view.k-v.k)<.001,view),"书签召回");
      await select("actions");await drawer.locator("[data-fly]").selectOption("z");await act("fly");await p.waitForFunction(()=>!document.querySelector("#stage").controls.scene.flight||Math.abs(document.querySelector("#stage").view.k-1)<.000001);await frames();
      await select("actions");await act("flow-layout");check(await graph()!==original,"分层排布");
      await click(drawer.locator("[data-cmd=undo]"));check(await graph()===original,"分层撤销");
      await act("orbit-layout");check(await graph()!==original,"环形排布");await click(drawer.locator("[data-cmd=undo]"));check(await graph()===original,"环形撤销");
      await choose("lens","fish");await change("lensRadius",90);await close();await frame(200,80);
      const target=await screen(215,35);
      if(touch){await press(target);await move({x:target.x+2,y:target.y});await up();}else await p.mouse.move(target.x,target.y);
      await stage.locator(".lens-ring").waitFor({state:"attached"});
      await select("actions");await choose("lens","tags");await frames();check(await stage.locator(".wire-lens text").count()>0,"路线标签");await choose("lens","off");
      const played=[];
      for(const name of ["relay","sling","gravity","radar","ink","notes"]){
        await select("play");await click(drawer.locator('button[data-game="'+name+'"]'));
        check(!await drawer.evaluate(d=>d.open),"进入玩法后让出画布");await frame(140,75,mobile?.72:1);
        const a=await point(chip),z={x:a.x+46,y:a.y+20};
        await press(a);
        if(["sling","gravity","ink","notes"].includes(name))await move(z);
        await frames();
        if(name==="gravity")check(await stage.evaluate(b=>b.controls.scene.game.offsets.size>0),"引力井位移");
        if(name==="notes")check(await stage.evaluate(b=>!!b.controls.scene.game.audio&&b.controls.scene.game.lights.size>0),"节点音阶");
        await up();await frames();
        check(await stage.locator(".play-layer > g > *").count()>0||name==="gravity","玩法绘制 "+name);
        await select("play");await act("leave");await close();check(await graph()===original,"玩法写入图 "+name);
        played.push(name);
      }
      await select("actions");await choose("interaction","snap");await act("select-all");check(await stage.locator(".wf-node.grouped").count()===4,"全选命令");
      await click(drawer.locator('[data-action=clear]'));await click(drawer.locator('[data-cmd=select]'));await close();
      await frame(350,100,mobile?.55:.85);
      const free=await point(stage.locator('[data-id=free] .node-main'));
      const delta=await stage.evaluate(b=>{
        const a=b.point("free","out","next"),z=b.point("p","in","input");return {x:(z.x-a.x)*b.view.k-8,y:(z.y-a.y)*b.view.k-5};
      });
      await press(free);await move({x:free.x+delta.x,y:free.y+delta.y});await frames();
      check(await stage.locator(".port.near-link").count()===2,"游离节点靠近端口出现连线预览");await up();
      check(await stage.evaluate(b=>b.graph.edges.some(e=>e.from==="free"&&e.to==="p")),"拖近松手建立连接");
      await select("actions");await click(drawer.locator('[data-cmd=undo]'));check(await graph()===original,"移动和自动接线一次撤销");
      await choose("interaction","snap");await choose("snapKind","port");await select("effects");await pref("plus").uncheck();
      const selectEdge=async()=>{await stage.locator('[data-edge=entry]').focus();await p.keyboard.press("Enter");await frames();};
      for(const cut of [false,true]){
        await select("effects");await pref("arcDrop").setChecked(cut);await close();await frame(340,0,mobile?.55:.88);
        await selectEdge();const knob=await point(stage.locator('[data-knob=to]')),blank=await screen(300,-148);
        await press(knob);await move(blank);await up();await frames();
        check(await stage.evaluate((b,cut)=>b.graph.edges.some(e=>e.id==="entry")!==cut,cut),"按空白断开开关处理改接");
      }
      await select("actions");await click(drawer.locator('[data-cmd=undo]'));await close();
      check(await graph()===original,"断开可撤销");
      await frame(175,-26,mobile?.63:.92);
      const out=await point(stage.locator('[data-node=s][data-port=next]')),blank=await screen(281,-100);
      await press(out);await move(blank);await up();await stage.locator(".continue-marker").waitFor();
      check(await graph()===original,"出现续接落点时图保持原样");
      const drop=await point(stage.locator(".continue-marker"));
      if(mobile)await click(p.locator("#open-library"));
      const item=p.locator('#node-list [data-type=prompt]'),grip=mobile?item.locator(".drag-grip"):item;
      await grip.scrollIntoViewIfNeeded();const from=await point(grip);await press(from);
      for(let i=1;i<=9;i++)await move({x:from.x+(drop.x-from.x)*i/9,y:from.y+(drop.y-from.y)*i/9});
      check(await stage.locator(".continue-marker.ready").count()===1,"从库拖入续接落点");await up();
      check(await stage.evaluate(b=>b.graph.nodes.length===5&&b.graph.edges.some(e=>e.from==="s"&&e.to===b.graph.nodes.at(-1).id)),"新节点已连上原端口");
      if(await p.locator("#close-panel").isVisible())await click(p.locator("#close-panel"));
      await select("actions");await click(drawer.locator('[data-cmd=undo]'));await close();check(await graph()===original,"续接一次撤销");
      await select("effects");await pref("plus").check();await close();await frame(285,64,mobile?.58:1);
      await selectEdge();await click(stage.locator(".edge-plus"));
      check(await graph()===original,"线上加号选择节点库，等待实际拖入");
      check(mobile?await p.locator(".library.open").count()===1:await p.locator("#node-search").evaluate(e=>e===document.activeElement),"线上加号打开节点库");
      check(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"页面横向溢出");
      check(errors.length===0,errors.join(" / "));
      reports.push({width,theme,styles,routes:3,arc:[.65,2],games:played,nodeSnap:true,dropDisconnect:true,continueFromLibrary:true,undo:true,scope:"独立草稿",errors});
    }catch(err){
      const state=await stage.evaluate(b=>({lens:b.controls?.scene.lens,pointer:b.controls?.scene.pointer,gesture:b.gesture?.kind,tab:b.controls?.tab,mode:b.controls?.scene.game.mode,html:b.controls?.scene.lensLayer.innerHTML.slice(0,100),view:b.view,drawer:b.controls?.root.open})).catch(()=>({}));
      throw Error(width+" "+err.message+" "+JSON.stringify({state,errors:errors.slice(0,3)}));
    }finally{await ctx.close();}
  }
  return reports;
}
