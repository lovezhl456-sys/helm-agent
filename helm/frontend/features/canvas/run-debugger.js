(function(){
  "use strict";
  const terminal=new Set(["done","failed","stopped"]);
  const visited=new Set(["running","waiting","done","failed","stopped"]);

  class RunDebugger {
    constructor(session,canvas,showRecord,inspectorSelection,refreshLog){
      this.session=session;
      this.canvas=canvas;
      this.showRecord=showRecord;
      this.inspectorSelection=inspectorSelection;
      this.refreshLog=refreshLog;
      this.order=[];
      this.generation=0;
      this.root=document.querySelector("#debug-template").content.firstElementChild.cloneNode(true);
      this.play=new ExecutionPath.Playback(()=>{
        this.inspected=null;
        this.paint();
        if(this.play.follow && this.selected)this.focus(this.selected);
      });
      this.pauseFollow=()=>{
        if(!this.play.follow)return;
        this.play.follow=false;
        this.root.querySelector("#replay-follow").checked=false;
      };
      this.canvas.addEventListener("wf-manual-pan",this.pauseFollow);
      this.play.bind(this.root,()=>canvas.fit(),()=>{if(this.selected)this.focus(this.selected);});
    }
    focus(id){
      const area=this.canvas.getBoundingClientRect(), panel=this.root.closest("#inspector")?.getBoundingClientRect();
      let width=area.width,height=area.height;
      if(panel && panel.left<area.right && panel.right>area.left){
        if(panel.top>area.top)height=Math.min(height,panel.top-area.top);
        else if(panel.left>area.left)width=Math.min(width,panel.left-area.left);
      }
      this.canvas.focusNode(id,height,width);
    }
    dispose(){
      this.canvas.removeEventListener("wf-manual-pan",this.pauseFollow);
      this.disposed=true;
      this.play.stop();
      clearTimeout(this.retry);
    }
    async restore(){
      const generation=++this.generation, s=this.session;
      clearTimeout(this.retry);
      try{
        const trace=await ModelWorkspace.trace(s.runId);
        if(this.disposed||generation!==this.generation)return;
        const ordered=trace.nodes.filter(n=>n.visited&&visited.has(s.records[n.nodeId]?.state)).map(n=>n.nodeId);
        this.order=[...new Set([...ordered,...this.order])];
        this.message="";
      }catch(error){
        if(this.disposed||generation!==this.generation)return;
        this.message=error.message;
        this.retry=setTimeout(()=>this.restore(),2500);
      }
      this.paint();
      this.refreshLog?.();
    }
    event(e){
      if(e.kind==="node.started")this.inspected=null;
      if(["node.started","node.failed","node.succeeded","node.degraded","node.cancelled"].includes(e.kind)&&!this.order.includes(e.nodeId))
        this.order.push(e.nodeId);
      if(e.nodeId&&this.selected===e.nodeId)this.recordKey=null;
    }
    inspect(nodeId){
      this.play.stop();
      this.inspected=nodeId;
      this.paint();
      if(this.canvas.instances?.owners.has(nodeId))this.focus(nodeId);
    }
    paint(){
      const s=this.session;
      if(!s.graph || this.disposed)return;
      const ended=terminal.has(s.state);
      if(ended&&this.inspected){
        const step=this.order.indexOf(this.inspected);
        this.play.index=step<0?null:step;
      }
      const index=ended?this.play.index:this.order.length-1;
      const path=ExecutionPath.project(s.graph,s.taken,this.order,index);
      const records=index===null||!ended?s.records:Object.fromEntries([...path.seen].map(id=>[id,s.records[id]]));
      if(s.breakpoint){path.taken.add(s.breakpoint.edgeId);path.current=new Set([s.breakpoint.edgeId]);}
      this.canvas.setTrace(records,path.taken,path.current,true);
      const id=this.inspected??(index===null?this.order.at(-1):this.order[index]);
      this.canvas.setSelection(this.inspectorSelection() || (id?{kind:"node",id}:null));
      const changed=this.selected!==id;
      this.selected=id;
      if(!ended && changed && id && this.play.follow && this.root.isConnected)this.focus(id);
      this.play.count=this.order.length;
      this.play.controls();
      this.root.querySelector(".debug-mode").textContent=ended?"执行回放":"实时调试";
      this.root.querySelector(".debug-playback").hidden=!ended;
      const request=this.root.querySelector(".debug-request");
      request.textContent=s.runId;
      request.href=ModelWorkspace.logURL({runId:s.runId});
      const node=this.canvas.byId.get(id);
      const selectedStep=this.inspected?this.order.indexOf(id):index;
      const position=selectedStep===null?"全程概览":this.inspected&&selectedStep<0?
        (this.order.length?"未经过":"暂无执行步号"):(selectedStep+1)+" / "+this.order.length;
      this.root.querySelector("#replay-position").textContent=position+" · "+(node?.name ?? (ended?"起点":"等待节点记录"));
      const message=this.root.querySelector(".debug-message");
      message.textContent=this.message||(path.missing?"部分步骤缺少连线记录。":"");message.hidden=!message.textContent;
      const key=[id,s.records[id]?.state,s.records[id]?.note,s.records[id]?.error].join("/");
      if(key!==this.recordKey){
        this.recordKey=key;
        const target=this.root.querySelector(".debug-record");
        if(node)this.showRecord(target,node);else target.replaceChildren();
      }
    }
  }
  window.RunDebugger=RunDebugger;
})();
