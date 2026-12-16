async page=>{
  // 可选独立对照测试，要求同源另行提供 /practice/wire-lab/ 原版模块。
  // 模型画布使用隔离浏览器草稿，仅点线和缩放。不可将对照源替换为 Helm 自身渲染器。
  const origin=new URL(page.url()).origin,results=[];
  const graph={version:1,name:"线缆绘制对照",nodes:[
    {id:"s",type:"start",name:"接收请求",x:0,y:110},{id:"z",type:"end",name:"返回结果",x:510,y:20}
  ],edges:[{id:"cable",from:"s",port:"next",to:"z"}]};
  for(const [theme,width,dpr] of [["dark",1440,1],["light",375,2]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height:width===375?812:900},deviceScaleFactor:dpr,colorScheme:theme});
    const p=await ctx.newPage(),errors=[];p.setDefaultTimeout(6000);
    p.on("pageerror",e=>errors.push(e.message));
    try{
      await ctx.addInitScript(g=>localStorage.setItem("model-ui.workflow.v1",JSON.stringify(g)),graph);
      await p.goto(origin+"/practice/model-ui/?draft=1");
      const stage=p.locator("#stage");await stage.locator(".edge-hit").waitFor({state:"attached"});
      const screen=await stage.evaluate(async(c,{theme,width})=>{
        const [arc,comet,geometry,physics]=await Promise.all(
          ["electric-arc.js","vendor/link-effects.js","geometry.js","vendor/aemotion-physics.js"].map(file=>import("../wire-lab/"+file)));
        const a=c.point("s","out","next"),b=c.point("z","in","input"),base=geometry.cableBase(a,b,false);
        physics.startWires({},false);physics.hang(physics.wireOf("sample"),base);physics.endWires();
        const path=c.querySelector(".edge-visible");
        if(path.getAttribute("d")!==base.d)throw Error("软线静止形状与原版不同");
        c.zoom(width===375?.7:1);c.centerAt({x:(a.x+b.x)/2,y:(a.y+b.y)/2});
        const metrics=geometry.measurePath(path),points=metrics.points,steps=points.length-1;
        const axis={length:metrics.length,find(distance,out){
          const index=Math.min(steps,Math.max(0,distance*steps/metrics.length)),i=Math.min(steps-1,Math.floor(index));
          const dx=points[i+1].x-points[i].x,dy=points[i+1].y-points[i].y,n=Math.hypot(dx,dy)||1;
          out.set([points[i].x+dx*(index-i),points[i].y+dy*(index-i),dx/n,dy/n]);
        }};
        const tone=theme==="dark"?"#69dfc0":"#249b80";
        const segment={path:axis,len:axis.length,chain:axis.length,u0:0,local:t=>t,within:t=>t>=0&&t<=1,pal:{primary:tone,secondary:tone,accent:tone}};
        function reference(actual){
          const canvas=document.createElement("canvas");
          canvas.width=actual.canvas.width;canvas.height=actual.canvas.height;
          return canvas.getContext("2d");
        }
        function prepare(expected,actual){
          const m=actual.getTransform(),v=c.view,ratio=Math.min(devicePixelRatio,2);
          if(Math.abs(m.a-v.k*ratio)>.0001||Math.abs(m.e-v.x*ratio)>.001||Math.abs(m.f-v.y*ratio)>.001)throw Error("像素与世界坐标变换不一致");
          expected.resetTransform();expected.clearRect(0,0,expected.canvas.width,expected.canvas.height);expected.setTransform(m);
        }
        function compare(expected,actual){
          const r=path.getBoundingClientRect(),s=c.surface.getBoundingClientRect(),d=Math.min(devicePixelRatio,2);
          const x=Math.max(0,Math.floor((r.left-s.left-50)*d)),y=Math.max(0,Math.floor((r.top-s.top-55)*d));
          const w=Math.min(actual.canvas.width-x,Math.ceil((r.width+100)*d)),h=Math.min(actual.canvas.height-y,Math.ceil((r.height+110)*d));
          const ref=expected.getImageData(x,y,w,h).data,got=actual.getImageData(x,y,w,h).data;
          let visible=0,mismatch=0;
          for(let i=0;i<got.length;i+=4){
            if(Math.max(got[i+3],ref[i+3])<10)continue;
            visible++;
            if([0,1,2,3].some(k=>Math.abs(ref[i+k]-got[i+k])>2))mismatch++;
          }
          return {visible,mismatch};
        }
        const stats=window.paintComparison={arc:[],comet:[],particles:[],crystal:[],ropePoints:points.length};
        const render=WireLabRenderers,liveArc=render.createArcPainter;
        // 三种粒子轮流画在同一张画布。对照层也复用同一 2D 上下文，
        // 使两边在连续读取像素后保持相同的浏览器光栅化路径。
        let particleReference;
        for(const [style,name] of [["comet","cometTrails"],["particles","stardust"],["crystal","merkabaBeads"]]){
          const live=render[name];
          render[name]=(actual,line,clock)=>{
            live(actual,line,clock);
            if(stats[style].length>=3)return;
            const expected=particleReference??=reference(actual);prepare(expected,actual);expected.save();
            comet[name](expected,segment,{linkFlow:c.fx.clock*2+.82,linkPhase:c.fx.clock*2.5,linkDir:1});expected.restore();
            stats[style].push(compare(expected,actual));
          };
        }
        render.createArcPainter=(actual,seed)=>{
          const live=liveArc(actual,seed),expected=reference(actual),draw=arc.createArcPainter(expected,seed);
          return (line,phase,now,age,reduced,light,strength,branches,gain)=>{
            live(line,phase,now,age,reduced,light,strength,branches,gain);
            prepare(expected,actual);
            draw(axis,c.fx.clock,now,age,false,theme==="light",1,4,gain);
            if(stats.arc.length<3)stats.arc.push(compare(expected,actual));
          };
        };
        const pt=path.getPointAtLength(axis.length/2).matrixTransform(path.getScreenCTM());return {x:pt.x,y:pt.y};
      },{theme,width});
      await p.mouse.click(screen.x,screen.y);
      await p.waitForFunction(()=>window.paintComparison.arc.length===3&&window.paintComparison.comet.length===3);
      await stage.locator(".canvas-drawer summary").click();
      for(const style of ["particles","crystal"]){
        await stage.locator('[data-choice=style][data-value="'+style+'"]').click();
        await p.waitForFunction(style=>window.paintComparison[style].length===3,style);
      }
      const stats=await p.evaluate(()=>window.paintComparison);
      for(const {visible,mismatch} of [...stats.arc,...stats.comet,...stats.particles,...stats.crystal]){
        if(visible<80||mismatch/visible>.005)throw Error("绘制偏差 "+JSON.stringify(stats));
      }
      if(errors.length)throw Error(errors.join(" / "));
      results.push({width,theme,dpr,...stats});
    }finally{await ctx.close();}
  }
  return results;
}
