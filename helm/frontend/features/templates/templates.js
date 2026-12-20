(()=>{
  "use strict";
  const {el,action,link,glyph}=WorkspaceUI,api=ModelWorkspace,tc=TemplateChecks;
  const $=id=>document.getElementById("tc-"+id);
  const scenes=FlowKit.scenes.filter(s=>s.group).sort((a,b)=>Number(b.id==="it-routing")-Number(a.id==="it-routing"));
  const groups=[...new Set(scenes.map(s=>s.group))],route=new URLSearchParams(location.search);
  const reports=new Map(),state=new Map();
  let active=route.get("scene")||"it-routing",generation=0,busy=false,draftKey,checking=false,loadError="";
  const main=document.querySelector(".tc-main");
  const chosen=()=>scenes.find(s=>s.id===active);
  const example=s=>FlowKit.example(s.id,s.tool?$("tool").value:undefined,true);
  const hasHuman=s=>example(s).nodes.some(n=>n.type==="human");
  const approvedText=["账号支持组","网络支持组","综合服务台"];
  for(const g of groups)$("group").add(new Option(g,g));
  for(const id of ["group","needs"])if([...$(id).options].some(o=>o.value===route.get(id)))$(id).value=route.get(id);
  $("ready").checked=route.get("ready")==="1";
  function lock(on){
    busy=on;
    for(const node of document.querySelectorAll(".tc-side, #tc-refresh, #tc-danger, #tc-tool, #tc-missing, #tc-results, #tc-run, #tc-partial, #tc-create"))node.inert=on;
  }
  function choose(id){
    if(busy)return;
    active=id;list();show();main.scrollTop=0;
    $("list").querySelector('[aria-pressed="true"]')?.focus({preventScroll:true});
  }
  function list(){
    const need=$("needs").value;
    const shown=scenes.filter(s=>(!$("group").value||s.group===$("group").value)&&
      (!$("ready").checked||reports.get(s.id)?.ready)&&
      (!need||({local:!s.models,model:s.models,mcp:s.tool,human:hasHuman(s)})[need]));
    if(shown.length&&!shown.some(s=>s.id===active))active=shown[0].id;
    const url=new URL(location.href);
    for(const [key,value] of Object.entries({group:$("group").value,needs:need,ready:$("ready").checked?"1":"",scene:active}))
      if(value)url.searchParams.set(key,value);else url.searchParams.delete(key);
    history.replaceState(null,"",url);
    $("list").replaceChildren();$("count").textContent=shown.length+" / "+scenes.length+" 个";
    main.hidden=!shown.length;
    const message=$("notice");
    message.hidden=!checking&&!loadError;
    message.replaceChildren();
    if(checking)message.textContent="正在检查模板依赖…";
    else if(loadError)message.append(loadError,action("重新检查","ws-link",reload));
    if(!shown.length){
      if(checking||loadError)return;
      $("list").append(el("p","","没有符合条件的场景。"),action("清除筛选","ws-link",()=>{
        $("group").value=$("needs").value="";$("ready").checked=false;list();show();
      }));return;
    }
    for(const s of shown){
      const entry=action("","tc-entry",()=>choose(s.id)),report=reports.get(s.id);
      entry.dataset.scene=s.id;entry.setAttribute("aria-pressed",String(active===s.id));
      const badge=el("em","",report?.ready?"可运行":report?.error||(!report&&loadError)?"未核实":report?"待配置":"检查中");badge.dataset.ready=String(Boolean(report?.ready));
      entry.append(glyph(s.icon),el("strong","",s.name),badge,el("small","",[s.group,s.models?"大模型":"无需模型",s.tool?"MCP":"",hasHuman(s)?"人工确认":"",s.id==="it-routing"?"推荐":""].filter(Boolean).join(" · ")));
      $("list").append(entry);
    }
    $("list").querySelector('[aria-pressed="true"]')?.scrollIntoView({block:"nearest"});
  }
  function show(){
    const s=chosen();if(!s)return;
    const g=example(s),report=reports.get(active);
    $("status").textContent="";$("name").textContent=s.name;$("description").textContent=s.description;
    $("expected").textContent="预期　"+s.expected;
    $("tools").hidden=!s.tool;
    $("missing").hidden=!s.tool||!!$("tool").value;
    $("create").hidden=!!s.tool&&!$("tool").value;
    $("create").href="./workflows.html?scene="+encodeURIComponent(s.id)+(s.tool?"&tool="+encodeURIComponent($("tool").value):"");
    const branches=g.nodes.filter(n=>n.type==="branch");
    $("tags").replaceChildren(...[s.nodes+" 个节点",branches.length+" 个分支判断",s.models?s.models+" 个模型节点":"无需模型",s.tool?"MCP · "+s.tool:"",hasHuman(s)?"含人工确认":""].filter(Boolean).map(v=>el("span","",v)));
    $("path").replaceChildren();
    const name=id=>g.nodes.find(n=>n.id===id)?.name;
    if(branches.length){
      for(const n of branches){
        const row=el("div");row.append(el("span","",n.name),document.createTextNode("　"+g.edges.filter(e=>e.from===n.id).map(e=>(e.port==="yes"?"是":"否")+" → "+name(e.to)).join("　／　")));
        $("path").append(row);
      }
    }else{
      for(const n of g.nodes)$("path").append(el("span","",n.name));
    }
    const sources=[g.nodes.some(n=>n.type==="tool"&&n.config.tool==="order")?"内置样例订单，未连接客户系统":"",
      g.nodes.some(n=>n.type==="knowledge")?"内置示例知识":"",s.tool?"Microsoft Learn 公开文档":"",g.nodes.some(n=>n.type==="tool"&&n.config.tool==="hours")?"内置营业时间":""];
    $("source").textContent="数据来源　"+(sources.filter(Boolean).join("、")||"预设样例输入");
    const blocked=report?.nodes.filter(n=>n.blocked)||[];
    $("deps").replaceChildren(el("p","",report?.error||(!report?loadError||"检查依赖中…":tc.risk(report)+(report.write?"":" · 无业务写入"))),...blocked.map(tc.blocked));
    $("run").disabled=!report?.ready;
    $("partial").disabled=!report||report.error||!report.nodes.some(n=>!n.skip);
    const saved=state.get(s.id)||s.inputs.map((input,i)=>({...input,match:s.id==="it-routing"?approvedText[i]:""}));
    state.set(s.id,saved);
    $("results").replaceChildren(...saved.map((sample,i)=>{
      const card=el("article","tc-case");card.dataset.example=String(i);
      const bar=el("div","tc-bar"),retry=action("单独验证","ws-link",()=>execute([sample]));
      retry.disabled=!report?.ready;
      bar.append(el("strong","",sample.label),el("span","",sample.status||"尚未执行"),retry);
      const label=el("label","","预期包含"),input=el("input");input.type="text";input.value=sample.match;
      input.placeholder="可填写预期关键词，留空则人工核对";input.maxLength=200;
      input.oninput=()=>{sample.match=input.value;if(sample.status){sample.status="预期已修改，需重新核对";sample.verdict="";update(sample);}};
      label.append(input);
      const result=el("output");result.setAttribute("aria-label",sample.label+"验证结果");
      sample.card=card;card.append(bar,el("p","",sample.text),label,result);update(sample);
      return card;
    }));
  }
  function update(sample){
    const card=sample.card;
    card.dataset.verdict=sample.verdict||"";
    card.querySelector(".tc-bar span").textContent=sample.status||"尚未执行";
    const output=card.querySelector("output");output.replaceChildren();
    if(sample.result)output.append(el("div","",sample.result));
    if(sample.id){
      const view=link("查看本次请求 ↗",api.logURL({runId:sample.id}));view.target="_blank";view.rel="noopener";output.append(view);
    }
  }
  async function full(sample,report,graph){
    sample.status="正在执行";sample.result="";sample.verdict="";sample.id=null;update(sample);
    const key=sample.pending||crypto.randomUUID();
    sample.pending=key;
    try{
      const head=await tc.run(report,graph,sample.text,key);sample.pending=null;
      sample.id=head.runId;const deadline=Date.now()+90000;
      let snapshot;
      do{
        snapshot=await api.snapshot(sample.id);
        if(!["queued","running"].includes(snapshot.run.status)||snapshot.pendingBreakpoint)break;
        await new Promise(resolve=>setTimeout(resolve,250));
      }while(Date.now()<deadline);
      const status=snapshot.run.status,output=snapshot.outputs.map(o=>o.text).join("\n");
      const path=snapshot.nodes.filter(n=>!["pending","skipped","unreached"].includes(n.state)).map(n=>n.name).join(" → ");
      const fallback=snapshot.nodes.some(n=>n.degraded);
      sample.result="实际　"+(output||snapshot.error?.message||"暂无输出")+"\n路径　"+path;
      if(status!=="succeeded"||fallback){
        sample.status=fallback?"已降级，需复核":snapshot.pendingBreakpoint?"断点暂停":status==="waiting_approval"?"等待人工确认":WorkspaceUI.labels[status]||status;
        sample.verdict=status==="failed"?"fail":"";
      }else if(sample.match.trim()){
        const ok=output.includes(sample.match.trim());sample.status=ok?"符合预期":"不符合预期";sample.verdict=ok?"pass":"fail";
      }else sample.status="执行完成，待人工核对";
    }catch(e){if(e.rejected)sample.pending=null;sample.status="未通过";sample.verdict="fail";sample.result=e.message;}
    update(sample);
  }
  async function execute(samples,partialSelection=null){
    if(busy)return;
    lock(true);
    try{
      const graph=example(chosen()),report=await tc.check(graph);
      reports.set(active,report);
      if(!partialSelection&&!await tc.confirm(report,{count:samples.length})){list();show();return;}
      $("status").textContent=partialSelection?"正在验证所选节点…":"正在验证 "+samples.length+" 组输入…";
      for(const sample of samples){
        if(!partialSelection){await full(sample,report,graph);continue;}
        const result=await tc.partial(graph,sample.text,partialSelection);
        sample.status="部分验证 · 已执行 "+result.executed+" 个节点";sample.id=null;sample.verdict="";
        sample.result=result.steps.map(n=>n.name+" · "+(n.skip?"跳过（"+n.skip+"）":n.text||"已执行")).join("\n");update(sample);
      }
      $("status").textContent=partialSelection?"仅验证所选内置节点，整图未验证。":
        "本次验证 "+samples.length+" 组，符合预期 "+samples.filter(s=>s.verdict==="pass").length+" 组。其余请逐条核对。";
    }catch(e){$("status").textContent=e.message;}finally{lock(false);}
  }
  async function refresh(){
    if(busy)return;
    const epoch=++generation,tool=$("tool").value||route.get("tool");
    checking=true;loadError="";reports.clear();list();show();
    const service=await ModelUIRequest("/health");
    if(!service.capabilities?.preflight)throw Error("当前后端不支持依赖预检，请先升级服务。");
    const servers=await api.servers().catch(()=>({items:[]}));
    if(epoch!==generation)return;
    const options=[];
    for(const server of servers.items)for(const t of server.tools)
      if(t.name===scenes.find(s=>s.tool).tool&&t.inputSchema?.properties?.url?.type==="string")options.push(new Option(server.name+" / "+t.name,server.id+"/"+t.name));
    $("tool").replaceChildren(new Option("请选择 MCP 工具",""),...options);
    if(options.some(o=>o.value===tool))$("tool").value=tool;
    else if(options.length===1)$("tool").value=options[0].value;
    await Promise.all(scenes.map(async s=>{
      const report=await tc.check(example(s)).catch(e=>({error:e.message,nodes:[]}));
      if(epoch===generation)reports.set(s.id,report);
    }));
    if(epoch===generation){
      checking=false;
      if([...reports.values()].some(r=>r.error))loadError="部分模板未能完成预检。";
      list();show();
    }
  }
  function reload(){
    if(busy||checking)return;
    refresh().catch(e=>{checking=false;loadError="未能读取模板依赖。"+e.message;list();show();});
  }
  for(const k of ["group","needs","ready"])$(k).onchange=()=>{list();show();main.scrollTop=0;};
  $("refresh").onclick=reload;
  $("tool").onchange=async()=>{
    if(checking)return;
    state.delete(active);
    const scene=chosen(),key=scene.id,epoch=++generation;
    const next=await tc.check(example(scene)).catch(e=>({error:e.message,nodes:[]}));
    if(epoch===generation){reports.set(key,next);list();show();}
  };
  $("missing").onclick=async()=>{
    if(busy)return;lock(true);
    try{
      const graph=example(chosen()),report=await tc.check(graph);
      if(!await tc.confirm(report,{draft:true}))return;
      draftKey??=crypto.randomUUID();const result=await api.create(graph,draftKey);location.href=api.workflowURL(result.id);
    }catch(e){$("status").textContent=e.message;}finally{lock(false);}
  };
  $("run").onclick=()=>execute(state.get(active));
  $("partial").onclick=()=>{
    $("safe").replaceChildren();
    for(const n of reports.get(active).nodes){
      const label=el("label"),input=el("input");input.type="checkbox";input.value=n.id;input.disabled=!!n.skip;input.checked=!n.skip;
      label.append(input,document.createTextNode(n.name+(n.skip?" · "+n.skip:"")));$("safe").append(label);
    }
    $("select").showModal();
  };
  $("cancel").onclick=()=>$("select").close();
  $("perform").onclick=()=>{
    const picked=[...$("safe").querySelectorAll("input:checked")].map(n=>n.value);
    if(!picked.length){$("safe").querySelector("input:not(:disabled)")?.focus();return;}
    $("select").close();execute(state.get(active),picked);
  };
  reload();
})();
