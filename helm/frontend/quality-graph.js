(() => {
  "use strict";
  const Q=Quality;
  const {arr,row,box,small,note,button,control,label,el}=Q;
  function graphMap(graph,choose,decisions=[],side={}){
    const nodes=arr(graph?.nodes);
    if(!nodes.length)return note("历史图未留存，可在逐调用记录中核对已有证据。");
    const map=box("q-map-canvas");
    const baseX=Math.min(...nodes.map(n=>n.x||0)),baseY=Math.min(...nodes.map(n=>n.y||0));
    const xy=new Map();
    for(const [i,n] of nodes.entries()){
      let x=Math.round(((n.x??i*255)-baseX)*.66)+12,y=Math.round(((n.y||0)-baseY)*.43)+12;
      if(x<0||x>30000)x=i*170+12;
      if(y<0||y>10000)y=12;
      while([...xy.values()].some(v=>Math.abs(x-v.x)<144&&Math.abs(y-v.y)<51))y+=54;
      xy.set(n.id,{x,y});
    }
    const w=Math.max(...[...xy.values()].map(v=>v.x))+151,h=Math.max(...[...xy.values()].map(v=>v.y))+59;
    map.style.width=w+"px";map.style.height=h+"px";
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("width",w);svg.setAttribute("height",h);svg.setAttribute("aria-hidden","true");
    for(const e of arr(graph.edges)){
      const a=xy.get(e.from),b=xy.get(e.to);if(!a||!b)continue;
      const x1=a.x+135,y1=a.y+22,x2=b.x,y2=b.y+22;
      const path=document.createElementNS(svg.namespaceURI,"path");
      path.setAttribute("d","M"+x1+" "+y1+" C"+(x1+26)+" "+y1+" "+(x2-26)+" "+y2+" "+x2+" "+y2);
      const active=arr(side.edgeIds).includes(e.id);
      path.dataset.edgeId=e.id;path.dataset.taken=String(active);
      path.setAttribute("stroke",active?"var(--accent)":"var(--wire)");path.setAttribute("stroke-width",active?"2.5":"1.5");
      if(!active&&side.edgeIds)path.setAttribute("stroke-dasharray","4 3");
      path.setAttribute("fill","none");svg.append(path);
    }
    map.append(svg);
    const checks=[];
    for(const n of nodes){
      const calls=decisions.filter(x=>(x.nodeId||x.nodePath?.at(-1))===n.id);
      const name=n.name||n.title||n.id;
      const step=arr(side.steps).find(s=>(s.nodeId||s.id||s)===n.id);
      const status=step?.status||step?.state;
      const inactive=side.steps&&(!step||["skipped","pending","queued"].includes(status));
      const view=choose?control(name,"selected",false,{type:"checkbox"}):el(side.openNode&&step?"button":"div","q-nodetext",name);
      if(!choose){
        if(side.openNode&&step){
          view.type="button";
          view.onclick=()=>side.openNode(n.id);
        }
        const caption=side.openNode?label(status||"未执行"):calls.length?[...new Set(calls.map(x=>label(x.resultSource)))].join(" / "):"";
        if(caption)view.append(small(caption));
      }
      if(choose)checks.push({node:n,check:view.input});
      const {x,y}=xy.get(n.id);view.style.left=x+"px";view.style.top=y+"px";view.classList.add("q-node");
      if(inactive)view.classList.add("q-idle");
      else if(status==="failed")view.classList.add("q-failed");
      else if(calls.length||side.openNode&&step)view.classList.add("q-used");
      if(!inactive&&calls.some(c=>c.selected))view.classList.add("q-variable");
      view.title=name+" · "+n.id;view.dataset.nodeId=n.id;map.append(view);
    }
    const outer=box("q-map-scroll",map);
    outer.tabIndex=0;outer.setAttribute("aria-label",choose?"选择实验节点":side.openNode?"历史执行路径":"回归路径");
    outer.read=()=>checks.filter(x=>x.check.checked).map(x=>x.node);
    if(!choose){
      const frame=box("q-map-fit",map);outer.append(frame);
      outer.fitRatio=()=>Math.min(1,(outer.clientWidth-2)/w,300/h);
      outer.scaleTo=zoom=>{
        frame.style.width=Math.floor(w*zoom)+"px";frame.style.height=Math.floor(h*zoom)+"px";
        map.style.transform="scale("+zoom+")";
      };
    }
    return outer;
  }
  // 两版的节点数量可能不同，按可滚动距离的比例定位同一段路径。
  function compareControls(maps){
    const graphs=maps.filter(g=>g.fitRatio);
    if(!graphs.length)return null;
    const caption=small(""),fit=button("适应全图",()=>setZoom(null));
    const out=button("缩小",()=>setZoom(scale-.2)),into=button("放大",()=>setZoom(scale+.2));
    const actual=button("原始大小",()=>setZoom(1));
    let scale=1,auto=true;
    const setZoom=value=>{
      if(!graphs[0].clientWidth)return;
      auto=value===null;
      const min=Math.max(.001,Math.min(...graphs.map(g=>g.fitRatio())));
      scale=auto?min:Math.min(2,Math.max(min,value));
      for(const g of graphs)g.scaleTo(scale);
      caption.textContent=Math.round(scale*100)+"%";
      fit.setAttribute("aria-pressed",String(auto));
    };
    for(const active of graphs){
      active.onscroll=()=>{
        for(const other of graphs)if(active!==other){
          for(const [prop,size,client] of [["scrollLeft","scrollWidth","clientWidth"],["scrollTop","scrollHeight","clientHeight"]]){
            const goal=active[prop]/Math.max(1,active[size]-active[client])*(other[size]-other[client]);
            if(Math.abs(goal-other[prop])>1)other[prop]=goal;
          }
        }
      };
    }
    const resize=new ResizeObserver(()=>{
      if(!graphs[0].isConnected){resize.disconnect();return;}
      if(auto)setZoom(null);
    });
    resize.observe(graphs[0]);
    return box("q-map-tools",graphs.length>1?small("双图同步"):null,out,caption,into,actual,fit);
  }
  Object.assign(Q,{graphMap,compareControls});
})();
