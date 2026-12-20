(() => {
  "use strict";
  const levels={none:"关闭",low:"低",medium:"中",high:"高",xhigh:"很高",max:"最高"};
  const roles={system:"系统提示词",developer:"开发者指令",user:"用户",assistant:"模型",tool:"工具返回"};
  const privateKey=/^(?:encrypted|reasoning)[_-]?content$/i;
  // 仅过滤展示副本。保留真实请求、原有字段名和用于回放的指纹。
  function replacer(key,value){
    if(privateKey.test(key))return undefined;
    if(key==="include"&&Array.isArray(value))return value.filter(s=>s!=="reasoning.encrypted_content");
    if(typeof value==="string"&&/(?:encrypted|reasoning)[_-]?content/i.test(value)){
      // 工具返回中可能嵌套一层序列化的模型请求。
      if(/^[\s]*[\[{]/.test(value)){
        try{return JSON.stringify(JSON.parse(value),replacer);}catch{}
      }
      return value.replace(/"(?:encrypted|reasoning)[_-]?content"\s*:\s*"(?:[^"\\]|\\.)*"/gi,'"已隐藏"');
    }
    return value;
  }
  const stringify=(value,space=2)=>typeof value==="string"?replacer("",value):JSON.stringify(value,replacer,space);
  function node(tag,text,cls){
    const el=document.createElement(tag);
    if(cls)el.className=cls;
    if(text!=null)el.textContent=text;
    return el;
  }
  function content(value){
    if(!Array.isArray(value))return stringify(value??"");
    return value.map(x=>typeof x==="string"?stringify(x):x?.text!=null?stringify(x.text):stringify(x)).join("\n");
  }
  const recoveryLabels={
    original:"使用本轮用户原话",unknown:"情绪和强度标记为未知",intent:"按其他诉求处理",
    empty:"以空检索结果继续",value:"使用节点配置的替代输出",reply:"返回降级答复并结束本轮",
    system:"补齐本轮缺少的前置结果"
  };
  function recovery(id,output,name){
    const d=output?.degradation;
    if(!d || d.nodeId!==id) return null;
    const section=node("section",null,"model-recovery");
    section.setAttribute("aria-label","节点异常降级");
    section.append(node("strong","已降级 · "+name));
    const facts=node("dl");
    facts.append(node("dt","原始错误"),node("dd",[d.code,d.message].filter(Boolean).join(" · ")),
      node("dt","处理方式"),node("dd",recoveryLabels[d.mode]||d.mode||"使用节点默认策略"));
    if(Object.hasOwn(d,"value")){
      const value=stringify(d.value);
      const result=node("dd");
      if(value.length>400){
        const detail=node("details");
        detail.append(node("summary","展开替代结果"),node("pre",value));
        result.append(detail);
      }else result.textContent=value;
      facts.append(node("dt","实际采用的结果"),result);
    }
    section.append(facts);
    return section;
  }
  const isRecoveryNote=note=>typeof note==="string"&&note.startsWith("异常降级");
  const guardReasons={
    TOOL_MARKUP:"发现工具标记", TOOL_JSON:"发现工具 JSON",
    NAMED_CALL:"发现函数调用", PARTIAL_MARKUP:"检测到未完整的工具标记"
  };
  const triggers={missingCall:"未按要求调用工具",invalidArguments:"原生调用参数不合规",
    unavailable:"模型限流、暂时不可用或传输失败"};
  function guardLabel(event){
    if(event?.kind!=="model.continued"||event.data?.reason!=="guardFallback")return "";
    const {from,to,blockedReason,trigger,errorCode}=event.data;
    const reason=Object.hasOwn(triggers,trigger)?[triggers[trigger],errorCode].filter(Boolean).join(" · "):
      Object.hasOwn(guardReasons,blockedReason)?guardReasons[blockedReason]:blockedReason;
    return [from+" → "+to,reason].filter(Boolean).join(" · ");
  }
  function guardFallback(events){
    const event=events?.find(guardLabel);
    if(!event)return null;
    const section=node("section",null,"model-recovery");
    section.setAttribute("aria-label","备用模型切换");
    const extra=Object.hasOwn(triggers,event.data.trigger);
    section.append(node("strong",extra?"已触发额外条件，尝试切换备用模型":"严格模式已阻断正文，尝试切换备用模型"),
      node("span",guardLabel(event)));
    return section;
  }
  // 摘要只展示执行证据，原始工具调用记录仍可按需展开查看。
  const toolErrors={
    MCP_CALL_REQUIRED:"没有成功调用工具",MCP_CALL_LIMIT:"工具调用数量或批次不符合要求",
    MCP_RECEIPT_INVALID:"回执字段或业务状态不符合要求",MCP_RECEIPT_MISMATCH:"答复全文与回执值不一致",
    MCP_SCHEMA_UNSUPPORTED:"工具参数结构不受支持",MCP_HTTP:"工具服务返回 HTTP 错误",
    MCP_TOOL_ERROR:"工具返回执行错误",MCP_TRANSPORT:"未能确认工具服务响应",
    MCP_ARGUMENTS:"工具参数不符合要求",MODEL_TOOL_PROTOCOL:"工具调用信息不完整或存在冲突",
    MCP_SOURCE_MISSING:"参数来源缺失或不可用",MCP_SOURCE_MISMATCH:"参数与指定来源不一致",
    MCP_OBJECTS_MISMATCH:"调用对象与清单不一致",MCP_AUTHORIZATION:"当前没有匹配的工具权限",
    MCP_REPLY_CONFLICT:"最终答复与已核对的回执冲突",
    MCP_OPERATION_CONFIRMED:"原操作已记录，本次未重复派发",MCP_OPERATION_PENDING:"原操作正在执行或查证",
    MCP_OPERATION_CONFLICT:"相同业务键对应不同参数",MCP_OPERATION_UNKNOWN:"原操作结果未知，请核对业务记录",
    MCP_OPERATION_DUPLICATE:"同批存在重复业务键",MCP_OPERATION_KEY:"业务键格式无效",
    MCP_OPERATION_STATUS:"只读工具或查证参数不符合要求"
  };
  const operationLabels={confirmed:"原操作已有工具回执，请按回执核对业务结果",
    verified:"已通过只读查询确认原操作达到指定状态",pending:"原操作正在执行或查证",
    conflict:"相同业务键对应不同参数",unknown:"原操作结果仍待核对",checking:"正在只读查证原操作"};
  function operationLabel(event){
    if(event?.kind!=="mcp.operation"||!Object.hasOwn(operationLabels,event.data?.state))return "";
    const {position,batchSize,state}=event.data;
    const part=Number.isInteger(position)&&Number.isInteger(batchSize)&&position>0&&position<=batchSize&&batchSize>1?
      "第 "+position+"/"+batchSize+" 笔 · ":"";
    return part+operationLabels[state];
  }
  function toolPolicy(detail){
    const mode=detail?.toolPolicy;
    if(mode!=="required"&&mode!=="receipt"){
      if(detail?.node?.error?.code!=="MCP_REPLY_CONFLICT")return null;
      return node("section","最终答复与业务回执冲突，已停止输出。","model-recovery");
    }
    const section=node("section",null,"model-recovery");
    section.setAttribute("aria-label","工具执行要求");
    const count=mode==="receipt"?1:detail.toolBatchSize;
    const title=mode==="receipt"?"校验业务回执":"必须调用工具"+(count?" · 固定一批 "+count+" 次":"");
    section.append(node("strong",title));
    const rules=[detail.matchCount&&"核对 "+detail.matchCount+" 项参数",detail.hasObjects&&"核对批量对象",
      detail.hasAuthorization&&"动态授权",detail.hasOperation&&"按业务键去重",detail.lockReply&&"锁定最终答复"].filter(Boolean);
    if(rules.length)section.append(node("span",rules.join(" · ")));
    const events=detail.toolEvents||[],status=detail.node;
    // started 在握手前写入。只有实际拿到工具回执才能据此确认派发。
    const started=events.filter(e=>e.kind==="mcp.started").length;
    const returned=events.filter(e=>e.kind==="mcp.succeeded").length;
    const before=events.filter(e=>e.kind==="mcp.failed"&&e.data?.error?.beforeTool===true).length;
    const confirmed=returned+events.filter(e=>e.kind==="mcp.failed"&&e.data?.result!=null).length;
    const unknown=Math.max(0,started-confirmed-before);
    section.append(node("span","已确认派发 "+confirmed+" 次，正常返回 "+returned+" 次。"));
    if(before)section.append(node("span",before+" 次在建立连接时失败，工具请求未派发。"));
    if(unknown)section.append(node("span",unknown+" 次执行结果待核对。"));
    const code=status?.error?.code;
    const check=events.findLast(operationLabel);
    if(check)section.append(node("span",operationLabel(check)+"，未重复派发"+(code?" · "+code:"。")));
    else if(Object.hasOwn(toolErrors,code))section.append(node("span",toolErrors[code]+" · "+code));
    if(status?.state==="failed"||status?.state==="cancelled"){
      section.dataset.outcome="failed";
      if(unknown) section.append(node("span","工具可能已经执行，重试前请核对业务结果。"));
      else if(confirmed) section.append(node("span","工具已派发，重试前请核对业务结果。"));
    }else if(status?.state==="succeeded"&&!status.degraded&&!status.error&&
      returned===started&&(count?returned===count:returned>0)){
      section.dataset.outcome="passed";
      section.append(node("span",mode==="required"?"已满足工具执行要求。":"回执校验通过，答复与回执值一致。"));
    }
    return section;
  }
  function visibleCall(detail){
    if(detail.node?.error?.code!=="MCP_REPLY_CONFLICT"&&
       (!detail.toolPolicy||detail.node?.state==="succeeded"&&!detail.node.degraded&&!detail.node.error))
      return detail.modelCall;
    return {...detail.modelCall,responseText:null};
  }
  function summary(request,receipt={},switched=false){
    const section=node("section",null,"model-evidence");
    const req=request||{},effort=req.reasoning?.effort??req.reasoning_effort;
    const tier=req.service_tier??req.serviceTier,actual=receipt?.serviceTier??receipt?.service_tier;
    const tags=node("div",null,"model-evidence-tags");
    const model=req.model||receipt?.requestedModel;
    if(model)tags.append(node("strong",switched?"首轮请求 · "+model:model));
    if(effort)tags.append(node("span","推理强度 "+(levels[effort]?levels[effort]+" · ":"")+effort));
    if(tier)tags.append(node("span",tier==="priority"?"请求 Fast · priority":"请求服务层级 · "+tier));
    if(actual)tags.append(node("span",(switched?"末次回执服务层级 · ":"回执服务层级 · ")+actual));
    else if(tier&&!switched)tags.append(node("span","服务端未返回层级，实际生效情况未知"));
    if(tags.childElementCount)section.append(tags);
    const names=Array.isArray(req.tools)?req.tools.map(t=>t?.name||t?.function?.name||t?.type).filter(Boolean):[];
    if(names.length)section.append(node("div","可用工具 · "+names.join("、"),"model-evidence-tools"));
    const lines=[];
    if(req.instructions)lines.push(["系统提示词",content(req.instructions)]);
    const input=req.input??req.messages;
    for(const entry of Array.isArray(input)?input:input!=null?[input]:[]){
      if(!entry||entry.type==="reasoning")continue;
      if(typeof entry==="string")lines.push(["用户",content(entry)]);
      else if(entry.type==="function_call_output")lines.push(["工具返回",content(entry.output)]);
      else if(entry.type==="function_call")lines.push(["调用 "+entry.name,content(entry.arguments)]);
      else{
        const text=content(entry.content??entry.text);
        if(text)lines.push([roles[entry.role]||entry.role||"输入",text]);
        for(const call of Array.isArray(entry.tool_calls)?entry.tool_calls:[]){
          const fn=call.function??call;
          lines.push(["调用 "+fn.name,content(fn.arguments)]);
        }
      }
    }
    if(lines.length){
      const details=node("details"),list=node("dl");
      details.append(node("summary","模型输入 · "+lines.length+" 条"),list);
      for(const [role,text] of lines)list.append(node("dt",role),node("dd",text));
      section.append(details);
    }
    section.hidden=!section.childElementCount;
    return section;
  }
  window.ModelEvidence={summary,stringify,recovery,isRecoveryNote,guardLabel,guardFallback,operationLabel,toolPolicy,visibleCall};
})();
