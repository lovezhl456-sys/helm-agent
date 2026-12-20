(function () {
  "use strict";

  const {
    types,
    ports,
    icon,
    summary
  } = window.FlowKit;
  const smallScreen=matchMedia("(max-width:700px)");
  const tones={start:"teal",end:"teal",llm:"violet",knowledge:"blue",tool:"blue",branch:"amber",classify:"violet",prompt:"amber",variable:"violet",human:"amber",text:"blue",merge:"blue",
    recall:"blue",converge:"blue",flowInput:"teal",flowOutput:"teal",flowReturn:"violet",flowSlot:"violet",function:"violet",api:"blue"};
  const ns = "http://www.w3.org/2000/svg";
  const labels = {
    running: "运行中",
    pending: "待执行",
    unreached: "未到达",
    done: "已完成",
    skipped: "未执行",
    failed: "失败",
    waiting: "待确认",
    stopped: "已停止"
  };
  const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
  function dockTowards(dx,dy,fallback){
    if(Math.abs(dy)>Math.abs(dx)*1.25)return dy<0?"top":"bottom";
    return dx ? (dx<0?"left":"right") : fallback;
  }
  function pathBetween(a, b) {
    const reach = Math.max(42, Math.abs(b.x - a.x) * .43);
    return `M${a.x},${a.y} C${a.x + reach},${a.y} ${b.x - reach},${b.y} ${b.x},${b.y}`;
  }
  class WorkflowCanvas extends HTMLElement {
    get mobile(){return smallScreen.matches;}
    get nodeWidth(){return this.mobile?132:154;}
    get nodeHeight(){return this.mobile?57:68;}
    get embedded(){return this.hasAttribute("data-embedded");}
    get minZoom(){return Math.min(.18,this.fitScale ?? .18);}
    get readOnly() { return this.hasAttribute("data-readonly"); }
    set readOnly(locked) {
      const changed=Boolean(locked)!==this.readOnly;
      if(locked&&!this.readOnly){
        this.controls?.scene.reset();if(this.controls)this.controls.flow=false;
        this.edit?.cancel();this.edit?.clearGroup();this.fx?.stop();
      }
      this.toggleAttribute("data-readonly",Boolean(locked));
      this.querySelectorAll(".port").forEach(port=>port.disabled=Boolean(locked));
      if(locked){this.clearContinuation();if(this.pending)this.clearWire();}
      if(locked && ["box","cut"].includes(this.mode))this.setMode("select");
      this.edit?.refresh();if(changed)this.controls?.sync();
    }
    connectedCallback() {
      if (this.world) {
        this.observer.observe(this);
        this.fx?.connect();
        return;
      }
      this.innerHTML = `<div class="surface" tabindex="0" role="region" aria-label="工作流画布">
        <div class="wire-world"><svg class="wires" width="1" height="1" aria-label="节点连线"><g class="connections"></g><g class="insert-preview" hidden><path></path><path></path></g><path class="pending-wire" hidden></path></svg></div>
        <div class="world"><div class="cards"></div></div>
        <svg class="gesture-layer" aria-hidden="true"><rect hidden></rect><path hidden></path></svg>
      </div>
      <div class="wire-context" role="toolbar" aria-label="画布选区操作" hidden></div>
      <div class="canvas-tools" role="toolbar" aria-label="编辑工具">
        <button type="button" data-cmd="select" aria-label="选择和移动节点" title="选择和移动节点">${icon("cursor")}</button>
        <button type="button" data-cmd="box" aria-label="框选节点和连线" title="点选多个对象或拖框选择">${icon("marquee")}</button>
        <button type="button" data-cmd="pan" aria-label="平移画布" title="平移画布">${icon("hand")}</button>
        <button type="button" data-cmd="cut" aria-label="划线剪断" title="划过连线，松手剪断">${icon("scissors")}</button>
        <i class="history-divider"></i><button type="button" data-cmd="undo" aria-label="撤销" title="撤销（⌘/Ctrl Z）">${icon("undo")}</button>
        <button type="button" data-cmd="redo" aria-label="重做" title="重做（⌘/Ctrl Shift Z）">${icon("redo")}</button>
      </div>
      <div class="zoom-dock" role="toolbar" aria-label="画布视图">
        <button type="button" data-cmd="minus" aria-label="缩小画布" title="缩小">${icon("minus")}</button><span class="zoom-value">100%</span>
        <button type="button" data-cmd="plus" aria-label="放大画布" title="放大">${icon("plus")}</button><i></i>
        <button type="button" data-cmd="fit" aria-label="适应画布" title="显示完整流程">${icon("fit")}</button>
        <button type="button" data-cmd="map" aria-label="显示或收起概览图" aria-pressed="false" title="概览图">${icon("flow")}</button>
      </div>
      <details class="wire-options"><summary>连线特效</summary><div><label><input type="checkbox" data-effect="comet">彗尾</label><label><input type="checkbox" data-effect="arc">电弧</label></div></details>
      <button class="map-box" hidden type="button" aria-label="画布概览，点击定位，按回车适应画布" title="点击概览图定位"><canvas width="176" height="86"></canvas></button>
      <div class="wiring-note" hidden>选择要连接的端口 <button type="button" data-cmd="cancel">取消</button></div>`;
      this.surface = this.querySelector(".surface");
      this.world = this.querySelector(".world");
      this.wireWorld=this.querySelector(".wire-world");
      this.cards = this.querySelector(".cards");
      this.wires = this.querySelector(".connections");
      this.draftLine = this.querySelector(".pending-wire");
      if(window.WireEffects)this.fx=new WireEffects.WireEffects(this);
      else this.querySelector(".wire-options").hidden=true;
      this.surface.addEventListener("pointerleave",()=>{
        if(this.gesture||!this.pending)return;
        // 触屏抬指会产生 pointerleave；保留选定的第一个端口，供下一次轻触完成接线。
        if(this.snapPort)this.portElement(this.snapPort)?.classList.remove("matched");
        this.snapPort=this.nearPort=this.wirePointer=null;
        this.draftLine.setAttribute("hidden","");
      });
      this.view = {
        x: 0,
        y: 0,
        k: 1
      };
      this.surface.addEventListener("blur",()=>this.surface.classList.remove("pointer-input"));
      this.pointers = new Map();
      this.setMode("select");
      this.nodeEls = new Map();
      this.edgeEls = new Map();
      if(window.WireEdit&&window.WireLabRenderers)this.edit=new WireEdit(this);
      // 编辑页同步装配扩展，再收集它添加的缩放按钮。重新连接时沿用原有控件。
      if(this.fx&&this.hasAttribute("data-editor"))this.send("editor-ready",{tones});
      this.zoomValues=this.querySelectorAll(".zoom-value");
      this.zoomOut=this.querySelectorAll('[data-cmd="minus"],[data-quick="minus"]');
      this.zoomIn=this.querySelectorAll('[data-cmd="plus"],[data-quick="plus"]');
      if(window.CanvasInstances)this.instances=new CanvasInstances(this);
      this.trace ??= {};
      this.taken ??= new Set();
      for (const [type, fn] of [["pointerdown", this.down], ["pointermove", this.move], ["pointerup", this.up], ["pointercancel", this.cancelPointer]]) {
        this.surface.addEventListener(type, fn.bind(this));
      }
      this.surface.addEventListener("lostpointercapture",event=>{
        if(this.pointers.has(event.pointerId))this.cancelPointer(event);
      });
      this.surface.addEventListener("click", event => {
        if(this.controls?.scene.game.mode)return;
        const remove = event.target.closest(".node-remove");
        if (remove) {
          if (!this.readOnly) this.send("remove-node", {id: remove.closest(".wf-node").dataset.id});
          return;
        }
        if (event.detail !== 0) return;
        const port = event.target.closest(".port"), edge=this.edgeHit(event.target);
        if(edge)this.send("select",{kind:"edge",id:edge.dataset.edge,inspect:true});
        else if (port) this.choosePort(port);else if (event.target.closest(".node-main")) this.send("select", {
          kind: "node",
          id: event.target.closest(".wf-node").dataset.id
        });
      });
      this.surface.addEventListener("keydown", event => {
        const game=this.controls?.scene.game;
        if(game?.mode){
          if(event.key==="Escape"){event.preventDefault();event.stopPropagation();this.controls.scene.stopGame();}
          else if(["Enter"," "].includes(event.key)){event.preventDefault();game.keyboard(this.byId.get(event.target.closest(".wf-node")?.dataset.id));}
          return;
        }
        this.surface.classList.remove("pointer-input");
        const edge = event.target.closest(".edge-hit");
        if (edge && ["Enter", " "].includes(event.key)) {
          event.preventDefault();
          this.send("select", {
            kind: "edge",
            id: edge.dataset.edge,inspect:true
          });
        }
        if (event.key === "Escape"){this.clearWire();this.clearContinuation();}
        if (event.target === this.surface && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) {
          event.preventDefault();
          this.takeViewControl();
          this.send("manual-pan",{});
          this.view.x += {
            ArrowLeft: 50,
            ArrowRight: -50
          }[event.key] || 0;
          this.view.y += {
            ArrowUp: 50,
            ArrowDown: -50
          }[event.key] || 0;
          this.applyView();
        }
      });
      this.surface.addEventListener("wheel", event => {
        if(this.embedded&&!event.ctrlKey&&!event.metaKey)return;
        event.preventDefault();
        if(this.gesture)return;
        const p=this.local(event.clientX,event.clientY);
        if(event.ctrlKey||event.metaKey||!event.shiftKey&&Math.abs(event.deltaY)>Math.abs(event.deltaX)){
          this.zoom(this.view.k*Math.exp(-event.deltaY*.002),p);
        }else{
          this.takeViewControl();
          this.send("manual-pan",{});
          this.view.x-=event.deltaX||event.deltaY;
          this.view.y-=event.shiftKey?0:event.deltaY;
          this.applyView();
        }
      },{passive:false});
      this.surface.addEventListener("dragover", event => {
        if (!this.readOnly && event.dataTransfer.types.includes("application/x-model-node")) {
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
        }
      });
      this.surface.addEventListener("drop", event => {
        const type = event.dataTransfer.getData("application/x-model-node");
        if (!Object.hasOwn(types, type)) return;
        event.preventDefault();
        this.dropNode(type, event.clientX, event.clientY);
      });
      this.addEventListener("click", event => {
        const cmd = event.target.closest("button")?.dataset.cmd;
        if (["select","pan","box","cut"].includes(cmd))this.setMode(cmd);
        if(cmd==="undo"||cmd==="redo")this.send("edit",{action:cmd});
        if(cmd==="map"){
          const map=this.querySelector(".map-box");map.hidden=!map.hidden;
          for(const button of this.querySelectorAll('[data-cmd="map"],[data-quick="map"]'))button.setAttribute("aria-pressed",String(!map.hidden));
          if(!map.hidden)this.drawMap();
        }
        if (cmd === "plus" || cmd === "minus") this.zoom(this.view.k * (cmd === "plus" ? 1.22 : 1 / 1.22));
        if (cmd === "fit") this.fit();
      });
      this.querySelector('[data-cmd="cancel"]').onclick = () => this.clearWire();
      this.querySelector(".map-box").addEventListener("click", event => {
        if (!event.detail || !this.mapView) {
          this.fit();
          return;
        }
        const rect = this.querySelector(".map-box canvas").getBoundingClientRect();
        const m = this.mapView;
        this.centerAt({
          x: ((event.clientX - rect.left) / rect.width * 176 - m.dx) / m.scale,
          y: ((event.clientY - rect.top) / rect.height * 86 - m.dy) / m.scale
        });
      });
      this.observer = new ResizeObserver(() => {
        const w = this.clientWidth,
          h = this.clientHeight;
        this.style.setProperty("--drawer-max",Math.max(55,h-62)+"px");
        if(this.graph && this.wasMobile!==this.mobile){
          this.wasMobile=this.mobile;this.positionCards();this.drawEdges();
        }
        if(this.fitted&&this.graph&&w&&h&&!this.hasAttribute("data-editor")){this.fit();return;}
        if (this.lastSize) {
          this.view.x += (w - this.lastSize.w) / 2;
          this.view.y += (h - this.lastSize.h) / 2;
        }
        this.lastSize = {
          w,
          h
        };
        this.applyView();
        if(w&&h&&this.selection?.kind==="node"&&!this.instances?.owners.has(this.selection.id))this.reveal(this.selection.id);
      });
      this.observer.observe(this);
      if (this.initialGraph) {
        this.setGraph(this.initialGraph);
        this.initialGraph = null;
        this.fit(true);
      }
    }
    disconnectedCallback() {
      this.controls?.scene.dispose();
      this.fx?.disconnect();
      this.observer?.disconnect();
      this.pointers?.clear();
      this.gesture = null;
      this.restoreDrag();
      this.clearWire();
    }
    send(kind, detail) {
      this.dispatchEvent(new CustomEvent("wf-" + kind, {
        detail,
        bubbles: true
      }));
    }
    edgeHit(target) {
      const group=target?.closest(".wire-group");
      return group && this.wires.contains(group) ? group.querySelector(".edge-hit") : null;
    }
    edgeAt(clientX, clientY) {
      return this.edgeHit(document.elementFromPoint(clientX,clientY))?.dataset.edge ?? null;
    }
    insertionEdge(x,y,previous=this.dropTarget){
      if(this.fx?.enabled("insert")===false)return null;
      const hit=this.edgeAt(x,y);
      if(hit)return hit;
      const under=document.elementFromPoint(x,y);
      if(!this.surface.contains(under)||under.closest(".wf-node")||!window.WireLabRenderers)return null;
      // 手在捕捉边界的小幅晃动不应反复取消和重建预览。直接命中另一条线仍立即切换。
      const p=this.fromClient(x,y),radius=(this.fx?.options.insertRadius??32)/this.view.k;
      const release=radius+6/this.view.k;
      let nearest=null,dist=release;
      for(const [id,group] of this.edgeEls){
        if(group.classList.contains("instance-internal"))continue;
        const limit=id===previous?release:radius;
        const path=group.querySelector(".edge-visible");
        if(!WireLabRenderers.overlaps(WireLabRenderers.measurePath(path).bounds,p.x-limit,p.y-limit,p.x+limit,p.y+limit))continue;
        const hit=WireLabRenderers.nearestPoint(path,p);
        if(hit.distance<=limit&&hit.distance<=dist){nearest=id;dist=hit.distance;}
      }
      return nearest;
    }
    previewDrop(type, clientX, clientY) {
      const continuation=this.overContinuation(clientX,clientY);
      this.continuation?.marker.classList.toggle("ready",!!type&&continuation&&this.canContinue(type));
      const id = !continuation && !this.readOnly && FlowKit.canInsertOnEdge(type) ? this.insertionEdge(clientX,clientY) : null;
      if (id !== this.dropTarget) {
        this.edgeEls.get(this.dropTarget)?.classList.remove("drop-target");
        this.edgeEls.get(id)?.classList.add("drop-target");
        this.dropTarget = id;
      }
      const edge=id?this.graph.edges.find(e=>e.id===id):null;
      const guides=this.querySelector(".insert-preview");
      guides.toggleAttribute("hidden",!edge);
      if(edge){
        const pt=this.fromClient(clientX,clientY),w=this.nodeWidth/2,h=this.nodeHeight/2;
        const previewPort=(id,fallback)=>{
          const n=this.byId.get(id),side=dockTowards(n.x+w-pt.x,n.y+h-pt.y,fallback);
          return {side,x:pt.x+(side==="left"?-w:side==="right"?w:0),y:pt.y+(side==="top"?-h:side==="bottom"?h:0)};
        };
        const curve=window.WireLabRenderers?.curve||pathBetween;
        const points=edge.points||[],index=this.fx?.segmentAt(edge,pt)||0;
        const shape=anchors=>anchors.slice(1).map((p,i)=>{
          const d=curve(anchors[i],p,this.mobile);return i?d.replace(/^M/,"L"):d;
        }).join(" ");
        guides.firstElementChild.setAttribute("d",shape([this.point(edge.from,"out",edge.port),...points.slice(0,index),previewPort(edge.from,"left")]));
        guides.lastElementChild.setAttribute("d",shape([previewPort(edge.to,"right"),...points.slice(index),this.point(edge.to,"in","input")]));
      }
      return edge;
    }
    dropNode(type, clientX, clientY, expectedEdge) {
      if (this.readOnly || !Object.hasOwn(types,type)) return;
      if(this.overContinuation(clientX,clientY)){
        if(this.canContinue(type)){
          const {point,origin}=this.continuation;
          this.clearContinuation();
          this.send("add",{type,origin,x:point.x-this.nodeWidth/2,y:point.y-this.nodeHeight/2});
        }
        return;
      }
      const edgeId = this.fx?.enabled("insert")===false?null:expectedEdge ? this.insertionEdge(clientX,clientY,expectedEdge.id) : this.edgeAt(clientX,clientY);
      if (expectedEdge && edgeId !== expectedEdge.id) return;
      if (edgeId) {
        const target=this.graph.edges.find(edge=>edge.id===edgeId);
        if(!expectedEdge || !target || !FlowKit.canInsertOnEdge(type))return;
        if(target.from!==expectedEdge.from||target.to!==expectedEdge.to||target.port!==expectedEdge.port)return;
      }
      const p = this.fromClient(clientX,clientY);
      const segment=edgeId&&this.fx?.segmentAt(this.graph.edges.find(e=>e.id===edgeId),p);
      this.send("add", {type, edgeId, segment, x: Math.round(p.x-this.nodeWidth/2), y: Math.round(p.y-this.nodeHeight/2)});
    }
    setMode(mode) {
      if((mode==="box"||mode==="cut") && (this.readOnly||!this.hasAttribute("data-editor")))return;
      this.controls?.scene.stopGame();this.clearContinuation();this.edit?.cancel();
      this.mode = mode;
      this.dataset.mode = mode;
      this.querySelectorAll('.canvas-tools [data-cmd]:not([data-cmd="undo"]):not([data-cmd="redo"])').forEach(el => el.setAttribute("aria-pressed", String(el.dataset.cmd === mode)));
      if(mode!=="select")this.clearWire();
      this.edit?.refresh();
    }
    local(x, y) {
      const r = this.surface.getBoundingClientRect();
      return {
        x: x - r.left,
        y: y - r.top
      };
    }
    toWorld(p) {
      return {
        x: (p.x - this.view.x) / this.view.k,
        y: (p.y - this.view.y) / this.view.k
      };
    }
    fromClient(x, y) {
      return this.toWorld(this.local(x, y));
    }
    centerPoint() {
      return this.toWorld({
        x: this.clientWidth / 2,
        y: this.clientHeight / 2
      });
    }
    // 新的视图操作接管镜头，避免上一段飞行动画在下一帧改回旧目标。
    takeViewControl() {
      this.controls?.scene.stopFlight();
      this.fitted=false;
    }
    centerAt(p) {
      this.takeViewControl();
      this.view.x = this.clientWidth / 2 - p.x * this.view.k;
      this.view.y = this.clientHeight / 2 - p.y * this.view.k;
      this.applyView();
    }
    zoom(k, p = {
      x: this.clientWidth / 2,
      y: this.clientHeight / 2
    }) {
      this.takeViewControl();
      const world = this.toWorld(p);
      const min=this.minZoom;
      this.view.k = k <= min + Number.EPSILON ? min : Math.min(k,2.7);
      this.view.x = p.x - world.x * this.view.k;
      this.view.y = p.y - world.y * this.view.k;
      this.applyView();
    }
    bounds() {
      const ns = this.graph?.nodes.filter(n=>!this.instances?.owners.has(n.id)) || [];
      const points=this.graph?.edges.filter(e=>!this.edgeEls.get(e.id)?.classList.contains("instance-internal")).flatMap(e=>e.points||[])||[];
      if (!ns.length) return {
        left: 0,
        top: 0,
        right: this.nodeWidth,
        bottom: this.nodeHeight
      };
      return {
        left: Math.min(...ns.map(n => n.x),...points.map(p=>p.x)),
        top: Math.min(...ns.map(n => n.y),...points.map(p=>p.y)),
        right: Math.max(...ns.map(n => n.x + this.nodeWidth),...points.map(p=>p.x)),
        bottom: Math.max(...ns.map(n => n.y + this.nodeHeight),...points.map(p=>p.y))
      };
    }
    fit(initial = false) {
      if (!this.graph || !this.clientWidth) return;
      this.lastSize = {
        w: this.clientWidth,
        h: this.clientHeight
      };
      if (initial && this.clientWidth < 560) {
        this.takeViewControl();
        const n = this.graph.nodes.find(n => n.type === "start");
        this.view = {
          x: 26 - n.x * .88,
          y: this.clientHeight * .42 - (n.y + this.nodeHeight / 2) * .88,
          k: .88
        };
        this.applyView();
        return;
      }
      const b = this.bounds();
      const padX = this.clientWidth < 560 ? 28 : 68,
        padY = 125;
      // 编辑器和嵌入日志都允许缩至完整图幅，手动缩放沿用适配后的下限。
      this.fitScale = Math.max(.01,Math.min((this.clientWidth - padX) / (b.right - b.left), (this.clientHeight - padY) / (b.bottom - b.top), 1.12));
      this.view.k = this.fitScale;
      if(initial&&this.hasAttribute("data-editor")&&this.view.k<.89&&this.graph.nodes.length>8){
        const target=this.graph.nodes.find(n=>n.config?.agentRole==="answer")||this.graph.nodes.find(n=>n.type==="start");
        if(target){this.focusNode(target.id);return;}
      }
      this.centerAt({
        x: (b.left + b.right) / 2,
        y: (b.top + b.bottom) / 2
      });
      this.fitted=true;
    }
    focusNode(id,visibleHeight=this.clientHeight,rightLimit=this.clientWidth){
      this.instances?.reveal(id);
      const n=this.byId.get(id);if(!n)return;
      this.takeViewControl();
      const w=Math.max(80,Math.min(rightLimit,this.clientWidth)),h=Math.max(80,Math.min(visibleHeight,this.clientHeight));
      const k=clamp(Math.min(1,(w-24)/this.nodeWidth,(h-22)/this.nodeHeight),.3,1);
      this.view={x:w/2-(n.x+this.nodeWidth/2)*k,y:h/2-(n.y+this.nodeHeight/2)*k,k};
      this.lastSize={w:this.clientWidth,h:this.clientHeight};this.applyView();
    }
    reveal(id, visibleHeight = this.clientHeight) {
      const n = this.byId.get(id);
      if (!n) return;
      const x = n.x * this.view.k + this.view.x,
        y = n.y * this.view.k + this.view.y;
      if (x < 12 || x + this.nodeWidth * this.view.k > this.clientWidth - 12 || y < 10 || y + this.nodeHeight * this.view.k > visibleHeight - 24) {
        this.controls?.scene.stopFlight();
        this.lastSize = {
          w: this.clientWidth,
          h: this.clientHeight
        };
        this.view.x = this.clientWidth / 2 - (n.x + this.nodeWidth / 2) * this.view.k;
        this.view.y = visibleHeight / 2 - (n.y + this.nodeHeight / 2) * this.view.k;
        this.applyView();
      }
    }
    applyView() {
      const {
        x,
        y,
        k
      } = this.view;
      this.world.style.transform = this.wireWorld.style.transform = `translate(${x}px,${y}px) scale(${k})`;
      this.fx?.schedule();this.edit?.paintHandles();this.controls?.scene.transform();this.positionContinuation();
      this.surface.style.backgroundPosition = `${x}px ${y}px`;
      this.surface.style.backgroundSize = `${21 * k}px ${21 * k}px`;
      for(const output of this.zoomValues)output.textContent=Math.round(k*100)+"%";
      for(const button of this.zoomOut)button.disabled=k<=this.minZoom;
      for(const button of this.zoomIn)button.disabled=k>=2.7;
      this.drawMap();
    }
    setGraph(graph) {
      if (!this.world) {
        this.initialGraph = graph;
        return;
      }
      this.clearWire();this.clearContinuation();
      this.transient = null;this.pausedEdge=null;
      this.graph = graph;
      this.byId = new Map(graph.nodes.map(n => [n.id, n]));
      this.nodeEls.clear();
      this.edgeEls.clear();
      this.dropTarget = null;
      this.querySelector(".insert-preview").setAttribute("hidden","");
      this.cards.replaceChildren();
      this.wires.replaceChildren();
      const connected=new Set(graph.edges.flatMap(e=>[e.from,e.to]));
      this.docks=this.portDocks(graph);
      for (const n of graph.nodes) {
        const type = types[n.type],
          box = document.createElement("article");
        box.className = "wf-node";
        box.dataset.id = n.id;
        box.dataset.type = n.type;
        box.dataset.color = type.color;
        box.style.transform = `translate(${n.x}px,${n.y}px)`;
        box.dataset.tone=tones[n.type]||"teal";
        box.dataset.free=String(!connected.has(n.id));
        const main = document.createElement("button");
        main.type = "button";
        main.className = "node-main";
        main.setAttribute("aria-label", "配置 " + n.name);
        const head = document.createElement("span");
        head.className = "node-head";
        const chip = document.createElement("span");
        chip.className = "node-icon";
        chip.innerHTML = icon(n.type);
        const titles = document.createElement("span");
        titles.className = "node-titles";
        const title = document.createElement("strong");
        title.textContent = n.name;
        const label = document.createElement("small");
        label.textContent = !connected.has(n.id) && n.type!=="start" ? type.title+" · 待接入" :
          n.name===type.title ? summary(n)||type.title : type.title;
        titles.append(title, label);
        head.append(chip, titles);

        const state = document.createElement("span");
        state.className = "node-status";
        main.title=[n.name,type.title,summary(n)].filter(Boolean).join(" · ");
        main.append(head, state);
        box.append(main);
        if (n.type !== "start") {
          const remove = document.createElement("button");
          remove.type = "button";
          remove.className = "node-remove";
          remove.innerHTML = icon("close");
          remove.title = "删除「" + n.name + "」";
          remove.setAttribute("aria-label", remove.title);
          box.append(remove, this.portButton(n, "in", "input", "输入"));
        }
        ports(n.type).forEach(p => box.append(this.portButton(n, "out", p.id, p.label)));
        this.nodeEls.set(n.id, box);
        this.cards.append(box);
      }
      for (const edge of graph.edges) {
        const group = document.createElementNS(ns, "g");
        group.setAttribute("class", "wire-group");
        const path = document.createElementNS(ns, "path");
        path.setAttribute("class", "edge-visible");
        const hit = document.createElementNS(ns, "path");
        hit.setAttribute("class", "edge-hit");
        hit.dataset.edge = edge.id;
        hit.setAttribute("tabindex", "0");
        hit.setAttribute("role", "button");
        hit.setAttribute("aria-label", `连线 ${this.byId.get(edge.from).name} ${ports(this.byId.get(edge.from).type).find(p => p.id === edge.port).label} 到 ${this.byId.get(edge.to).name}`);
        group.dataset.tone=edge.port==="no"?"violet":(tones[this.byId.get(edge.from).type]||"teal");
        const halo=document.createElementNS(ns,"path");halo.setAttribute("class","edge-halo");
        group.append(halo,path);
        group.append(hit);
        if(edge.route){
          this.uid ||= "canvas-"+crypto.randomUUID();path.id=this.uid+"-route-"+edge.id;
          const text=document.createElementNS(ns,"text"),onPath=document.createElementNS(ns,"textPath");
          onPath.setAttribute("href","#"+path.id);onPath.setAttribute("startOffset","18%");
          const priority=edge.route.priority!=null?" · 优先级 "+edge.route.priority:"";
          onPath.textContent=EdgeRoutes.title(edge.route)+priority;text.setAttribute("class","route-caption");text.setAttribute("aria-hidden","true");
          text.setAttribute("dy","-7");text.append(onPath);group.append(text);
          hit.setAttribute("aria-label",hit.getAttribute("aria-label")+" · "+onPath.textContent);
        }
        if(edge.breakpoint){
          const dot=document.createElementNS(ns,"circle");
          dot.setAttribute("class","break-dot");dot.setAttribute("r","4.5");group.append(dot);group.breakMark=dot;
          hit.setAttribute("aria-description","已设连线断点");
        }
        this.wires.append(group);
        this.edgeEls.set(edge.id, group);
      }
      this.positionCards();
      this.instances?.reset();
      this.controls?.graphChanged();
      this.edit?.graphChanged();
      this.fx?.graphChanged();
      this.drawEdges();
      this.mark();
      this.drawMap();
    }
    portDocks(graph){
      const result=new Map(),links=new Map();
      const key=(id,port)=>id+"/"+port;
      const add=(id,port,other)=>{
        const k=key(id,port);
        if(!links.has(k))links.set(k,[]);
        links.get(k).push(this.byId.get(other));
      };
      for(const e of graph.edges){add(e.from,e.port,e.to);add(e.to,"input",e.from);}
      for(const n of graph.nodes){
        const sides=new Map();
        const slots=ports(n.type).map(p=>p.id);
        if(n.type!=="start")slots.unshift("input");
        for(const port of slots){
          const k=key(n.id,port),adj=links.get(k)||[];
          const dx=adj.reduce((sum,o)=>sum+o.x-n.x,0),dy=adj.reduce((sum,o)=>sum+o.y-n.y,0);
          const side=dockTowards(dx,dy,port==="input"?"left":"right");
          if(!sides.has(side))sides.set(side,[]);
          sides.get(side).push(k);
        }
        for(const [side,keys] of sides)keys.forEach((k,i)=>result.set(k,{side,slot:(i+1)/(keys.length+1)}));
      }
      return result;
    }
    portOffset(id,port){
      const {side,slot}=this.docks.get(id+"/"+port);
      const horizontal=side==="left"||side==="right";
      return {side,x:horizontal?(side==="left"?0:this.nodeWidth):this.nodeWidth*slot,
        y:horizontal?this.nodeHeight*slot:(side==="top"?0:this.nodeHeight)};
    }
    positionCards(){
      for(const [id,box] of this.nodeEls){
        box.style.width=this.nodeWidth+"px";box.style.height=this.nodeHeight+"px";
        for(const port of box.querySelectorAll(".port")){
          const pos=this.portOffset(id,port.dataset.port);
          port.dataset.dock=pos.side;port.style.left=pos.x+"px";port.style.top=pos.y+"px";
        }
      }
    }
    portButton(n, kind, port, label) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "port " + kind;
      btn.dataset.port = port;
      btn.dataset.kind = kind;
      btn.dataset.node = n.id;
      btn.setAttribute("aria-label", `${n.name} · ${label}端口`);
      btn.title = `${n.name} · ${label}端口`;

      if (n.type === "branch" && kind === "out") {
        const tag = document.createElement("span");
        tag.className = "port-label";
        tag.textContent = label;
        btn.append(tag);
      }
      return btn;
    }
    displayedNode(node){
      const p=this.transient?.id===node.id?this.transient:this.edit?.positions.get(node.id)||node;
      return this.controls?.scene.game.display(node.id,p)||p;
    }
    point(node, kind, port) {
      node=this.instances?.owners.get(node)||node;
      const origin=this.displayedNode(this.byId.get(node));
      const offset=this.portOffset(node,port);
      return {x:origin.x+offset.x,y:origin.y+offset.y,side:offset.side};
    }
    dragEdges(){
      if(this.fx){this.fx.geometryDirty=true;this.fx.schedule();}else this.drawEdges();
    }
    edgePoints(edge){
      if(this.edit?.previewPoints?.id===edge.id)return this.edit.previewPoints.points;
      if(edge.points?.length||!edge.route)return edge.points||[];
      const peers=this.graph.edges.filter(e=>e.route&&e.from===edge.from&&e.to===edge.to&&e.port===edge.port);
      if(peers.length<2)return [];
      const a=this.point(edge.from,"out",edge.port),z=this.point(edge.to,"in","input");
      const lane=peers.findIndex(p=>p.id===edge.id)-(peers.length-1)/2;
      return [{x:(a.x+z.x)/2,y:(a.y+z.y)/2+lane*68}];
    }
    drawEdges() {
      if(!this.graph)return;
      if(this.fx){this.fx.geometry();this.fx.schedule();return;}
      for (const edge of this.graph.edges) {
        const ends=[this.point(edge.from,"out",edge.port),...this.edgePoints(edge),this.point(edge.to,"in","input")];
        const path=ends.slice(1).map((p,i)=>{
          const d=pathBetween(ends[i],p);return i?d.replace(/^M/,"L"):d;
        }).join(" ");
        const group=this.edgeEls.get(edge.id);
        for(const child of group.querySelectorAll("path"))child.setAttribute("d",path);
        if(group.breakMark){
          const body=group.querySelector(".edge-visible"),mid=body.getPointAtLength(body.getTotalLength()/2);
          group.breakMark.setAttribute("cx",mid.x);group.breakMark.setAttribute("cy",mid.y);
        }
      }
    }
    setSelection(s) {
      this.selection = s;
      if(s?.kind)this.edit?.clearGroup();
      this.mark();
    }
    setBreakpoint(id){
      if(this.pausedEdge!==id)this.edgeEls?.get(this.pausedEdge)?.classList.remove("break-hit");
      this.pausedEdge=id;this.edgeEls?.get(id)?.classList.add("break-hit");
    }
    setTrace(records, taken, current = new Set(), observing = this.readOnly) {
      this.fx?.schedule();
      this.trace = records;
      this.taken = taken;
      this.current = current;
      const changed=this.hasAttribute("data-observing")!==observing;
      this.toggleAttribute("data-observing",observing);
      if(changed)this.controls?.sync();
      this.mark();
    }
    mark() {
      if (!this.nodeEls) return;
      this.nodeEls.forEach((el, id) => {
        const state = this.trace[id]?.state || "";
        el.dataset.state = state;
        el.classList.toggle("selected", this.selection?.kind === "node" && this.selection.id === id);
        el.querySelector(".node-status").textContent = labels[state] || "";
      });
      this.edgeEls.forEach((el, id) => {
        el.classList.toggle("selected", this.selection?.kind === "edge" && this.selection.id === id);
        el.classList.toggle("taken", this.taken.has(id));
        el.classList.toggle("current-edge", this.current?.has(id) || false);
      });
      this.instances?.status();
      this.edit?.refresh();this.controls?.scene.scheduleOverlay();
    }
    drawMap() {
      if(this.querySelector(".map-box").hidden)return;
      if (!this.graph) return;
      const canvas = this.querySelector(".map-box canvas");
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const b = this.bounds();
      const k = Math.min(156 / Math.max(300, b.right - b.left), 67 / Math.max(160, b.bottom - b.top));
      const dx = (176 - (b.right - b.left) * k) / 2 - b.left * k,
        dy = (86 - (b.bottom - b.top) * k) / 2 - b.top * k;
      this.mapView = {
        dx,
        dy,
        scale: k
      };
      ctx.clearRect(0, 0, 176, 86);
      ctx.strokeStyle = "#8f9bab";
      ctx.lineWidth = .8;
      this.graph.edges.forEach(e => {
        if(this.edgeEls.get(e.id)?.classList.contains("instance-internal"))return;
        const a = this.point(e.from, "out", e.port),
          b = this.point(e.to, "in", "input");
        ctx.beginPath();
        ctx.moveTo(dx + a.x * k, dy + a.y * k);
        for(const p of [...this.edgePoints(e),b])ctx.lineTo(dx+p.x*k,dy+p.y*k);
        ctx.stroke();
      });
      this.graph.nodes.forEach(n => {
        const el = this.nodeEls.get(n.id);
        if(el?.hidden)return;
        ctx.fillStyle = el ? getComputedStyle(el.querySelector(".node-icon")).color : "#888";
        ctx.fillRect(dx + n.x * k, dy + n.y * k, this.nodeWidth * k, Math.max(3, this.nodeHeight * k));
      });
      const a = this.toWorld({
          x: 0,
          y: 0
        }),
        z = this.toWorld({
          x: this.clientWidth,
          y: this.clientHeight
        });
      ctx.strokeStyle = "#7264d9";
      ctx.fillStyle = "rgba(114,100,217,.06)";
      const x = clamp(dx + a.x * k, 2, 174),
        y = clamp(dy + a.y * k, 2, 84),
        w = clamp(dx + z.x * k, 2, 174) - x,
        h = clamp(dy + z.y * k, 2, 84) - y;
      ctx.fillRect(x, y, w, h);
      ctx.strokeRect(x, y, w, h);
    }
    portElement(p){
      return this.nodeEls.get(p.node)?.querySelector('.port[data-port="'+CSS.escape(p.port)+'"]');
    }
    startWire(origin,replacing=null){
      this.clearWire();
      this.pending=origin;this.replacing=replacing;
      this.dataset.wiring=origin.kind;
      this.portElement(origin)?.classList.add("origin");
      this.edgeEls.get(replacing)?.classList.add("rewiring");
      // 只把不会引入环路或重复边的端口列入吸附候选。保存时仍由整图校验。
      const edges=this.graph.edges.filter(e=>e.id!==replacing),blocked=new Set([origin.node]),queue=[origin.node];
      for(let i=0;i<queue.length;i++)for(const e of edges){
        const [a,z]=origin.kind==="out"?[e.to,e.from]:[e.from,e.to];
        if(a===queue[i]&&!blocked.has(z)){blocked.add(z);queue.push(z);}
      }
      this.candidates=[];
      for(const n of this.graph.nodes){
        if(blocked.has(n.id))continue;
        const targets=origin.kind==="in"?ports(n.type).map(p=>p.id):n.type==="start"?[]:["input"];
        for(const port of targets){
          const target={node:n.id,port,kind:origin.kind==="in"?"out":"in"};
          const [from,to]=origin.kind==="out"?[origin,target]:[target,origin];
          if(!edges.some(e=>e.from===from.node&&e.port===from.port&&e.to===to.node))this.candidates.push(target);
        }
      }
      this.wireHint(replacing?"选择新端口改接，Esc 取消":"拖向高亮端口，或点选另一端");
      this.edit?.refresh();
    }
    wireHint(text){
      const note=this.querySelector(".wiring-note");
      note.firstChild.textContent=text+" ";note.hidden=false;
    }
    choosePort(btn){
      if(this.readOnly)return false;
      const p={node:btn.dataset.node,kind:btn.dataset.kind,port:btn.dataset.port};
      if(!this.pending){this.startWire(p);return false;}
      if(this.pending.node===p.node&&this.pending.port===p.port){this.clearWire();return true;}
      const match=this.candidates.find(t=>t.node===p.node&&t.port===p.port);
      if(!match){this.wireHint("此端口不可连接，请选择兼容端口");return true;}
      const [from,to]=p.kind==="out"?[p,this.pending]:[this.pending,p],edgeId=this.replacing;
      this.clearWire();
      this.send(edgeId?"reconnect":"connect",{...(edgeId?{edgeId}:{}),from:from.node,port:from.port,to:to.node});
      return true;
    }
    wireTo(pos){
      if(!this.pending)return;
      const p=this.pending, start=this.point(p.node,p.kind,p.port);
      const o=this.fx?.options,magnet=this.fx?.enabled("snap")!==false&&o?.snapKind!=="node";
      const radius=magnet?(o?.radius??44):(this.gesture?.pointerType==="touch"?20:9);
      let best=null,distance=Math.max(105,radius+40);
      for(const target of this.candidates){
        const t=this.point(target.node,target.kind,target.port);
        const gap=Math.hypot(pos.x-t.x,pos.y-t.y)*this.view.k;
        if(gap<distance){distance=gap;best=target;}
      }
      const limit=magnet&&this.snapPort&&best===this.snapPort?radius+6:radius;
      if(this.snapPort)this.portElement(this.snapPort)?.classList.remove("matched");
      this.nearPort=best;this.snapPort=distance<=limit?best:null;this.wirePointer=pos;
      const screen=this.surface.getBoundingClientRect();
      const hovered=document.elementFromPoint(screen.left+this.view.x+pos.x*this.view.k,screen.top+this.view.y+pos.y*this.view.k)?.closest(".port");
      const invalid=hovered&&this.cards.contains(hovered)&&!this.candidates.some(t=>t.node===hovered.dataset.node&&t.port===hovered.dataset.port);
      if(invalid)this.nearPort=this.snapPort=null;
      let end=pos;
      if(this.snapPort){
        const target=this.snapPort;
        this.portElement(target)?.classList.add("matched");end=this.point(target.node,target.kind,target.port);
        this.wireHint("松开连接 · "+this.byId.get(target.node).name);
      }else this.wireHint(invalid?"此端口不可连接，请选择兼容端口":this.replacing?"选择新端口改接，Esc 取消":"拖向高亮端口，或点选另一端");
      this.draftLine.classList.toggle("invalid",Boolean(invalid));
      const [a,z]=p.kind==="out"?[start,end]:[end,start];
      this.draftLine.removeAttribute("hidden");
      const knots=this.graph.edges.find(edge=>edge.id===this.replacing)?.points||[];
      const anchors=[a,...knots,z],curve=window.WireLabRenderers?.curve||pathBetween;
      this.draftLine.setAttribute("d",anchors.slice(1).map((p,i)=>{
        const d=curve(anchors[i],p,this.mobile);return i?d.replace(/^M/,"L"):d;
      }).join(" "));
      if(this.gesture?.moved && Math.hypot(start.x-pos.x,start.y-pos.y)>3)this.fx?.hold([this.draftLine],p.kind==="in");
      this.fx?.schedule();
    }
    clearWire(){
      if(this.pending)this.fx?.release();
      this.edgeEls?.get(this.replacing)?.classList.remove("rewiring");
      this.pending=this.snapPort=this.nearPort=this.wirePointer=this.replacing=null;this.candidates=[];
      delete this.dataset.wiring;
      this.querySelectorAll(".port.origin,.port.matched").forEach(port=>port.classList.remove("origin","matched"));
      this.draftLine?.setAttribute("hidden","");
      const note=this.querySelector(".wiring-note");if(note)note.hidden=true;
      this.edit?.refresh();
    }
    down(e) {
      if(e.target.closest(".node-remove,.edge-plus,.continue-marker,.instance-toggle"))return;
      this.clearContinuation();
      this.controls?.scene.stopFlight();
      this.surface.classList.add("pointer-input");
      if (e.button !== 0 && e.button !== 1) return;
      const p = this.local(e.clientX, e.clientY);
      this.pointers.set(e.pointerId, p);
      if (this.pointers.size === 2) {
        const [a, b] = [...this.pointers.values()],
          mid = {
            x: (a.x + b.x) / 2,
            y: (a.y + b.y) / 2
          };
        this.controls?.scene.game.cancel();this.restoreDrag();
        this.edit?.cancel();
        this.clearWire();
        this.gesture = {
          kind: "pinch",
          distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
          k: this.view.k,
          anchor: this.toWorld(mid)
        };
        this.surface.setPointerCapture(e.pointerId);
        return;
      }
      const port = e.target.closest(".port"),
        node = e.target.closest(".wf-node"),
        edge = this.edgeHit(e.target);
      const game=this.controls?.scene.game;
      if(game?.mode&&e.button===0&&!this.readOnly){
        this.gesture={kind:"game",id:e.pointerId,p,moved:false};
        this.surface.focus({preventScroll:true});this.surface.setPointerCapture(e.pointerId);e.preventDefault();
        game.down(this.toWorld(p),node&&this.byId.get(node.dataset.id));return;
      }
      if(e.pointerType==="touch"&&this.controls&&this.controls.scene.lens!=="off"){
        this.gesture={kind:"lens",id:e.pointerId,p,moved:false};this.controls.scene.pointer=p;
        this.controls.scene.scheduleOverlay();this.surface.setPointerCapture(e.pointerId);e.preventDefault();return;
      }
      if(this.edit?.down(e,p))return;
      if(this.edit?.hasGroup){this.edit.clearGroup();this.edit.refresh();}
      let g = {
        p,
        pointerType:e.pointerType,
        id: e.pointerId,
        moved: false
      };
      if (this.mode === "pan" || e.button === 1) Object.assign(g, {
        kind: "pan",
        v: {
          ...this.view
        }
      });else if (port && !this.readOnly) {
        if(!this.pending && port.classList.contains("edit-end")){
          this.edit.arm(this.selection.id,port.dataset.kind==="out"?"source":"target");g.kind="wire";
        }else if (this.choosePort(port)) g.kind = "complete";else g.kind = "wire";
      } else if (node) {
        this.clearWire();
        const n = this.byId.get(node.dataset.id);
        if(this.edit?.enabled){this.setSelection({kind:"node",id:n.id});node.classList.add("dragging");}
        Object.assign(g, {
          kind: "node",
          node: n,
          origin: {
            x: n.x,
            y: n.y
          }
        });
      } else if (edge) {
        this.clearWire();
        if(this.edit?.enabled)this.setSelection({kind:"edge",id:edge.dataset.edge});
        Object.assign(g, {
          kind: "edge",
          edge: edge.dataset.edge
        });
      } else {
        this.clearWire();
        Object.assign(g, {
          kind: "pan",
          v: {
            ...this.view
          }
        });
      }
      this.gesture = g;
      this.surface.focus({preventScroll:true});this.surface.setPointerCapture(e.pointerId);e.preventDefault();
    }
    move(e) {
      const p = this.local(e.clientX, e.clientY);
      if (this.pointers.has(e.pointerId)) this.pointers.set(e.pointerId, p);
      const g = this.gesture;
      if (!g) {
        if (this.pending) this.wireTo(this.toWorld(p));
        return;
      }
      if (g.kind === "pinch") {
        if (this.pointers.size < 2) return;
        const [a, b] = [...this.pointers.values()];
        this.fitted=false;
        this.view.k = clamp(g.k * Math.hypot(a.x - b.x, a.y - b.y) / g.distance, this.minZoom, 2.7);
        this.view.x = (a.x + b.x) / 2 - g.anchor.x * this.view.k;
        this.view.y = (a.y + b.y) / 2 - g.anchor.y * this.view.k;
        this.applyView();
        return;
      }
      if (g.id !== e.pointerId) return;
      if(g.kind==="lens"){this.controls.scene.pointer=p;this.controls.scene.scheduleOverlay();return;}
      const dx = p.x - g.p.x,
        dy = p.y - g.p.y;
      g.moved ||= Math.hypot(dx, dy) > 3;
      if (!g.moved) return;
      if(g.kind==="game"){
        const under=document.elementFromPoint(e.clientX,e.clientY)?.closest(".wf-node");
        this.controls.scene.game.move(this.toWorld(p),under&&this.cards.contains(under)?under.dataset.id:null);return;
      }
      if(this.edit?.move(g,p))return;
      if (g.kind === "node" && !this.readOnly) {
        this.transient = {
          id: g.node.id,
          x: g.origin.x + dx / this.view.k,
          y: g.origin.y + dy / this.view.k
        };
        this.nodeEls.get(g.node.id).classList.add("dragging");
        this.nodeEls.get(g.node.id).style.transform = `translate(${this.transient.x}px,${this.transient.y}px)`;
        this.previewNearby(g);this.dragEdges();
        g.paths??=this.graph.edges.filter(edge=>edge.from===g.node.id||edge.to===g.node.id)
          .map(edge=>this.edgeEls.get(edge.id).querySelector(".edge-visible"));
        this.fx?.hold(g.paths);
      } else if (g.kind === "pan") {
        if(!g.followPaused){this.send("manual-pan",{});g.followPaused=true;}
        this.fitted=false;
        this.view.x = g.v.x + dx;
        this.view.y = g.v.y + dy;
        this.applyView();
      } else if (g.kind === "wire") this.wireTo(this.toWorld(p));
    }
    up(e) {
      const g = this.gesture;
      if(g && g.kind!=="pinch" && g.id===e.pointerId)this.move(e);
      this.pointers.delete(e.pointerId);
      if (!g) return;
      if (g.kind === "pinch") {
        const first = this.pointers.entries().next().value;
        this.gesture = first ? {
          id: first[0],
          p: first[1],
          kind: "pan",
          v: {
            ...this.view
          },
          moved: true
        } : null;
        return;
      }
      if (g.id !== e.pointerId) return;
      this.fx?.release();
      this.gesture = null;
      if(g.kind==="lens"){this.controls.scene.scheduleOverlay();return;}
      if(g.kind==="game"){this.controls.scene.game.up(this.toWorld(this.local(e.clientX,e.clientY)),g.moved);return;}
      if(g.moved&&["node","group-move","cut","knot"].includes(g.kind)&&
        !this.surface.contains(document.elementFromPoint(e.clientX,e.clientY))){
        this.edit?.cancel();this.restoreDrag();return;
      }
      if(this.edit?.up(g))return;
      if (g.kind === "node") {
        this.nodeEls.get(g.node.id)?.classList.remove("dragging");
        if (this.transient) {
          const final = this.transient;
          this.transient = null;
          this.clearNearby();this.send("move", {...final,link:g.nearby});
        } else this.send("select", {
          kind: "node",
          id: g.node.id
        });
      } else if (g.kind === "edge" && !g.moved) {
        this.send("select", {kind:"edge",id:g.edge});
        this.fx?.pulse(this.edgeEls.get(g.edge)?.querySelector(".edge-visible"));
        this.edit?.edgeTapped(g.edge,e);
      } else if (g.kind === "wire" && g.moved) {
        if(!this.surface.contains(document.elementFromPoint(e.clientX,e.clientY))){this.clearWire();return;}
        this.wireTo(this.fromClient(e.clientX,e.clientY));
        const hovered=document.elementFromPoint(e.clientX,e.clientY)?.closest(".port");
        const target=hovered&&this.cards.contains(hovered)?hovered:this.snapPort&&this.portElement(this.snapPort);
        if(target && target.dataset.kind!==this.pending?.kind)this.choosePort(target);
        else{
          const edgeId=this.replacing,origin=this.pending,under=document.elementFromPoint(e.clientX,e.clientY);
          const blank=under&&this.surface.contains(under)&&!this.edgeHit(under)&&!under.closest(".wf-node,.edit-knob,.edge-plus");
          this.clearWire();
          if(blank&&!edgeId&&origin&&this.controls)this.offerContinuation(origin,this.fromClient(e.clientX,e.clientY));
          if(blank&&edgeId&&this.fx?.options.arcDrop&&this.fx.options.arc)
            this.send("edit",{action:"delete",nodes:[],edges:[edgeId]});
        }
      } else if (g.kind === "pan" && !g.moved && this.mode !== "pan") this.send("select", {
        kind: null
      });
    }
    offerContinuation(origin,point){
      this.clearContinuation();
      const marker=document.createElement("div");marker.className="continue-marker";
      const hint=document.createElement("span");
      hint.textContent=origin.kind==="in"?"拖入单出口节点续接":"从节点库拖入续接";
      const cancel=document.createElement("button");cancel.type="button";cancel.textContent="×";cancel.setAttribute("aria-label","取消续接");
      cancel.onclick=()=>this.clearContinuation();marker.append(hint,cancel);this.surface.append(marker);
      const path=document.createElementNS(ns,"path");path.setAttribute("class","pending-wire");this.wires.after(path);
      this.continuation={origin,point,marker,path};this.positionContinuation();
    }
    clearContinuation(){
      this.continuation?.marker.remove();this.continuation?.path.remove();this.continuation=null;
    }
    positionContinuation(){
      if(!this.continuation)return;
      const {origin,point,marker,path}=this.continuation,v=this.view;
      const endpoint=this.point(origin.node,origin.kind,origin.port);
      const [a,z]=origin.kind==="out"?[endpoint,point]:[point,endpoint];
      path.setAttribute("d",WireLabRenderers.curve(a,z,this.mobile));
      marker.style.left=(v.x+point.x*v.k)+"px";marker.style.top=(v.y+point.y*v.k)+"px";
    }
    overContinuation(x,y){
      if(!this.continuation)return false;
      const box=this.continuation.marker.getBoundingClientRect();
      return x>=box.left-5&&x<=box.right+5&&y>=box.top-5&&y<=box.bottom+5;
    }
    canContinue(type){
      return !!type&&Object.hasOwn(types,type)&&type!=="start"&&(this.continuation.origin.kind==="out"||ports(type).length===1);
    }
    clearNearby(){
      this.querySelectorAll(".near-link").forEach(p=>p.classList.remove("near-link"));
      this.nearPreview?.remove();this.nearPreview=null;
    }
    previewNearby(g){
      const o=this.fx?.options,n=g.node;
      if(!this.fx?.enabled("snap")||o.snapKind!=="node"||this.nodeEls.get(n.id).dataset.free!=="true"||["start","end"].includes(n.type))return;
      let nearest=null,gap=o.nearRadius+6;
      for(const other of this.graph.nodes){
        if(other===n)continue;
        for(const [source,target] of [[n,other],[other,n]]){
          if(target.type==="start")continue;
          for(const out of ports(source.type)){
            const a=this.point(source.id,"out",out.id),z=this.point(target.id,"in","input");
            const d=Math.hypot(a.x-z.x,a.y-z.y)*this.view.k;
            const retained=g.nearby?.from===source.id&&g.nearby.to===target.id&&g.nearby.port===out.id;
            if(d<=gap&&d<=o.nearRadius+(retained?6:0)){gap=d;nearest={from:source.id,port:out.id,to:target.id,a,z};}
          }
        }
      }
      this.clearNearby();g.nearby=null;if(!nearest)return;
      const {from,to,port,a,z}=nearest;g.nearby={from,to,port};
      this.portElement({node:from,port})?.classList.add("near-link");
      this.portElement({node:to,port:"input"})?.classList.add("near-link");
      this.nearPreview=document.createElementNS(ns,"path");this.nearPreview.setAttribute("class","pending-wire");
      this.nearPreview.setAttribute("d",WireLabRenderers.curve(a,z,this.mobile));this.wires.after(this.nearPreview);
    }
    restoreDrag() {
      this.clearNearby();
      this.querySelector(".wf-node.dragging")?.classList.remove("dragging");
      if (!this.transient) return;
      const n = this.byId.get(this.transient.id);
      this.transient = null;
      this.nodeEls.get(n.id).classList.remove("dragging");
      this.nodeEls.get(n.id).style.transform = `translate(${n.x}px,${n.y}px)`;
      this.drawEdges();
    }
    cancelPointer(e) {
      this.controls?.scene.game.cancel();
      this.edit?.cancel();
      this.fx?.stop();
      this.pointers.delete(e.pointerId);
      this.gesture = null;
      this.restoreDrag();
      this.clearWire();
    }
  }
  customElements.define("workflow-canvas", WorkflowCanvas);
})();
