(function () {
  "use strict";
  const canvasStates = {pending:"pending", running:"running", waiting_approval:"waiting", succeeded:"done",
    failed:"failed", skipped:"skipped", cancelled:"stopped", unreached:"unreached"};

  window.createRequestReplay = function ({runId, initialNode, stepToNode, inspectNode}) {
    const $ = id => document.getElementById(id);
    const canvas = $("replay-canvas"), view = $("replay-view"), message = $("replay-loading");
    const map=$("replay-map"),toggle=$("replay-toggle"),skip=$("replay-skip");
    let trace, snapshot, loading = false, steps = [], stepByNode = new Map();
    let recordedEdges = new Set();
    // null 表示全程概览，-1 表示回到首个节点之前。
    let selected=initialNode,watching=!initialNode;
    const playback=new ExecutionPath.Playback(()=>{
      watching=false;
      selected=steps[playback.index]?.nodeId || "";
      draw();
      follow();
      stepToNode(selected);
    });
    function follow(){
      if(snapshot&&!map.hidden&&selected&&(playback.follow||canvas.instances?.owners.has(selected)))canvas.focusNode(selected);
    }
    playback.bind(view,()=>{if(snapshot&&!map.hidden)canvas.fit();},follow);
    canvas.addEventListener("wf-manual-pan",()=>{
      playback.follow=false;
      $("replay-follow").checked=false;
    });
    function draw() {
      if (!trace) return;
      const live=watching&&["queued","running","waiting_approval"].includes(trace.request.status);
      // 实时跟随时控件也使用最新步号；进入终态时停在最后一步，已结束请求初次打开仍显示概览。
      if(live||(watching&&selected)){
        playback.index=steps.length-1;
        watching=live;
        const latest=steps[playback.index]?.nodeId||"";
        if(latest!==selected){
          selected=latest;
          stepToNode(selected);
          follow();
        }
      }
      const cursor=playback.index;
      const node=steps[cursor], item=trace.nodes.find(n=>n.nodeId===selected);
      $("replay-position").textContent=cursor===null ? (item?"全程概览 · "+item.name+" · 未经过":"全程概览") :
        (live?"实时 · ":"")+(cursor+1)+" / "+steps.length+" · "+(node?node.name+" · "+WorkspaceUI.labels[node.state]:"起点");
      $("replay-detail").hidden=!item;
      playback.count=steps.length;
      playback.controls();
      skip.hidden=map.hidden||!steps.length;
      if (!snapshot||map.hidden) return;
      const records = Object.create(null);
      for (const n of trace.nodes) {
        const index = stepByNode.get(n.nodeId);
        if (cursor === null || (index !== undefined && index <= cursor)) {
          records[n.nodeId] = {state:canvasStates[n.state],degraded:n.degraded};
        }
      }
      const confirmed=snapshot.run.lastSeq>trace.request.lastSeq
        ? new Set(snapshot.graph.edges.filter(e=>recordedEdges.has(e.id)&&records[e.from]?.state==="done"&&stepByNode.has(e.to)).map(e=>e.id))
        : recordedEdges;
      const projection=ExecutionPath.project(snapshot.graph,confirmed,steps.map(n=>n.nodeId),cursor);
      canvas.setTrace(records,projection.taken,projection.current,true);
      canvas.setSelection(selected ? {kind:"node",id:selected} : null);
      $("replay-edge-count").textContent=projection.taken.size+" / "+snapshot.graph.edges.length+" 条连线"+(projection.missing?" · 部分步骤缺少连线记录":"");
    }
    function update(latest) {
      trace = latest;
      steps = trace.nodes.filter(n=>n.visited);
      stepByNode = new Map(steps.map((n,i)=>[n.nodeId,i]));
      if(!watching&&selected)playback.index=stepByNode.get(selected)??null;
      view.hidden=false;
      draw();
      loadCanvas();
    }

    // 步号和回放只依赖日志。按需加载快照，失败或慢响应均不重置游标。
    async function loadCanvas(){
      if(map.hidden||loading||snapshot?.run.lastSeq>=trace.request.lastSeq)return;
      const target=trace.request.lastSeq;
      loading=true;
      $("replay-retry").hidden=true;
      message.textContent="正在读取运行画布…";
      message.hidden=false;
      try {
        const [fresh]=await Promise.all([
          ModelWorkspace.snapshot(runId),
          customElements.get("workflow-canvas")||import("../../shared/canvas/canvas.js?v=6de8b9ed55")
        ]);
        if(!snapshot){
          canvas.setGraph(fresh.graph);
          canvas.readOnly=true;
          bindCanvasKeys(fresh.graph);
          canvas.hidden=false;
          $("replay-help").hidden=false;
          canvas.fit();
        }
        snapshot=fresh;
        recordedEdges=new Set(fresh.takenEdges);
        message.hidden=true;
        view.querySelector(".replay-legend").hidden=map.hidden;
        draw();
        follow();
      } catch(error) {
        message.textContent=(snapshot?"画布未更新，仍显示上次快照。":"无法读取画布，可继续查看执行步骤。")+error.message;
        $("replay-retry").hidden=false;
        return;
      } finally {loading=false;}
      if(trace.request.lastSeq>target)loadCanvas();
    }

    function bindCanvasKeys(graph){
      // 只读连线无操作。整个画布只有一个入口，节点和子流程按钮用方向键浏览。
      for(const hit of canvas.querySelectorAll(".edge-hit")){
        hit.removeAttribute("tabindex");
        hit.removeAttribute("role");
      }
      for(const node of graph.nodes){
        canvas.nodeEls.get(node.id).querySelector(".node-main").setAttribute("aria-label","查看"+node.name+"的运行数据");
      }
      const surface=canvas.surface;
      surface.setAttribute("aria-describedby","replay-help");
      const actions=[...surface.querySelectorAll(".node-main,.instance-toggle")];
      for(const action of actions)action.tabIndex=-1;
      surface.addEventListener("keydown",event=>{
        const entering=event.target===surface&&event.key==="Enter";
        if(!entering&&!actions.includes(event.target))return;
        const visible=actions.filter(button=>!button.closest("[hidden]"));
        let next;
        if(entering)next=visible.find(button=>button.closest(".wf-node").dataset.id===selected)||visible[0];
        else if(event.key==="Escape")next=surface;
        else if(["ArrowLeft","ArrowUp","ArrowDown","ArrowRight"].includes(event.key)){
          const delta=["ArrowLeft","ArrowUp"].includes(event.key)?-1:1;
          next=visible[visible.indexOf(event.target)+delta]||event.target;
        }else return;
        event.preventDefault();
        if(!next)return;
        playback.stop();
        playback.controls();
        if(next!==surface)canvas.focusNode(next.closest(".wf-node").dataset.id);
        canvas.scrollIntoView({block:"nearest"});
        next.focus({preventScroll:true});
      });
    }
    toggle.onclick=()=>{
      map.hidden=!map.hidden;
      toggle.setAttribute("aria-expanded",String(!map.hidden));
      toggle.textContent=map.hidden?"展开画布":"收起画布";
      $("replay-follow").parentElement.hidden=map.hidden;
      view.querySelector(".replay-legend").hidden=map.hidden||!snapshot;
      draw();
      if(!map.hidden){
        if(snapshot)canvas.fit();
        follow();
        loadCanvas();
      }
    };
    skip.onclick=()=>{
      const target=$("request-path").querySelector("[aria-current]")||$("request-path").querySelector(".path-step");
      target?.focus();
    };
    $("replay-detail").onclick = () => {
      playback.stop();
      playback.controls();
      $("record-panel").focus({preventScroll:true});
      $("record-panel").scrollIntoView({block:"start"});
    };
    $("replay-retry").onclick = loadCanvas;
    canvas.addEventListener("wf-select", e => {
      if (e.detail.kind === "node") inspectNode(e.detail.id);
    });
    window.addEventListener("pagehide",()=>playback.stop());
    return {update, select(node) {
      watching=false;
      playback.stop();
      selected = node;
      playback.index = stepByNode.get(node) ?? null;
      draw();
      follow();
    }};
  };
})();
