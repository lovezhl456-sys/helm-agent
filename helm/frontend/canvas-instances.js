(()=>{
  "use strict";
  // 从实例的入口沿真实连线找到其返回点；同一来源在两个位置展开时必须独立处理。
  function instances(graph){
    const nodes=new Map(graph.nodes.map(n=>[n.id,n])),out=new Map();
    for(const edge of graph.edges){
      if(!out.has(edge.from))out.set(edge.from,[]);
      out.get(edge.from).push(edge);
    }
    const result=[];
    for(const entry of graph.nodes){
      const origin=entry.config?.origin;
      if(entry.type!=="flowInput"||!origin?.workflowId)continue;
      const members=new Set(),agenda=[entry.id],links=new Set(),ends=new Set();
      while(agenda.length){
        const id=agenda.pop(),node=nodes.get(id);
        if(!node||members.has(id))continue;
        members.add(id);
        if(node.type==="flowReturn"&&node.config?.origin?.workflowId===origin.workflowId){
          ends.add(id);continue;
        }
        for(const link of out.get(id)||[]){agenda.push(link.to);links.add(link.id);}
      }
      if(ends.size!==1)continue;
      const exit=nodes.get([...ends][0]);
      if(graph.edges.some(e=>!members.has(e.from)&&members.has(e.to)&&e.to!==entry.id))continue;
      result.push({entry,exit,members,links,origin});
    }
    return result.sort((a,b)=>b.members.size-a.members.size);
  }
  function button(name,run){
    const b=document.createElement("button");
    b.type="button";b.className=name;
    b.addEventListener("click",event=>{event.stopPropagation();run();});
    return b;
  }
  class CanvasInstances{
    static groups(graph){return instances(graph);}
    constructor(board){
      this.board=board;
      this.groups=[];this.collapsed=new Set();this.owners=new Map();
      this.previous=null;
      this.toggleAll=button("instance-all",()=>{
        this.previous=null;
        this.collapsed=this.groups.every(g=>this.collapsed.has(g.entry.id))?new Set():new Set(this.groups.map(g=>g.entry.id));
        this.redraw();
      });
      this.back=button("instance-back",()=>this.restore());
      this.back.textContent="返回定位前";
      this.toggleAll.hidden=this.back.hidden=true;
      (board.querySelector(".quick-view")||board.querySelector(".zoom-dock")).prepend(this.back,this.toggleAll);
    }
    reset(){
      const b=this.board;
      this.groups=instances(b.graph);
      this.collapsed=new Set(this.groups.filter(g=>this.collapsed.has(g.entry.id)).map(g=>g.entry.id));
      this.previous=null;
      for(const g of this.groups){
        g.button=button("instance-toggle",()=>{
          this.previous=null;
          const key=g.entry.id;
          if(this.collapsed.has(key))this.collapsed.delete(key);else this.collapsed.add(key);
          this.redraw();
          g.button.focus({preventScroll:true});
        });
        b.nodeEls.get(g.entry.id).append(g.button);
      }
      this.apply();
    }
    redraw(){
      this.apply();
      this.board.edit?.clearGroup();this.board.clearWire();
      this.board.drawEdges();this.board.drawMap();
      this.board.fx?.schedule();
    }
    apply(){
      const b=this.board;
      this.owners.clear();
      this.toggleAll.hidden=!this.groups.length;
      this.toggleAll.textContent=this.groups.every(g=>this.collapsed.has(g.entry.id))?"全部展开":"折叠流程";
      this.toggleAll.title="按子流程实例折叠或展开，不修改工作流";
      this.back.hidden=!this.previous;
      const hiddenEdges=new Set();
      for(const g of this.groups){
        const fold=this.collapsed.has(g.entry.id);
        b.nodeEls.get(g.entry.id).classList.toggle("instance-folded",fold);
        g.button.setAttribute("aria-expanded",String(!fold));
        if(!fold)continue;
        for(const id of g.members)if(id!==g.entry.id&&!this.owners.has(id))this.owners.set(id,g.entry.id);
        for(const id of g.links)hiddenEdges.add(id);
      }
      for(const [id,el] of b.nodeEls)el.hidden=this.owners.has(id);
      for(const [id,el] of b.edgeEls)el.classList.toggle("instance-internal",hiddenEdges.has(id));
      this.status();
    }
    status(){
      const b=this.board;
      for(const g of this.groups){
        const records=[...g.members].map(id=>b.trace?.[id]).filter(Boolean);
        const bad=records.filter(r=>r.degraded||["failed","stopped"].includes(r.state)).length;
        const reached=records.filter(r=>["done","running","waiting","failed","stopped"].includes(r.state)).length;
        const info=bad?bad+" 处异常":reached?"已走 "+reached+"/"+g.members.size:
          b.hasAttribute("data-observing")?"未走":g.members.size+" 节点";
        const folded=this.collapsed.has(g.entry.id);
        const value=(folded?"＋ 展开":"− 折叠")+" · v"+g.origin.revision+" · "+info;
        if(value!==g.button.textContent)g.button.textContent=value;
        g.button.dataset.alert=String(bad>0);
        g.button.title=value+"　入口 "+g.entry.name+" → 出口 "+g.exit.name;
        g.button.setAttribute("aria-label",g.button.title);
        if(folded){
          const label=b.nodeEls.get(g.entry.id).querySelector(".node-titles small");
          if(g.label==null)g.label=label.textContent;
          label.textContent="入口 → 出口 · "+g.exit.name;
        }else if(g.label!=null){
          b.nodeEls.get(g.entry.id).querySelector(".node-titles small").textContent=g.label;
          g.label=null;
        }
      }
    }
    reveal(id){
      if(!this.owners.has(id))return false;
      if(!this.previous)this.previous={folds:new Set(this.collapsed),view:{...this.board.view}};
      for(const group of this.groups)if(group.entry.id!==id&&group.members.has(id))this.collapsed.delete(group.entry.id);
      this.redraw();return true;
    }
    restore(){
      if(!this.previous)return;
      const b=this.board;
      this.collapsed=this.previous.folds;
      b.view=this.previous.view;this.previous=null;
      b.send("manual-pan",{});
      this.redraw();b.applyView();this.toggleAll.focus({preventScroll:true});
    }
  }
  window.CanvasInstances=CanvasInstances;
})();
