(async function () {
  "use strict";
  if(document.documentElement.dataset.openingWorkspace==="true")return;

  const {
    types,
    groups,
    icon,
    ports,
    makeNode,
    example,
    validateGraph,
    runGraph,
    id
  } = window.FlowKit;
  const $ = selector => document.querySelector(selector);
  const canvas = $("#stage"),
    studio = $("#studio"),
    panel = $("#inspector"),
    body = $("#panel-body"),
    library = $("#library");
  canvas.querySelector('[data-cmd="undo"]').id="undo";
  canvas.querySelector('[data-cmd="redo"]').id="redo";
  const storageKey = "model-ui.workflow.v1";
  const httpPage = /^https?:$/.test(location.protocol);
  const route=new URLSearchParams(location.search);
  const workflowListURL = "./workflows.html" + ModelWorkspace.params({
    q: route.get("listQ"), kind: route.get("listKind"), type: route.get("listType"),
    category: route.get("listCategory"), sort: route.get("listSort"),
    size: route.get("listSize"), page: route.get("listPage"),
    focus: route.has("listPage") ? route.get("workflow") : null
  });
  const generalNodes = new Set(["start", "end", "llm", "branch", "classify", "merge", "prompt", "text", "variable"]);
  for (const link of document.querySelectorAll('a[href="./workflows.html"]')) link.href = workflowListURL;

  // 显式传入 run 就进入快照入口。空编号也要报错，避免意外回退到可编辑草稿。
  const runRequested = httpPage && route.has("run");
  const linkedRun = runRequested ? route.get("run") : null;
  const workflowId = httpPage && !runRequested ? route.get("workflow") : null;
  const targetNode = route.get("node");
  const targetEdge = route.get("edge");
  const cacheSuffix = workflowId ? "." + workflowId : (linkedRun ? ".snapshot." + linkedRun : "");
  const remote = new window.ModelBackendRuns(cacheSuffix, workflowId);
  const managed = workflowId ? new window.ManagedWorkflowEditor(workflowId, workspaceState) : null;
  if (window.parent !== window && managed) {
    window.modelUIResourceBeforeClose = async () => {
      if(managed.locked)return true;
      if (!managed.pending && !managed.saving) return true;
      try {
        await managed.flush();
        return true;
      } catch (error) {
        return confirm(error.message+(managed.durable?"\n暂存本页修改并返回 Agent？再次打开这个流程可继续处理。":"\n本页修改尚未保存，关闭后将丢失。确认放弃并返回 Agent？"));
      }
    };
  }
  const modeStorageKey=workflowId?"model-ui.run-mode."+workflowId:"model-ui.run-mode";
  let runMode = httpPage ? "backend" : "local";
  try { if (httpPage && localStorage.getItem(modeStorageKey) === "local") runMode = "local"; } catch {}
  if(linkedRun)runMode="backend";
  let healthNote = "";
  let modelProfiles=[], defaultModel="";
  const serverStates = {
    queued: "queued", pending: "pending", running: "running", waiting_approval: "waiting",
    succeeded: "done", failed: "failed", cancelled: "stopped", skipped: "skipped"
  };
  const labels = {
    idle: "待运行", queued:"排队中", submitting:"提交中", loading:"读取中", pending:"未开始",
    running: "运行中",
    waiting: "待确认",
    done: "已完成",
    failed: "失败", unreached:"未到达",
    stopped: "已停止",
    skipped: "未执行"
  };
  let graph,
    selection = null,
    panelMode = null,
    nodeTab = "config",
    testInput = "",
    session = null,
    toastTimer,
    themeChoice,
    savedIssue = "";
  const past = [],
    future = [];
  const themeMedia = matchMedia("(prefers-color-scheme:dark)");
  const el = (tag, className, text) => {
    const e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined) e.textContent = text;
    return e;
  };
  const glyph = name => {
    const span = el("span");
    span.innerHTML = icon(name);
    return span;
  };
  const btn = (text, cls, action, symbol) => {
    const b = el("button", cls);
    b.type = "button";
    if (symbol) b.append(glyph(symbol));
    b.append(document.createTextNode(text));
    b.addEventListener("click", action);
    return b;
  };
  function notify(text) {
    clearTimeout(toastTimer);
    $("#toast").textContent = text;
    toastTimer = setTimeout(() => {
      $("#toast").textContent = "";
    }, 2700);
  }
  function theme(value, persist = false) {
    document.documentElement.dataset.theme = value;
    if (persist) {
      themeChoice = value;
      try {
        localStorage.setItem("model-ui-theme", value);
      } catch {}
    }
    const dark = value === "dark";
    $("#theme").innerHTML = icon(dark ? "sun" : "moon");
    $("#theme").ariaLabel = dark ? "切换浅色模式" : "切换深色模式";
    $("#theme").title = $("#theme").ariaLabel;
    if (canvas.graph) canvas.drawMap();
  }
  function setSaved(ok = true, message = "已保存到本机") {
    $("#save-state").textContent = message;
    $("#save-state").dataset.ok = String(ok);
  }
  function save() {
    if(linkedRun)return;
    if(managed){managed.update(graph);return;}
    try {
      localStorage.setItem(storageKey, JSON.stringify(graph));
      setSaved();
    } catch {
      setSaved(false, "当前页暂存");
    }
  }
  function startNode() {
    return graph.nodes.find(n => n.type === "start");
  }
  function resetInput() {
    testInput = startNode().config.sample;
  }
  function remember() {
    past.push(JSON.stringify(graph));
    if (past.length > 60) past.shift();
    future.length = 0;
  }
  function clearSession() {
    if (session) {
      const old = session;
      session = null;
      old.debug?.dispose();
      if (old.remote) remote.detach();
      else old.controller.abort();
    }
    canvas.setTrace({}, new Set(),new Set(),false);
    if(managed&&new URLSearchParams(location.search).has("run"))history.replaceState(null,"",ModelWorkspace.workflowURL(workflowId));
  }
  function viewGraph() { return session?.remote && session.graph ? session.graph : graph; }
  function readOnly() { return Boolean(linkedRun || session?.remote && session.graph); }
  function lockWorkspace() {
    // 账号变化时同时清掉运行、历史栈和可见内容，避免新成员看到上一人的数据。
    window.helmSessionChanged = true;
    remote.detach();
    remote.clearPending();
    session?.controller?.abort();
    session?.debug?.dispose();
    graph = null;
    selection = null;
    session = null;
    panelMode = null;
    testInput = "";
    past.length = future.length = 0;
    for (const dialog of document.querySelectorAll("dialog")) {
      if (dialog.open) dialog.close();
      dialog.remove();
    }
    studio.hidden = true;
    studio.inert = true;
    studio.replaceChildren();
    $(".top-actions").inert = true;
    document.title = "画布需要重新载入 · Helm";
  }

  function workspaceState(kind, message, detail = "") {
    if (kind === "locked") {
      lockWorkspace();
      kind = "missing";
    }
    setSaved(kind === "saved", message);
    $("#workspace-notice").hidden = !["offline", "conflict", "missing"].includes(kind);
    $("#workspace-message").textContent = detail || message;
    $("#reload-definition").hidden = kind !== "conflict" && kind !== "missing";
    $("#copy-definition").hidden = kind !== "conflict" || !managed?.pending;
  }

  function returnToDraft() {
    if (linkedRun) {
      const node = selection?.kind === "node" ? selection.id : targetNode;
      const href = session?.workflowAvailable ? ModelWorkspace.workflowURL(session.workflowId, node) : workflowListURL;
      remote.detach();
      location.assign(href);
      return;
    }
    clearSession();
    selection = null;
    redraw();
    resetInput();
    closePanel();
    openPanel("run");
  }

  function snapshotLabels() {
    if (!linkedRun || !session?.workflowId) return [];
    const labels = [session.workflowRevision ? "修订 " + session.workflowRevision : "修订未知"];
    if (!session.workflowAvailable) labels.push("原画布已删除");
    else if (session.liveRevisionUnknown) labels.push("当前修订待核实");
    else if (session.currentWorkflow?.revision && session.currentWorkflow.revision !== session.workflowRevision) {
      labels.push("当前修订 " + session.currentWorkflow.revision);
    }
    return labels;
  }

  function counts() {
    const view = viewGraph();
    const locked = readOnly();
    const general = view.workflowType === "general";
    const parts = [];
    if (locked) parts.push("运行快照", "只读", ...snapshotLabels());
    if (general) parts.push("通用", "system." + view.outputKey);
    parts.push(view.nodes.length + " 个节点", view.edges.length + " 条连线");
    $("#graph-count").textContent = parts.join(" · ");
    if (locked || document.activeElement !== $("#flow-name")) $("#flow-name").value = view.name;
    $("#flow-name").readOnly=locked;
    $("#back-draft").hidden=!locked && !(session?.remote && session.runId);
    if(linkedRun)$("#back-draft").textContent=session?.workflowAvailable?"打开当前画布":"工作流管理";
    $("#editor-logs").href=ModelWorkspace.logURL(session?.runId?{runId:session.runId}:workflowId?{workflowId}:{});
    $("#save-definition").hidden=!managed||locked;
    $("#open-templates").hidden=$("#open-generate").hidden=locked;
    $("#open-templates").disabled=locked||general;
    $("#open-generate").disabled=locked||general||!httpPage;
    $("#open-library").disabled=locked;
    $("#node-list").querySelectorAll("button").forEach(b=>b.disabled=locked);
    updateLocator();
    canvas.readOnly=locked;
    document.title = view.name + " · 大模型工作流画布 · Helm";
    $("#undo").disabled = locked || !past.length;
    $("#redo").disabled = locked || !future.length;
  }
  function redraw() {
    const view=viewGraph();canvas.setGraph(view);
    if (selection && !(selection.kind === "node" ? view.nodes : view.edges).some(x => x.id === selection.id)) selection = null;
    canvas.setSelection(selection);
    counts();
  }
  function mutate(action, {
    next,
    layoutOnly = false,
    discharge = false
  } = {}) {
    if (readOnly()) {redraw();notify("返回草稿后可编辑工作流");return false;}
    const draft = structuredClone(graph);
    try {
      action(draft);
      const clean = validateGraph(draft);
      remember();
      if (!layoutOnly) clearSession();
      if(discharge)canvas.fx?.dischargeRemoved(clean);
      graph = clean;
    } catch (error) {
      notify(error.message);
      return false;
    }
    if (next !== undefined) selection = next;
    redraw();
    save();
    if (panelMode === "selection" && !selection) closePanel();else if (panelMode) drawPanel();
    return true;
  }
  function replaceGraph(next) {
    if(readOnly()){notify("请先返回可编辑画布");return false;}
    let clean;
    try {
      clean = validateGraph(next);
      if(managed){
        if(graph.workflowType==="general"){
          if(clean.nodes.some(n=>n.config.toolPolicy))throw Error("通用前置工作流不能执行 MCP 工具。");
          clean.workflowType="general";clean.outputKey=graph.outputKey;
        }else{
          delete clean.workflowType;delete clean.outputKey;
        }
      }
    } catch (error) {
      notify(error.message);
      return false;
    }
    remember();
    clearSession();
    graph = clean;
    selection = null;
    resetInput();
    closePanel();
    closeLibrary();
    drawLibrary();
    redraw();
    save();
    requestAnimationFrame(() => canvas.fit(true));
    return true;
  }
  function historyMove(undo) {
    if (readOnly()) return;
    const previousType=graph.workflowType;
    const source = undo ? past : future,
      dest = undo ? future : past;
    if (!source.length) return;
    dest.push(JSON.stringify(graph));
    clearSession();
    canvas.fx?.resetCables();
    graph = JSON.parse(source.pop());
    if(graph.workflowType!==previousType)drawLibrary();
    selection = null;
    resetInput();
    closePanel();
    redraw();
    save();
  }
  function bindEdit(input, current, write, affectsRun = true) {
    let grouped = false;
    input.addEventListener("focus", () => {
      grouped = false;
    });
    const event = input.tagName === "SELECT" ? "change" : "input";
    input.addEventListener(event, () => {
      if (input.value === current()) return;
      if (!grouped) {
        remember();
        grouped = true;
      }
      if (affectsRun) clearSession();
      write(input.value);
      redraw();
      save();
    });
    if (input.tagName === "SELECT") input.addEventListener("change", () => {
      grouped = false;
    });
  }
  function closeLibrary() {
    library.classList.remove("open");
    $(".library-shade").hidden = true;
    $("#open-library").setAttribute("aria-expanded", "false");
  }
  function openLibrary() {
    library.classList.add("open");
    $(".library-shade").hidden = false;
    $("#open-library").setAttribute("aria-expanded", "true");
    (matchMedia("(pointer: coarse)").matches ? $(".close-library") : $("#node-search")).focus();
  }
  function drawLibrary() {
    const list = $("#node-list"),
      q = $("#node-search").value.trim().toLowerCase();
    const general=graph.workflowType==="general";
    list.replaceChildren();
    let count = 0;
    for (const group of groups) {
      const entries = Object.entries(types).filter(([type, spec]) => {
        if (spec.group !== group || (general && !generalNodes.has(type))) return false;
        // 保留已有条件节点的旧图入口，新 Agent 图在连线上配置路由。
        if (type === "branch" && !general && !graph.nodes.some(node => node.type === "branch")) return false;
        return `${type} ${spec.title} ${spec.desc} ${group}`.toLowerCase().includes(q);
      });
      if (!entries.length) continue;
      list.append(el("h3", "", group));
      for (const [type, t] of entries) {
        count++;
        const b = el("button", "library-item");
        b.type = "button";
        b.disabled = readOnly();
        b.dataset.color = t.color;
        b.dataset.type = type;
        b.ariaLabel = "拖入" + t.title + "节点";
        b.title = t.desc + " · 拖入画布";
        const chip = el("span", "lib-icon");
        chip.innerHTML = icon(type);
        const grip = el("span", "drag-grip", "⠿");
        grip.setAttribute("aria-hidden", "true");
        b.append(chip, el("span", "", t.title), grip);
        list.append(b);
      }
    }
    $("#node-type-count").textContent = count;
    if (!count) list.append(el("p", "empty", "没有匹配的节点。"));
  }
  function insertOnEdge(draft, node, edgeId, segment) {
    const at = draft.edges.findIndex(edge => edge.id === edgeId);
    if (at < 0 || !FlowKit.canInsertOnEdge(node.type)) throw Error("目标连线已变化，请重新拖入。");
    const edge = draft.edges[at];
    const points = edge.points || [];

    // 原出口仍控制选路和暂停。插入点只切分路径，后半段从新节点的单一出口开始。
    const incoming = {
      id: id("e"), from: edge.from, port: edge.port, to: node.id,
      points: points.slice(0, segment)
    };
    if (edge.route) incoming.route = edge.route;
    if (edge.breakpoint) incoming.breakpoint = edge.breakpoint;
    const outgoing = {
      id: id("e"), from: node.id, port: ports(node.type)[0].id, to: edge.to,
      points: points.slice(segment)
    };
    draft.edges.splice(at, 1, incoming, outgoing);
    window.WireLabRenderers?.openInsertionSpace(draft, edge, node.id, canvas.mobile);
  }

  function addNode(type, x, y, edgeId, segment = 0, origin = null) {
    if (readOnly()) return;
    if(graph.workflowType==="general"&&!generalNodes.has(type)){notify("此节点不可用于通用工作流。");return;}
    closeLibrary();
    if (!Object.hasOwn(types, type)) return;
    if (type === "start") {
      inspect({
        kind: "node",
        id: startNode().id
      });
      notify("已选中当前工作流的开始节点");
      return;
    }
    const node = makeNode(type, id("n"), x, y);
    if (mutate(g => {
      g.nodes.push(node);
      if (origin) {
        const link = origin.kind === "out"
          ? {from: origin.node, port: origin.port, to: node.id}
          : {from: node.id, port: ports(node.type)[0].id, to: origin.node};
        g.edges.push({id: id("e"), ...link});
      }
      if (edgeId) insertOnEdge(g, node, edgeId, segment);
    }, {
      next: {
        kind: "node",
        id: node.id
      }
    })) inspect({
      kind: "node",
      id: node.id
    });
  }
  function bindPaletteDrag() {
    const list = $("#node-list");
    let drag = null, ghost = null;
    function showGhost(x, y) {
      if (!ghost) {
        closeLibrary();
        ghost = el("div", "palette-ghost");
        ghost.setAttribute("aria-hidden", "true");
        const copy=el("span","ghost-copy");
        copy.append(el("strong","",types[drag.type].title),el("small"));
        ghost.append(glyph(drag.type),copy);
        document.body.append(ghost);
      }
      drag.x = x;
      drag.y = y;
      ghost.style.left = x + "px";
      ghost.style.top = y + "px";
      const inside=canvas.surface.contains(document.elementFromPoint(x,y));
      const invalidEdge=inside&&!FlowKit.canInsertOnEdge(drag.type)&&canvas.fx?.enabled("insert")!==false&&canvas.edgeAt(x,y);
      ghost.dataset.over = String(inside&&!invalidEdge);
      drag.target = canvas.previewDrop(drag.type,x,y);
      ghost.dataset.splice=String(Boolean(drag.target));
      ghost.style.setProperty("--ghost-scale",String(canvas.view.k));
      ghost.style.width=canvas.nodeWidth+"px";ghost.style.height=canvas.nodeHeight+"px";
      const continuation=canvas.overContinuation(x,y);
      ghost.querySelector("small").textContent=!inside?"移到画布内放置":invalidEdge?"仅单出口节点可插入连线":
        continuation?(canvas.canContinue(drag.type)?"松开创建并续接":"请选择兼容节点"):drag.target?"松开插入连线":"松开放置";
    }
    function finish(drop = false) {
      if (!drag) return;
      const {type, pointer, x, y, target} = drag;
      const place = drop && ghost && canvas.surface.contains(document.elementFromPoint(x,y));
      drag = null;
      ghost?.remove();
      ghost = null;
      if (pointer != null && list.hasPointerCapture(pointer)) list.releasePointerCapture(pointer);
      canvas.previewDrop(null,x,y);
      if (place) canvas.dropNode(type,x,y,target);
    }
    list.addEventListener("pointerdown", e => {
      const item = e.target.closest(".library-item");
      if (drag || !item || item.disabled || !e.isPrimary || e.button !== 0) return;
      drag = {type:item.dataset.type, pointer:e.pointerId, x:e.clientX, y:e.clientY,
        scrollRow:e.pointerType === "touch" && !e.target.closest(".drag-grip")};
      list.setPointerCapture(e.pointerId);
    });
    list.addEventListener("pointermove", e => {
      if (drag?.pointer !== e.pointerId) return;
      if (!ghost) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.hypot(dx,dy) < 7) return;
        if (drag.scrollRow && Math.abs(dy) > Math.abs(dx)) {finish();return;}
      }
      showGhost(e.clientX,e.clientY);
    });
    list.addEventListener("pointerup", e => {
      if (drag?.pointer !== e.pointerId) return;
      if (ghost && (e.clientX !== drag.x || e.clientY !== drag.y)) showGhost(e.clientX,e.clientY);
      finish(true);
    });
    for (const kind of ["pointercancel","lostpointercapture"]) {
      list.addEventListener(kind, e => {if (e.target === list && drag?.pointer === e.pointerId) finish();});
    }
    window.addEventListener("blur", () => finish());
    // 键盘使用拾取、移动、放置三步，单击条目不会创建节点。
    list.addEventListener("click", e => {
      const item = e.target.closest(".library-item");
      if (e.detail !== 0 || !item || item.disabled || drag) return;
      drag = {type:item.dataset.type, pointer:null};
      const r = canvas.surface.getBoundingClientRect();
      showGhost(r.left + r.width/2, r.top + r.height/2);
      canvas.surface.focus({preventScroll:true});
      notify("方向键移动，回车放置，Esc 取消");
    });
    document.addEventListener("keydown", e => {
      if (!drag) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        finish();
        return;
      }
      if (drag.pointer !== null) return;
      if (e.key === "Tab") {finish();return;}
      const arrows = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};
      const step = arrows[e.key];
      if (!step && e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();e.stopImmediatePropagation();
      if (step) {
        const r = canvas.surface.getBoundingClientRect();
        showGhost(Math.min(r.right-1,Math.max(r.left+1,drag.x+step[0]*24)),
          Math.min(r.bottom-1,Math.max(r.top+1,drag.y+step[1]*24)));
      } else if (!e.repeat) finish(true);
    }, true);
  }
  function connect(from, port, to) {
    const edge = {
      id: id("e"),
      from,
      port,
      to
    };
    if (mutate(g => g.edges.push(edge))) notify("已连接节点");
  }
  function removeNode(id) {
    if (readOnly()) return;
    const node = graph.nodes.find(n => n.id === id);
    if (!node) return;
    if (node.type === "start") {notify("每个工作流需要保留开始节点");return;}
    if (mutate(g => {
      g.nodes = g.nodes.filter(n => n.id !== id);
      g.edges = g.edges.filter(e => e.from !== id && e.to !== id);
    },{discharge:true})) notify("节点已删除，可撤销");
  }
  function removeSelection() {
    if (readOnly()) return;
    if (!selection) return;
    if (selection.kind === "node") {
      removeNode(selection.id);
    } else {
      const key = selection.id;
      if (mutate(g => {
        g.edges = g.edges.filter(e => e.id !== key);
      }, {
        next: null,discharge:true
      })) notify("连线已删除，可撤销");
    }
  }
  const locate=$("#locate-node"), jumpInspector=$("#jump-inspector");
  let panelOpener=null, browsingNodes=false;
  function focusInspector(opener){
    if(panel.hidden)return;
    panelOpener=opener;
    $("#panel-title").focus({preventScroll:true});
  }
  jumpInspector.onclick=e=>{e.preventDefault();focusInspector(locate);};
  let locatorKey="";
  function updateLocator(){
    const nodes=viewGraph().nodes;
    const key=JSON.stringify(nodes.map(n=>[n.id,n.name]));
    if(locatorKey===key)return;
    locatorKey=key;
    locate.replaceChildren(new Option("定位节点",""));
    for(const n of nodes)locate.add(new Option(n.name+" · "+n.id,n.id));
  }
  // 原生下拉框连续按方向键时保留当前位置，按回车或 Tab 再进入面板。
  locate.onkeydown=e=>{
    // 同时支持不展开菜单的逐项定位和原生下拉选择（空格、Alt + ↓）。
    if((e.key==="ArrowDown"||e.key==="ArrowUp")&&!e.altKey&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&locate.options.length>1){
      e.preventDefault();
      browsingNodes=true;
      const next=locate.selectedIndex+(e.key==="ArrowDown"?1:-1);
      locate.selectedIndex=Math.min(locate.options.length-1,Math.max(1,next));
      locate.onchange();
      return;
    }
    if(browsingNodes&&locate.value&&!panel.hidden&&(e.key==="Enter"||e.key==="Tab"&&!e.shiftKey)){
      e.preventDefault();focusInspector(locate);return;
    }
    browsingNodes=["Home","End","PageUp","PageDown"].includes(e.key)||(e.key.length===1&&e.key!==" ");
  };
  locate.onpointerdown=()=>{browsingNodes=false;};
  locate.onblur=()=>{browsingNodes=false;locate.value="";};
  locate.onchange=()=>{
    const id=locate.value;
    if(!id)return;
    if(!browsingNodes)locate.value="";
    if(panelMode==="run"){
      canvas.focusNode(id);
      if(session?.debug)session.debug.inspect(id);
    }else focusLinkedNode(id,"config");
    if(!browsingNodes)focusInspector(locate);
  };
  function closePanel() {
    const restore=panel.contains(document.activeElement);
    if(session)session.logAnchor=null;
    session?.debug?.play.stop();
    panel.hidden=jumpInspector.hidden=true;
    panelMode = null;
    studio.classList.remove("has-panel");
    if(restore){
      const opener=panelOpener?.isConnected&&panelOpener.getClientRects().length?panelOpener:locate;
      opener.focus({preventScroll:true});
    }
    panelOpener=null;
  }
  function inspect(s, tab = "config") {
    if (!s?.kind) {
      selection = null;
      canvas.setSelection(null);
      if (panelMode === "selection") closePanel();
      return;
    }
    selection = s;
    nodeTab = readOnly() ? "data" : tab;
    canvas.setSelection(s);
    openPanel("selection");
    if (s.kind === "node" && innerWidth > 850) requestAnimationFrame(() => canvas.reveal(s.id));
  }
  function focusLinkedNode(id,tab){
    if(!viewGraph().nodes.some(n=>n.id===id))return false;
    inspect({kind:"node",id},tab);
    requestAnimationFrame(()=>{
      const stage=canvas.getBoundingClientRect(),aside=panel.getBoundingClientRect();
      const h=innerWidth<=700?aside.top-stage.top:stage.height;
      const w=innerWidth>700&&innerWidth<=850?aside.left-stage.left:stage.width;
      canvas.focusNode(id,h,w);
    });
    return true;
  }
  function openPanel(mode) {
    const openingRun = mode === "run" && panelMode !== "run";
    closeLibrary();
    panelMode = mode;
    panel.hidden=jumpInspector.hidden=false;
    studio.classList.add("has-panel");
    drawPanel();
    if (openingRun && innerWidth > 850) {
      const id=selection?.kind==="node"?selection.id:session?.debug?.selected;
      if(id)requestAnimationFrame(()=>canvas.reveal(id));
    }
    if (openingRun && runMode==="backend") void checkHealth();
  }
  function formField(label, control, help = "") {
    control.setAttribute("aria-label", label);
    const wrap = el("label", "form-field");
    wrap.append(el("span", "", label), control);
    if (help) wrap.append(el("small", "field-help", help));
    return wrap;
  }
  function selectControl(options) {
    const select = el("select");
    options.forEach(([value, label]) => select.append(new Option(label, value)));
    return select;
  }
  function dataBlock(title, value, open = false) {
    const details = el("details", "data");
    details.open = open;
    details.append(el("summary", "", title), el("pre", "data-value", ModelEvidence.stringify(value)));
    return details;
  }
  function stateBadge(state) {
    const tag = el("span", "state-pill", labels[state] || "尚未运行");
    tag.dataset.state = state;
    return tag;
  }
  function showRecord(target, node) {
    const r = session?.records[node.id];
    target.dataset.record=node.id;
    target.replaceChildren();
    if (session?.remote && session.runId) {
      const trace = el("a", "outline", "查看此节点的请求日志");
      trace.href = ModelWorkspace.logURL({runId:session.runId,nodeId:node.id});
      target.append(trace);
    }
    if (!r) {
      target.append(el("p", "empty", "运行工作流后，可在这里查看这个节点的输入、输出和状态。"), btn("打开试运行", "outline", () => openPanel("run"), "play"));
      return;
    }
    const status=stateBadge(r.state);
    if (r.degraded) {status.textContent="已降级";status.dataset.state="degraded";}
    target.append(status);
    if (r.note && !r.degraded) target.append(el("p", "panel-caption", r.note));
    if (r.error) target.append(el("div", "error-box", r.error));
    if(session?.remote && session.runId){
      const entry=loadRemoteDetail(session,node,target);
      if(entry.loading)target.append(el("p","field-help","正在读取持久化节点数据…"));
      if(entry.error)target.append(el("p","error-box",entry.error));
      const d=entry.detail;
      const recovery=ModelEvidence.recovery(node.id,d?.output,node.name);
      if (recovery) {
        status.textContent="已降级";
        status.dataset.state="degraded";
        target.append(recovery);
      }
      if(d?.input!=null)target.append(dataBlock("节点输入",d.input));
      if(d?.output!=null)target.append(dataBlock("节点输出",d.output,true));
      const fallback=ModelEvidence.guardFallback(d?.toolEvents);
      if(fallback)target.append(fallback);
      const policy=ModelEvidence.toolPolicy(d);
      if(policy)target.append(policy);
      if(d?.toolEvents?.length)target.append(dataBlock(fallback?"模型切换与工具记录":"MCP 工具调用记录",d.toolEvents,!policy));
      if(d?.routing)target.append(dataBlock("连线路由决策",d.routing,true));
      if(d?.origin)target.append(dataBlock("业务流程来源",d.origin));
      if(d?.modelCall){
        const {request,...receipt}=ModelEvidence.visibleCall(d);
        target.append(ModelEvidence.summary(request,receipt,!!fallback),dataBlock(fallback?"首轮模型请求":"实际模型请求",request),
          dataBlock(fallback?"模型调用记录（含末次回执）":"模型调用记录",receipt,true));
      }
    }
    if (!session?.remote && r.degraded) {
      const recovery=ModelEvidence.recovery(node.id,r.output,node.name);
      if (recovery) target.append(recovery);
    }
    if (r.input !== undefined) target.append(dataBlock("节点输入", r.input));
    if (r.output !== undefined) target.append(dataBlock("节点输出", r.output, true));
    if (r.state === "skipped") target.append(el("p", "panel-caption", "本次没有上游数据流入此节点。"));
    if(!target.classList.contains("debug-record"))target.append(btn("返回试运行", "flat", returnToLog, "history"));
  }
  function edgeTitle(edge) {
    const from = viewGraph().nodes.find(n => n.id === edge.from),
      to = viewGraph().nodes.find(n => n.id === edge.to);
    const port = ports(from.type).find(p => p.id === edge.port);
    return `${edge.route?EdgeRoutes.title(edge.route)+" · ":""}${from.name}${from.type === "branch" ? "（" + port.label + "）" : ""} → ${to.name}`;
  }
  function drawNode(node) {
    const spec = types[node.type];
    const intro = el("div", "node-intro");
    intro.dataset.color = spec.color;
    const chip = el("span", "type-chip");
    chip.innerHTML = icon(node.type);
    intro.append(chip, el("strong", "", spec.title));
    body.append(intro, el("p", "node-description", spec.desc));
    if (readOnly()) {
      body.append(dataBlock("快照中的节点配置",node.config));
      const data = el("div");
      data.id = "node-data";
      body.append(data);
      showRecord(data, node);
      return;
    }
    const tabs = el("div", "panel-tabs");
    for (const [key, label] of [["config", "配置"], ["data", "运行数据"]]) {
      const b = btn(label, "", () => {
        nodeTab = key;
        drawPanel();
      });
      b.setAttribute("aria-pressed", String(nodeTab === key));
      tabs.append(b);
    }
    body.append(tabs);
    if (nodeTab === "data") {
      const data = el("div");
      data.id = "node-data";
      body.append(data);
      showRecord(data, node);
      return;
    }
    const title = el("input");
    title.type = "text";
    title.value = node.name;
    const getNode = () => graph.nodes.find(n => n.id === node.id);
    bindEdit(title, () => getNode().name, v => {
      getNode().name = v.trim() || spec.title;
    }, false);
    title.addEventListener("blur", () => {
      title.value = getNode().name;
    });
    body.append(formField("节点名称", title));
    if(node.type==="llm"){
      const settings=el("div","model-settings");
      if(graph.workflowType!=="general"){
        const toolsBox=el("div","mcp-node-tools");
        body.append(toolsBox);
        const servers=ModelAuthoring.nodeTools(toolsBox,node.config.mcpTools||[],refs=>mutate(draft=>{
          const config=draft.nodes.find(n=>n.id===node.id).config;
          if(refs.length)config.mcpTools=refs;else delete config.mcpTools;
          if(!refs.length)removeTrigger(config,"invalidArguments");
        }),node.config.toolPolicy?.operation?.status?.tool);
        drawToolPolicy(toolsBox,node,servers);
      }
      settings.id="model-settings";body.append(settings);drawModelSettings(settings,node);
    }
    const controls = {};
    const updateConfig=changes=>mutate(draft=>Object.assign(draft.nodes.find(n=>n.id===node.id).config,changes));
    if(["recall","knowledge","llm"].includes(node.type)){
      const parallel=el("input");parallel.value=node.config.parallelGroup||"";parallel.placeholder="例如 entry";
      const advanced=el("details");advanced.append(el("summary","","并行编排"),formField("并行组",parallel),
        btn("应用并行组","outline",()=>mutate(g=>{
          const cfg=g.nodes.find(n=>n.id===node.id).config,group=parallel.value.trim();
          if(group&&!/^[A-Za-z0-9_-]{1,64}$/.test(group))throw Error("并行组使用 1 到 64 个字母、数字、短横线或下划线。");
          if(group)cfg.parallelGroup=group;else delete cfg.parallelGroup;
        })));
      body.append(advanced);
    }
    if(["recall","flowSlot"].includes(node.type)) NodeAssets.composition(body,node,updateConfig);
    if (["function","api","knowledge"].includes(node.type)) NodeAssets.resource(body,graph,node,updateConfig);
    for (const f of spec.fields) {
      if (f.kind === "asset") continue;
      if (node.type === "knowledge" && f.key === "collection" && node.config.libraryId) continue;
      if (graph.workflowType === "general" && node.type === "variable" && f.key === "scope") continue;
      const input = f.kind === "select" ? selectControl(f.choices) : el(f.kind === "area" ? "textarea" : "input");
      if (input.tagName === "INPUT") input.type = "text";
      if (input.tagName === "TEXTAREA") input.rows = 2;
      input.value = node.config[f.key]??f.value;
      if (node.type==="llm" && f.key==="format") {
        input.addEventListener("change",()=>{
          const saved=mutate(draft=>{
            const cfg=draft.nodes.find(n=>n.id===node.id).config;
            cfg.format=input.value;
            if (cfg.format==="structured"&&!cfg.outputSchema) cfg.outputSchema=NodeAssets.blankSchema();
          });
          if (!saved) input.value=getNode().config.format;
        });
      } else {
        bindEdit(input, () => getNode().config[f.key]??f.value, v => {
          getNode().config[f.key] = v;
          if (node.type === "start" && f.key === "sample") testInput = v;
        });
      }
      const field = formField(f.label, input);
      if (node.type === "llm" && ["instruction", "template"].includes(f.key)) {
        NodeAssets.prompt(field, input, graph, node);
      } else if (node.type === "branch" && f.key === "field") {
        NodeAssets.variables(field, input, graph, node, false);
      } else if (f.kind === "area" && ["template", "query", "argument", "inputTemplate", "source", "value", "message"].includes(f.key)) {
        NodeAssets.variables(field, input, graph, node, true);
      }
      controls[f.key] = field;
      body.append(field);
      if (node.type === "branch" && f.key === "operator") input.addEventListener("change", () => {
        controls.match.hidden = input.value === "exists";
      });
    }
    if (node.type==="llm" && node.config.format==="structured") NodeAssets.schema(body,node,updateConfig);
    NodeAssets.recovery(body,graph,node,workflowId,policy=>mutate(draft=>{
      const cfg=draft.nodes.find(n=>n.id===node.id).config;
      if (policy) cfg.onError=policy;
      else delete cfg.onError;
    }));
    if (node.type === "branch") controls.match.hidden = node.config.operator === "exists";
    if (spec.fields.some(f => f.kind === "area" && f.key !== "sample" && f.key !== "rules")) {
      const help = graph.workflowType === "general"
        ? "模板可引用 {{question}}、{{text}} 和 {{vars.key}}。"
        : "模板可引用 {{question}}、{{vars.key}}、{{session.key}}、{{message.key}} 和已启用的系统变量（例如 {{system.rewrite}}）。";
      body.append(el("p", "field-help", help));
    }
    if(node.type==="variable"&&graph.workflowType!=="general")body.append(el("p","field-help","会话变量在同一 Agent 会话的后续消息中可用，消息变量仅在当前轮可用。"));
    if (node.type === "llm") body.append(el("p", "field-help", "后端执行会向已配置的模型发送展开后的消息。本地回放使用上游文本。"));
    body.append(el("hr", "section-rule"), el("h3", "", "节点连线"));
    const links = el("div", "link-list");
    const connected = graph.edges.filter(e => e.from === node.id || e.to === node.id);
    for (const edge of connected) links.append(btn(edgeTitle(edge), "link-row", () => inspect({
      kind: "edge",
      id: edge.id
    }), "link"));
    if (!connected.length) links.append(el("span", "field-help", "尚未连接。"));
    body.append(links);
    if (ports(node.type).length) {
      const more = el("details", "connect-more");
      more.append(el("summary", "", "连接下游节点"));
      const source = selectControl(ports(node.type).map(p => [p.id, p.label]));
      const candidates = graph.nodes.filter(n => n.type !== "start" && n.id !== node.id);
      const target = selectControl(candidates.map(n => [n.id, n.name]));
      const add = btn("建立连线", "outline", () => connect(node.id, source.value, target.value), "link");
      add.disabled = !candidates.length;
      more.append(formField("输出端口", source), formField("下游节点", target), add);
      body.append(more);
    }
    if (node.type !== "start") body.append(btn("删除节点", "danger", removeSelection, "trash"));
  }
  function bindingSlot(node){
    return node.type==="flowSlot" && node.config.agentRole==="flow";
  }
  function writeRoute(edge,route,to=edge.to,creating=false){
    if(route && route.kind!=="default" && graph.edges.some(e=>e.id!==edge.id && e.from===edge.from && e.port===edge.port &&
        e.route?.kind===route.kind && e.route.priority===route.priority))
      throw Error("这个出口已有同类型、同优先级的连线，请换一个优先级。");
    const saved=mutate(g=>{
      const target=creating?{id:edge.id,from:edge.from,port:edge.port,to}:g.edges.find(e=>e.id===edge.id);
      if(route)target.route=route;else delete target.route;
      if(creating)g.edges.push(target);
    },{next:{kind:"edge",id:edge.id}});
    if(!saved)throw Error($("#toast").textContent||"请检查连线配置。");
  }
  function addRoutingEdge(edge,kind){
    const upstream=new Set([edge.from]), queue=[edge.from];
    for(const n of queue)for(const e of graph.edges)if(e.to===n && !upstream.has(e.from)){upstream.add(e.from);queue.push(e.from);}
    const targets=graph.nodes.filter(n=>n.type!=="start" && !upstream.has(n.id) && !bindingSlot(n));
    if(!targets.length){notify("请先添加可连接的下游节点");return;}
    const dest=selectControl(targets.map(n=>[n.id,n.name]));
    if(targets.some(n=>n.id===edge.to))dest.value=edge.to;
    const used=new Set(graph.edges.filter(e=>e.from===edge.from && e.port===edge.port && e.route?.kind===kind).map(e=>e.route.priority));
    let priority=10;while(used.has(priority))priority++;
    const route=kind==="rule"?{kind,field:"question",op:"contains",value:"",priority}:{kind,field:"intent",intent:"",priority};
    const pending={id:id("edge"),from:edge.from,port:edge.port,to:dest.value,route};
    body.replaceChildren(formField("目标节点",dest),
      EdgeRoutes.editor(pending,r=>writeRoute(pending,r,dest.value,true),{creating:true}),
      btn("取消","flat",drawPanel));
    $("#panel-title").textContent=kind==="rule"?"添加规则边":"添加意图边";
  }
  async function showAgentCanvases(target){
    try {
      const {items}=await ModelUIRequest("/agents");
      if(!target.isConnected || !items.length)return;
      const pick=selectControl([["","选择 Agent 主画布…"],...items.map(a=>[a.workflowId,a.name])]);
      pick.setAttribute("aria-label","选择 Agent 主画布");
      const open=btn("打开主画布","outline",async()=>{
        try{await managed?.flush();location.assign(ModelWorkspace.workflowURL(pick.value));}catch(err){notify(err.message);}
      });
      open.disabled=true;pick.onchange=()=>open.disabled=!pick.value;target.append(pick,open);
    }catch(err){if(target.isConnected)target.textContent=err.message;}
  }
  function drawEdge(edge) {
    const g=viewGraph(), target=g.nodes.find(n=>n.id===edge.to);
    body.append(el("div","result-box",edgeTitle(edge)));
    if(readOnly()){
      if(edge.route)body.append(dataBlock("路由条件",edge.route,true));
    }else if(g.workflowType!=="general"){
      const binding=bindingSlot(target) && edge.route?.kind==="intent" && edge.route.intent==="$binding";
      body.append(EdgeRoutes.editor(edge,route=>writeRoute(edge,route),{binding}));
      if(binding){
        const links=el("div","route-agent-links");body.append(links);void showAgentCanvases(links);
      }
      if(edge.route){
        const actions=el("div","route-add-actions");
        actions.append(btn("添加规则边","outline",()=>addRoutingEdge(edge,"rule")),btn("添加意图边","outline",()=>addRoutingEdge(edge,"intent")));
        body.append(el("p","field-help","同一出口先匹配规则，再匹配意图。每类按优先级从小到大，首条命中后停止；均未命中时走兜底边。"),actions);
      }
    }
    body.append(el("hr","section-rule"),btn("查看来源节点","outline",()=>inspect({kind:"node",id:edge.from})),
      document.createTextNode(" "),btn("查看目标节点","outline",()=>inspect({kind:"node",id:edge.to})));
    if(edge.points?.length)body.append(el("p","panel-caption","转向点 "+edge.points.length+" 个"));
    if(edge.breakpoint){
      const r=edge.breakpoint,condition=r.mode==="always"?"每次经过":[r.field,FlowKit.comparisons[r.op],r.value].filter(Boolean).join(" ");
      body.append(el("p","panel-caption","连线断点 · "+condition));
    }
    if(!readOnly())body.append(el("hr","section-rule"),btn("删除连线","danger",removeSelection,"trash"));
  }
  function running() {
    return ["queued","submitting","loading","running","waiting"].includes(session?.state);
  }
  function errorText(e) {return e ? (e.code ? e.code + " · " : "") + e.message : "";}
  function removeTrigger(cfg,key){
    if(!cfg.backupTriggers)return;
    cfg.backupTriggers=cfg.backupTriggers.filter(k=>k!==key);
    if(!cfg.backupTriggers.length)delete cfg.backupTriggers;
  }
  function drawToolPolicy(box,node,servers){
    const cfg=node.config,count=cfg.mcpTools?.length||0,policy=cfg.toolPolicy;
    if(cfg.agentRole==="answer"&&!cfg.origin)
      box.append(el("p","field-help","生成主图时，答复节点使用 Agent 绑定的工具。使用状态查证时，Agent 也要绑定业务工具和只读查询。若 Agent 指定了主模型，优先使用该模型。"));
    if(!count){
      box.append(el("p","field-help","绑定工具后可要求实际调用，或校验业务回执。"));
      return;
    }
    const mode=selectControl([["auto","自动"],["required","必须调用工具"],["receipt","校验业务回执"]]);
    mode.id="llm-tool-policy";
    mode.value=policy?.mode||"auto";
    const query=policy?.operation?.status?.tool;
    const eligible=count===(query?2:1)&&cfg.format==="plain"&&!policy?.objects;
    mode.options[2].disabled=!eligible;
    const guide={
      auto:"由模型决定是否调用工具。",
      required:"直接答复或只在正文中写出调用都不能通过。",
      receipt:"须调用一次工具，答复全文须与回执值一致。"
    };
    const hint=eligible?"":policy?.objects?"启用回执前请关闭批量对象核对。":"校验业务回执须只绑定一个业务工具，并选择简短答复。";
    box.append(formField("工具执行要求",mode,guide[mode.value]+hint));
    function savePolicy(next,focus=mode.id,refs){
      const scroll=body.scrollTop;
      const ok=mutate(draft=>{
        const config=draft.nodes.find(n=>n.id===node.id).config;
        if(refs)config.mcpTools=refs;
        if(next)config.toolPolicy=next;
        else{
          delete config.toolPolicy;
          if(query)config.mcpTools=config.mcpTools.filter(t=>t!==query);
          removeTrigger(config,"missingCall");
        }
      });
      if(ok){
        body.scrollTop=scroll;
        const target=document.getElementById(focus);
        if(refs)requestAnimationFrame(()=>target?.focus());else target?.focus();
      }
      return ok;
    }
    const edit=()=>ModelAuthoring.receipt(cfg,savePolicy);
    mode.onchange=()=>{
      const selected=mode.value;
      mode.value=policy?.mode||"auto";
      if(selected==="receipt")return edit();
      if(selected==="auto"){
        if(policy&&ToolRules.summary(policy)&&!confirm("切回自动将清除当前节点的执行规则"+(query?"，并解除专用状态查询绑定":"")+"。确认切换？"))return;
        savePolicy(null);return;
      }
      if(policy?.lockReply&&!confirm("切换后将不再按业务回执锁定本轮答复。确认切换？"))return;
      const next={mode:selected};
      for(const key of ["match","authorization","operation"])if(policy?.[key])next[key]=policy[key];
      savePolicy(next);
    };
    if(policy?.mode==="required"){
      const options=[["","不限批次 · 至少一次"]];
      for(let size=1;size<=8;size++)options.push([String(size),"固定一批 · "+size+" 次调用"]);
      const batch=selectControl(options);
      batch.id="llm-tool-batch-size";
      batch.value=String(policy.batchSize??"");
      batch.onchange=()=>{
        const next={...policy};
        if(batch.value)next.batchSize=Number(batch.value);else delete next.batchSize;
        if(!savePolicy(next,batch.id))batch.value=String(policy.batchSize??"");
      };
      if(policy.operation&&!policy.objects){
        batch.options[0].textContent="按业务键 · 一次调用";
        for(const opt of batch.options)if(Number(opt.value)>1)opt.disabled=true;
      }else if(policy.objects)batch.options[0].textContent="按对象清单 · 固定一批";
      box.append(formField("调用批次",batch,policy.batchSize
        ?"模型须一次提交 "+policy.batchSize+" 次工具调用。数量不符或再次提交时，整批不派发。已执行的调用不会撤回。"
        :policy.objects?"按清单逐项核对，不允许重复、遗漏或多出的对象。"
        :policy.operation?"按业务键去重，只允许一次调用。"
        :"至少成功调用一次工具。需要精确控制调用次数时，选择固定一批。"));
    }
    if(policy?.mode==="receipt"){
      const summary=el("p","field-help",policy.statusPath?"同时校验业务状态 · 回执值路径 ":"回执值路径 ");
      summary.append(el("code","",policy.valuePath));
      box.append(summary,btn("编辑回执规则","outline",edit));
    }
    if(policy){
      const summary=ToolRules.summary(policy);
      const rules=btn(summary?"编辑执行规则":"添加执行规则","outline",async()=>{
        const available=await servers;
        if(rules.isConnected&&!readOnly()&&!document.getElementById("tool-rules"))
          ToolRules.edit(graph,node,available,(next,refs)=>savePolicy(next,rules.id,refs));
      });
      rules.id="llm-tool-rules";
      const guide=policy.mode==="receipt"?"可锁定最终答复，也可核对来源、限制工具权限或防止重复执行。":"可核对来源及批量对象、限制工具权限或防止重复执行。";
      box.append(rules,el("p","field-help",summary||guide));
      box.append(el("p","field-help","后端校验工具参数。执行要求未满足时停止，不使用替代答复。"));
    }
  }
  function drawModelSettings(box,node){
    box.replaceChildren();
    const cfg=node.config, current=cfg.modelId || defaultModel;
    const profile=modelProfiles.find(m=>m.id===current);
    // 配置变更会重绘整个面板，恢复当前控件的位置与键盘焦点。
    const changes=action=>{
      const active=box.contains(document.activeElement)?document.activeElement.id:null;
      const scroll=body.scrollTop;
      const open=box.querySelector(".guard-options")?.open;
      if(!mutate(draft=>action(draft.nodes.find(n=>n.id===node.id).config)))return;
      const options=document.querySelector("#model-settings .guard-options");
      if(open&&options)options.open=true;
      body.scrollTop=scroll;
      if(active)document.getElementById(active)?.focus();
    };
    const options=[["","服务端默认"+(defaultModel?" · "+defaultModel:"")]];
    const available=[["","不启用"]];
    for(const m of modelProfiles){
      const name=({openai:"OpenAI",deepseek:"DeepSeek",qwen:"Qwen"})[m.provider]||m.provider;
      const label=name+" · "+m.model;
      options.push([m.id,label+(m.configured?"":"（待配置密钥）")]);
      if(m.configured&&m.id!==current)available.push([m.id,label]);
    }
    if(cfg.modelId&&!profile)options.push([cfg.modelId,cfg.modelId+"（当前目录未提供）"]);
    const model=selectControl(options);model.id="llm-model";model.value=cfg.modelId||"";
    model.onchange=()=>changes(c=>{
      if(model.value)c.modelId=model.value;else delete c.modelId;
      const nextId=model.value||defaultModel;
      if(c.backupModelId&&c.backupModelId===nextId){
        delete c.backupModelId;
        delete c.backupTriggers;
        notify("所选执行模型与备用模型相同，已关闭备用。");
      }
      const next=modelProfiles.find(m=>m.id===nextId);
      if(!next?.reasoningEfforts.includes(c.reasoningEffort))delete c.reasoningEffort;
      if(!next?.fastSupported)delete c.fastMode;
    });
    box.append(formField("执行模型",model));
    if(profile?.reasoningEfforts.length||cfg.reasoningEffort){
      const labels={none:"关闭思考",low:"低",medium:"中",high:"高",xhigh:"很高",max:"最高"};
      const values=[...new Set([...(profile?.reasoningEfforts||[]),...(cfg.reasoningEffort?[cfg.reasoningEffort]:[])])];
      const effort=selectControl([["","模型默认"],...values.map(e=>[e,labels[e]+" · "+e])]);
      effort.id="llm-effort";effort.value=cfg.reasoningEffort||"";
      effort.onchange=()=>changes(c=>{if(effort.value)c.reasoningEffort=effort.value;else delete c.reasoningEffort;});
      box.append(formField("推理强度",effort));
    }
    if(profile?.fastSupported){
      const fast=selectControl([["off","关闭 · 标准处理"],["on","开启 · 优先处理"]]);fast.id="llm-fast";fast.value=cfg.fastMode?"on":"off";
      fast.onchange=()=>changes(c=>{c.fastMode=fast.value==="on";});
      box.append(formField("OpenAI Fast 模式",fast),el("p","field-help","开启后按 OpenAI 的 Fast 费率计费。"));
    }
    const mode=selectControl([["compat","兼容模式"],["strict","严格模式"]]);
    mode.id="llm-tool-call-mode";mode.value=cfg.toolCallMode||"compat";
    mode.onchange=()=>changes(c=>{
      c.toolCallMode=mode.value;
      if(mode.value==="compat"){
        delete c.backupModelId;delete c.backupTriggers;delete c.allowFencedExamples;
      }
    });
    const strict=mode.value==="strict";
    box.append(formField("工具调用模式",mode,strict
      ?"后端阻断正文中的工具调用，跳过候选复核。Agent 也会按已生成主图中的设置执行。"
      :"正文中的工具调用作为候选，按模型配置决定是否复核。"));
    if(strict){
      const backup=selectControl(available);
      backup.id="llm-backup-model";
      const stale=cfg.backupModelId&&!available.some(([id])=>id===cfg.backupModelId);
      if(stale){
        const option=new Option(cfg.backupModelId+"（不可用）",cfg.backupModelId);
        option.disabled=true;
        backup.append(option);
      }
      backup.value=cfg.backupModelId||"";
      backup.onchange=()=>changes(c=>{
        if(backup.value)c.backupModelId=backup.value;
        else {delete c.backupModelId;delete c.backupTriggers;}
      });
      box.append(formField("备用模型",backup,
        "默认仅首轮正文被拦截且未派发工具时切换一次。备用模型使用默认推理设置，可能额外计费。"));
      if(stale)box.append(el("p","error-box",cfg.backupModelId===current
        ?"备用模型与执行模型相同，请重新选择或关闭备用。"
        :"备用模型不可用，请重新选择或关闭备用。"));
      else if(modelProfiles.length&&available.length===1)
        box.append(el("p","field-help","当前没有其他已配置的模型。"));
      ToolRules.strictOptions(box,cfg,changes);
    }
    if(!modelProfiles.length)box.append(el("p","field-help",healthNote||"正在读取服务端模型目录。"));
  }
  async function checkHealth(known){
    try {
      const info=known||await remote.health();
      modelProfiles=info.models||[];defaultModel=info.defaultModel||"";
      healthNote = info.modelConfigError || (info.modelConfigured
        ? "服务已就绪 · " + modelProfiles.filter(m => m.configured).length + " 个模型已配置"
        : "服务已就绪 · 尚未配置模型，确定性节点可运行");
    } catch(e) {healthNote=e.message;}
    if(!graph)return;
    const label=$("#backend-health");if(label)label.textContent=healthNote;
    const settings=$("#model-settings"),node=graph.nodes.find(n=>n.id===selection?.id);
    if(settings&&node?.type==="llm")drawModelSettings(settings,node);
  }
  function drawBackendControls() {
    const mode=selectControl([["backend","后端执行"],["local","本地回放"]]);
    mode.value=runMode;mode.disabled=!httpPage||Boolean(linkedRun);
    mode.addEventListener("change",()=>{
      clearSession();selection=null;runMode=mode.value;
      try{localStorage.setItem(modeStorageKey,runMode);}catch{}
      redraw();drawPanel();if(runMode==="backend")void checkHealth();
    });
    body.append(formField("执行方式",mode));
    if(runMode!=="backend")return;
    const status=el("p","field-help",healthNote || "正在连接工作流后端…");status.id="backend-health";body.append(status);
    const history=el("details","data history-box");history.append(el("summary","","最近的后端运行"));
    const list=el("div","link-list");history.append(list);body.append(history);
    async function loadHistory(cursor) {
      try{
        const result=await remote.history(cursor);if(!history.isConnected)return;
        if(!cursor)list.replaceChildren();
        for(const row of result.items){
          const title=`${row.name} · ${labels[serverStates[row.status]]} · ${new Date(row.createdAt).toLocaleTimeString()}`;
          list.append(btn(title,"link-row",()=>linkedRun?location.assign(ModelWorkspace.runURL(row.runId)):observe(row.runId),"history"));
        }
        if(result.nextCursor){
          const more = btn("查看更多", "flat", () => {
            more.remove();
            void loadHistory(result.nextCursor);
          });
          list.append(more);
        }
        if(!list.childElementCount)list.append(el("p","field-help","尚无后端运行。"));
      }catch(e){list.replaceChildren(el("p","error-box",e.message));}
    }
    history.addEventListener("toggle",()=>{if(history.open)void loadHistory(null);});
  }
  function newRemote(state) {
    return {
      remote: true, state, records: Object.create(null), taken: new Set(),
      outputs: [], review: null, details: new Map(),
      connection: "", error: "", runId: null, graph: null
    };
  }

  function inaccessibleRun(error) {
    let text;
    if ([401, 403].includes(error.status)) text = "当前无权查看这次运行，请核对成员身份。";
    else if ([404, 410].includes(error.status)) text = "找不到这次运行，记录可能已经过期。";
    else text = "读取运行快照失败。" + error.message;

    remote.detach();
    studio.hidden = true;
    studio.inert = true;
    $("#open-run").hidden = true;
    if (session) {
      clearSession();
      graph = null;
      selection = null;
      studio.replaceChildren();
    }
    document.title = "运行快照不可用 · Helm";
    workspaceState("missing", "运行快照不可用", text);
    const reload = $("#reload-definition");
    reload.hidden = false;
    reload.textContent = "重新读取";
    reload.onclick = () => location.reload();
    $("#editor-logs").href = "./logs.html";
  }

  function loadCurrentRevision(run) {
    // 仅为历史画布补充当前修订号，图定义始终以当时的运行快照为准。
    ModelWorkspace.list({q: run.workflowId, limit: 1}).then(page => {
      if (run !== session) return;
      run.currentWorkflow = page.items.find(item => item.id === run.workflowId);
      counts();
    }).catch(() => {
      if (run !== session) return;
      run.liveRevisionUnknown = true;
      counts();
    });
  }

  function restorePendingActions(run, id, snapshot) {
    run.review = null;
    run.breakpoint = snapshot.pendingBreakpoint;
    if (run.breakpoint) {
      run.breakpoint.release = () => remoteAction(run, () => remote.release(id, snapshot.pendingBreakpoint.edgeId));
    }
    const approval = snapshot.pendingApproval;
    if (!approval) return;
    run.review = {
      id: approval.approvalId,
      message: approval.prompt,
      context: {text: "读取待确认内容…"},
      decide: yes => remoteAction(run, () => remote.decide(id, approval.approvalId, yes))
    };

    // 审批详情比事件流晚到时，不得覆盖下一次确认的内容。
    const isCurrent = () => run === session && run.review?.id === approval.approvalId;
    remote.detail(id, approval.nodeId).then(detail => {
      if (!isCurrent()) return;
      const values = Array.isArray(detail.input) ? detail.input : [detail.input];
      run.review.context = {text: values.filter(Boolean).map(value => value.text).join("\n")};
      syncRun();
    }).catch(error => {
      if (!isCurrent()) return;
      run.review.context = {text: error.message};
      syncRun();
    });
  }

  function showFirstSnapshot(run, id) {
    redraw();
    if (panelMode === "run") drawPanel();
    if (linkedRun === id && targetNode) {
      if (focusLinkedNode(targetNode, "data")) return;
      notify("这次运行没有指定的节点");
    }
    requestAnimationFrame(() => {
      if (run !== session) return;
      if (run.debug.play.follow && run.debug.selected && panelMode === "run") run.debug.focus(run.debug.selected);
      else canvas.fit(true);
    });
  }

  function applyRunSnapshot(run, id, snapshot) {
    const first = !run.graph;
    run.graph = snapshot.graph;
    run.input = snapshot.input;
    run.state = serverStates[snapshot.run.status];
    run.outputs = snapshot.outputs;
    run.error = errorText(snapshot.error);
    run.workflowId = snapshot.run.workflowId;
    run.workflowAvailable = snapshot.workflowAvailable;
    run.workflowRevision = snapshot.run.workflowRevision;
    if (first && linkedRun === id && run.workflowAvailable && run.workflowId) loadCurrentRevision(run);

    // 断线恢复时全量替换节点和走过的连线，丢弃旧事件对应的详情。
    run.connection = "";
    run.taken = new Set(snapshot.takenEdges);
    run.records = Object.create(null);
    run.details.clear();
    run.debug.recordKey = null;
    const terminal = ["succeeded", "failed", "cancelled"].includes(snapshot.run.status);
    for (const node of snapshot.nodes) {
      run.records[node.nodeId] = {
        id: node.nodeId,
        state: terminal && node.state === "pending" ? "unreached" : serverStates[node.state],
        note: node.note,
        degraded: node.degraded === true,
        error: errorText(node.error)
      };
    }
    restorePendingActions(run, id, snapshot);
    if (first) showFirstSnapshot(run, id);
    void run.debug.restore();
    syncRun();
  }

  function applyNodeEvent(run, event) {
    const step = event.kind.slice("node.".length);
    const nodeId = event.nodeId;
    // 同一次执行的完成事件可能跟在降级事件之后。节点重新开始时才清掉降级标记。
    const degraded = step === "degraded" || (step !== "started" && run.records[nodeId]?.degraded === true);
    let state = serverStates[step];
    if (step === "started") state = "running";
    if (step === "degraded") state = "done";
    run.records[nodeId] = {id: nodeId, state, note: event.data.note, degraded, error: errorText(event.data.error)};
    run.details.delete(nodeId);
    if (step === "started" && innerWidth <= 700 && panelMode === "run") {
      canvas.reveal(nodeId, panel.getBoundingClientRect().top - canvas.getBoundingClientRect().top);
    }
  }

  function applyRunEvent(run, event) {
    if (event.kind === "edge.taken") run.taken.add(event.edgeId);
    if (event.kind.startsWith("node.")) applyNodeEvent(run, event);
    if (event.kind === "run.started") run.state = "running";
    if (event.kind === "run.queued") run.state = "queued";
    if (event.kind === "run.waiting_approval") run.state = "waiting";
    if (event.kind.startsWith("mcp.") || event.kind === "model.continued") run.details.delete(event.nodeId);
    run.debug.event(event);
    syncRun();
  }

  function observe(id, run = newRemote("loading"), initial) {
    if (session !== run) {
      clearSession();
      selection = null;
      session = run;
      redraw();
    }
    run.runId = id;
    run.debug ??= new RunDebugger(run, canvas, showRecord, () => panelMode === "selection" ? selection : null, refreshRunLog);
    if (managed) history.replaceState(null, "", ModelWorkspace.runURL(id));
    counts();
    openPanel("run");

    // 换图、重试或返回草稿后，旧订阅不能再改动正在显示的运行。
    void remote.watch(id, {
      snapshot(snapshot) {
        if (session === run) applyRunSnapshot(run, id, snapshot);
      },
      event(event) {
        if (session === run) applyRunEvent(run, event);
      },
      unavailable(error) {
        if (session !== run) return;
        if (linkedRun) {
          inaccessibleRun(error);
          return;
        }
        clearSession();
        selection = null;
        redraw();
        drawPanel();
        workspaceState("missing", "运行记录不可用", error.message);
      },
      connection(text) {
        if (session !== run) return;
        run.connection = text;
        syncRun();
      }
    }, initial);
  }

  async function remoteAction(run, action) {
    if (session !== run || run.action) return;
    run.action = true;
    syncRun();
    try {
      await action();
      if (session === run) observe(run.runId, run);
    } catch (error) {
      if (session === run) {
        notify(error.message);
        observe(run.runId, run);
      }
    } finally {
      if (session === run) {
        run.action = false;
        syncRun();
      }
    }
  }

  async function runBackend(retry = false) {
    if (!retry && remote.pending()) {
      notify("请先处理上次尚未确认的提交");
      return;
    }
    if (!testInput.trim() && !retry) {
      notify("请输入测试问题");
      return;
    }
    clearSession();
    const run = newRemote("submitting");
    session = run;
    syncRun();
    try {
      // 重试沿用已经提交的请求，只有新运行需要先保存并绑定当前修订。
      const binding = managed && !retry ? await managed.flush() : {};
      if (session !== run) return;
      const head = await remote.submit(graph, testInput, retry, binding);
      if (session === run) observe(head.runId, run);
    } catch (error) {
      if (session !== run) return;
      run.state = "failed";
      run.error = errorText(error);
      syncRun();
    }
  }

  function loadRemoteDetail(run, node, target) {
    const state = run.records[node.id]?.state;
    const prior = run.details.get(node.id);
    if (prior && prior.state === state) {
      if (prior.error) {
        target.append(btn("重新读取节点详情", "outline", () => {
          run.details.delete(node.id);
          showRecord(target, node);
        }));
      }
      return prior;
    }

    const entry = {state, loading: true};
    run.details.set(node.id, entry);
    remote.detail(run.runId, node.id).then(detail => {
      entry.detail = detail;
    }).catch(error => {
      entry.error = error.message;
    }).finally(() => {
      entry.loading = false;
      if (session !== run || run.details.get(node.id) !== entry) return;
      for (const visible of body.querySelectorAll("#node-data,.debug-record")) {
        if (visible.dataset.record === node.id) showRecord(visible, node);
      }
    });
    return entry;
  }
  function drawRun() {
    drawBackendControls();
    const intro = el("div", "run-intro");
    intro.append(el("strong", "", runMode==="backend"?"后端运行":"本地回放"), stateBadge(session?.state || "idle"));
    intro.lastChild.id = "run-state";
    body.append(intro);
    if(!session?.runId)body.append(el("p","panel-caption",runMode==="backend"?"提交当前画布和测试输入，运行可在关页后继续。":"浏览器使用本地样例回放，点击节点查看数据。"));
    const form = el("div", "run-form"),
      input = el("textarea");
    input.id = "test-input";
    input.rows = 2;
    input.value = readOnly()?(session?.input||""):testInput;
    input.addEventListener("input", () => {
      testInput = input.value;
    });
    form.append(formField("测试输入", input));
    const examples = el("div", "example-inputs");
    for (const [name, text] of FlowKit.exampleInputs(viewGraph())) {
      examples.append(btn(name, "", () => {
        testInput = text;
        input.value = text;
      }));
    }
    const actions = el("div", "run-actions");
    const startLabel = linkedRun
      ? (session?.workflowAvailable ? "打开当前画布" : "工作流管理")
      : (readOnly() ? "回到草稿" : "运行工作流");
    const start = btn(startLabel, "primary", () => readOnly() ? returnToDraft() : run(), "play");
    const stop = btn("停止", "outline", () => session?.remote
      ? remoteAction(session, () => remote.cancel(session.runId))
      : session?.controller.abort(), "stop");
    start.id = "run-button";
    stop.id = "stop-button";
    actions.append(start, stop);
    form.append(examples, actions);
    const results = el("div");
    results.id = "run-result";
    const logs = el("div", "run-log");
    logs.id = "run-log";
    const heading=el("h3","","运行记录");
    heading.id="run-log-heading";logs.setAttribute("aria-labelledby",heading.id);
    body.append(form,results,heading,logs);
    if(session?.debug){
      session.debug.recordKey=null;
      body.prepend(session.debug.root);
      session.debug.paint();
    }
    if(session?.runId)body.prepend(intro,results);
    const pause=el("div");pause.id="edge-pause";body.prepend(pause);
    refreshRun();
  }
  function refreshRun() {
    if (panelMode !== "run") return;
    const state = session?.state || "idle",
      s = $("#run-state");
    s.dataset.state = state;
    s.textContent = session?.breakpoint?"连线断点 · 已暂停":labels[state];
    $("#run-button").disabled = !readOnly() && !!running();
    $("#stop-button").hidden = !running() || (session?.remote&&!session.runId);
    $("#stop-button").disabled=Boolean(session?.action);
    $("#test-input").disabled = !!running() || readOnly();
    body.querySelectorAll(".example-inputs button").forEach(b => {
      b.disabled = !!running() || readOnly();
    });
    const results = $("#run-result");
    results.replaceChildren();
    if(session?.connection)results.append(el("p","error-box",session.connection));
    if(runMode==="backend"&&!running()&&remote.pending()){
      results.append(btn("重试同一次提交","outline",()=>runBackend(true)),btn("放弃待确认的提交","flat",()=>{remote.clearPending();refreshRun();}));
    }
    const pause=$("#edge-pause");pause.replaceChildren();pause.hidden=!session?.breakpoint;
    if(session?.breakpoint){
      const bp=session.breakpoint,g=viewGraph(),name=id=>g.nodes.find(n=>n.id===id)?.name||id;
      const box=el("div","review-box edge-pause");
      box.append(
        el("strong", "", "命中连线断点"),
        el("p", "", name(bp.from) + " → " + name(bp.to)),
        dataBlock("连线传递的数据", JSON.stringify(bp.payload, null, 2), true),
        btn("放行并继续", "primary", bp.release, "play")
      );
      box.querySelector("button:last-child").disabled=Boolean(session.action);
      pause.append(box);
    }
    if (session?.review) {
      const review = session.review,
        box = el("div", "review-box");
      box.append(
        el("strong", "", "等待人工确认"),
        el("p", "", review.message),
        dataBlock("待确认内容", review.context.text, true),
        btn("通过并继续", "primary", () => review.decide(true), "check"),
        btn("拒绝", "danger", () => review.decide(false))
      );
      results.append(box);
      box.querySelectorAll("button").forEach(b=>b.disabled=Boolean(session.action));
    }
    if (session?.error) results.append(el("div", "error-box", session.error));
    if (session?.outputs?.length) {
      const label = session.outputs.length > 1 ? "最终输出（" + session.outputs.length + " 路）" : "最终输出";
      results.append(el("h3", "", label));
      for(const o of session.outputs){
        const text=session.outputs.length===1?o.text:o.name+"\n"+o.text;
        const answer=el("div","result-box",text);
        results.append(answer);
        if(text?.length>200){
          answer.classList.add("short-answer");
          const expand=btn("展开完整答复","flat",()=>{
            const short=answer.classList.toggle("short-answer");
            expand.textContent=short?"展开完整答复":"收起答复";
          });
          results.append(expand);
        }
      }
    }
    const entries = Object.values(session?.records || {});
    const problem=entries.find(n=>n.state==="failed")||entries.find(n=>n.degraded);
    if(problem){
      const label=problem.degraded?"查看降级原因及替代值":"定位失败节点";
      results.append(btn(label,"outline",()=>{
        if(session.debug){session.debug.inspect(problem.id);session.debug.focus(problem.id);}
        else inspect({kind:"node",id:problem.id},"data");
      }));
    }
    if(session?.runId&&entries.some(r=>r.state==="done"&&viewGraph().nodes.some(n=>n.id===r.id&&n.type==="tool")))
      results.append(el("small","panel-caption","内置工具返回样例，不代表真实业务结果。"));
    refreshRunLog();
  }
  function refreshRunLog(){
    const logs=$("#run-log");
    if(!logs)return;
    const records=session?.records||{},entries=Object.values(records);
    if(!entries.length){
      $("#run-log-heading").textContent="运行记录";
      logs.replaceChildren(el("p","empty","运行后，这里会列出经过的节点。"));
      return;
    }
    const nodes=new Map(viewGraph().nodes.map(n=>[n.id,n]));
    const order=session.debug?.order||session.visited||[];
    const seen=new Set(order);
    // 先以已记录的执行顺序展示，慢快照返回前保留已有执行记录。
    const passed=order.map(id=>records[id]).filter(Boolean),other=[];
    for(const record of entries){
      if(seen.has(record.id))continue;
      if(["pending","skipped","unreached"].includes(record.state))other.push(record);
      else passed.push(record);
    }
    const focused=logs.contains(document.activeElement)?document.activeElement.dataset.node:null;
    const open=logs.querySelector("details")?.open??session.logAnchor?.open??false;
    function choice(record,index){
      const n=nodes.get(record.id);
      if(!n)return;
      const row=btn("","log-row",()=>{
        session.logAnchor={id:n.id,open:!!logs.querySelector("details")?.open,top:row.getBoundingClientRect().top};
        inspect({kind:"node",id:n.id},"data");
        session.debug?.inspect(n.id);
        focusInspector($("#open-run"));
      });
      row.dataset.node=record.id;
      row.dataset.state=record.degraded?"degraded":record.state;
      row.title=n.name;
      if(index!=null)row.append(el("span","log-index",String(index+1)));
      row.append(el("strong","",n.name),el("small","",record.degraded?"已降级":labels[record.state]));
      return row;
    }
    logs.replaceChildren(...passed.map(choice).filter(Boolean));
    $("#run-log-heading").textContent="运行记录 · 实际经过 "+passed.length+" 个节点";
    if(other.length){
      const group=el("details","log-other");
      group.open=open;
      group.append(el("summary","","未经过节点（"+other.length+"）"),...other.map(r=>choice(r)).filter(Boolean));
      logs.append(group);
    }
    if(focused)logs.querySelector('[data-node="'+CSS.escape(focused)+'"]')?.focus({preventScroll:true});
  }
  function returnToLog(){
    const anchor=session?.logAnchor;
    openPanel("run");
    const row=anchor&&$("#run-log")?.querySelector('[data-node="'+CSS.escape(anchor.id)+'"]');
    if(!row){focusInspector($("#open-run"));return;}
    const group=row.closest("details");
    if(group)group.open=true;
    body.scrollTop+=row.getBoundingClientRect().top-anchor.top;
    row.focus({preventScroll:true});
    session.logAnchor=null;
  }
  function drawPanel() {
    if (!panelMode) return;
    body.replaceChildren();
    body.scrollTop = 0;
    if (panelMode === "run") {
      $("#panel-title").textContent = session?.runId?"执行调试":"试运行";
      drawRun();
      return;
    }
    if (!selection) {
      closePanel();
      return;
    }
    if (selection.kind === "node") {
      $("#panel-title").textContent = "节点属性";
      drawNode(viewGraph().nodes.find(n => n.id === selection.id));
    } else {
      $("#panel-title").textContent = "连线属性";
      drawEdge(viewGraph().edges.find(e => e.id === selection.id));
    }
  }
  function syncRun() {
    canvas.setBreakpoint(session?.breakpoint?.edgeId);
    if(session?.debug&&session.graph)session.debug.paint();
    else if(session?.visited){
      const cursor=["running","waiting"].includes(session.state)?session.visited.length-1:null;
      const path=ExecutionPath.project(graph,session.taken,session.visited,cursor);
      canvas.setTrace(session.records,path.taken,path.current,true);
    }
    else canvas.setTrace(session?.records || {}, session?.taken || new Set(),new Set(),Boolean(session));
    if (panelMode === "run") refreshRun();
    if (panelMode === "selection" && nodeTab === "data" && selection?.kind === "node") {
      const data = $("#node-data");
      if (data) showRecord(data, viewGraph().nodes.find(n => n.id === selection.id));
    }
  }
  function approve(s, node, context, message) {
    return new Promise((resolve, reject) => {
      const signal = s.controller.signal;
      function finish(accepted, cancelled = false) {
        signal.removeEventListener("abort", abort);
        s.review = null;
        if (cancelled) {
          reject(new DOMException("运行已停止。", "AbortError"));
          return;
        }
        s.state = "running";
        s.records[node.id].state = "running";
        syncRun();
        resolve(accepted);
      }
      const abort = () => finish(false, true);
      if (signal.aborted) {
        abort();
        return;
      }
      signal.addEventListener("abort", abort, {
        once: true
      });
      s.state = "waiting";
      s.records[node.id].state = "waiting";
      s.review = {
        context,
        message,
        decide: accepted => finish(accepted)
      };
      openPanel("run");
      syncRun();
    });
  }
  async function run() {
    if (running()) return;
    if(runMode==="backend")return runBackend();
    const s = {
      state: "running",
      controller: new AbortController(),
      visited: [],
      records: Object.create(null),
      taken: new Set(),
      outputs: [],
      review: null,
      error: ""
    };
    session = s;
    syncRun();
    try {
      s.outputs = await runGraph(graph, testInput, {
        signal: s.controller.signal,
        onNode(record) {
          if (session === s) {
            s.records[record.id] = record;
            if(record.state==="running")s.visited.push(record.id);
            syncRun();
            if (record.state === "running" && panelMode === "run" && innerWidth <= 700) {
              const visible = panel.getBoundingClientRect().top - canvas.getBoundingClientRect().top;
              canvas.reveal(record.id, visible);
            }
          }
        },
        onEdge(key) {
          if (session === s) {
            s.taken.add(key);
          }
        },
        onBreakpoint:(edge,payload)=>new Promise((resolve,reject)=>{
          const signal=s.controller.signal;
          const abort=()=>{s.breakpoint=null;reject(new DOMException("运行已停止。","AbortError"));};
          if(signal.aborted){abort();return;}
          signal.addEventListener("abort",abort,{once:true});
          s.breakpoint={from:edge.from,to:edge.to,edgeId:edge.id,payload,release(){
            signal.removeEventListener("abort", abort);
            s.breakpoint = null;
            syncRun();
            resolve();
          }};
          openPanel("run");syncRun();
        }),
        approve: (n, c, m) => approve(s, n, c, m)
      });
      s.state = "done";
    } catch (error) {
      s.state = s.controller.signal.aborted ? "stopped" : "failed";
      if (s.state === "failed") s.error = error.message;
    }
    if (session === s) syncRun();
  }
  function inlineSelection(s){
    selection=s?.kind?s:null;
    canvas.setSelection(selection);
    if(panelMode==="selection")closePanel();
  }
  canvas.addEventListener("wf-context",e=>inlineSelection(e.detail));
  canvas.addEventListener("wf-select", e => {
    if(panelMode==="run" && session?.debug && e.detail.kind==="node"){
      session.debug.inspect(e.detail.id);
    }else if(!e.detail.inspect && !readOnly() && e.detail.kind==="edge" && !graph.edges.find(w=>w.id===e.detail.id)?.route){
      inlineSelection(e.detail);
    }else inspect(e.detail);
  });
  canvas.addEventListener("wf-reconnect",({detail})=>{
    if(readOnly())return;
    const {edgeId,from,port,to}=detail;
    const original=graph.edges.find(e=>e.id===edgeId);
    if(!original||original.from===from&&original.port===port&&original.to===to)return;
    if(mutate(g=>{
      const edge=g.edges.find(e=>e.id===edgeId);
      Object.assign(edge,{from,port,to});
      delete edge.breakpoint;
    },{next:{kind:"edge",id:edgeId},discharge:true}))
      notify("连线已改接，可撤销");
  });
  function editBreakpoint(edge) {
    if (graph.workflowType === "general") {
      notify("通用工作流的连线使用普通连接，流向可由条件分支控制。");
      return;
    }
    const dialog = $("#edge-break-dialog");
    const form = dialog.querySelector("form");
    const fields = form.elements;
    const rule = edge.breakpoint || {mode: "always"};
    const error = dialog.querySelector(".break-error");
    const remove = dialog.querySelector("[data-remove]");
    dialog.querySelector(".break-route").textContent = [edge.from, edge.to]
      .map(id => graph.nodes.find(n => n.id === id).name).join(" → ");
    fields.mode.value = rule.mode;
    fields.field.value = rule.field || "text";
    fields.op.value = rule.op || "eq";
    fields.value.value = rule.value || "";
    error.textContent = "";
    remove.hidden = !edge.breakpoint;

    function update() {
      form.querySelector("fieldset").hidden = fields.mode.value === "always";
      fields.value.parentElement.hidden = fields.op.value === "exists";
    }
    function save(rule) {
      canvas.send("edit", {action: "set-breakpoint", edgeId: edge.id, rule});
      dialog.close();
    }

    fields.mode.onchange = fields.op.onchange = update;
    update();
    form.onsubmit = event => {
      event.preventDefault();
      try {
        save(FlowKit.breakpointRule({
          mode: fields.mode.value, field: fields.field.value.trim(),
          op: fields.op.value, value: fields.value.value
        }));
      } catch (e) {
        error.textContent = e.message;
      }
    };
    remove.onclick = () => save(null);
    dialog.querySelector("[data-close]").onclick = () => dialog.close();
    dialog.showModal();
  }
  canvas.addEventListener("wf-notice",e=>notify(e.detail.message));
  canvas.addEventListener("wf-edit",({detail})=>{
    if(readOnly())return;
    const {action}=detail;
    if(action==="undo"||action==="redo"){historyMove(action==="undo");return;}
    if(action==="break"){editBreakpoint(graph.edges.find(e=>e.id===detail.edgeId));return;}
    if(action==="details"||action==="route"){inspect(detail.selection);return;}
    if(action==="insert"){
      if(canvas.mobile)openLibrary();else $("#node-search").focus();
      notify("把单出口节点拖到选中的连线上，松手插入");return;
    }
    if(action==="layout"){
      if(mutate(g=>canvas.controls.arrange(g,detail.layout),{layoutOnly:true}))canvas.fit();
      return;
    }
    if(action==="points"||action==="set-breakpoint"){
      mutate(g=>{
        const edge=g.edges.find(e=>e.id===detail.edgeId);
        if(action==="points")edge.points=detail.points;
        else if(detail.rule)edge.breakpoint=detail.rule;
        else delete edge.breakpoint;
      },{layoutOnly:action==="points",next:{kind:"edge",id:detail.edgeId}});
      return;
    }
    if(action==="move"){
      const positions=new Map(detail.positions.map(pos=>[pos.id,pos]));
      mutate(g=>{for(const n of g.nodes)if(positions.has(n.id))Object.assign(n,positions.get(n.id));},{layoutOnly:true});
      return;
    }
    const picked=new Set(detail.nodes),edges=new Set(detail.edges);
    if(action==="copy"){
      const ids=new Map(graph.nodes.filter(n=>n.type!=="start"&&picked.has(n.id)).map(n=>[n.id,id("n")]));
      if(!ids.size)return;
      const next={kind:"node",id:ids.values().next().value};
      if(mutate(g=>{
        const copies=g.nodes.filter(n=>ids.has(n.id)).map(n=>({...structuredClone(n),id:ids.get(n.id),name:n.name+" 副本",x:n.x+32,y:n.y+48}));
        for(const copy of copies)if(copy.config.toolPolicy)ToolRules.remap(copy.config.toolPolicy,ids);
        const links = g.edges
          .filter(edge => ids.has(edge.from) && ids.has(edge.to))
          .map(edge => ({
            ...edge, id: id("e"), from: ids.get(edge.from), to: ids.get(edge.to),
            points: edge.points?.map(p => ({x: p.x + 32, y: p.y + 48})) || []
          }));
        g.nodes.push(...copies);
        g.edges.push(...links);
      },{next}))notify("已复制 "+ids.size+" 个节点，可撤销");
    }else if(action==="delete"||action==="detach"){
      const removing=new Set(action==="delete"?graph.nodes.filter(n=>n.type!=="start"&&picked.has(n.id)).map(n=>n.id):[]);
      const disconnect=action==="detach"?picked:removing;
      if(!removing.size&&!graph.edges.some(e=>edges.has(e.id)||disconnect.has(e.from)||disconnect.has(e.to)))return;
      if(mutate(g=>{
        g.edges=g.edges.filter(e=>!edges.has(e.id)&&!disconnect.has(e.from)&&!disconnect.has(e.to));
        g.nodes=g.nodes.filter(n=>!removing.has(n.id));
      },{next:action==="detach"?selection:null,discharge:true}))notify(action==="detach"?"已断开连线，可撤销":"已删除选中项，可撤销");
    }
  });
  canvas.addEventListener("wf-remove-node", e => removeNode(e.detail.id));
  canvas.addEventListener("wf-add", e => addNode(e.detail.type, e.detail.x, e.detail.y, e.detail.edgeId, e.detail.segment, e.detail.origin));
  canvas.addEventListener("wf-move", e => {
    const {
      id: key,
      x,
      y
    } = e.detail;
    mutate(g => {
      Object.assign(g.nodes.find(n => n.id === key), {x,y});
      if(e.detail.link)g.edges.push({id:id("e"),...e.detail.link});
    }, {
      layoutOnly: !e.detail.link, next:{kind:"node",id:key}
    });
  });
  canvas.addEventListener("wf-connect", e => connect(e.detail.from, e.detail.port, e.detail.to));
  $("#node-search").addEventListener("input", drawLibrary);
  bindPaletteDrag();
  ModelAuthoring.generator(replaceGraph,readOnly);
  $("#open-library").onclick = openLibrary;
  function toggleDesktopLibrary(collapsed) {
    $("#studio").classList.toggle("palette-collapsed", collapsed);
    $(collapsed ? "#expand-library" : "#collapse-library").focus({preventScroll:true});
  }
  $("#collapse-library").onclick = () => toggleDesktopLibrary(true);
  $("#expand-library").onclick = () => toggleDesktopLibrary(false);
  $(".close-library").onclick = closeLibrary;
  $(".library-shade").onclick = closeLibrary;
  $("#close-panel").onclick = closePanel;
  $("#back-draft").onclick = returnToDraft;
  $("#open-run").onclick = e => {
    openPanel("run");
    panelOpener=e.currentTarget;
    if(!e.detail)focusInspector(panelOpener);
  };
  $("#export").onclick = () => {
    const data = new Blob([JSON.stringify(viewGraph(), null, 2)], {
      type: "application/json"
    });
    const url = URL.createObjectURL(data);
    const link = el("a");
    link.href = url;
    link.download = (viewGraph().name.replace(/[/\\:*?"<>|]/g, "-") || "workflow") + ".json";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  $("#import").onclick = () => $("#import-file").click();
  $("#import-file").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      const next = window.ModelUIParse(await file.text());
      if (replaceGraph(next)) notify("工作流已导入，可撤销");
    } catch (error) {
      notify(error.code==="UNSAFE_INTEGER"?error.message:"文件不是有效的工作流 JSON。");
    }
  };
  const dialog = $("#templates");
  ModelScenarios.bindEditor({
    apply:replaceGraph,locked:readOnly,
    beforeCreate:()=> (managed?.pending||managed?.saving) ? managed.flush() : Promise.resolve()
  });
  document.addEventListener("keydown", event => {
    if (!graph || document.querySelector("dialog[open]")) return;
    if (!event.defaultPrevented && !event.isComposing && (event.metaKey || event.ctrlKey) &&
        !event.altKey && !event.shiftKey && event.key.toLowerCase() === "s") {
      const saveButton=$("#save-definition");
      if (!managed || readOnly() || saveButton.hidden || saveButton.closest("[inert]")) return;
      event.preventDefault();
      if (!event.repeat && !saveButton.disabled) saveButton.click();
      return;
    }
    if (event.key === "Escape") {
      if (canvas.pending) {
        event.preventDefault();
        canvas.clearWire();
        return;
      }
      if (library.classList.contains("open")) {
        event.preventDefault();
        closeLibrary();
        return;
      }
      if (panelMode) { event.preventDefault(); closePanel(); }
      return;
    }
    if (event.target.closest("input,textarea,select,[contenteditable=true]")) return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      historyMove(!event.shiftKey);
    } else if ((event.key === "Delete" || event.key === "Backspace") && selection &&
      canvas.mode==="select"&&canvas.surface.contains(event.target)&&!canvas.gesture&&!canvas.pending) {
      const focused=event.target.closest(".wf-node,.edge-hit");
      if(event.target!==canvas.surface&&(!focused||(focused.dataset.id||focused.dataset.edge)!==selection.id))return;
      event.preventDefault();
      if(selection.kind==="edge"&&canvas.edit?.knot!=null)canvas.edit.act("delete");else removeSelection();
    }
  });
  $(".skip").addEventListener("click", event => {
    event.preventDefault();
    canvas.surface.focus();
  });
  document.querySelectorAll("[data-icon]").forEach(target => {
    target.innerHTML = icon(target.dataset.icon);
  });
  try {
    themeChoice = localStorage.getItem("model-ui-theme");
  } catch {}
  theme(themeChoice || (themeMedia.matches ? "dark" : "light"));
  $("#theme").onclick = () => theme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
  themeMedia.addEventListener("change", () => {
    if (!themeChoice) theme(themeMedia.matches ? "dark" : "light");
  });
  $("#reload-definition").onclick = () => {
    if (managed?.pending) {
      if (!confirm("载入服务器当前版本并放弃本页尚未保存的修改？")) return;
      managed.discard();
    }
    location.reload();
  };
  $("#copy-definition").onclick = async () => {
    if (!managed?.pending) return;
    const copy = structuredClone(managed.pending);
    copy.name = Array.from(copy.name).slice(0, 110).join("") + " · 副本";
    const button = $("#copy-definition");
    const reload = $("#reload-definition");
    const key = managed.copyKey();
    button.disabled = reload.disabled = true;
    try {
      const created = await ModelWorkspace.create(copy, key, {editorScope: managed.scope});
      if (managed.locked) return;
      // 等待回执期间仍然可以编辑，成功保存的副本只对应点击时的内容。
      if (managed.copyId !== key) {
        notify("副本已保存，本页后续修改仍保留。");
        return;
      }
      managed.discard();
      location.assign(ModelWorkspace.workflowURL(created.id));
    } catch (error) {
      if (error.code === "WORKFLOW_EDITOR_CHANGED") managed.lock(error.message);
      else notify(error.message);
    } finally {
      button.disabled = reload.disabled = false;
    }
  };
  $("#save-definition").onclick = () => {
    if (managed) managed.flush().then(() => notify("工作流已保存")).catch(error => notify(error.message));
  };
  $("#save-definition").setAttribute("aria-keyshortcuts", "Control+S Meta+S");
  $("#save-definition").title = "保存工作流（" + (/Mac/i.test(navigator.platform) ? "⌘" : "Ctrl") + " + S）";
  for (const link of document.querySelectorAll(".work-nav")) {
    link.addEventListener("click", async event => {
      if (!managed?.pending || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      try {
        await managed.flush();
        location.assign(link.href);
      } catch (error) {
        notify(error.message);
      }
    });
  }

  function refreshManagedGraph(current) {
    graph = current;
    selection = null;
    past.length = 0;
    future.length = 0;
    resetInput();
    closePanel();
    drawLibrary();
    redraw();
    canvas.fit(true);
  }

  function canRestoreLocalDraft(health, accountKey) {
    // 老草稿没有成员标记。仅独立模式允许读取，断网时也要有上次核对时的账号标记。
    const team = health?.capabilities?.team;
    const ownerKey = storageKey + ".local";
    let allowed = team === false;
    try {
      const epoch = localStorage.getItem(accountKey) || "";
      if (allowed) localStorage.setItem(ownerKey, epoch);
      else if (team === true) localStorage.removeItem(ownerKey);
      else if (!health) allowed = localStorage.getItem(ownerKey) === epoch;
    } catch {}
    return allowed;
  }

  let stored, initialRun, draftHealth;
  if (managed) {
    studio.inert = true;
    $(".top-actions").inert = true;
    setSaved(false, "正在载入工作流…");
    $("#flow-name").value = "";
    managed.onRefresh = refreshManagedGraph;
    try {
      graph = await managed.open();
    } catch (error) {
      studio.hidden = true;
      workspaceState("missing", "载入失败", error.message);
      return;
    }
    if (managed.scope !== "local") {
      remote.usePrivateCache(() => managed.verifyMember());
      canvas.controls?.clearPrivateMarks();
    }
    studio.inert = false;
    $(".top-actions").inert = false;
  } else if (runRequested) {
    addEventListener("storage", event => {
      if (event.key === "model-ui.team.changed") inaccessibleRun({status: 401});
    });
    studio.hidden = true;
    $("#open-run").hidden = true;
    setSaved(false, "正在读取运行快照…");
    try {
      if (!linkedRun.trim()) throw Error("运行编号不能为空。");
      initialRun = await ModelWorkspace.snapshot(linkedRun);
      if (!initialRun?.graph || initialRun.run?.runId !== linkedRun) throw Error("缺少对应的运行定义。");
    } catch (error) {
      inaccessibleRun(error);
      return;
    }
    graph = initialRun.graph;
    studio.hidden = false;
    $("#open-run").hidden = false;
    setSaved(true, "运行快照");
  } else {
    if (httpPage) {
      studio.inert = true;
      $(".top-actions").inert = true;
      $("#flow-name").value = "";
      setSaved(false, "正在核对工作区…");
      const accountKey = "model-ui.team.changed";
      addEventListener("storage", event => {
        if (event.key === accountKey) workspaceState("locked", "请重新载入", "成员身份已变化，请从工作流管理重新打开。");
      });
      addEventListener("pageshow", event => {
        if (event.persisted) location.reload();
      });
      try {
        draftHealth = await remote.health();
      } catch {}
      if (window.helmSessionChanged) return;
      if (!canRestoreLocalDraft(draftHealth, accountKey)) {
        const team = draftHealth?.capabilities?.team;
        studio.hidden = true;
        workspaceState("missing", "本机草稿不可用", team
          ? "团队模式请从工作流管理打开已授权画布。"
          : "暂时无法核对工作区，请联网后重试。");
        $("#reload-definition").hidden = team === true;
        return;
      }
      studio.inert = false;
      $(".top-actions").inert = false;
    }
    try {
      stored = localStorage.getItem(storageKey);
      if (stored) graph = validateGraph(window.ModelUIParse(stored));
    } catch {
      savedIssue = "上次草稿未能读取，已打开示例。";
    }
  }
  graph ||= example("support");
  if (initialRun) testInput = initialRun.input || "";
  else resetInput();
  drawLibrary();
  redraw();
  if (savedIssue) {
    setSaved(false, "草稿读取失败");
    notify(savedIssue);
  } else if (!managed && !linkedRun) {
    if (stored) setSaved();
    else save();
  }
  const nameInput = $("#flow-name");
  bindEdit(nameInput, () => graph.name, v => {
    graph.name = v.trim() || "未命名工作流";
  }, false);
  nameInput.addEventListener("blur", () => {
    nameInput.value = viewGraph().name;
  });
  nameInput.addEventListener("keydown", e => {
    if (e.key === "Enter") nameInput.blur();
  });
  requestAnimationFrame(() => canvas.fit(true));
  if(httpPage)void checkHealth(draftHealth);
  if(linkedRun)observe(linkedRun,undefined,initialRun);
  else if(!managed&&runMode==="backend" && remote.current())observe(remote.current());
  else if(managed&&targetEdge){
    const path=canvas.edgeEls.get(targetEdge)?.querySelector(".edge-visible");
    if(path){
      inspect({kind:"edge",id:targetEdge});
      requestAnimationFrame(()=>canvas.centerAt(path.getPointAtLength(path.getTotalLength()/2)));
    }else notify("当前修订中找不到这条连线。");
  }else if(managed&&targetNode&&!focusLinkedNode(targetNode,"config"))notify("当前版本已没有这个节点，原节点仍可在运行快照中查看");
})();
