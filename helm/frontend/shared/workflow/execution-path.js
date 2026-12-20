(function () {
  "use strict";
  // cursor 为 null 时展示全程，-1 为第一步之前。运行次序来自持久化节点记录。
  function project(graph, recorded, steps, cursor) {
    const taken=new Set(), current=new Set();
    const seen=new Set(cursor===null?steps:steps.slice(0,cursor+1));
    const active=cursor===null?null:steps[cursor];
    const hasInput=new Set(), provenInput=new Set();
    for(const edge of graph.edges){
      hasInput.add(edge.to);
      if(!recorded.has(edge.id))continue;
      if(cursor===null || seen.has(edge.from)&&seen.has(edge.to)){
        taken.add(edge.id);
        provenInput.add(edge.to);
        if(active===edge.to)current.add(edge.id);
      }
    }
    const missing=[...seen].some(id=>hasInput.has(id)&&!provenInput.has(id));
    return {seen,taken,current,missing};
  }

  class Playback {
    constructor(change) {
      this.change=change;
      this.index=null;
      this.count=0;
      this.delay=1500;
      this.timer=null;
    }
    stop(){clearTimeout(this.timer);this.timer=null;}
    move(index){
      this.stop();
      this.index=index===null?null:Math.max(-1,Math.min(this.count-1,index));
      this.change();
    }
    advance(){
      this.stop();
      this.index=Math.min(this.count-1,(this.index??-1)+1);
      if(this.index<this.count-1)this.timer=setTimeout(()=>this.advance(),this.delay);
      this.change();
    }
    bind(root,fit,followNode){
      const get=k=>root.querySelector("#replay-"+k);
      this.get=get;
      get("play").onclick=()=>{
        if(this.timer!==null){this.stop();this.controls();return;}
        if(this.index===this.count-1)this.index=-1;
        this.advance();
      };
      get("prev").onclick=()=>this.move((this.index??0)-1);
      get("next").onclick=()=>this.move((this.index??-1)+1);
      get("reset").onclick=()=>{this.move(-1);fit();};
      get("overview").onclick=()=>{this.move(null);fit();};
      get("speed").value=String(this.delay);
      get("speed").onchange=()=>{
        this.delay=Number(get("speed").value);
        if(this.timer!==null){this.stop();this.timer=setTimeout(()=>this.advance(),this.delay);}
      };
      get("follow").checked=this.follow??matchMedia("(max-width:700px)").matches;
      this.follow=get("follow").checked;
      get("follow").onchange=()=>{this.follow=get("follow").checked;if(this.follow)followNode();else fit();};
      this.controls();
    }
    controls(){
      if(!this.get)return;
      const get=this.get, index=this.index??-1;
      get("play").textContent=this.timer!==null?"暂停回放":this.count&&index===this.count-1?"重新播放":"播放回放";
      get("play").disabled=!this.count;
      get("prev").disabled=index<0;
      get("next").disabled=index>=this.count-1;
      get("reset").disabled=!this.count||this.index===-1;
      get("overview").disabled=this.index===null;
    }
  }
  window.ExecutionPath={project,Playback};
})();
