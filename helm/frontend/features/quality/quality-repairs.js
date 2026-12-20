(() => {
  "use strict";
  const Q=Quality;
  const {arr,panel,row,grid,stack,small,mono,badge,pair,note,facts,evidence,button,jump,tools,el,
    control,select,number,edit,decision,id,asTime,short,str,label,external}=Q;
  const kinds={persona:"人设",prompt:"系统提示词",intentEdge:"意图边",ruleEdge:"规则边",workflow:"业务流程",knowledge:"知识检索",api:"API 映射",mcp:"MCP 工具",python:"Python 函数"};
  const statuses=["queued","attributing","awaiting_confirmation","building","testing","completed","rejected","failed"];
  function configure({policy,api,settings}){
    edit("修复模式",[select("新任务采用","repairMode",policy.repairMode||"confirm",{confirm:"人工确认方案后再构建和跑测",auto:"自动修复并跑测"}),
      note("切换只影响新建任务。已创建的任务和重试沿用原模式。两种模式都需要逐次审批线上流量。")],
      v=>api.save(settings.revision,{repairMode:v.repairMode}));
  }
  async function newRepair(ctx,change,runId){
    const d=await ctx.api.write(ctx.api.agent+"/repairs",{baseReleaseId:ctx.release,dependencySelection:change,
      ...(runId?{cases:[{runId}]}:{})});
    return ()=>Q.go("repairs",{repairId:d.repairId});
  }
  async function manual(ctx){
    const data=await ctx.api.releases(ctx.release);
    const graph=data.graph||data.release?.graph||data.items?.[0]?.graph||{};
    const fields={
      persona:{persona:"人设内容"},prompt:{instruction:"模型指令",template:"提示词模板"},
      intentEdge:{description:"识别说明",priority:"优先级",intent:"意图标识"},ruleEdge:{value:"比较值",priority:"优先级",field:"规则字段"},
      knowledge:{contentTags:"内容标签（逗号分隔）",topK:"召回条数",query:"检索表达式"},
      api:{apiRevision:"目标接口修订",outputs:"响应字段映射"},python:{functionVersion:"目标函数版本",code:"Python 代码"},
      workflow:{workflowRevision:"目标工作流修订",to:"连线目标节点"},mcp:{revision:"工具修订",description:"工具说明",inputSchema:"工具入参结构"}};
    const kind=select("变更对象","objectKind","prompt",kinds),editor=stack();
    const nodes=arr(graph.nodes).map(x=>[x.id,(x.name||x.title||x.id)+" · "+x.id]);
    const edges=arr(graph.edges).map(x=>[x.id,x.from+" → "+x.to+" · "+x.id]);
    function update(){
      const k=kind.input.value;
      const field=select("修改字段","fieldPath","",fields[k]),value=stack();
      function change(){
        const path=field.input.value,isEdge=k.endsWith("Edge")||path==="to",key=isEdge?"edgeId":"nodeId";
        const pick=isEdge?edges:nodes;
        const reference=pick.length?select(isEdge?"连线":"节点",key,"",[["","自动匹配"],...pick]):control(isEdge?"连线 ID":"节点 ID",key,"",{placeholder:"可自动匹配时留空"});
        const body=[reference];
        if(k==="mcp"){
          const tools=[...new Set(arr(graph.nodes).flatMap(n=>arr(n.config?.mcpTools)))];
          body.push(tools.length?select("MCP 服务 / 工具名称","resourceId","",[["","请选择已绑定工具"],...tools.map(t=>[t,t])]):
            control("MCP 服务 ID / 工具名称","resourceId","",{required:true,placeholder:"服务 ID/工具名"}));
          if(path==="description")body.push(select("预期行为","expectedToolUse","call",{call:"选择目标工具",skip:"不调用目标工具"}));
          if(path==="inputSchema")body.push(note("输入对象类型的 JSON Schema。必填项、字段类型和额外字段会在派发前校验。模拟返回不能证明工具调用成功。"));
        }
        if(path==="outputs")body.push(grid(control("输出名称","outputName","",{required:true}),control("响应路径","outputPath","",{required:true}),
          select("类型","outputType","string",["string","number","integer","boolean","array","object"])));
        else if(["priority","topK","functionVersion","apiRevision","workflowRevision","revision"].includes(path)){
          const target=number("候选值","after",1,0);target.input.required=true;body.push(target);
        }else body.push(control("候选值","after","",{type:"textarea",required:true,rows:["code","inputSchema"].includes(path)?9:4}));
        value.replaceChildren(...body);
      }
      field.input.onchange=change;change();editor.replaceChildren(field,value);
    }
    kind.input.onchange=update;update();
    edit("新建候选修复",[note("创建隔离候选，沿用当前修复模式。共享 FAQ 或切片改动从知识库编辑进入。"),kind,editor],
      v=>{
        if(v.fieldPath==="outputs"){
          const clash=WorkspaceUI.apiOutputError(v.outputName.trim());if(clash)throw Error(clash);
          v.after=[{name:v.outputName,path:v.outputPath,type:v.outputType,required:true}];
          delete v.outputName;delete v.outputPath;delete v.outputType;
        }
        if(v.fieldPath==="contentTags")v.after=v.after.split(/[,，]/).map(s=>s.trim()).filter(Boolean);
        if(v.objectKind==="mcp"){
          const [service,name]=v.resourceId.split("/");
          if(!service||!name)throw Error("请选择要核验的 MCP 服务和工具。");
          v.toolName=name;
          if(v.fieldPath==="inputSchema"){
            try{v.after=JSON.parse(v.after);}catch{throw Error("请检查工具入参结构的 JSON 格式。");}
            if(v.after?.type!=="object")throw Error("工具入参结构必须是 object 类型。");
          }
        }
        return newRepair(ctx,v);
      },"创建任务");
  }
  function changeCard(c,ctx){
    const wf=c.origin?.workflowId||ctx.releases.workflowId||ctx.agents.find(a=>a.id===ctx.agent)?.workflowId;
    const target=c.edgeId?{edge:c.origin?.edgeId||c.edgeId}:{node:c.origin?.nodeId||c.nodeId||c.nodePath?.at(-1)};
    const evidenceLinks=row(...arr(c.evidenceRefs).map(x=>x?.runId?jump("查看证据","traffic",{runId:x.runId,nodeId:c.nodeId}):null));
    return panel((kinds[c.objectKind]||c.objectKind)+" · "+(c.fieldPath||"变更内容"),
      row(small("源修订 "+(c.sourceRevision??"—")),mono(c.resourceId),wf?external("定位当前画布 ↗","./"+ModelWorkspace.params({workflow:wf,...target})):null),
      c.objectKind==="mcp"?facts([["目标工具",c.toolName],["目标修订",c.targetRevision??"未记录"],
        ["核验要求",c.fieldPath==="description"?(c.expectedToolUse==="skip"?"不调用目标工具":"选择目标工具"):"按候选入参实际调用并成功"]]):null,
      grid(stack(small("原内容"),el("pre","q-evidence",str(c.before??c.beforeRef))),
        stack(small("候选内容"),el("pre","q-evidence",str(c.after??c.afterRef)))),
      evidenceLinks,evidence("源位置与证据",c));
  }
  async function detail(ctx){
    const {api,query}=ctx;
    const path="/repairs/"+id(query.repairId);
    const task=query.repairId?Q.scopeCheck(await api.get(path)):null;
    Q.watch(task?.status);
    const candidateId=task?.candidateId||query.candidateId;
    const candidate=candidateId?Q.scopeCheck(await api.get("/candidates/"+id(candidateId))):null;
    const taskId=task?.repairId||candidate?.repairId;
    const controls=[];
    const changes=arr(candidate?.changes||task?.proposal?.changes);
    const base=task?.baseReleaseId||candidate?.baseReleaseId;
    const outdated=base&&ctx.release&&base!==ctx.release;
    const restored=candidate?.sourceKind==="restore";
    const draft=candidate?.sourceKind==="draft"||restored;
    if(task?.status==="awaiting_confirmation"&&!outdated){
      const decide=approve=>decision(approve?"确认修复方案":"驳回修复方案",stack(
        note("本次确认授权构建候选和执行回归。开放线上流量另行审批。"),...changes.map(c=>changeCard(c,ctx))),
        reason=>api.write(path+"/decisions",{expectedRevision:task.revision,decision:approve?"approve":"reject",reason,proposalDigest:task.proposalDigest}),approve?"确认并跑测":"确认驳回");
      controls.push(button("驳回",()=>decide(false)),button("确认方案",()=>decide(true),"ws-primary"));
    }
    if(task?.status==="failed")controls.push(button("重试失败步骤",()=>decision("重试失败步骤",note("重试沿用创建任务时的修复模式。"),
      reason=>api.write(path+"/retries",{expectedRevision:task.revision,failedStep:task.failedStep,reason}))));
    if(candidateId&&!outdated)controls.push(jump("新建回归","replay",{new:1,candidateId},"ws-primary"));
    Q.detailTitle(task?"修复任务":"候选版本",controls);
    const k=candidate?.knowledgeChangeId||task?.knowledgeChangeId;
    return stack(panel(draft?(restored?"恢复候选":"已保存草稿")+" · 主图修订 "+candidate.workflowRevision:"修复 "+short(taskId),
      draft?row(badge("candidate"),small(asTime(candidate.createdAt)),candidate.reason):
        row(badge(task?.status||candidate.status),small("创建时模式"),badge(task?.repairMode||"—"),small(asTime(task?.createdAt))),
      facts([["稳定基线",mono(task?.baseReleaseId||candidate?.baseReleaseId)],["候选编号",mono(candidateId)],["方案指纹",mono(task?.proposalDigest||candidate?.proposalDigest)]]),
      outdated?note("线上稳定版已经变化，请对照当前版本重新创建修复。","warn"):null,
      task?.error?note(task.error.message||str(task.error),"bad"):null,
      row(candidate?.releaseId?jump("版本中心","versions",{releaseId:candidate.releaseId}):null,
        restored&&candidate.restoreFromReleaseId?jump("恢复来源","versions",{releaseId:candidate.restoreFromReleaseId}):null,
        task?.inspectionId?jump("原会话","inspection",{inspectionId:task.inspectionId}):null,
        ...arr(task?.cases).map(x=>x.runId?jump("原请求 "+short(x.runId),"traffic",{runId:x.runId}):null),
        ...arr(task?.batchIds||candidate?.batchIds).map(x=>jump("回归报告 "+short(x),"replay",{batchId:x})),
        k?jump("知识影响与发布","gates",{knowledgeChangeId:k}):null)),
      task?panel("首错与归因",el("div","",task.rootCause?.summary||task.rootCause?.reason||str(task.rootCause||"等待归因结果")),
        evidence("证据依据",task.evidenceRefs),evidence("审核记录",task.approval),evidence("执行尝试",task.attempts)):null,
      ...changes.map(c=>changeCard(c,ctx)),candidate?panel("资源依赖",evidence("当前依赖",candidate.dependencies),
        ...arr(candidate.availableUpgrades).map(u=>row(small(kinds[u.objectKind]||u.objectKind),mono(u.resourceId),
          button("独立升级",()=>decision("选择升级版本",evidence("版本差异",u),()=>newRepair(ctx,{...u,after:u.targetRevision||u.availableRevision||u.latestRevision})))))):null);
  }
  Q.views.repairs=async ctx=>{
    if(ctx.query.repairId||ctx.query.candidateId)return detail(ctx);
    const create=button("新建修复",()=>manual(ctx),"ws-primary","plus");create.disabled=!ctx.release;
    tools(button("修复模式",()=>configure(ctx),"ws-secondary","tool"),create);
    const filter=Q.filter("repairs",[["status","任务状态",{options:[["","全部状态"],...statuses]}],["repairMode","创建时模式",{options:[["","全部模式"],"auto","confirm"]}],["from","起始时间",{type:"datetime-local"}]]);
    const list=await Q.ledger("/repairs",{...Q.filters("repairs"),inspectionId:ctx.query.inspectionId},
      ["修复任务","模式","处理状态","候选","最近回归","更新时间"],t=>[
        pair(jump(short(t.repairId),"repairs",{repairId:t.repairId}),t.rootCause?.summary||t.proposal?.changes?.map(c=>kinds[c.objectKind]).join("、")),
        label(t.repairMode),badge(t.status),t.candidateId?jump(short(t.candidateId),"repairs",{candidateId:t.candidateId}):"—",
        t.batchIds?.length?jump("查看报告","replay",{batchId:t.batchIds.at(-1)}):"—",asTime(t.updatedAt||t.createdAt)],"暂时没有修复任务");
    return stack(row(badge(ctx.policy.repairMode||"confirm"),small("用于新任务"),!ctx.release?jump("先登记稳定版","traffic",{releases:1}):null),panel("",filter),panel("修复任务",list));
  };
})();
