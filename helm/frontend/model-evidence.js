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
  function summary(request,receipt={}){
    const section=node("section",null,"model-evidence");
    const req=request||{},effort=req.reasoning?.effort??req.reasoning_effort;
    const tier=req.service_tier??req.serviceTier,actual=receipt?.serviceTier??receipt?.service_tier;
    const tags=node("div",null,"model-evidence-tags");
    const model=req.model||receipt?.requestedModel;
    if(model)tags.append(node("strong",model));
    if(effort)tags.append(node("span","推理强度 "+(levels[effort]?levels[effort]+" · ":"")+effort));
    if(tier)tags.append(node("span",tier==="priority"?"请求 Fast · priority":"请求服务层级 · "+tier));
    if(actual)tags.append(node("span","回执服务层级 · "+actual));
    else if(tier)tags.append(node("span","服务端未返回层级，实际生效情况未知"));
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
  window.ModelEvidence={summary,stringify,recovery,isRecoveryNote};
})();
