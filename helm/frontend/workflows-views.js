// 三个视图共享同一页目录结果、运行证据和编辑入口。列表先显示，图仅按可见范围读取。
(() => {
  "use strict";
  const {el,link,action,glyph,time,labels}=WorkspaceUI;
  const viewKey="helm.workflows.view";
  const tones=["blue","teal","purple","orange","indigo","pink"];
  // 团队模式下仅有工作流查看权限时，接口保留类型，但会隐藏关联的 Agent。
  const mainFlow=row=>!!row.agentId||(row.type==="agent"&&row.kind!=="agentTemplate");
  function role(row){
    if(mainFlow(row))return "Agent 主图";
    if(row.kind==="agentTemplate")return "公共模板";
    return row.kind==="general"?"通用前置":"普通工作流";
  }
  function roleBadge(row,configurable=false){
    const tag=row.agentId&&configurable?link(role(row),agentURL(row),"flow-role"):el("span","flow-role",role(row));
    if(row.type==="agent")tag.classList.add("wf-agent-tag");
    if(row.agentName)tag.title="所属 Agent · "+row.agentName;
    if(row.agentId&&configurable){
      tag.title="配置 Agent · "+(row.agentName||row.name);
      tag.setAttribute("aria-label",tag.title);
      tag.append(glyph("right"));
    }
    return tag;
  }
  function agentURL(row){return "./agents.html?agent="+encodeURIComponent(row.agentId);}
  function scene(row){
    return row.sourceScene&&FlowKit.scenes.find(s=>s.id===row.sourceScene);
  }
  function tile(row){
    const mark=el("span","flow-mark");
    const key=mainFlow(row)?"llm":row.kind==="agentTemplate"?"stack":row.kind==="general"?"prompt":scene(row)?.icon||"flow";
    mark.append(glyph(key));
    return mark;
  }
  function identify(node,row){
    node.dataset.workflowId=row.id;
    const index=[...row.id].reduce((n,c)=>n+c.charCodeAt(0),0)%tones.length;
    node.style.setProperty("--wf-tone","var(--"+(mainFlow(row)?"purple":tones[index])+")");
    return node;
  }
  function descriptive(row){
    const hints=[];
    if(row.sourceScene)hints.push("示例 · "+(scene(row)?.name||row.sourceScene));
    if(row.kind==="general")hints.push("system."+row.outputKey);
    return hints.join(" · ");
  }
  function evidence(row){
    const result=el("div","flow-evidence");
    const {currentRun:current,latestRun:latest}=row;
    function record(run,label){
      const title=label+" · "+(labels[run.status]||run.status)+(run.degraded?" · 已降级":"");
      const a=link(title,ModelWorkspace.logURL({runId:run.runId}),"flow-record");
      a.dataset.state=run.degraded?"degraded":run.status;
      a.title=title+" · "+time(run.createdAt)+" · "+run.runId;
      result.append(a,el("time","",time(run.createdAt)));
    }
    if(current)record(current,"本版");
    else if(!row.type&&row.lastRunStatus)result.append(el("span","","最近运行 · "+labels[row.lastRunStatus]+"（修订待核实）"));
    else result.append(el("span","",row.type?"本版未见运行":"本版运行待核实"));
    if(latest&&latest.runId!==current?.runId)record(latest,latest.workflowRevision?"历史修订 "+latest.workflowRevision:"历史修订未知");
    return result;
  }
  // 用实际入口和返回点折叠整个子流程实例，同一来源在不同位置的实例独立保留。
  function summaryGraph(graph,groups){
    const owners=new Map();
    for(const group of groups){
      for(const id of group.members)if(!owners.has(id))owners.set(id,group.entry.id);
    }
    const main=graph.nodes.filter(n=>!owners.has(n.id)||n.id===owners.get(n.id));
    const nodes=main.map(n=>({...n,label:n.type==="flowInput"?n.name.replace(/^进入 · /,"").split(" · ")[0]:n.name}));
    const edges=graph.edges.map(e=>({from:owners.get(e.from)||e.from,to:owners.get(e.to)||e.to})).filter(e=>e.from!==e.to);
    const depths=new Map(nodes.map(n=>[n.id,0]));
    // 展开图的坐标在折叠后会留下大段空白，主流程视图按依赖层级重新排布。
    for(let pass=0;pass<nodes.length;pass++){
      let changed=false;
      for(const e of edges)if(depths.get(e.to)<=depths.get(e.from)){
        depths.set(e.to,depths.get(e.from)+1);changed=true;
      }
      if(!changed)break;
    }
    const layers=new Map();
    for(const n of nodes){
      const level=depths.get(n.id);
      if(!layers.has(level))layers.set(level,[]);
      layers.get(level).push(n);
    }
    for(const [level,group] of layers){
      group.sort((a,b)=>a.y-b.y).forEach((n,i)=>{
        n.x=level*192;
        n.y=(i-(group.length-1)/2)*145;
      });
    }
    return {nodes,edges,summary:true};
  }
  function diagram(graph,compact){
    const svg=(name,props={})=>{
      const n=document.createElementNS("http://www.w3.org/2000/svg",name);
      for(const [k,v] of Object.entries(props))n.setAttribute(k,v);
      return n;
    };
    const points=new Map(),w=compact?158:graph.summary?151:176,h=compact?83:58;
    const nodes=graph.nodes;
    const edges=graph.edges;
    if(!nodes.length)return el("span","ws-muted","画布暂无节点");
    const margin=compact?60:30;
    // 沿用画布坐标和真实连线。占用同一位置的节点仅在缩略视图内错开。
    for(const [i,n] of nodes.entries()){
      const x=Number.isFinite(n.x)?n.x:i*240;
      let y=Number.isFinite(n.y)?n.y:0;
      while([...points.values()].some(p=>Math.abs(x-p.x)<w&&Math.abs(y-p.y)<h))y+=h+12;
      points.set(n.id,{x,y});
    }
    const coords=[...points.values()],xs=coords.map(p=>p.x),ys=coords.map(p=>p.y);
    const x0=Math.min(...xs)-margin,y0=Math.min(...ys)-margin;
    const width=Math.max(...xs)+w+margin-x0,height=Math.max(...ys)+h+margin-y0;
    // 单节点也保留可缩放的画布范围，避免默认适配把单个节点放大到占满预览。
    const padX=compact?0:Math.max(0,(690-width)/2),padY=compact?0:Math.max(0,(320-height)/2);
    const root=svg("svg",{viewBox:[x0-padX,y0-padY,width+2*padX,height+2*padY].join(" "),class:"wf-diagram",role:"img",
      "aria-label":"工作流结构，"+nodes.length+" 个节点，"+edges.length+" 条连线"});
    const colors={start:"teal",end:"teal",recall:"blue",knowledge:"blue",llm:"purple",branch:"orange",function:"indigo",api:"blue",flowInput:"cyan",flowOutput:"cyan",human:"orange"};
    const ink=n=>compact?"var(--wf-tone)":"var(--"+(colors[n.type]||"indigo")+")";
    const byId=new Map(nodes.map(n=>[n.id,n]));
    for(const edge of edges){
      const a=points.get(edge.from),b=points.get(edge.to);
      if(!a||!b)continue;
      const from=a.x+(compact?w/2:w),to=b.x+(compact?w/2:0),mid=Math.max(30,Math.abs(to-from)*.46);
      const d="M"+from+" "+(a.y+h/2)+" C"+(from+mid)+" "+(a.y+h/2)+" "+(to-mid)+" "+(b.y+h/2)+" "+to+" "+(b.y+h/2);
      const path=svg("path",{d,fill:"none",stroke:ink(byId.get(edge.from)),opacity:.68,"stroke-width":compact?11:3.5});
      root.append(path);
    }
    for(const n of nodes){
      const {x,y}=points.get(n.id),color=ink(n);
      const g=svg("g",{transform:"translate("+x+" "+y+")","data-node-id":n.id});
      const title=svg("title");title.textContent=n.name;g.append(title);
      if(compact){
        if(n.type==="start"||n.type==="end")g.append(svg("circle",{cx:w/2,cy:h/2,r:h/2,fill:color}));
        else if(n.type==="branch")g.append(svg("path",{d:"M79 -11 143 41 79 94 15 41Z",fill:"var(--surface)",stroke:color,"stroke-width":10}));
        else g.append(svg("rect",{width:w,height:h,rx:20,fill:"var(--surface)",stroke:color,"stroke-width":10}));
        g.append(svg("circle",{cx:w/2,cy:h/2,r:13,fill:["start","end"].includes(n.type)?"var(--surface)":color}));
      }else{
        g.append(svg("rect",{width:w,height:h,rx:12,fill:"var(--surface)",stroke:color,"stroke-width":2.2}));
        const icon=glyph(n.type).firstElementChild;
        if(icon){icon.setAttribute("x",10);icon.setAttribute("y",18);icon.setAttribute("width",22);icon.setAttribute("height",22);icon.style.color=color;g.append(icon);}
        const chars=Array.from(n.label||n.name||n.id);
        const limit=graph.summary?6:8;
        const name=svg("text",{x:40,y:chars.length>limit?25:35,fill:"var(--ink)","font-size":graph.summary?17:16,"font-weight":550});
        name.textContent=chars.slice(0,limit).join("");
        if(chars.length>limit){
          const line=svg("tspan",{x:40,dy:20});
          line.textContent=chars.length>limit*2?chars.slice(limit,limit*2-1).join("")+"…":chars.slice(limit).join("");
          name.append(line);
        }
        g.append(name);
      }
      root.append(g);
    }
    return root;
  }
  function create({list,editorURL,openDialog,refresh,remember,canEdit}){
    const switcher=document.getElementById("workflow-views"),buttons=[...switcher.children];
    let mode="table",items=[],selected=null,observer,controller,detailController;
    try{
      const stored=localStorage.getItem(viewKey);
      if(buttons.some(b=>b.dataset.view===stored))mode=stored;
    }catch{}
    function commands(row,compact){
      const actions=el("div","flow-actions");
      if(!canEdit(row.id))return actions;
      for(const [cmd,label,symbol] of [["rename","改名","inspect"],["delete","删除","trash"]]){
        if(cmd==="delete"&&(row.kind==="agentTemplate"||mainFlow(row)))continue;
        const b=action(compact?"":label,"ws-icon",()=>openDialog(cmd,row));
        if(cmd==="rename"){
          const icon=glyph(symbol);
          icon.querySelector("svg").innerHTML='<path d="m14 5 5 5m-16 11 5.5-1.5 12-12a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0l-12 12Z"/>';
          b.append(icon);
        }else b.prepend(glyph(symbol));
        b.setAttribute("aria-label",label+" "+row.name);b.title=label;actions.append(b);
      }
      return actions;
    }
    function links(row,withAgent=true){
      const group=el("div","flow-card-bottom");
      group.append(link("打开画布",editorURL(row.id),"ws-open"),link("执行日志",ModelWorkspace.logURL({workflowId:row.id})));
      if(row.agentId&&withAgent)group.append(link("配置 Agent",agentURL(row)));
      return group;
    }
    function title(row){
      const name=link(row.name,editorURL(row.id),"wf-title");
      if(row.id===selected)name.setAttribute("aria-current","true");
      name.dataset.catalogId=row.id;name.title=row.name+" · "+row.id;
      return name;
    }
    function card(row,modern=false){
      const c=identify(el("article","flow-card"),row);
      const top=el("div","flow-card-top"),caption=el("div","wf-caption"),h=el("h3");
      h.append(title(row));caption.append(h,roleBadge(row));
      top.append(tile(row),caption,commands(row,modern));c.append(top);
      if(modern){
        const slot=action("读取缩略图…","wf-thumbnail",()=>showPreview(row));
        slot.setAttribute("aria-label","预览 "+row.name);
        slot.title="查看工作流预览";c.append(slot);
      }
      const facts=el("div","flow-meta");
      facts.append(el("span","",row.nodeCount+" 个节点"),el("span","",row.edgeCount+" 条连线"),el("span","","修订 "+row.revision));
      c.append(facts);
      if(row.path||descriptive(row)){
        const summary=el("small","dir-meta",[row.path,descriptive(row)].filter(Boolean).join(" · "));
        summary.title=summary.textContent+" · "+row.id;c.append(summary);
      }
      const state=el("div","wf-state");
      const updated=el("small","flow-updated","更新于 "+time(row.updatedAt));
      state.append(evidence(row),updated);c.append(state,links(row));return c;
    }
    function table(){
      const table=el("table","wf-table"),head=table.createTHead().insertRow(),body=table.createTBody();
      table.setAttribute("aria-label","我的工作流");
      for(const title of ["工作流名称","类型 / 用途","所属分类","节点 / 连线","修订","运行情况","更新时间","操作"]){
        const cell=el("th","",title);cell.scope="col";head.append(cell);
      }
      for(const r of items){
        const tr=identify(body.insertRow(),r);tr.classList.add("flow-card");
        const rowName=el("div","wf-name"),text=el("div","wf-caption");
        text.append(title(r));
        const hint=descriptive(r);
        if(hint){const sub=el("small","dir-meta",hint);sub.title=hint;text.append(sub);}
        rowName.append(tile(r),text);
        tr.insertCell().append(rowName);
        tr.insertCell().append(roleBadge(r,true));
        const path=tr.insertCell();
        path.textContent=r.path?.split(" / ").pop()||"未分类";path.title=r.path||"未分类";
        tr.insertCell().textContent=r.nodeCount+" / "+r.edgeCount;
        const revision=tr.insertCell();
        revision.textContent=String(r.revision);
        revision.setAttribute("aria-label","修订 "+r.revision);
        tr.insertCell().append(evidence(r));
        const when=tr.insertCell();when.title=time(r.updatedAt);when.textContent=when.title.slice(5,16);
        const tools=el("div","wf-row-actions");
        tools.append(links(r,false),commands(r,true));tr.insertCell().append(tools);
        tr.addEventListener("click",e=>{if(!e.target.closest("button,a")&&!window.getSelection()?.toString())showPreview(r);});
      }
      return table;
    }
    // 只取得当前卡片加载所需的数据，不把提示词、配置和凭据放进 DOM 或浏览器存储。
    async function readGraph(row,host,signal,compact){
      try{
        const saved=await ModelUIRequest("/workflows/"+encodeURIComponent(row.id),{signal});
        if(signal.aborted||!host.isConnected)return;
        if(saved.id!==row.id||saved.revision!==row.revision){
          if(compact)host.textContent="修订已更新，点击核对";
          else host.replaceChildren("画布已有新修订。",action("刷新列表","ws-link",refresh));
          return;
        }
        const graph=saved.graph;
        if(compact){host.replaceChildren(diagram(graph,true));return;}
        const groups=window.CanvasInstances?.groups?.(graph)||[];
        // 只留绘图所需信息，切换折叠状态不会重复请求完整工作流。
        const topology={nodes:graph.nodes.map(({id,type,name,x,y})=>({id,type,name,x,y})),edges:graph.edges.map(({from,to})=>({from,to}))};
        previewGraph(host,topology,groups.length?summaryGraph(topology,groups):null,groups.length);
      }catch(err){
        if(signal.aborted||!host.isConnected)return;
        if(err.status===401||err.status===403){
          clear();
          const denied=WorkspaceUI.empty("暂时无法查看工作流",err.message);
          denied.append(action("重新加载列表","ws-link",refresh));list.append(denied);
          return;
        }
        if(compact)host.textContent="缩略图不可用，点击查看";
        else host.replaceChildren(el("span","",err.message),action("重新加载","ws-link",()=>readGraph(row,host,signal,false)));
      }
    }
    function previewGraph(host,expanded,collapsed,count,fold=true){
      const map=diagram(fold&&collapsed?collapsed:expanded,false);
      if(map.localName!=="svg"){host.replaceChildren(map);return;}
      const scroll=el("div","wf-scroll"),tools=el("div","wf-map-tools");
      scroll.tabIndex=0;scroll.setAttribute("aria-label","只读画布，可放大后滚动查看");
      scroll.addEventListener("pointerdown",event=>{
        if(event.button!==0||!event.isPrimary||
            (scroll.scrollWidth<=scroll.clientWidth&&scroll.scrollHeight<=scroll.clientHeight))return;
        const originX=scroll.scrollLeft+event.clientX,originY=scroll.scrollTop+event.clientY;
        scroll.setPointerCapture(event.pointerId);
        scroll.classList.add("panning");
        scroll.onpointermove=move=>{
          if(move.pointerId===event.pointerId)scroll.scrollTo(originX-move.clientX,originY-move.clientY);
        };
        scroll.onlostpointercapture=()=>{
          scroll.onpointermove=null;scroll.classList.remove("panning");
        };
      });
      if(collapsed){
        const toggle=action(fold?"展开 "+count+" 个子流程":"折叠子流程","ws-link",()=>{
          previewGraph(host,expanded,collapsed,count,!fold);
          host.querySelector(".wf-map-tools .ws-link").focus();
        });
        toggle.setAttribute("aria-expanded",String(!fold));tools.append(toggle);
      }
      const drawing=map.viewBox.baseVal;
      const fit=()=>{map.style.width=map.style.height="100%";scroll.classList.remove("zoomed");};
      const scale=step=>{
        const visible=Math.min(map.clientWidth/drawing.width,map.clientHeight/drawing.height);
        const min=Math.min(scroll.clientWidth/drawing.width,scroll.clientHeight/drawing.height);
        const ratio=Math.min(Math.max(min*1.5,2),Math.max(min,visible*step));
        if(ratio<=min)return fit();
        const x=(scroll.scrollLeft+scroll.clientWidth/2)/map.clientWidth,y=(scroll.scrollTop+scroll.clientHeight/2)/map.clientHeight;
        scroll.classList.add("zoomed");
        map.style.width=Math.max(scroll.clientWidth,drawing.width*ratio)+"px";
        map.style.height=Math.max(scroll.clientHeight,drawing.height*ratio)+"px";
        scroll.scrollTo(x*map.clientWidth-scroll.clientWidth/2,y*map.clientHeight-scroll.clientHeight/2);
      };
      for(const [name,icon,fn] of [["缩小","minus",()=>scale(.67)],["适应全图","fit",fit],["放大","plus",()=>scale(1.5)]]){
        const b=action("","ws-icon",fn);b.title=name;b.setAttribute("aria-label",name);b.append(glyph(icon));tools.append(b);
      }
      scroll.append(map);host.replaceChildren(scroll,tools);
    }
    function cards(){
      const targets=new Map(),queue=new Set(),signal=controller.signal;
      let pending=0;
      // 仅加载视口内的缩略图，限制并发；滚过尚未开始的卡片时将其移出队列。
      function drain(){
        while(!signal.aborted&&pending<3&&queue.size){
          const host=queue.values().next().value;
          queue.delete(host);observer.unobserve(host);
          if(!host.isConnected)continue;
          pending++;
          readGraph(targets.get(host),host,signal,true).finally(()=>{pending--;drain();});
        }
      }
      observer=new IntersectionObserver(entries=>{
        if(signal.aborted)return;
        for(const e of entries)if(e.isIntersecting)queue.add(e.target);else queue.delete(e.target);
        drain();
      },{root:list});
      for(const row of items){
        const article=card(row,true),host=article.querySelector(".wf-thumbnail");
        targets.set(host,row);list.append(article);observer.observe(host);
      }
    }
    function split(reordered){
      const nav=el("div","wf-picker"),entries=el("div","wf-entries"),detail=el("article","wf-detail");
      nav.append(el("strong","wf-count","本页工作流 · "+items.length),entries);
      list.append(nav,detail);
      function select(row,focus=false){
        selected=row.id;
        for(const b of entries.children){
          const active=b.dataset.catalogId===selected;
          b.setAttribute("aria-pressed",String(active));b.tabIndex=active?0:-1;
        }
        const target=entries.querySelector('[aria-pressed="true"]');
        if(focus)target.focus({preventScroll:true});
        target.scrollIntoView({block:"nearest"});
        if(focus)remember(selected);
        const top=el("div","flow-card-top"),cap=el("div","wf-caption");
        // 预览最窄时约能容纳十个汉字。只拆分含长标识的连续混排标题，保留短词和英文词组的换行规则。
        const mixedId=/\w{10}/.test(row.name)&&/\p{Script=Han}/u.test(row.name)&&!/\s/.test(row.name);
        cap.append(el("h3",mixedId?"wf-mixed-id":"",row.name),el("small","dir-meta",[row.path,role(row),descriptive(row)].filter(Boolean).join(" · ")));
        top.append(tile(row),cap,commands(row,true));
        const meta=el("div","flow-meta");
        for(const name of [row.nodeCount+" 个节点",row.edgeCount+" 条连线","修订 "+row.revision])
          meta.append(el("span","",name));
        meta.append(el("small","flow-updated","更新于 "+time(row.updatedAt)));
        const box=el("div","wf-map","正在读取画布…"),status=el("div","wf-activity"),bottom=links(row);
        status.append(glyph("history"),el("strong","","运行记录"),evidence(row));
        const id=el("code","","ID "+row.id.slice(0,8));id.title=row.id;bottom.prepend(id);
        identify(detail,row);detail.replaceChildren(top,meta,box,status,bottom);
        detailController?.abort();detailController=new AbortController();
        void readGraph(row,box,detailController.signal,false);
      }
      for(const r of items){
        const b=identify(action("","wf-entry",()=>select(r)),r);b.dataset.catalogId=r.id;
        b.title=r.name+" · "+r.id;
        const cap=el("div","wf-caption");
        cap.append(el("strong","",r.name),el("small","",r.nodeCount+" 个节点 · 修订 "+r.revision));
        b.append(tile(r),cap,glyph("right"));
        entries.append(b);
      }
      entries.addEventListener("keydown",e=>{
        const next={ArrowDown:e.target.nextElementSibling,ArrowUp:e.target.previousElementSibling,
          Home:entries.firstElementChild,End:entries.lastElementChild};
        if(!Object.hasOwn(next,e.key)||e.metaKey||e.ctrlKey||e.altKey)return;
        e.preventDefault();
        const target=next[e.key];
        if(target&&target!==e.target)select(items.find(r=>r.id===target.dataset.catalogId),true);
      });
      const match=items.find(r=>r.id===selected);
      if(!match&&selected&&reordered){
        // 重排会回到首页，不要把原选中对象的操作悄悄换成另一个工作流。
        selected=null;
        entries.firstElementChild.tabIndex=0;
        for(const b of entries.children)b.setAttribute("aria-pressed","false");
        const message=el("p","ws-muted","排序后原工作流不在本页，请从列表重新选择。");
        message.setAttribute("role","status");detail.append(message);
      }else select(match||items[0]);
    }
    function clear(){
      observer?.disconnect();controller?.abort();detailController?.abort();
      items=[];list.replaceChildren();
    }
    // 请求切换分类、条件或页面时，不能让旧缩略图或上一次选中的详情继续绘制。
    new MutationObserver(()=>{if(list.inert)clear();}).observe(list,{attributes:true,attributeFilter:["inert"]});
    function render(rows,focusId,reordered){
      clear();items=rows;switcher.hidden=false;
      if(focusId)selected=focusId;
      controller=new AbortController();
      list.dataset.view=mode;list.scrollTop=0;
      for(const b of buttons)b.setAttribute("aria-pressed",String(b.dataset.view===mode));
      if(!rows.length)return;
      if(mode==="cards")cards();
      else if(mode==="table")list.append(table());
      else split(reordered);
    }
    function setMode(key,anchor){
      if(key===mode)return;
      // 在三种视图间切换时用同一工作流定位，避免按不同高度的卡片和表格行换算滚动量。
      if(items.length&&!list.inert){
        const viewport=list.getBoundingClientRect();
        const rows=[...list.querySelectorAll("[data-catalog-id]")];
        const visible=node=>{
          const rect=node.getBoundingClientRect();
          return rect.bottom>viewport.top+(mode==="table"?42:0)&&rect.top<viewport.bottom;
        };
        const current=rows.find(node=>node.dataset.catalogId===selected);
        selected=anchor||(current&&visible(current)?selected:rows.find(visible)?.dataset.catalogId);
      }
      mode=key;
      try{localStorage.setItem(viewKey,key);}catch{}
      if(items.length&&!list.inert){
        render(items);
        const target=selected&&list.querySelector('[data-catalog-id="'+CSS.escape(selected)+'"]');
        if(target){
          target.scrollIntoView({block:"nearest"});
          remember(selected);
        }
      }
      else{
        list.dataset.view=mode;
        for(const b of buttons)b.setAttribute("aria-pressed",String(b.dataset.view===mode));
      }
    }
    function showPreview(row){
      setMode("preview",row.id);
      list.querySelector(".wf-entry[aria-pressed=true]")?.focus({preventScroll:true});
    }
    for(const button of buttons)button.onclick=()=>setMode(button.dataset.view);
    selected=new URLSearchParams(location.search).get("focus")||history.state?.dirFocus;
    return {render,card,clear};
  }
  window.WorkflowViews={create};
})();
