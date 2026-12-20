(() => {
  "use strict";
  const el=(tag,cls,text)=>{
    const n=document.createElement(tag);
    if(cls)n.className=cls;
    if(text!=null)n.textContent=text;
    return n;
  };
  const button=(text,action,cls="outline")=>{
    const b=el("button",cls,text);
    b.type="button";
    b.onclick=action;
    return b;
  };
  const checkbox=(title,checked,name)=>{
    const label=el("label","rule-toggle"),input=el("input");
    input.type="checkbox";input.checked=!!checked;input.name=name;
    label.append(input,el("span","",title));
    return {label,input};
  };

  function strictOptions(box,cfg,update){
    const hasTools=!!cfg.mcpTools?.length;
    if((hasTools||cfg.requiredTool)&&!cfg.backupModelId)return;
    const details=el("details","guard-options");
    const active=(cfg.backupTriggers?.length||0)+(cfg.allowFencedExamples?1:0);
    details.append(el("summary","","严格模式选项"+(active?" · 已启用 "+active+" 项":"")));
    const add=(key,title,checked,apply)=>{
      const {label,input}=checkbox(title,checked,key);
      input.id="llm-"+key;
      input.onchange=()=>update(c=>apply(c,input.checked));
      details.append(label);
    };
    if(cfg.backupModelId){
      details.append(el("p","field-help","首轮正文被拦截时会切换一次。也可选以下情况，仅在工具未派发时生效。"));
      const options=[["unavailable","限流、服务异常或网络超时"]];
      if(cfg.toolPolicy)options.push(["missingCall","要求调用工具，模型却直接答复"]);
      if(hasTools)options.push(["invalidArguments","原生工具参数未通过格式校验"]);
      for(const [key,title] of options)add(key,title,cfg.backupTriggers?.includes(key),(c,on)=>{
        const values=new Set(c.backupTriggers);
        if(on)values.add(key);else values.delete(key);
        if(values.size)c.backupTriggers=[...values];else delete c.backupTriggers;
      });
      details.append(el("small","field-help","越权、来源不符和工具执行失败均不重试。"));
    }
    if(!hasTools&&!cfg.requiredTool){
      add("allowFencedExamples","允许技术讲解中的代码示例",cfg.allowFencedExamples,(c,on)=>{
        if(on)c.allowFencedExamples=true;else delete c.allowFencedExamples;
      });
      details.append(el("small","field-help","仅限无工具的技术讲解。工具示例请将「示例：」单独成行，再用完整 Markdown 围栏包住一条 JSON 调用。整轮检查后才显示，不适合语音播报。"));
    }
    box.append(details);
  }

  function summary(p){
    return [p.match&&"参数核对 "+Object.keys(p.match).length+" 项",p.objects&&"批量对象",
      p.authorization&&"动态授权",p.operation&&(p.operation.status?"业务去重及查证":"业务去重"),
      p.lockReply&&"锁定答复"].filter(Boolean).join(" · ");
  }

  // 复制选中的一组节点时，只重写组内引用。工具名、匹配值和参数指针均不参与替换。
  function remap(policy,ids){
    const mapped=path=>path.replace(/^nodes\.([^.]+)\./,(_,id)=>"nodes."+(ids.get(id)||id)+".");
    for(const key of Object.keys(policy.match||{}))policy.match[key]=mapped(policy.match[key]);
    for(const rule of [policy.objects,policy.authorization])if(rule)rule.source=mapped(rule.source);
  }

  function edit(graph,node,servers,save){
    const config=node.config,policy=config.toolPolicy;
    const previousQuery=policy.operation?.status;
    const tools=config.mcpTools.filter(t=>t!==previousQuery?.tool);
    const names=new Map(),queries=new Set();
    for(const service of servers)for(const tool of service.tools){
      const ref=service.id+"/"+tool.name;
      names.set(ref,service.name+" / "+tool.name);
      if(tool.annotations?.readOnlyHint===true&&tools.some(key=>key!==ref&&key.startsWith(service.id+"/")))
        queries.add(ref);
    }
    const dialog=el("dialog","tool-rules"),form=el("form"),content=el("div","rule-body");
    dialog.id="tool-rules";dialog.setAttribute("aria-labelledby","tool-rules-title");
    form.autocomplete="off";form.spellcheck=false;
    const title=el("h2","","工具执行规则"),head=el("header"),footer=el("footer");
    title.id="tool-rules-title";
    const close=()=>dialog.close();
    const closeIcon=button("×",close,"square");closeIcon.setAttribute("aria-label","关闭执行规则");
    head.append(title,el("span","rule-mode",policy.mode==="receipt"?"校验业务回执":"必须调用工具"),closeIcon);
    const error=el("div","rule-error"),submit=el("button","primary","保存执行规则");
    submit.type="submit";error.setAttribute("role","alert");
    footer.append(error,button("取消",close),submit);
    form.append(head,content,footer);dialog.append(form);
    const sources=el("datalist");sources.id="rule-sources";dialog.append(sources);
    // 同一弹窗中的所有来源输入共用一次上游变量读取。
    const {pick,ready}=NodeAssets.variableOptions(graph,node);
    ready.then(()=>{
      for(const option of pick.options)if(option.value){
        const group=option.parentElement.label;
        sources.append(new Option((group?group+" · ":"")+option.text,option.value));
      }
    });
    function field(title,name,value="",hint="",kind="text"){
      const label=el("label","rule-field"),input=el(kind==="select"?"select":"input");
      input.name=name;
      if(kind!=="select"){input.value=value;input.placeholder=hint;}
      if(kind==="source")input.setAttribute("list",sources.id);
      label.append(el("span","",title),input);
      return label;
    }
    const pairs=(...fields)=>{const row=el("div","rule-pair");row.append(...fields);return row;};
    function option(key,title,hint,parent=content,initial=policy[key]){
      const group=el("section","rule-section"),{label,input}=checkbox(title,initial,key);
      const fields=el("fieldset");
      fields.setAttribute("aria-label",title);
      const show=()=>{fields.hidden=fields.disabled=!input.checked;};
      input.onchange=show;show();
      group.append(label,el("p","field-help",hint),fields);parent.append(group);
      return {input,fields};
    }
    function rows(section,buttonTitle,initial,makeRow){
      const list=el("div","rule-list");
      const plus=button(buttonTitle,()=>add(null,true),"rule-add");
      function add(value,focus){
        if(list.childElementCount>=16)return;
        const row=makeRow(value);
        const remove=button("移除",()=>{
          const target=row.nextElementSibling||row.previousElementSibling;
          row.remove();plus.disabled=false;
          if(!list.childElementCount){section.input.checked=false;section.input.onchange();section.input.focus();}
          else target.querySelector("input").focus();
          refresh();
        },"rule-remove");
        row.append(remove);list.append(row);
        plus.disabled=list.childElementCount>=16;
        if(focus){refresh();row.querySelector("input").focus();}
      }
      for(const item of initial)add(item,false);
      section.input.addEventListener("change",()=>{if(section.input.checked&&!list.childElementCount)add(null,true);});
      section.fields.append(list,plus);
      return list;
    }
    const match=option("match","按来源核对参数","每笔参数都必须与上游字段的值和类型一致。请使用已确认的来源，避免用模型自己生成的值作证。");
    const matches=rows(match,"＋ 添加参数",Object.entries(policy.match||{}),pair=>
      pairs(field("参数路径","matchPath",pair?.[0],"/orderId"),
        field("值的来源","matchSource",pair?.[1],"vars.orderId","source")));
    let objects;
    if(policy.mode==="required"){
      objects=option("objects","按清单核对批量对象","一次提交 1 至 8 笔。对象编号为字符串或整数，不可重复、遗漏或多出，顺序不限。");
      objects.fields.append(pairs(field("对象参数路径","objectPath",policy.objects?.path,"/orderId"),
        field("清单来源 · 数组","objectSource",policy.objects?.source,"nodes.order.structured.ids","source")));
    }
    const authorization=option("authorization","按上游结果授权工具","按可信上游字段的完整文本匹配。模型只能使用匹配项中的工具，未命中时停止。");
    authorization.fields.append(field("授权依据","authSource",policy.authorization?.source,"vars.action","source"));
    const access=rows(authorization,"＋ 添加授权值",policy.authorization?.rules||[],rule=>{
      const list=el("div","rule-tools");
      list.append(el("span","","允许使用"));
      for(const key of tools){
        const {input,label}=checkbox(names.get(key)||key,rule?.tools.includes(key),"authTool");
        input.value=key;list.append(label);
      }
      return pairs(field("匹配值","authValue",rule?.value,"refund"),list);
    });
    const operation=option("operation","防止重复执行","同一服务和工具按业务键跨运行去重。请使用业务系统分配的唯一编号，采用整数或 1 至 256 字的字符串。");
    operation.fields.append(field("业务键 · 从上方已绑定参数中选择","keyPath","","","select"));
    const status=option("status","结果未知时核对状态","同键同参重提时，只核对上次结果。请确认所选工具确实只读。保存后自动绑定该查询，不提供给模型。",operation.fields,previousQuery);
    status.fields.append(pairs(field("只读查询工具","statusTool","","","select"),
      field("传入业务键的参数名","statusArgument",previousQuery?.argument,"requestId")),
      pairs(field("返回的业务键路径","statusKeyPath",previousQuery?.keyPath,"/structuredContent/requestId"),
        field("返回的状态路径","statePath",previousQuery?.statePath,"/structuredContent/state")),
      field("成功状态","success",previousQuery?.success,"done"));
    if(policy.mode==="receipt")option("lockReply","锁定最终答复","Agent 答复和结束步骤直接沿用回执原文。请选可直接展示的字段。下游答复另有工具执行要求时，本轮会停止。");
    const controls=form.elements;
    const query=controls.statusTool;
    query.add(new Option("请选择已核实的只读查询",""));
    for(const key of queries)query.add(new Option(names.get(key),key));
    if(previousQuery&&!queries.has(previousQuery.tool)){
      const old=new Option((names.get(previousQuery.tool)||previousQuery.tool)+"（待核实）",previousQuery.tool);
      old.disabled=true;query.add(old);
    }
    query.value=previousQuery?.tool||"";
    if(!queries.size)status.fields.prepend(el("p","field-help","未找到同服务的只读声明。请先在 MCP 服务中发现并保存工具，再核对接口确实只读。"));
    function refresh(){
      error.textContent="";
      const keys=new Set();
      if(match.input.checked&&!objects?.input.checked)
        for(const item of matches.querySelectorAll("[name=matchPath]"))if(item.value)keys.add(item.value);
      if(objects?.input.checked&&controls.objectPath.value)keys.add(controls.objectPath.value);
      const key=controls.keyPath,prior=key.value;
      key.replaceChildren(new Option(keys.size?"请选择业务键":"请先设置参数来源或批量对象",""));
      for(const path of keys)key.add(new Option(path,path));
      if(keys.has(prior))key.value=prior;
      for(const input of access.querySelectorAll("[name=authTool]")){
        const hidden=operation.input.checked&&status.input.checked&&query.value===input.value;
        input.disabled=hidden;input.parentElement.hidden=hidden;
      }
    }
    form.oninput=refresh;refresh();
    controls.keyPath.value=policy.operation?.keyPath||"";
    form.onsubmit=event=>{
      event.preventDefault();
      const draft={mode:policy.mode};
      for(const k of ["batchSize","valuePath","statusPath","expectedStatus"])if(Object.hasOwn(policy,k))draft[k]=policy[k];
      let refs=tools.slice();
      const fail=(input,message)=>{
        error.textContent=message;
        input?.focus();input?.scrollIntoView({block:"nearest"});
      };
      if(match.input.checked){
        const values=new Map();
        for(const row of matches.children){
          const [path,source]=row.querySelectorAll("input");
          if(values.has(path.value))return fail(path,"同一参数不能重复绑定。");
          values.set(path.value,source.value);
        }
        draft.match=Object.fromEntries(values);
      }
      if(objects?.input.checked)draft.objects={path:controls.objectPath.value,source:controls.objectSource.value};
      if(authorization.input.checked){
        draft.authorization={source:controls.authSource.value,rules:[...access.children].map(row=>({
          value:row.querySelector("[name=authValue]").value,
          tools:[...row.querySelectorAll("[name=authTool]:checked:enabled")].map(input=>input.value)
        }))};
      }
      if(operation.input.checked){
        draft.operation={keyPath:controls.keyPath.value};
        if(!draft.operation.keyPath)return fail(controls.keyPath,"请选择业务键，先将它绑定到参数来源或批量对象。");
        if(status.input.checked){
          if(!queries.has(query.value))return fail(query,"请选择一个同服务且声明只读的查询工具。");
          draft.operation.status={tool:query.value,argument:controls.statusArgument.value,keyPath:controls.statusKeyPath.value,
            statePath:controls.statePath.value,success:controls.success.value};
          // 保留未变化的工具顺序，避免保存其他规则时连带改变模型可见的工具别名。
          if(query.value===previousQuery?.tool)refs=config.mcpTools.slice();
          else if(!refs.includes(query.value))refs.push(query.value);
        }
      }
      if(controls.lockReply?.checked)draft.lockReply=true;
      try{
        FlowKit.normalizeToolPolicy(draft,{...config,mcpTools:refs});
      }catch(e){
        const row=/^(matchPath|matchSource|authValue)(\d+)$/.exec(e.field||"");
        const input=row?form.querySelectorAll("[name="+row[1]+"]")[Number(row[2])]:controls.namedItem(e.field||"");
        return fail(input||operation.input,e.message);
      }
      if(save(draft,refs))close();
      else error.textContent="规则未保存，请核对当前画布与工具绑定。";
    };
    dialog.onclose=()=>dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
  }
  window.ToolRules={edit,strictOptions,summary,remap};
})();
