(function(){
  "use strict";
  const ns="http://www.w3.org/2000/svg";
  function svg(tag,attrs={}){
    const el=document.createElementNS(ns,tag);
    for(const [key,value] of Object.entries(attrs))el.setAttribute(key,value);
    return el;
  }
  const instruments={start:"message",llm:"intent",knowledge:"knowledge",tool:"order",end:"reply",human:"ask",
    branch:"order",classify:"intent",merge:"knowledge",text:"ask",prompt:"reply",variable:"message"};
  const clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));
  let serial=0;
  class CanvasInstruments{
    constructor(board,tones){
      this.b=board;this.id=++serial;
      const overlay=board.querySelector(".gesture-layer");
      this.playWorld=svg("g");
      this.playLayer=svg("svg",{class:"play-layer","aria-hidden":"true",hidden:""});
      this.playLayer.append(this.playWorld);overlay.before(this.playLayer);
      this.lensLayer=svg("g",{class:"wire-lens"});overlay.prepend(this.lensLayer);
      this.plus=document.createElement("button");this.plus.type="button";this.plus.className="edge-plus";this.plus.textContent="+";
      this.plus.setAttribute("aria-label","从节点库拖入到此连线");this.plus.hidden=true;board.surface.append(this.plus);
      this.plus.addEventListener("pointerdown",e=>e.stopPropagation());
      this.plus.onclick=e=>{
        e.stopPropagation();if(!this.plusEdge||board.readOnly)return;
        board.send("context",{kind:"edge",id:this.plusEdge});
        board.send("edit",{action:"insert",edges:[this.plusEdge],selection:board.selection});
      };
      const types=Object.fromEntries(Object.entries(FlowKit.types).map(([id,t])=>[id,{title:t.title,tone:tones[id],instrument:instruments[id]}]));
      const adapter={
        playWorld:this.playWorld,canvas:board.surface,reducedMotion:board.fx.reduced,
        get view(){return board.view;},get nodeViews(){return board.nodeEls;},
        get graph(){return {nodes:board.graph.nodes,edges:board.graph.edges,byId:board.byId};},
        edgeViews:{get(id){const el=board.edgeEls.get(id);return el&&{body:el.querySelector(".edge-visible"),tone:el.dataset.tone};}},
        get mobile(){return board.mobile;},
        displayed:n=>this.game.display(n.id,n),center:n=>({x:n.x+board.nodeWidth/2,y:n.y+board.nodeHeight/2}),
        world:p=>board.toWorld(p),positions:()=>this.positions(),requestDraw:()=>board.fx.schedule(),
        notify:message=>board.send("notice",{message})
      };
      this.game=WireLabRenderers.makePlayground(adapter,types);
      this.lens="off";this.lensRadius=82;this.hoverNode=null;this.hoverEdge=null;
      board.surface.addEventListener("pointermove",e=>{
        this.pointer=board.local(e.clientX,e.clientY);
        const node=e.target.closest(".wf-node")?.dataset.id,edge=e.target.closest(".edge-hit")?.dataset.edge;
        if(node!==this.hoverNode||edge!==this.hoverEdge||this.lens!=="off"){
          this.hoverNode=node;this.hoverEdge=e.target.closest(".edge-plus")?this.plusEdge:edge;
          this.scheduleOverlay();
        }
      });
      board.surface.addEventListener("pointerleave",e=>{
        this.hoverNode=this.hoverEdge=null;
        if(e.pointerType!=="touch"||this.lens==="off")this.pointer=null;
        this.scheduleOverlay();
      });
    }
    positions(){
      const b=this.b;
      for(const n of b.graph?.nodes||[]){
        const p=this.game.display(n.id,n);
        b.nodeEls.get(n.id).style.transform='translate('+p.x+'px,'+p.y+'px)';
      }
      b.dragEdges();
    }
    stopGame(){
      if(!this.game.mode)return;
      this.game.leave();this.positions();this.b.dataset.game="";this.b.controls?.sync();
    }
    play(mode){
      const b=this.b;if(b.readOnly||!b.graph)return;
      const previous=this.game.mode;this.stopGame();
      if(!mode||previous===mode)return;
      b.setMode("select");b.clearWire();b.send("context",{kind:null});
      this.game.mode=mode;b.dataset.game=mode;b.surface.dataset.game=mode;
      b.fx.schedule();
    }
    gameFrame(now){
      if(!this.game.mode)return;
      this.game.physics(now);this.game.paint(now);
    }
    scheduleOverlay(){
      if(!this.frame)this.frame=requestAnimationFrame(()=>{this.frame=0;this.paintOverlays();});
    }
    transform(){
      const v=this.b.view;this.playWorld.setAttribute("transform",`translate(${v.x} ${v.y}) scale(${v.k})`);
      this.scheduleOverlay();
    }
    reset(){
      this.stopGame();this.stopFlight();this.hoverNode=this.hoverEdge=this.pointer=null;
      this.plus.hidden=true;this.plusEdge=null;this.lensLayer.replaceChildren();
    }
    dispose(){
      this.reset();cancelAnimationFrame(this.frame);this.frame=0;
      const audio=this.game.audio;
      if(audio&&audio.state!=="closed")audio.close().catch(()=>{});
      this.game.audio=this.game.soundBus=null;
    }
    paintOverlays(){
      const b=this.b;if(!b.graph||!b.fx)return;
      const o=b.fx.options,observing=b.hasAttribute("data-observing"),game=this.game.mode;
      const trace=!observing&&!game&&o.trace&&(this.hoverNode||(b.selection?.kind==="node"&&b.selection.id));
      const flow=b.controls?.flow&&!observing&&!game;
      const enabled=!!(trace||flow||o.plus||this.lens!=="off");
      if(!enabled&&!this.overlaysActive)return;
      this.overlaysActive=enabled;
      for(const edge of b.graph.edges){
        const group=b.edgeEls.get(edge.id);
        const routed=trace&&(edge.from===trace||edge.to===trace);
        group.classList.toggle("trace-line",!!routed);group.classList.toggle("trace-dim",!!trace&&!routed);
        this.arrow(group,edge.id,!!(routed||flow),b.fx.reduced.matches);
      }
      const id=!observing&&!game&&o.plus&&!b.pending&&!b.gesture&&(this.hoverEdge||(b.selection?.kind==="edge"&&b.selection.id));
      const path=id&&b.edgeEls.get(id)?.querySelector(".edge-visible");
      this.plus.hidden=!path;this.plusEdge=path?id:null;
      if(path){
        const p=path.getPointAtLength(path.getTotalLength()/2);
        this.plus.style.left=(b.view.x+p.x*b.view.k)+"px";this.plus.style.top=(b.view.y+p.y*b.view.k)+"px";
      }
      this.paintLens();
    }
    arrow(group,id,visible,still){
      let arrow=group.flowArrow;
      if(!visible||arrow&&arrow.staticMode!==still){arrow?.remove();group.flowArrow=arrow=null;}
      if(!visible)return;
      const path=group.querySelector(".edge-visible");
      if(!path.hasAttribute("d"))return;
      if(!arrow){
        arrow=svg("g",{class:"flow-indicator","pointer-events":"none"});arrow.staticMode=still;
        arrow.append(svg("polygon",{points:"-6,-3.5 4,0 -6,3.5 -3.5,0"}));group.append(arrow);group.flowArrow=arrow;
        if(!still){
          path.id="flow-path-"+this.id+"-"+id;
          const motion=svg("animateMotion",{dur:Math.max(.7,path.getTotalLength()/105)+"s",rotate:"auto",repeatCount:"indefinite",begin:"indefinite"});
          motion.append(svg("mpath",{href:"#"+path.id}));arrow.append(motion);motion.beginElement();
        }
      }
      if(still&&arrow.shape!==group.drawn){
        const half=path.getTotalLength()/2,p=path.getPointAtLength(half),q=path.getPointAtLength(half+1);
        arrow.setAttribute("transform",`translate(${p.x} ${p.y}) rotate(${Math.atan2(q.y-p.y,q.x-p.x)*180/Math.PI})`);arrow.shape=group.drawn;
      }
    }
    paintLens(){
      const b=this.b,layer=this.lensLayer,pt=this.pointer;
      if(this.lens==="off"||!pt||this.game.mode||(b.gesture&&b.gesture.kind!=="lens")){if(layer.childElementCount)layer.replaceChildren();return;}
      const r=this.lensRadius,v=b.view,center=b.toWorld(pt),radius=r/v.k,fish=this.lens==="fish";
      const clip="wire-lens-"+this.id;
      const project=p=>{
        const dx=(p.x-center.x)*v.k,dy=(p.y-center.y)*v.k,k=fish?1+.95*Math.max(0,1-Math.hypot(dx,dy)/r):1;
        return {x:pt.x+dx*k,y:pt.y+dy*k};
      };
      const defs=svg("clipPath",{id:clip});defs.append(svg("circle",{cx:pt.x,cy:pt.y,r}));
      const content=svg("g",{"clip-path":"url(#"+clip+")"});
      content.append(svg("circle",{cx:pt.x,cy:pt.y,r,class:"lens-bg"}));let labels=0;
      for(const e of b.graph.edges){
        const group=b.edgeEls.get(e.id),path=group.querySelector(".edge-visible");
        const shape=WireLabRenderers.measurePath(path);
        if(!WireLabRenderers.overlaps(shape.bounds,center.x-radius,center.y-radius,center.x+radius,center.y+radius))continue;
        const pts=shape.points.map(project);const stroke=getComputedStyle(path).stroke;
        content.append(svg("polyline",{points:pts.map(p=>p.x+","+p.y).join(" "),fill:"none",stroke,"stroke-width":2.8}));
        if(!fish&&labels<4){
          const hit=WireLabRenderers.nearestPoint(path,center);if(hit.distance>radius)continue;
          const p=project(hit.point),label=svg("text",{x:clamp(p.x+4,pt.x-r+8,pt.x+5),y:clamp(p.y+14+(labels%2)*12,pt.y-r+15,pt.y+r-3)});
          label.textContent=b.byId.get(e.from).name+" → "+b.byId.get(e.to).name;content.append(label);labels++;
        }
      }
      if(fish)for(const [id,box] of b.nodeEls)for(const port of box.querySelectorAll(".port")){
        const p=b.point(id,port.dataset.kind,port.dataset.port);if(Math.hypot(p.x-center.x,p.y-center.y)>radius)continue;
        const local=project(p);content.append(svg("circle",{cx:local.x,cy:local.y,r:4,fill:getComputedStyle(port).getPropertyValue("--tone")}));
      }
      layer.replaceChildren(defs,content,svg("circle",{cx:pt.x,cy:pt.y,r,class:"lens-ring"}));
    }
    stopFlight(){cancelAnimationFrame(this.flight);this.flight=0;}
    fly(id){
      const b=this.b,n=b.byId.get(id);if(!n)return;
      this.stopFlight();const start={...b.view},k=1;
      const end={x:b.clientWidth/2-(n.x+b.nodeWidth/2)*k,y:b.clientHeight/2-(n.y+b.nodeHeight/2)*k,k};
      const begin=performance.now();b.fitted=false;
      const draw=now=>{
        const t=b.fx.reduced.matches?1:Math.min(1,(now-begin)/460),f=t*t*(3-2*t);
        for(const key of ["x","y","k"])b.view[key]=start[key]+(end[key]-start[key])*f;
        b.applyView();this.flight=t<1?requestAnimationFrame(draw):0;
      };
      this.flight=requestAnimationFrame(draw);
    }
  }
  window.CanvasInstruments=CanvasInstruments;
})();
