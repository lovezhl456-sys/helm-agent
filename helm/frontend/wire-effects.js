(function () {
  "use strict";
  const paint = window.WireLabRenderers;
  if (!paint) return;
  const key = "model-ui.wire-effects.v1";
  const clamp = (v,min,max) => Math.max(min,Math.min(max,v));
  const defaults={style:"comet",speed:1,arc:true,strength:100,branches:4,arcDrop:false,handshake:true,
    interaction:"combined",spring:true,profile:"rope",amount:1,snap:true,snapKind:"port",radius:44,nearRadius:120,insert:true,insertRadius:32,
    routing:"soft",trace:false,dash:false,plus:false};
  const choices={interaction:["combined","spring","snap","insert"],style:["off","particles","crystal","comet"],profile:["rope","whip","gel"],snapKind:["port","node"],routing:["soft","right","metro"]};
  const ranges={speed:[.25,2,.25],strength:[0,200,5],branches:[0,8,1],amount:[.3,2,.1],radius:[12,88,1],nearRadius:[40,180,1],insertRadius:[10,70,1]};
  function setting(name,value){
    const fallback=defaults[name];
    if(choices[name])return choices[name].includes(value)?value:fallback;
    if(ranges[name]){
      const [min,max,step]=ranges[name];
      return typeof value==="number"&&Number.isFinite(value)?+clamp(min+Math.round((value-min)/step)*step,min,max).toFixed(2):fallback;
    }
    return typeof value==="boolean"?value:fallback;
  }
  const particlePainters={comet:"cometTrails",particles:"stardust",crystal:"merkabaBeads"};
  const palettes = {
    dark:{teal:"#69dfc0",blue:"#89bcf2",violet:"#b49af0",amber:"#eac184"},
    light:{teal:"#249b80",blue:"#387caf",violet:"#895eb4",amber:"#a76c27"}
  };
  function layer(surface,name) {
    const canvas=document.createElement("canvas");
    canvas.className="fx-layer "+name;
    canvas.setAttribute("aria-hidden","true");
    canvas.hidden=true;
    surface.append(canvas);
    return canvas;
  }
  function prepare(canvas,view,w,h,dpr) {
    if(canvas.width!==w)canvas.width=w;
    if(canvas.height!==h)canvas.height=h;
    canvas.hidden=false;
    const ctx=canvas.getContext("2d");
    ctx.resetTransform();
    ctx.clearRect(0,0,w,h);
    ctx.setTransform(view.k*dpr,0,0,view.k*dpr,view.x*dpr,view.y*dpr);
    return ctx;
  }
  class WireEffects {
    constructor(board) {
      this.board=board;
      this.particles=layer(board.surface,"comet-layer");
      this.arcLayer=layer(board.surface,"arc-layer");
      this.handLayer=layer(board.surface,"port-hands");
      this.handShapes=paint.hands.build();
      this.anchors=new Map();
      this.samples=new WeakMap();
      this.pulses=new Map();
      this.held=[];
      this.afterglow=[];
      this.arcs=new Map();
      this.rope=paint.makeCables(()=>this.schedule());
      this.clock=0;
      this.seed=0;
      this.frame=0;
      this.reduced=matchMedia("(prefers-reduced-motion: reduce)");
      let prefs;
      try{prefs=JSON.parse(localStorage.getItem(key));}catch{}
      this.options={...defaults};
      for(const name of Object.keys(defaults))this.options[name]=setting(name,prefs?.[name]);
      if(prefs?.style===undefined&&prefs?.comet===false)this.options.style="off";
      this.rope.configure(this.options.profile,this.options.amount);
      for(const option of ["comet","arc"]){
        const input=board.querySelector('[data-effect="'+option+'"]');
        if(!input)continue;
        input.checked=option==="arc"?this.options.arc:this.options.style!=="off";
        const lastStyle=this.options.style==="off"?"comet":this.options.style;
        if(option==="comet"&&lastStyle!=="comet")input.parentElement.lastChild.textContent=lastStyle==="particles"?"星尘":"晶体粒子";
        input.onchange=()=>this.setOption(option==="comet"?"style":option,option==="comet"?(input.checked?lastStyle:"off"):input.checked);
      }
      this.resume=()=>{this.last=0;this.schedule();};
      this.mediaChanged=()=>{this.stop();this.board.drawEdges();this.resume();};
      this.intersection=new IntersectionObserver(([entry])=>{
        this.offscreen=!entry.isIntersecting;
        if(!this.offscreen)this.resume();
      });
      this.themeObserver=new MutationObserver(()=>this.schedule());
      this.connect();
    }
    enabled(mode){return this.options[mode]&&(this.options.interaction==="combined"||this.options.interaction===mode);}
    get comet(){return this.options.style==="comet";}
    get arc(){return this.options.arc&&this.options.strength>0;}
    setOption(name,value){
      if(!Object.hasOwn(defaults,name))return;
      const next=setting(name,value);
      if(this.options[name]===next)return;
      this.options[name]=next;
      if(name==="interaction"&&next==="spring")this.options.routing="soft";
      try{localStorage.setItem(key,JSON.stringify({...this.options,comet:this.comet}));}catch{}
      if(!this.arc)this.stop();
      if(["interaction","routing","spring","profile","amount"].includes(name)){
        this.resetCables();this.graphChanged();this.board.drawEdges();
      }
      if(["arc","strength","branches"].includes(name)&&this.arc){
        const b=this.board,selected=b.selection;
        const edge=b.graph?.edges.find(e=>e.id===selected?.id||e.from===selected?.id||e.to===selected?.id)||b.graph?.edges[0];
        if(edge)this.pulse(b.edgeEls.get(edge.id)?.querySelector(".edge-visible"));
      }
      this.board.controls?.sync();this.schedule();
    }
    resetCables(){
      this.rope=paint.makeCables(()=>this.schedule());
      this.rope.configure(this.options.profile,this.options.amount);
    }
    connect(){
      this.intersection.observe(this.board);
      this.themeObserver.observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]});
      document.addEventListener("visibilitychange",this.resume);
      this.reduced.addEventListener("change",this.mediaChanged);
      this.schedule();
    }
    disconnect(){
      this.stop();this.afterglow.length=0;
      cancelAnimationFrame(this.frame);this.frame=0;this.last=0;
      this.intersection.disconnect();this.themeObserver.disconnect();
      document.removeEventListener("visibilitychange",this.resume);
      this.reduced.removeEventListener("change",this.mediaChanged);
    }
    schedule(){
      if(!this.frame && !document.hidden && !this.offscreen && this.board.isConnected)
        this.frame=requestAnimationFrame(now=>{this.frame=0;this.draw(now);});
    }
    // SVG 命中线、粒子和电弧读取同一条求解后的路径。每张画布持有独立软线状态。
    geometry(dt=0){
      const b=this.board;
      if(!b.graph)return;
      this.geometryDirty=false;
      const o=this.options,smart=o.routing!=="soft",physics=!smart&&this.enabled("spring");
      const boxes=smart?b.graph.nodes.map(n=>{
        const p=b.displayedNode(n);return {id:n.id,l:p.x,r:p.x+b.nodeWidth,t:p.y,b:p.y+b.nodeHeight};
      }):[];
      const moved=[];
      if(smart&&this.boxes)boxes.forEach((box,i)=>{
        const old=this.boxes[i];if(old&&(old.l!==box.l||old.t!==box.t)){moved.push(old,box);}
      });
      this.boxes=smart?boxes:null;
      this.rope.stepWires(dt);
      this.rope.startWires(this,this.reduced.matches);
      for(const edge of b.graph.edges){
        const group=b.edgeEls.get(edge.id);
        const points=b.edgePoints(edge), ends=[b.point(edge.from,"out",edge.port),...points,b.point(edge.to,"in","input")];
        const spans=this.anchors.get(edge.id).spans;
        spans.length=ends.length-1;
        const commands=[];
        for(let i=0;i<spans.length;i++){
          const a=ends[i],z=ends[i+1];
          const span=spans[i]??={key:Symbol(edge.id)};
          const signature=[a.x,a.y,a.side,z.x,z.y,z.side,b.mobile,o.routing,physics].join(",");
          const area=span.bounds;
          if(span.signature!==signature||area&&moved.some(r=>r.l<=area.r&&r.r>=area.l&&r.t<=area.b&&r.b>=area.t)){
            span.signature=signature;span.bounds=null;
            if(smart){
              span.bounds={};
              span.base=paint.routedPath(a,z,boxes,o.routing,i===0?a.side:null,i===spans.length-1?z.side:null,edge.from,edge.to,span.bounds);
            }else if(physics)span.curve=paint.cableBase(a,z,b.mobile);
            else span.base=paint.curve(a,z,b.mobile);
          }
          if(physics){
            const wire=this.rope.wireOf(span.key);
            if(wire)this.rope.hang(wire,span.curve);
            span.shape=span.curve.d;
          }else span.shape=span.base;
          commands.push(i?span.shape.replace(/^M/,"L"):span.shape);
        }
        const d=commands.join(" ");
        if(group.drawn!==d){
          for(const path of group.querySelectorAll("path"))path.setAttribute("d",d);
          group.drawn=d;
          if(group.breakMark){
            const body=group.querySelector(".edge-visible"),p=body.getPointAtLength(body.getTotalLength()/2);
            group.breakMark.setAttribute("cx",p.x);group.breakMark.setAttribute("cy",p.y);
          }
        }
      }
      this.rope.endWires();b.edit?.paintHandles();b.controls?.paintOverlays();
    }
    segmentAt(edge,point){
      const parts=this.anchors.get(edge.id)?.spans;
      if(!parts||parts.length<2)return 0;
      const path=document.createElementNS("http://www.w3.org/2000/svg","path");
      let nearest=Infinity,index=0;
      parts.forEach((span,i)=>{
        path.setAttribute("d",span.shape);
        const {distance}=paint.nearestPoint(path,point);
        if(distance<nearest){nearest=distance;index=i;}
      });
      return index;
    }
    graphChanged(){
      // 配对或锚点数量改变时，新线段从自己的端点开始模拟。
      const anchors=new Map();
      for(const e of this.board.graph.edges){
        const prior=this.anchors.get(e.id),signature=JSON.stringify([e.from,e.port,e.to,e.points?.length||0]);
        anchors.set(e.id,prior?.signature===signature&&this.options.routing==="soft"?prior:{signature,spans:[]});
      }
      this.anchors=anchors;this.boxes=null;
      this.pulses.clear();this.held=[];this.arcs.clear();
      this.schedule();
    }
    segment(path){
      const d=path.getAttribute("d");
      let cached=this.samples.get(path);
      if(cached?.d!==d){
        cached={d,value:paint.sampledPath(path)};
        this.samples.set(path,cached);
      }
      return cached.value;
    }
    pulse(path){
      if(!this.arc||!path)return;
      this.pulses.set(path,performance.now());this.schedule();
    }
    hold(paths,reverse=false){
      if(!this.arc)return;
      this.held=paths;this.reverse=reverse;this.schedule();
    }
    release(){
      if(!this.reduced.matches)for(const path of this.held){
        const painter=this.arcs.get(path);
        if(painter && path.isConnected && path.getAttribute("d"))
          this.afterglow.push({path:paint.arcPath(this.segment(path),this.reverse),painter,start:performance.now()});
      }
      this.held=[];this.reverse=false;this.schedule();
    }
    dischargeRemoved(next){
      if(!this.arc || this.reduced.matches)return;
      const targets=new Map(next.edges.map(e=>[e.id,e]));
      const ctx=this.arcLayer.getContext("2d");
      for(const old of this.board.graph.edges){
        const target=targets.get(old.id);
        if(target&&target.from===old.from&&target.port===old.port&&target.to===old.to)continue;
        const path=this.board.edgeEls.get(old.id)?.querySelector(".edge-visible");
        if(path?.getAttribute("d"))this.afterglow.push({
          path:paint.arcPath(this.segment(path),target?.from!==undefined&&target.from!==old.from),
          painter:paint.createArcPainter(ctx,++this.seed),start:performance.now()
        });
      }
      this.schedule();
    }
    stop(){
      this.held=[];this.reverse=false;this.pulses.clear();this.afterglow.length=0;this.arcs.clear();
      clearTimeout(this.expiry);
      this.arcLayer.hidden=true;this.handLayer.hidden=true;
    }
    draw(now){
      const b=this.board;
      if(!b.graph||!b.clientWidth||!b.clientHeight||!b.isConnected||document.hidden||this.offscreen){this.last=0;return;}
      const reduced=this.reduced.matches,dt=this.last?Math.min(.06,(now-this.last)/1000):0;
      this.last=now;
      if(!reduced)this.clock+=dt*this.options.speed;
      b.controls?.gameFrame(now);
      if(this.geometryDirty||this.rope.awake)this.geometry(dt);
      const v=b.view,dpr=Math.min(devicePixelRatio||1,2),w=Math.round(b.clientWidth*dpr),h=Math.round(b.clientHeight*dpr);
      const light=(document.documentElement.dataset.theme||
        (matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"))==="light";
      const palette=light?palettes.light:palettes.dark;
      const left=(-v.x-35)/v.k,top=(-v.y-35)/v.k,right=left+(b.clientWidth+70)/v.k,bottom=top+(b.clientHeight+70)/v.k;
      let ctx=null,ordinal=0;
      const painter=paint[particlePainters[this.options.style]];
      if(painter)for(const [id,group] of b.edgeEls){
        if(group.classList.contains("instance-internal"))continue;
        ordinal++;
        if(b.hasAttribute("data-observing")&&!b.current?.has(id))continue;
        const path=group.querySelector(".edge-visible");
        if(!path.hasAttribute("d")||!paint.overlaps(paint.measurePath(path).bounds,left,top,right,bottom))continue;
        ctx??=prepare(this.particles,v,w,h,dpr);
        const line=this.segment(path),tone=palette[group.dataset.tone]||palette.teal;
        line.pal={primary:tone,secondary:tone,accent:tone};
        ctx.save();
        painter(ctx,line,{linkFlow:this.clock*2+(ordinal%11)*.82,linkPhase:this.clock*2.5,linkDir:1});
        ctx.restore();
      }
      this.particles.hidden=!ctx;
      let ac=null,nextExpiry=Infinity;
      const active=new Map(this.held.map(path=>[path,1]));
      if(this.arc && b.controls?.flow && this.options.style==="off" && !b.hasAttribute("data-observing")){
        for(const group of b.edgeEls.values())active.set(group.querySelector(".edge-visible"),1);
      }
      for(const [path,start] of this.pulses){
        const remaining=720-(now-start);
        if(remaining<=0||!path.isConnected)this.pulses.delete(path);
        else{if(!active.has(path))active.set(path,reduced?1:clamp(remaining/220,0,1));nextExpiry=Math.min(nextExpiry,remaining);}
      }
      for(const path of this.arcs.keys())if(!active.has(path))this.arcs.delete(path);
      for(const [path,gain] of active){
        if(!path.isConnected||!path.getAttribute("d")||path.closest(".instance-internal"))continue;
        ac??=prepare(this.arcLayer,v,w,h,dpr);
        if(!this.arcs.has(path))this.arcs.set(path,paint.createArcPainter(ac,++this.seed));
        const axis=paint.arcPath(this.segment(path),path===b.draftLine&&this.reverse);
        this.arcs.get(path)(axis,this.clock,now/1000,-1,reduced,light,this.options.strength/100,this.options.branches,gain);
      }
      this.afterglow=this.afterglow.filter(s=>now-s.start<550);
      for(const s of this.afterglow){
        ac??=prepare(this.arcLayer,v,w,h,dpr);
        s.painter(s.path,this.clock,now/1000,(now-s.start)/1000,false,light,this.options.strength/100,this.options.branches);
      }
      this.arcLayer.hidden=!ac;
      const handMoving=this.drawHands(now,light,reduced);
      if(!reduced && (ctx||ac||handMoving))this.schedule();
      else if(reduced && Number.isFinite(nextExpiry)){
        clearTimeout(this.expiry);this.expiry=setTimeout(()=>this.schedule(),nextExpiry+2);
      }
    }
    drawHands(now,light,reduced){
      const b=this.board,drag=b.gesture;
      if(!this.options.handshake||drag?.kind!=="wire"||!drag.moved||!b.pending||!b.wirePointer){
        this.handLayer.hidden=true;this.lock=null;return false;
      }
      const p=b.wirePointer,t=b.snapPort||b.nearPort;
      const end=t?b.point(t.node,t.kind,t.port):null;
      const base=b.point(b.pending.node,b.pending.kind,b.pending.port);
      const turn=end?Math.atan2(end.y-p.y,end.x-p.x):Math.atan2(p.y-base.y,p.x-base.x);
      const v=b.view,d=end?Math.hypot(end.x-p.x,end.y-p.y)*v.k:0;
      const unit=b.mobile ? .73 : .83,scale=Math.min(devicePixelRatio||1,2),size=Math.round(256*scale);
      const layer=this.handLayer;
      if(layer.width!==size||layer.height!==size){layer.width=size;layer.height=size;}
      layer.hidden=false;layer.style.transform='translate('+(v.x+p.x*v.k-128)+'px,'+(v.y+p.y*v.k-128)+'px)';
      const ctx=layer.getContext("2d");
      ctx.setTransform(scale,0,0,scale,0,0);ctx.clearRect(0,0,256,256);ctx.translate(128,128);
      ctx.lineJoin="round";ctx.lineCap="round";
      if(b.snapPort){
        const target=t.node+":"+t.kind+":"+t.port;
        if(target!==this.lock){this.lock=target;this.flash=now;}
        const off=Math.min(d/2,22),x=Math.cos(turn)*off,y=Math.sin(turn)*off;
        if(!reduced)paint.hands.shine(ctx,x,y,unit,Math.min(1,(now-this.flash)/680),"#6edfc6",!light);
        paint.hands.clasp(ctx,this.handShapes,x,y,turn,unit,Math.cos(turn)<0,"#6edfc6",(d-off)/unit);
        return !reduced&&now-this.flash<680;
      }
      this.lock=null;
      const sizeAtPoint=end?Math.min(unit,d/76):unit;
      paint.hands.glove(ctx,this.handShapes,false,0,0,turn+(end||reduced?0:.12*Math.sin(now/230)),sizeAtPoint,"#6edfc6");
      if(end){
        const stretch=clamp((d-70)*.24,0,20);
        paint.hands.glove(ctx,this.handShapes,true,Math.cos(turn)*(d-stretch),Math.sin(turn)*(d-stretch),turn+Math.PI,sizeAtPoint,"#bbabff",stretch/sizeAtPoint);
      }
      return !end&&!reduced;
    }
  }
  window.WireEffects={WireEffects};
})();
