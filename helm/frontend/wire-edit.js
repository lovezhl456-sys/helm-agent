(function(){
  "use strict";
  const $=(root,selector)=>root.querySelector(selector);
  function svg(tag,attrs={}){
    const node=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [key,value] of Object.entries(attrs))node.setAttribute(key,value);
    return node;
  }
  class WireEdit {
    constructor(board){
      this.b=board;
      this.nodes=new Set();
      this.edges=new Set();
      this.positions=new Map();
      this.bar=$(board,".wire-context");
      this.routeButton=document.createElement("button");
      this.routeButton.type="button";this.routeButton.className="edge-route-shortcut";
      this.routeButton.textContent="设置路由";this.routeButton.hidden=true;
      this.routeButton.onclick=()=>this.act("route");board.append(this.routeButton);
      this.overlay=$(board,".gesture-layer");
      this.handles=svg("g",{class:"edit-handles"});
      this.overlay.append(this.handles);
      this.knot=null;
      this.previewPoints=null;
      this.bar.onclick=e=>{
        const action=e.target.closest("button")?.dataset.action;
        if(action)this.act(action);
      };
      board.surface.addEventListener("contextmenu",e=>{
        const n=e.target.closest(".wf-node"),line=board.edgeHit(e.target);
        if(!this.enabled||!n&&!line)return;
        e.preventDefault();this.cancel();
        board.send("context",{kind:n?"node":"edge",id:n?n.dataset.id:line.dataset.edge});
        board.controls?.openActions();board.surface.focus({preventScroll:true});
      });
      board.addEventListener("keydown",e=>{
        if(e.key==="Escape"){
          this.cancel();board.clearWire();
          if(board.gesture){board.restoreDrag();board.gesture=null;}
          this.clearGroup();this.refresh();
        }
        if(!this.enabled||e.target.closest("input,select,textarea"))return;
        if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="a"&&board.surface.contains(e.target)){
          e.preventDefault();this.selectAll();return;
        }
        if((this.hasGroup||this.knot!==null) && ["Delete","Backspace"].includes(e.key)){
          e.preventDefault();e.stopPropagation();this.act("delete");
        }
      });
    }
    get enabled(){return this.b.hasAttribute("data-editor")&&!this.b.readOnly;}
    selectAll(){
      if(!this.enabled)return;
      const b=this.b;b.setMode("box");b.send("context",{kind:null});this.clearGroup();
      for(const [id,el] of b.nodeEls){if(el.hidden)continue;this.nodes.add(id);el.classList.add("grouped");}
      for(const [id,el] of b.edgeEls){if(el.classList.contains("instance-internal"))continue;this.edges.add(id);el.classList.add("grouped");}
      this.refresh();
    }
    get hasGroup(){return this.nodes.size>0||this.edges.size>0;}
    clearGroup(){
      for(const id of this.nodes)this.b.nodeEls.get(id)?.classList.remove("grouped");
      for(const id of this.edges)this.b.edgeEls.get(id)?.classList.remove("grouped");
      this.nodes.clear();this.edges.clear();
    }
    refresh(){
      const b=this.b,s=b.selection;
      this.routeButton.hidden=!this.enabled || b.pending || s?.kind!=="edge" || !this.edge || !!this.edge.route || this.hasGroup || this.knot!==null;
      if(s?.kind!=="edge"||s.id!==this.edgeId)this.knot=null;
      this.edgeId=s?.kind==="edge"?s.id:null;
      if(!b.graph||!this.enabled||b.pending||!s?.kind&&!this.hasGroup){
        this.bar.hidden=true;this.menuKey=null;this.clearHandles();return;
      }
      const edge=this.edge;
      if(this.knot!==null&&!edge?.points?.[this.knot]&&!this.previewPoints)this.knot=null;
      const type=this.hasGroup?"group":this.knot!==null?"knot":s.kind;
      const key=type+":"+(type==="group"?[...this.nodes,"/",...this.edges].join(","):s.id);
      if(this.menuKey===key){this.paintHandles();return;}
      this.menuKey=key;this.bar.replaceChildren();this.clearHandles();
      const title=document.createElement("strong");
      title.textContent=type==="group"?this.nodes.size+" 节点 · "+this.edges.size+" 线":type==="edge"?"连线":type==="knot"?"转向点":"节点";
      this.bar.append(title);
      const add=(action,label,disabled=false)=>{
        const button=document.createElement("button");
        button.type="button";button.dataset.action=action;button.textContent=label;button.disabled=disabled;
        this.bar.append(button);
      };
      if(type==="edge"){
        const edge=b.graph.edges.find(e=>e.id===s.id);
        if(!edge){this.bar.hidden=true;return;}
        add("route","路由条件");add("break",edge.breakpoint?"编辑断点":"连线断点");add("source","改起点");add("target","改终点");add("bend","加转向点");add("insert","从库插入");add("details","连线详情");add("delete","删除连线");
        for(const port of [b.portElement({node:edge.from,port:edge.port}),b.portElement({node:edge.to,port:"input"})])port?.classList.add("edit-end");
      }else if(type==="knot"){
        add("delete","删除转向点");
      }else if(type==="node"){
        const n=b.byId.get(s.id);
        if(!n){this.bar.hidden=true;return;}
        add("details","节点属性");add("copy","复制",n.type==="start");
        add("detach","断开连线",!b.graph.edges.some(e=>e.from===n.id||e.to===n.id));add("delete","删除",n.type==="start");
      }else{
        add("copy","复制选中节点",![...this.nodes].some(id=>b.byId.get(id)?.type!=="start"));
        add("delete","删除选中项");
      }
      add("clear","×");this.bar.lastChild.setAttribute("aria-label","取消选择");
      this.bar.hidden=false;this.paintHandles();
    }
    get edge(){return this.b.selection?.kind==="edge"?this.b.graph?.edges.find(e=>e.id===this.b.selection.id):null;}
    clearHandles(){
      this.b.querySelectorAll(".port.edit-end").forEach(p=>p.classList.remove("edit-end"));
      this.handles.replaceChildren();this.handleKey=null;
    }
    paintHandles(){
      const b=this.b,edge=this.edge,body=edge&&b.edgeEls.get(edge.id)?.querySelector(".edge-visible");
      if(!body?.getAttribute("d")||!this.enabled||b.pending||b.mode!=="select"||this.hasGroup){
        if(this.handles.childElementCount){this.handles.replaceChildren();this.handleKey=null;}
        return;
      }
      const view=b.view,shape=body.getAttribute("d"),points=b.edgePoints(edge);
      const key=[edge.id,shape,view.k,view.x,view.y,this.knot,b.mobile].join("/");
      if(this.handleKey===key)return;
      this.handleKey=key;
      const length=body.getTotalLength(),offset=Math.min(length*.28,(b.mobile?32:20)/view.k);
      const anchors=[body.getPointAtLength(offset),body.getPointAtLength(length-offset),...points];
      while(this.handles.children.length>anchors.length)this.handles.lastChild.remove();
      anchors.forEach((p,i)=>{
        let knob=this.handles.children[i];
        if(!knob){
          const type=["from","to"][i]??String(i-2);
          knob=svg("g",{class:"edit-knob","data-knob":type});
          const tip=svg("title");tip.textContent=["拖动改接起点","拖动改接终点"][i]||"拖动转向点";
          knob.append(tip,svg("circle",{class:"halo"}),i<2?svg("circle",{class:"dot",r:4.6}):svg("rect",{class:"dot",x:-4.5,y:-4.5,width:9,height:9,rx:1.5,transform:"rotate(45)"}));
          this.handles.append(knob);
        }
        knob.querySelector(".halo").setAttribute("r",b.mobile?14:10);
        knob.classList.toggle("active",i>=2&&i-2===this.knot);
        knob.setAttribute("transform","translate("+(view.x+p.x*view.k)+" "+(view.y+p.y*view.k)+")");
      });
    }
    setPoints(edge,points,selected){
      this.knot=null;
      this.b.send("edit",{action:"points",edgeId:edge.id,points});
      this.knot=selected;this.menuKey=null;this.refresh();this.b.surface.focus({preventScroll:true});
    }
    bend(point){
      const edge=this.edge;if(!edge)return;
      const path=this.b.edgeEls.get(edge.id).querySelector(".edge-visible");
      const p=point?WireLabRenderers.nearestPoint(path,point).point:path.getPointAtLength(path.getTotalLength()/2);
      const points=[...(edge.points||[])],index=this.b.fx?.segmentAt(edge,p)||0;
      if(points.length>=64){this.b.send("notice",{message:"每条连线最多 64 个转向点。"});return;}
      points.splice(index,0,{x:p.x,y:p.y});this.setPoints(edge,points,index);
    }
    edgeTapped(id,event){
      if(!this.enabled||this.b.mode!=="select")return;
      const last=this.lastTap,time=performance.now();
      if(last?.id===id&&last.pointer===event.pointerType&&time-last.time<=520&&Math.hypot(last.x-event.clientX,last.y-event.clientY)<12){
        this.lastTap=null;this.bend(this.b.fromClient(event.clientX,event.clientY));return;
      }
      this.lastTap={id,time,pointer:event.pointerType,x:event.clientX,y:event.clientY};
    }
    graphChanged(){
      this.menuKey=null;
      for(const id of this.nodes){
        const box=this.b.nodeEls.get(id);
        if(box)box.classList.add("grouped");else this.nodes.delete(id);
      }
      for(const id of this.edges){
        const group=this.b.edgeEls.get(id);
        if(group)group.classList.add("grouped");else this.edges.delete(id);
      }
    }
    act(action){
      if(!this.enabled)return;
      const b=this.b,s=b.selection;
      if(action==="bend"){this.bend();return;}
      if(action==="break"){b.send("edit",{action:"break",edgeId:this.edge.id});return;}
      if(action==="delete"&&this.knot!==null&&this.edge){
        const edge=this.edge,points=edge.points.filter((_,index)=>index!==this.knot);
        this.setPoints(edge,points,null);return;
      }
      if(action==="clear"){this.knot=null;this.clearGroup();b.send("context",{kind:null});this.refresh();return;}
      if(action==="source"||action==="target"){this.arm(s?.id,action);return;}
      const nodes=this.hasGroup?[...this.nodes]:s?.kind==="node"?[s.id]:[];
      const edges=this.hasGroup?[...this.edges]:s?.kind==="edge"?[s.id]:[];
      if(action==="delete"||action==="copy")this.clearGroup();
      b.send("edit",{action,nodes,edges,selection:s});
    }
    arm(id,side){
      const b=this.b,edge=b.graph.edges.find(e=>e.id===id);
      if(!this.enabled||!edge)return;
      const origin=side==="source"?{node:edge.to,kind:"in",port:"input"}:{node:edge.from,kind:"out",port:edge.port};
      b.startWire(origin,id);
      b.surface.focus({preventScroll:true});
    }
    down(e,point){
      if(!this.enabled||e.button!==0)return false;
      const b=this.b,n=e.target.closest(".wf-node"),edge=b.edgeHit(e.target);
      const knob=e.target.closest("[data-knob]")?.dataset.knob;
      if(b.mode==="select"&&knob!=null&&this.edge){
        const edge=this.edge;this.lastTap=null;
        if(knob==="from"||knob==="to"){
          this.arm(edge.id,knob==="from"?"source":"target");
          b.gesture={kind:"wire",id:e.pointerId,pointerType:e.pointerType,p:point,moved:false};
        }else{
          this.knot=Number(knob);this.refresh();
          b.gesture={kind:"knot",id:e.pointerId,p:point,moved:false,edge,index:this.knot};
        }
        b.surface.setPointerCapture(e.pointerId);b.surface.focus({preventScroll:true});e.preventDefault();return true;
      }
      this.knot=null;
      if(!edge)this.lastTap=null;
      const pick=n?{nodes:true,id:n.dataset.id}:edge?{nodes:false,id:edge.dataset.edge}:null;
      let kind;
      if(e.shiftKey&&e.altKey)kind="cut";
      else if(this.hasGroup && n && this.nodes.has(n.dataset.id)&&!e.target.closest(".port")&&b.mode!=="pan"&&b.mode!=="cut")kind="group-move";
      else if(b.mode==="box"||e.shiftKey)kind="box";
      else if(b.mode==="cut")kind="cut";
      else return false;
      b.clearWire();
      if(kind!=="group-move"){
        if(kind==="cut"||!pick&&!e.shiftKey)this.clearGroup();
        if(e.shiftKey && b.selection?.kind)(b.selection.kind==="node"?this.nodes:this.edges).add(b.selection.id);
        b.send("context",{kind:null});
      }
      b.gesture={kind,id:e.pointerId,p:point,last:point,moved:false,pick,trail:[point],cut:new Set(),
        extend:e.shiftKey?{nodes:[...this.nodes],edges:[...this.edges]}:null};
      b.surface.setPointerCapture(e.pointerId);b.surface.focus({preventScroll:true});
      return true;
    }
    move(g,p){
      if(g.kind==="knot"){
        const point=this.b.toWorld(p);
        this.previewPoints={id:g.edge.id,points:g.edge.points.map((original,i)=>g.index===i?point:original)};
        this.b.dragEdges();return true;
      }
      if(!["box","cut","group-move"].includes(g.kind))return false;
      const b=this.b,dx=p.x-g.p.x,dy=p.y-g.p.y;
      if(g.kind==="group-move"){
        for(const id of this.nodes){
          const n=b.byId.get(id);if(!n)continue;
          const pos={id,x:n.x+dx/b.view.k,y:n.y+dy/b.view.k};
          this.positions.set(id,pos);b.nodeEls.get(id).style.transform='translate('+pos.x+'px,'+pos.y+'px)';
        }
        b.dragEdges();
        b.fx?.hold(b.graph.edges.filter(e=>this.nodes.has(e.from)||this.nodes.has(e.to)).map(e=>b.edgeEls.get(e.id).querySelector(".edge-visible")));
      }else if(g.kind==="box"){
        const rect=$(this.overlay,"rect");
        for(const [key,value] of Object.entries({x:Math.min(p.x,g.p.x),y:Math.min(p.y,g.p.y),width:Math.abs(dx),height:Math.abs(dy)}))rect.setAttribute(key,value);
        rect.removeAttribute("hidden");
        const a=b.toWorld(g.p),z=b.toWorld(p),l=Math.min(a.x,z.x),r=Math.max(a.x,z.x),t=Math.min(a.y,z.y),h=Math.max(a.y,z.y);
        this.clearGroup();
        if(g.extend){
          for(const id of g.extend.nodes)this.nodes.add(id);
          for(const id of g.extend.edges)this.edges.add(id);
        }
        for(const n of b.graph.nodes)if(!b.nodeEls.get(n.id).hidden&&n.x<r&&n.x+b.nodeWidth>l&&n.y<h&&n.y+b.nodeHeight>t){
          this.nodes.add(n.id);b.nodeEls.get(n.id).classList.add("grouped");
        }
        for(const [id,group] of b.edgeEls){
          if(group.classList.contains("instance-internal"))continue;
          const measure=WireLabRenderers.measurePath(group.querySelector(".edge-visible"));
          if(WireLabRenderers.overlaps(measure.bounds,l,t,r,h)&&measure.points.some(pt=>pt.x>=l&&pt.x<=r&&pt.y>=t&&pt.y<=h)){
            this.edges.add(id);group.classList.add("grouped");
          }
        }
        if(g.extend)this.graphChanged();
        this.refresh();
      }else{
        const a=b.toWorld(g.last),z=b.toWorld(p);
        for(const [id,group] of b.edgeEls){
          if(g.cut.has(id)||group.classList.contains("instance-internal"))continue;
          const m=WireLabRenderers.measurePath(group.querySelector(".edge-visible"));
          if(!WireLabRenderers.overlaps(m.bounds,Math.min(a.x,z.x),Math.min(a.y,z.y),Math.max(a.x,z.x),Math.max(a.y,z.y)))continue;
          const points=m.points;
          if(points.some((pt,i)=>i>0&&WireLabRenderers.crosses(a,z,points[i-1],pt))){g.cut.add(id);group.classList.add("cut-target");}
        }
        g.trail.push(p);
        const path=$(this.overlay,"path");path.removeAttribute("hidden");
        path.setAttribute("d",g.trail.map((pt,i)=>(i?"L":"M")+pt.x+","+pt.y).join(" "));
      }
      g.last=p;return true;
    }
    up(g){
      if(g.kind==="knot"){
        const preview=this.previewPoints;this.previewPoints=null;
        if(preview&&g.moved)this.setPoints(g.edge,preview.points,g.index);
        return true;
      }
      if(!["box","cut","group-move"].includes(g.kind))return false;
      const positions=[...this.positions.values()],edges=[...g.cut];
      this.cancel();
      if(!g.moved&&g.pick&&(g.kind==="box"||g.kind==="group-move"&&this.b.mode==="box")){
        const ids=g.pick.nodes?this.nodes:this.edges,els=g.pick.nodes?this.b.nodeEls:this.b.edgeEls;
        if(ids.has(g.pick.id))ids.delete(g.pick.id);else ids.add(g.pick.id);
        els.get(g.pick.id)?.classList.toggle("grouped",ids.has(g.pick.id));
      }
      if(g.kind==="group-move"&&g.moved)this.b.send("edit",{action:"move",positions});
      if(g.kind==="cut"&&g.moved&&edges.length)this.b.send("edit",{action:"delete",nodes:[],edges});
      this.refresh();return true;
    }
    cancel(){
      if(this.previewPoints){this.previewPoints=null;this.b.drawEdges();}
      this.overlay.querySelectorAll(":scope > rect,:scope > path").forEach(el=>el.setAttribute("hidden",""));
      this.b.querySelectorAll(".cut-target").forEach(el=>el.classList.remove("cut-target"));
      if(!this.positions.size)return;
      for(const [id] of this.positions){
        const n=this.b.byId.get(id);
        if(n)this.b.nodeEls.get(id).style.transform='translate('+n.x+'px,'+n.y+'px)';
      }
      this.positions.clear();this.b.drawEdges();
    }
  }
  window.WireEdit=WireEdit;
})();
