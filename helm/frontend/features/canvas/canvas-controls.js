(function(){
  "use strict";
  const $=(root,q)=>root.querySelector(q);
  const games={
    relay:["信号接力","点一个节点，看光包沿下游分流、汇合。"],
    sling:["节点弹弓","向后拖住节点，松手发射光弹。"],
    gravity:["引力井","按住空白处并移动，吸引附近节点和软线。"],
    radar:["回声雷达","点画布发出扫描波，依次点亮节点。"],
    ink:["霓虹画笔","在空白处拖动，笔迹会化成星点。"],
    notes:["节点音阶","按住并划过节点，弹奏各自的音。"]
  };
  // 玩法图示沿用 Wire Lab 的 play-ui.js。
  const gameArt={
    relay:["teal","M5 21h14l12-13h19m-31 13 12 13h19",[[6,21],[32,8],[50,8],[32,34],[50,34]]],
    sling:["amber","M6 11 24 24 7 35m17-11 10-3m5-1 4-1m4-1 3-1",[[6,11],[7,35],[24,24],[51,17]]],
    gravity:["violet","M7 18c4-14 29-18 43-5M50 27c-4 13-32 18-42 4M39 19c2 7-16 13-20 6s14-13 19-8",[[7,18],[49,27],[29,21]]],
    radar:["blue","M8 34a8 8 0 0 1 8-8m-8-2a15 15 0 0 1 15 10M8 16a23 23 0 0 1 23 18M8 8a31 31 0 0 1 31 26M8 34 40 9",[[8,34],[24,21],[40,9]]],
    ink:["violet","M4 29c6-24 16-24 14-6s7 17 13 1 10-18 18-9",[[5,28],[32,21],[49,15]]],
    notes:["teal","M5 23h6l3-14 5 27 5-19 5 9 5-21 4 26 5-10h7",[[5,23],[49,21]]]
  };
  function thumbnail(key){
    const [color,path,dots]=gameArt[key];
    return `<svg viewBox="0 0 56 42" aria-hidden="true" style="color:var(--wf-${color})"><path d="${path}"/>${dots.map(([x,y])=>`<circle cx="${x}" cy="${y}" r="2.3"/>`).join("")}</svg>`;
  }
  const range=(key,label,min,max,step,unit)=>`<label class="drawer-range"><span>${label}<output data-value-for="${key}"></output></span>
    <input type="range" aria-label="${label}" data-pref="${key}" data-unit="${unit}" min="${min}" max="${max}" step="${step}"></label>`;
  const toggle=(key,label)=>`<label class="drawer-check"><input type="checkbox" data-pref="${key}">${label}</label>`;
  const choices=(key,label,items)=>`<div class="drawer-field"><span>${label}</span><div class="drawer-choices" role="group" aria-label="${label}">${items.map(([v,t])=>`<button type="button" data-choice="${key}" data-value="${v}">${t}</button>`).join("")}</div></div>`;
  const tabNames=[["effects","连线特效"],["actions","画布操作"],["play","画布玩法"]];
  let serial=0;
  class CanvasControls{
    constructor(board,tones){
      this.b=board;this.root=board.querySelector(".wire-options");this.root.classList.add("canvas-drawer");
      this.scene=new CanvasInstruments(board,tones);
      this.tab="effects";this.flow=false;
      const id="canvas-tools-"+(++serial),params=new URLSearchParams(location.search);
      this.bookKey="model-ui.canvas.views."+ (params.get("workflow")||params.get("run")||"draft");
      try{const saved=JSON.parse(localStorage.getItem(this.bookKey));this.marks=Array.isArray(saved)?saved.filter(m=>typeof m?.name==="string"&&[m.x,m.y,m.k].every(Number.isFinite)&&m.k>0):[];}catch{this.marks=[];}
      this.root.innerHTML=`<summary aria-controls="${id}-body"><svg aria-hidden="true" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M2 5h5m3 0h8M2 10h10m3 0h3M2 15h2m3 0h11M7 3v4m5 1v4M5 13v4"/></svg><span>特效与操作</span><i aria-hidden="true"></i></summary>
      <div class="drawer-body" id="${id}-body"><div class="drawer-tabs" role="tablist" aria-label="画布面板">${tabNames.map(([key,name])=>`<button type="button" role="tab" id="${id}-tab-${key}" aria-controls="${id}-${key}" data-tab="${key}">${name}</button>`).join("")}</div><div data-slot="context"></div>
      <section role="tabpanel" id="${id}-effects" aria-labelledby="${id}-tab-effects" data-page="effects">
      ${choices("style","常态连线",[["off","原线"],["particles","星尘"],["crystal","晶体粒子"],["comet","彗尾"]])}
      ${range("speed","流动速度",.25,2,.25,"×")}
      <div class="drawer-section">${toggle("arc","叠加交互电弧")}
        <div data-controls="arc">${range("strength","电流强度",0,200,5,"%")}${range("branches","主分叉数",0,8,1," 条")}${toggle("arcDrop","改接时放到空白处断开")}</div>
        ${toggle("handshake","端口握手")}</div>
      <div class="drawer-section">${choices("routing","智能绕线",[["soft","软线"],["right","直角避障"],["metro","地铁斜线"]])}
        <div class="drawer-switches">${toggle("dash","流动虚线")}${toggle("trace","悬停追线")}${toggle("plus","线上加号")}</div>
        <button type="button" data-do="flow" class="drawer-button">演示流向</button></div></section>
      <section role="tabpanel" id="${id}-actions" aria-labelledby="${id}-tab-actions" data-page="actions">
        <div data-slot="tools"></div><div data-slot="view"></div>
        <div class="drawer-section" data-mutable>${choices("interaction","交互模式",[["combined","综合编排"],["spring","软线回弹"],["snap","端口吸附"],["insert","拖入插点"]])}
          <div class="drawer-switches" data-tuning="combined">${toggle("spring","软线回弹")}${toggle("snap","端口吸附")}${toggle("insert","拖入插点")}</div>
          <div data-tuning="spring">${toggle("spring","启用软线回弹")}${choices("profile","线缆材质",[["rope","软缆"],["whip","弹簧"],["gel","黏性"]])}${range("amount","松弛程度",.3,2,.1,"×")}</div>
          <div data-tuning="snap">${toggle("snap","启用吸附")}${choices("snapKind","吸附方式",[["port","拉线到端口"],["node","拖近节点"]])}<div data-snap="port">${range("radius","捕捉半径",12,88,1," px")}</div><div data-snap="node">${range("nearRadius","端口间距",40,180,1," px")}</div></div>
          <div data-tuning="insert">${toggle("insert","启用节点库插入")}${range("insertRadius","插入捕捉距离",10,70,1," px")}</div></div>
        <div class="drawer-section" data-mutable><span class="drawer-label">整理节点</span><div class="drawer-choices"><button type="button" data-do="flow-layout">分层排布</button><button type="button" data-do="orbit-layout">环形排布</button></div></div>
        <div class="drawer-section">${choices("lens","连线透镜",[["off","关闭"],["fish","鱼眼放大"],["tags","路线标签"]])}<div data-lens-radius>${range("lensRadius","透镜半径",48,150,1," px")}<button type="button" class="drawer-button" data-do="lens-node">定位节点</button></div></div>
        <div class="drawer-section"><label class="drawer-label">镜头飞行<select data-fly aria-label="飞行目标节点"></select></label><div class="drawer-choices"><button type="button" data-do="fly">飞到节点</button><button type="button" data-do="next">下一节点</button></div></div>
        <div class="drawer-section"><label class="drawer-label">视图书签<input type="text" maxlength="60" data-mark-name placeholder="书签名称"></label>
          <button type="button" class="drawer-button" data-do="save-mark">保存当前视图</button><div class="drawer-bookmarks"><select aria-label="已存视图" data-marks></select><button type="button" data-do="recall">召回</button><button type="button" data-do="remove-mark">移除</button></div></div>
      </section>
      <section role="tabpanel" id="${id}-play" aria-labelledby="${id}-tab-play" data-page="play"><div class="drawer-games">${Object.entries(games).map(([k,[name,hint]])=>`<button type="button" data-game="${k}"><span class="game-title">${thumbnail(k)}<strong>${name}</strong></span><small>${hint}</small></button>`).join("")}</div>
        <label class="drawer-check" data-sound-label><input type="checkbox" data-sound checked>节点音效</label><button type="button" class="drawer-button" data-do="leave">返回编辑</button></section>
      </div>`;
      // 保留原抽屉完整操作，同时让常用缩放和定位始终可直接触达。
      const dock=board.querySelector(".zoom-dock"),quick=dock.cloneNode(true);
      quick.classList.add("quick-view");quick.setAttribute("aria-label","快速调整视图");
      for(const control of quick.querySelectorAll("[data-cmd]")){
        const command=control.dataset.cmd,original=dock.querySelector('[data-cmd="'+command+'"]');
        delete control.dataset.cmd;control.dataset.quick=command;
        control.onclick=()=>original.click();
      }
      const slots={context:".wire-context",tools:".canvas-tools",view:".zoom-dock"};
      for(const [slot,selector] of Object.entries(slots))$(this.root,'[data-slot="'+slot+'"]').append(board.querySelector(selector));
      board.append(quick);
      const skip=document.createElement("button");
      skip.type="button";skip.className="canvas-skip";skip.textContent="跳过节点与连线，前往视图工具";
      skip.addEventListener("pointerdown",e=>e.stopPropagation());
      skip.onclick=()=>$(quick,"button[data-quick]:not(:disabled):not([hidden])").focus({preventScroll:true});
      board.surface.prepend(skip);
      board.surface.addEventListener("focusin",e=>this.revealFocus(e.target));
      const all=document.createElement("button");all.type="button";all.dataset.do="select-all";all.textContent="全选";all.title="全选节点与连线（⌘/Ctrl A）";
      $(this.root,".canvas-tools").append(all);
      const labels={select:"选择",box:"框选",pan:"平移",cut:"剪线",undo:"撤销",redo:"重做",minus:"缩小",plus:"放大",fit:"适应",map:"概览"};
      for(const b of this.root.querySelectorAll("[data-cmd]")){
        const title=document.createElement("span");title.textContent=labels[b.dataset.cmd];b.append(title);
      }
      this.root.addEventListener("click",e=>this.click(e));
      this.root.addEventListener("input",e=>{
        const input=e.target;
        if(input.dataset.pref){
          const name=input.dataset.pref,value=input.type==="checkbox"?input.checked:input.valueAsNumber;
          if(name==="lensRadius"){this.scene.lensRadius=value;this.sync();this.scene.paintLens();}
          else board.fx.setOption(name,value);
        }
        if(input.hasAttribute("data-sound")){this.scene.game.sound=input.checked;this.scene.game.muteChanged();}
      });
      this.root.addEventListener("keydown",e=>{
        if(e.key==="Escape"&&this.root.open){e.stopPropagation();e.preventDefault();this.close(true);}
        if(e.target.matches("[role=tab]")&&["ArrowRight","ArrowLeft","Home","End"].includes(e.key)){
          e.preventDefault();const tabs=[...this.root.querySelectorAll("[role=tab]")],index=tabs.indexOf(e.target);
          const dest=e.key==="Home"?0:e.key==="End"?tabs.length-1:(index+(e.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length;
          this.show(tabs[dest].dataset.tab);tabs[dest].focus();
        }
      });
      this.root.addEventListener("toggle",()=>{if(this.root.open)this.sync();});
      this.show("effects");this.updateMarks();
    }
    openActions(){this.show("actions");this.root.open=true;}
    close(focus=false){this.root.open=false;if(focus)this.root.querySelector("summary").focus({preventScroll:true});}
    // 键盘与鼠标共用画布视图坐标。禁止浏览器为键盘焦点另开一套原生滚动偏移。
    revealFocus(target){
      const b=this.b,node=target.closest(".wf-node"),edge=target.closest(".edge-hit");
      if(!(node||edge)||!target.matches(":focus-visible")||b.gesture)return;
      const k=b.view.k;
      const item=node?b.byId.get(node.dataset.id):null;
      const center=item?{x:item.x+b.nodeWidth/2,y:item.y+b.nodeHeight/2}:edge.getPointAtLength(edge.getTotalLength()/2);
      const x=b.view.x+k*center.x,y=b.view.y+k*center.y;
      const dx=item?b.nodeWidth*k/2+14:16,dy=item?b.nodeHeight*k/2+14:16;
      if(k>=1&&x>=dx&&x<=b.clientWidth-dx&&y>=dy+48&&y<=b.clientHeight-dy-60&&!this.root.open)return;
      this.scene.stopFlight();
      this.close();
      b.send("manual-pan",{});
      b.view.k=Math.max(k,1);
      b.centerAt(center);
    }
    show(tab){
      this.tab=tab;
      for(const button of this.root.querySelectorAll("[data-tab]")){
        const on=button.dataset.tab===tab;button.setAttribute("aria-selected",on);button.tabIndex=on?0:-1;
      }
      for(const section of this.root.querySelectorAll("[data-page]"))section.hidden=section.dataset.page!==tab;
      this.sync();
    }
    sync(){
      const b=this.b,o=b.fx.options,root=this.root,locked=b.readOnly,scene=this.scene;
      for(const input of root.querySelectorAll("[data-pref]")){
        const key=input.dataset.pref,value=key==="lensRadius"?scene.lensRadius:o[key];
        if(input.type==="checkbox")input.checked=value;
        else{input.value=value;$(root,'[data-value-for="'+key+'"]').textContent=value+input.dataset.unit;}
      }
      for(const button of root.querySelectorAll("[data-choice]")){
        const key=button.dataset.choice,val=key==="lens"?scene.lens:o[key];
        button.setAttribute("aria-pressed",button.dataset.value===val);
      }
      for(const div of root.querySelectorAll("[data-tuning]"))div.hidden=div.dataset.tuning!==o.interaction;
      for(const div of root.querySelectorAll("[data-snap]"))div.hidden=div.dataset.snap!==o.snapKind;
      for(const div of root.querySelectorAll("[data-mutable]"))div.hidden=locked;
      $(root,"[data-controls=arc]").hidden=!o.arc;
      $(root,"[data-lens-radius]").hidden=scene.lens==="off";
      for(const input of root.querySelectorAll('[data-pref=amount],[data-choice=profile]'))input.disabled=!o.spring;
      for(const input of root.querySelectorAll('[data-choice=snapKind],[data-pref=radius],[data-pref=nearRadius]'))input.disabled=!o.snap;
      $(root,"[data-pref=insertRadius]").disabled=!o.insert;
      $(root,"[data-pref=speed]").disabled=o.style==="off"&&!o.arc;
      $(root,"[data-do=select-all]").hidden=locked;
      for(const name of ["arcDrop","plus"])$(root,'[data-pref="'+name+'"]').disabled=locked;
      for(const btn of root.querySelectorAll("button[data-game]")){
        btn.setAttribute("aria-pressed",btn.dataset.game===scene.game.mode);btn.disabled=locked;
      }
      $(root,"[data-sound-label]").hidden=scene.game.mode!=="notes";
      $(root,"[data-do=leave]").hidden=!scene.game.mode;
      const flow=$(root,"[data-do=flow]");flow.disabled=b.hasAttribute("data-observing");flow.setAttribute("aria-pressed",this.flow);flow.textContent=this.flow?"停止演示":"演示流向";
      b.classList.toggle("dash-wire",o.dash);
      this.paintOverlays();
    }
    click(e){
      const t=e.target.closest("button");if(!t||t.disabled)return;
      const mode=t.dataset.cmd;
      if(["select","box","pan","cut"].includes(mode)&&this.b.mode!==mode&&this.b.edit?.enabled){
        this.b.edit.clearGroup();
        this.b.edit.lastTap=null;
        this.b.send("context",{kind:null});
      }
      if(t.matches('[data-action=source],[data-action=target],[data-action=insert]')){this.close();return;}
      if(t.dataset.tab){this.show(t.dataset.tab);return;}
      if(t.dataset.choice){
        const {choice,value}=t.dataset;
        if(choice==="lens"){this.scene.lens=value;if(value!=="off"&&!this.scene.pointer)this.scene.pointer={x:this.b.clientWidth/2,y:this.b.clientHeight/2};}
        else this.b.fx.setOption(choice,value);
        this.sync();return;
      }
      if(t.dataset.game){
        this.scene.play(t.dataset.game);this.sync();this.close();this.b.surface.focus({preventScroll:true});
        if(this.scene.game.mode)this.b.send("notice",{message:games[t.dataset.game][1]});return;
      }
      const name=t.dataset.do,root=this.root,b=this.b;if(!name)return;
      if(name==="flow"){this.flow=!this.flow;b.fx.schedule();}
      if(name==="select-all")b.edit?.selectAll();
      if(name==="leave")this.scene.stopGame();
      if(name.endsWith("-layout")&&!b.readOnly)b.send("edit",{action:"layout",layout:name==="orbit-layout"?"orbit":"flow"});
      if(name==="lens-node"&&b.graph.nodes.length){
        const i=((this.lensIndex??-1)+1)%b.graph.nodes.length;this.lensIndex=i;
        const n=b.graph.nodes[i];b.focusNode(n.id);
        this.scene.pointer={x:b.view.x+(n.x+b.nodeWidth/2)*b.view.k,y:b.view.y+(n.y+b.nodeHeight/2)*b.view.k};
        this.close();
      }
      if(name==="fly"||name==="next"){
        const list=$(root,"[data-fly]");
        if(name==="next"&&list.length){
          const next=b.graph.edges.find(e=>e.from===list.value)?.to;
          list.value=next||b.graph.nodes.find(n=>n.type==="start").id;
        }
        this.scene.fly(list.value);this.close();
      }
      if(["save-mark","recall","remove-mark"].includes(name))this.bookmark(name);
      this.sync();
    }
    clearPrivateMarks(){
      this.bookKey=null;this.marks=[];this.updateMarks();
      $(this.root,"[data-mark-name]").placeholder="仅本页保存";
    }
    bookmark(action){
      const root=this.root,b=this.b,menu=$(root,"[data-marks]"),idx=menu.selectedIndex;
      if(action==="recall"){
        const m=this.marks[idx];if(m){this.scene.stopFlight();b.fitted=false;b.view={x:m.x,y:m.y,k:m.k};b.applyView();this.close();}return;
      }
      if(action==="save-mark"){
        const input=$(root,"[data-mark-name]"),name=input.value.trim()||("视图 "+(this.marks.length+1));
        this.marks.push({name,...b.view});input.value="";
      }else if(idx>=0)this.marks.splice(idx,1);
      try{if(this.bookKey)localStorage.setItem(this.bookKey,JSON.stringify(this.marks));}catch{}
      this.updateMarks(action==="save-mark"?this.marks.length-1:idx);
    }
    updateMarks(index=0){
      const menu=$(this.root,"[data-marks]");menu.replaceChildren(...this.marks.map(m=>new Option(m.name)));
      if(menu.length)menu.selectedIndex=Math.min(index,menu.length-1);
      $(this.root,".drawer-bookmarks").hidden=!menu.length;
    }
    graphChanged(){
      this.scene.reset();
      const menu=$(this.root,"[data-fly]"),value=menu.value;
      menu.replaceChildren(...this.b.graph.nodes.map(n=>new Option(n.name,n.id)));
      if(this.b.byId.has(value))menu.value=value;
    }
    paintOverlays(){this.scene.paintOverlays();}
    gameFrame(now){this.scene.gameFrame(now);}
    arrange(g,kind){
      const b=this.b,{incoming,order}=FlowKit.topological(g),level=new Map(),layers=new Map();
      for(const id of order){
        const depth=Math.max(0,...incoming.get(id).map(e=>level.get(e.from)+1));
        level.set(id,depth);if(!layers.has(depth))layers.set(depth,[]);layers.get(depth).push(id);
      }
      const positions=new Map(),w=b.nodeWidth,h=b.nodeHeight;
      if(kind==="orbit"){
        const radius=Math.max(1.25*h,(w+30)/(2*Math.sin(Math.PI/Math.max(2,order.length))));
        [...layers.values()].flat().forEach((id,i)=>{const a=i/order.length*2*Math.PI-Math.PI/2;positions.set(id,{x:radius*Math.cos(a)*(b.mobile?1:1.18),y:radius*Math.sin(a)});});
      }else for(const [depth,ids] of layers)ids.forEach((id,i)=>{
        const lane=i-(ids.length-1)/2;
        positions.set(id,b.mobile?{x:lane*(w+36),y:depth*(h+63)}:{x:depth*(w+102),y:lane*(h+55)});
      });
      const moves=new Map();
      for(const n of g.nodes){const p=positions.get(n.id);moves.set(n.id,{x:p.x-n.x,y:p.y-n.y});Object.assign(n,p);}
      for(const e of g.edges)(e.points||[]).forEach((p,i,all)=>{
        const t=(i+1)/(all.length+1),a=moves.get(e.from),z=moves.get(e.to);p.x+=a.x*(1-t)+z.x*t;p.y+=a.y*(1-t)+z.y*t;
      });
    }
  }
  document.addEventListener("wf-editor-ready",event=>{
    const board=event.target;
    if(!board.matches?.("workflow-canvas[data-editor]")||board.controls||!board.fx)return;
    board.controls=new CanvasControls(board,event.detail.tones);
  });
})();
