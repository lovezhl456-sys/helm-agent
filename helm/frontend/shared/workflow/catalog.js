(function () {
  "use strict";

  const glyphs = {
    marquee:'<rect x="3" y="3" width="18" height="18" rx="3" stroke-dasharray="4 3"/>',
    scissors:'<path d="M9 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0 M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0 M8 8l12 12M8 16 20 4"/>',
    logo: '<path d="M6 7h6a4 4 0 0 1 4 4v6M6 7v10h10"/><rect x="3" y="4" width="6" height="6" rx="1.5" fill="currentColor"/><rect x="13" y="14" width="6" height="6" rx="1.5" fill="currentColor"/>',
    function: '<path d="m8 5-6 7 6 7m8-14 6 7-6 7m-3-16-2 18"/>',
    api: '<path d="M3 6h11l-3-3m3 3-3 3m10 9H10l3-3m-3 3 3 3"/>',
    start: '<path d="M4 4h16v12H9l-5 4z M8 8h8m-8 4h5"/>',
    end: '<path d="m3 10 18-7-7 18-3-8z M11 13l10-10"/>',
    llm: '<path d="M10 4c-3-2-5 1-5 3-3 1-3 5-1 7-1 3 1 6 4 6l2-2z M14 4c3-2 5 1 5 3 3 1 3 5 1 7 1 3-1 6-4 6l-2-2z M6 9l3 2m9-2-3 2"/>',
    prompt: '<path d="M8 4c-5 0 0 7-5 8 5 1 0 8 5 8 M16 4c5 0 0 7 5 8-5 1 0 8-5 8"/>',
    knowledge: '<path d="M3 5c4-1 7 0 9 2 2-2 5-3 9-2v14c-4-1-7 0-9 2-2-2-5-3-9-2z M12 7v14"/>',
    classify: '<path d="M2 12h7m0 0 5-7h7 M9 12h12 M9 12l5 7h7"/>',
    branch: '<path d="M12 2l7 7-7 7-7-7z M12 16v5 M5 9H2m17 0h3"/>',
    merge: '<path d="M3 5h5v5h5m-10 9h5v-5h5 M14 5v14m3-14v14m0-7h5"/>',
    human: '<path d="M5 3h14v18H5z M8 12l3 3 5-7"/>',
    tool: '<path d="M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0 M3 12h18m-9-9c-5 5-5 13 0 18m0-18c5 5 5 13 0 18"/>',
    variable: '<path d="M3 5l7 12m0-12L3 17m10-7h8m-8 4h8"/>',
    text: '<path d="M8 3H4v18h4m8-18h4v18h-4 M8 10h8m-8 4h5"/>',
    library: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><path d="M14 17.5h7m-3.5-3.5v7"/>',
    flow: '<rect x="2.5" y="8.5" width="6" height="6" rx="1.5"/><rect x="15" y="2.5" width="6" height="6" rx="1.5"/><rect x="15" y="15" width="6" height="6" rx="1.5"/><path d="M8.5 11.5h2a2 2 0 0 0 2-2v-2a2 2 0 0 1 2-2h.5m-4.5 6a2 2 0 0 1 2 2V16a2 2 0 0 0 2 2h.5"/>',
    search: '<circle cx="10" cy="10" r="6.6"/><path d="m15 15 5.4 5.4"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    minus: '<path d="M5 12h14"/>',
    undo: '<path d="m9 5-5 5 5 5M4 10h10a6 6 0 0 1 6 6v2"/>',
    redo: '<path d="m15 5 5 5-5 5m5-5H10a6 6 0 0 0-6 6v2"/>',
    play: '<path d="m7 4 13 8-13 8z" fill="currentColor" stroke="none"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none"/>',
    moon: '<path d="M20 14A8.9 8.9 0 0 1 10 4a8.5 8.5 0 1 0 10 10z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19"/>',
    check: '<path d="m4 12 5 5L20 6"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    down: '<path d="m6 9 6 6 6-6"/>',
    right: '<path d="m9 5 7 7-7 7"/>',
    cursor: '<path d="m5 3 14 10-7 1-3 7z"/>',
    hand: '<path d="M7 12V6a1.5 1.5 0 0 1 3 0v5-7a1.5 1.5 0 0 1 3 0v7-6a1.5 1.5 0 0 1 3 0v6-4a1.5 1.5 0 0 1 3 0v7c0 4-2 7-6 7h-1c-2.8 0-4.3-1.4-6-3.6l-3-4a1.5 1.5 0 0 1 2.3-1.9L7 14z"/>',
    fit: '<path d="M3 9V4h5m8 0h5v5m0 7v5h-5M8 21H3v-5"/><rect x="8" y="9" width="8" height="6" rx="1"/>',
    upload: '<path d="M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4"/>',
    download: '<path d="M12 3v13m-5-5 5 5 5-5M4 17v4h16v-4"/>',
    link: '<path d="m9.5 14.5 5-5M7.5 11l-2.8 2.8a4 4 0 0 0 5.6 5.6l2.7-2.7m-2-9.2 2.8-2.8a4 4 0 0 1 5.6 5.6L16.7 13"/>',
    trash: '<path d="M3 6h18M9 6V4h6v2M6 6l1 14h10l1-14M10 10v6m4-6v6"/>',
    inspect: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',
    history: '<path d="M3 10a9 9 0 1 1 1.8 7M3 4v6h6m3-2v5l3 2"/>',
    stack: '<path d="m12 3 9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5"/>',
    file: '<path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6"/>',
    keyboard: '<rect x="2" y="5" width="20" height="14" rx="3"/><path d="M6 9h1m3 0h1m3 0h1m3 0h.1M6 13h1m3 0h1m3 0h1m3 0h.1M8 16h8"/>'
  };
  function icon(name) {
    name=({recall:"knowledge",converge:"merge",flowSlot:"flow",flowInput:"start",flowOutput:"end",flowReturn:"merge"})[name]||name;
    return `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[name] || ""}</svg>`;
  }
  const field = (key, label, value, kind = "text", choices) => ({
    key,
    label,
    value,
    kind,
    choices
  });
  const types = {
    start: {
      title: "开始",
      group: "输入与输出",
      color: "teal",
      desc: "接收本次运行的用户输入。",
      fields: [field("sample", "默认测试输入", "请查一下订单 A1024 的物流进度。", "area")]
    },
    end: {
      title: "结束",
      group: "输入与输出",
      color: "slate",
      desc: "把上游结果作为流程的最终输出。",
      fields: [field("template", "返回内容", "{{text}}", "area")]
    },
    llm: {
      title: "大模型",
      group: "模型与知识",
      color: "purple",
      desc: "将上游数据组装为提示词，调用模型生成答复。",
      fields: [field("instruction", "系统提示词", "根据参考资料直接回答用户。", "area"), field("template", "用户消息", "问题：{{question}}\n参考资料：{{text}}", "area"), field("format", "答复格式", "plain", "select", [["plain", "简短答复"], ["list", "列表"], ["json", "JSON · 兼容格式"], ["structured","结构化输出"]])]
    },
    prompt: {
      title: "提示词模板",
      group: "模型与知识",
      color: "indigo",
      desc: "用上游字段填充模板，生成下一步使用的文本。",
      fields: [field("template", "模板内容", "请整理以下内容：\n{{text}}", "area")]
    },
    knowledge: {
      title: "知识检索",
      group: "模型与知识",
      color: "blue",
      desc: "按问题匹配本地知识条目，并返回资料和出处。",
      fields: [field("collection", "知识库", "support", "select", [["support", "客户服务知识库"], ["store", "门店指南"]]), field("query", "检索文本", "{{question}}", "area")]
    },
    classify: {
      title: "问题分类",
      group: "模型与知识",
      color: "violet",
      desc: "逐行匹配关键词，将分类名称写入 category。",
      fields: [field("rules", "分类 = 关键词", "订单 = 订单, 物流, 快递\n售后 = 退货, 退款, 换货", "area"), field("fallback", "默认分类", "其他")]
    },
    branch: {
      title: "条件分支",
      group: "流程控制",
      color: "orange",
      desc: "检查指定字段，根据判断结果选择「是」或「否」端口。",
      fields: [field("field", "判断字段", "question"), field("operator", "比较方式", "contains", "select", [["contains", "包含任一关键词"], ["equals", "完全等于"], ["exists", "有内容"]]), field("match", "比较值", "订单, 物流, 快递")]
    },
    merge: {
      title: "合并文本",
      group: "流程控制",
      color: "cyan",
      desc: "等待本次激活的上游分支，将各路文本依次合并。",
      fields: [field("separator", "合并方式", "lines", "select", [["lines", "逐行拼接"], ["paragraph", "空行分隔"], ["bullet", "项目列表"]])]
    },
    human: {
      title: "人工确认",
      group: "流程控制",
      color: "pink",
      desc: "在此暂停，等待审核人通过或拒绝当前结果。",
      fields: [field("message", "确认提示", "请核对生成的答复，确认后继续。", "area")]
    },
    recall:{title:"知识召回",group:"模型与知识",color:"blue",desc:"在已绑定知识库内先按内容标签筛选，再做混合检索。",fields:[field("query","检索文本","{{question}}","area"),field("topK","最多返回条数","3")]},
    converge:{title:"汇合",group:"流程控制",color:"teal",desc:"等待激活的上游结果，按出边配置选择路径。",fields:[]},
    flowSlot:{title:"引用工作流",group:"流程控制",color:"indigo",desc:"执行已选择的业务工作流。",fields:[field("workflowId","业务工作流","","asset"),field("inputTemplate","业务输入","{{question}}","area")]},
    flowInput:{title:"流程输入",color:"teal",desc:"接收本轮问题。",fields:[field("inputTemplate","业务输入","{{question}}","area")]},
    flowOutput:{title:"流程输出",color:"teal",desc:"记录业务流程的一个结束结果。",fields:[field("template","返回内容","{{text}}","area")]},
    flowReturn:{title:"流程结果",color:"indigo",desc:"返回实际执行的业务流程结果。",fields:[]},
    function: {
      title:"Python 函数",group:"数据与工具",color:"purple",desc:"选择已发布的 Python 函数和版本，用上游字段执行计算。",
      fields:[field("functionId","函数","","asset"),field("functionVersion","版本","","asset")]
    },
    api: {
      title:"API 调用",group:"数据与工具",color:"green",desc:"调用工作区中已调试的 HTTP 接口。",
      fields:[field("apiId","接口","","asset")]
    },
    tool: {
      title: "工具调用",
      group: "数据与工具",
      color: "green",
      desc: "根据输入参数执行本地工具并传递结构化结果。",
      fields: [field("tool", "可用工具", "order", "select", [["order", "查询订单"], ["hours", "查询营业时间"], ["length", "统计文本字数"]]), field("argument", "工具参数", "{{question}}", "area")]
    },
    variable: {
      title: "变量赋值",
      group: "数据与工具",
      color: "blue",
      desc: "将值写入工作流、会话或消息变量，供下游模板引用。",
      fields: [field("scope", "变量范围", "workflow", "select", [["workflow", "工作流变量"], ["session", "会话变量"], ["message", "消息变量"]]), field("key", "变量名", "topic"), field("value", "变量值", "{{question}}", "area")]
    },
    text: {
      title: "文本处理",
      group: "数据与工具",
      color: "cyan",
      desc: "对输入文本执行清理、提取或分行操作。",
      fields: [field("operation", "处理方式", "trim", "select", [["trim", "清理空白"], ["orderId", "提取订单号"], ["lines", "按句分行"]]), field("source", "输入文本", "{{text}}", "area")]
    }
  };
  const groups = ["输入与输出", "模型与知识", "流程控制", "数据与工具"];
  function variableNamespace(config) {
    return config.scope==="session"||config.scope==="message"?config.scope:"vars";
  }
  const recoveryTypes = new Set([
    "llm", "function", "api", "knowledge", "recall", "prompt", "text", "tool", "variable",
    "branch", "merge", "classify", "end", "flowOutput"
  ]);
  function builtInRecovery(workflowId) {
    if (workflowId==="ae000011-0000-4000-8000-000000000001") return "多轮改写异常时，使用本轮用户原话。";
    if (workflowId==="ae000011-0000-4000-8000-000000000002") return "情绪识别异常时，情绪和强度均记为未知。";
    return "";
  }
  function checkReplacement(schema, value, path) {
    const type=schema?.type;
    const actual=Array.isArray(value)?"array":value===null?"null":typeof value;
    if (type==="integer" ? !Number.isSafeInteger(value) : type!==actual || type==="number"&&!Number.isFinite(value)) {
      throw Error("替代输出的 "+path+" 应为 "+type+"。");
    }
    if (type==="array") value.forEach((item,i)=>checkReplacement(schema.items,item,path+"["+i+"]"));
    if (type!=="object") return;
    for (const key of schema.required||[]) {
      if (!Object.hasOwn(value,key)) throw Error("替代输出缺少必填字段 "+path+"."+key+"。");
    }
    for (const [key,item] of Object.entries(value)) {
      if (Object.hasOwn(schema.properties||{},key)) checkReplacement(schema.properties[key],item,path+"."+key);
      else if (schema.additionalProperties===false) throw Error("替代输出包含未定义的字段 "+path+"."+key+"。");
    }
  }
  function normalizeOnError(type, config) {
    const policy=config.onError;
    if (!recoveryTypes.has(type) || !policy || typeof policy!=="object" || Array.isArray(policy))
      throw Error("此节点的异常处理配置无效。");
    const expected={auto:["mode"],stop:["mode"],reply:["mode","text"],value:["mode","value"]};
    if (!Object.hasOwn(expected,policy.mode) || Object.keys(policy).some(k=>!expected[policy.mode].includes(k)))
      throw Error("请选择有效的异常处理方式。");
    if (policy.mode==="stop"||policy.mode==="auto") return {mode:policy.mode};
    if (policy.mode==="reply") {
      if (typeof policy.text!=="string" || !policy.text.trim() || policy.text.length>2000)
        throw Error("请填写 1 到 2000 字的降级答复。");
      return {mode:"reply",text:policy.text};
    }
    if (type!=="llm" || config.mcpTools?.length)
      throw Error("采用替代输出需要一个未绑定 MCP 工具的模型节点。");
    if (!Object.hasOwn(policy,"value")) throw Error("请填写替代输出。");
    const value=policy.value;
    if (config.format==="structured") {
      checkReplacement(config.outputSchema,value,"$");
    } else if (typeof value!=="string" || !value.trim()) {
      throw Error("请填写非空的替代输出文本。");
    }
    if (config.format==="json") {
      let parsed;
      try { parsed=JSON.parse(value); } catch {}
      if (typeof parsed?.answer!=="string"||!parsed.answer.trim())
        throw Error("JSON 兼容格式需要含非空 answer 文本的 JSON 对象。");
    } else if (config.format==="list") {
      for (const line of value.split(/\r\n|[\r\n]/)) {
        const part=line.trim();
        const match=/^(?:[-*•] |[0-9]+\. )(.*)$/u.exec(part);
        if (part&&!match?.[1].trim()) throw Error("替代列表的每行应包含项目符号和正文，例如「- 已收到」。");
      }
    }
    const text=typeof value==="string"?value:JSON.stringify(value);
    if (new TextEncoder().encode(text).length>65536) throw Error("替代输出最多 64 KiB。");
    return {mode:"value",value:structuredClone(value)};
  }
  // 画布导入和表单保存共用这组检查。只接受明确声明的字段，避免下次保存时丢失约束。
  const policyRecord=value=>value!==null&&typeof value==="object"&&!Array.isArray(value);
  function checkToolRules(policy,tools){
    const invalid=(field,message)=>{throw Object.assign(Error(message),{field});};
    const shape=(value,keys,field)=>{
      if(!policyRecord(value)||Object.keys(value).some(k=>!keys.includes(k)))
        invalid(field,"请检查规则中的字段，含有未识别的设置。");
    };
    const pointer=(value,field,structured=false)=>{
      if(typeof value!=="string"||value.length>256||!value.startsWith(structured?"/structuredContent/":"/")||
         value.endsWith("/")||value.includes("//")||/~(?![01])|[\u0000-\u001f\u007f-\u009f]/.test(value))
        invalid(field,structured?"查询回执路径须指向 /structuredContent/ 下的字段。":"参数路径须是 / 开头的 JSON 指针，最多 256 个字符，不含空路径段。");
    };
    const source=(value,field)=>{
      if(typeof value!=="string"||value.length>256||value.split(".").some(k=>!/^[-\p{L}\p{N}_]+$/u.test(k)||
         ["__proto__","prototype","constructor"].includes(k))||value==="nodes"||value.startsWith("nodes.")&&value.split(".").length<3)
        invalid(field,"请填写来源路径，例如 question、vars.amount 或 nodes.order.text，不需要双花括号。");
    };
    const text=value=>typeof value==="string"&&value.length>0&&value.length<=128&&value===value.trim();
    if(Object.hasOwn(policy,"match")){
      const matches=policy.match;
      if(!policyRecord(matches)||!Object.keys(matches).length||Object.keys(matches).length>16)
        invalid("match","参数核对需要 1 至 16 组参数和来源。");
      Object.entries(matches).forEach(([key,value],i)=>{
        pointer(key,"matchPath"+i);source(value,"matchSource"+i);
      });
    }
    if(Object.hasOwn(policy,"objects")){
      shape(policy.objects,["path","source"],"objects");
      pointer(policy.objects.path,"objectPath");source(policy.objects.source,"objectSource");
      if(Object.hasOwn(policy.match||{},policy.objects.path))
        invalid("objectPath","逐项核对的参数不能同时用于固定值核对。");
    }
    if(Object.hasOwn(policy,"operation")){
      const op=policy.operation;
      shape(op,["keyPath","status"],"operation");pointer(op.keyPath,"keyPath");
      if(!Object.hasOwn(policy.match||{},op.keyPath)&&op.keyPath!==policy.objects?.path)
        invalid("keyPath","业务键须先绑定到参数来源或批量对象。");
      if(policy.objects&&op.keyPath!==policy.objects.path)
        invalid("keyPath","批量操作的业务键须使用逐项核对的对象编号。");
      if(!policy.objects&&policy.batchSize>1)
        invalid("keyPath","多笔操作请用批量对象中的不同业务键，或改为只调用一次。");
      if(Object.hasOwn(op,"status")){
        const status=op.status;
        shape(status,["tool","argument","keyPath","statePath","success"],"status");
        if(tools.length!==2||!tools.includes(status.tool)||tools[0].split("/")[0]!==tools[1].split("/")[0])
          invalid("statusTool","仅可为一个业务工具绑定同一服务的另一项只读查询。");
        if(typeof status.argument!=="string"||!/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(status.argument))
          invalid("statusArgument","查询参数须以字母或下划线开头，限 64 位字母、数字和下划线。");
        pointer(status.keyPath,"statusKeyPath",true);pointer(status.statePath,"statePath",true);
        if(status.keyPath===status.statePath)invalid("statePath","业务键和业务状态须使用不同的回执字段。");
        if(!text(status.success))invalid("success","请填写表示成功的状态，限 1 至 128 个字符，首尾不能有空白。");
      }else if(tools.length!==1)invalid("operation","业务去重只允许一个业务工具。若另有状态查询，请指定只读查询工具。");
    }
    if(Object.hasOwn(policy,"authorization")){
      const auth=policy.authorization;
      shape(auth,["source","rules"],"authorization");source(auth.source,"authSource");
      if(!Array.isArray(auth.rules)||!auth.rules.length||auth.rules.length>16)
        invalid("authorization","动态授权需要 1 至 16 条规则。");
      const values=new Set();
      auth.rules.forEach((rule,i)=>{
        shape(rule,["value","tools"],"authValue"+i);
        if(!text(rule.value)||values.has(rule.value))
          invalid("authValue"+i,"授权值须唯一，限 1 至 128 个字符，首尾不能有空白。");
        values.add(rule.value);
        if(!Array.isArray(rule.tools)||!rule.tools.length||new Set(rule.tools).size!==rule.tools.length||
           rule.tools.some(t=>!tools.includes(t)||t===policy.operation?.status?.tool))
          invalid("authValue"+i,"每个授权值至少允许一个已绑定的业务工具，不可重复选择或使用专用查询工具。");
      });
    }
    if(Object.hasOwn(policy,"lockReply")&&policy.lockReply!==true)
      invalid("lockReply","锁定答复只接受 true，未启用时请省略。");
  }
  function normalizeToolPolicy(policy,config){
    if(!policy||typeof policy!=="object"||Array.isArray(policy)||!["auto","required","receipt"].includes(policy.mode))
      throw Error("工具执行要求无效。");
    const keys=["mode"];
    if(policy.mode!=="auto")keys.push("match","authorization","operation");
    if(policy.mode==="required")keys.push("objects","batchSize");
    if(policy.mode==="receipt")keys.push("valuePath","statusPath","expectedStatus","lockReply");
    if(Object.keys(policy).some(k=>!keys.includes(k)))throw Error("工具执行要求中含有不适用的字段。");
    if(policy.mode==="auto")return;
    if(!config.mcpTools?.length)throw Error("必须保留至少一个 MCP 工具。要解除绑定，请先将工具执行要求改为自动。");
    checkToolRules(policy,config.mcpTools);
    if(policy.mode==="required"){
      const size=policy.batchSize;
      if(Object.hasOwn(policy,"batchSize")&&(!Number.isInteger(size)||size<1||size>8))
        throw Error("固定批次的工具调用次数须为 1 至 8 的整数。");
      return structuredClone(policy);
    }
    if(config.mcpTools.length!==(policy.operation?.status?2:1)||config.format!=="plain")
      throw Error("校验业务回执须绑定一个工具并选择简短答复。请先更改工具执行要求。");
    const invalid=(field,message)=>{throw Object.assign(Error(message),{field});};
    for(const key of ["valuePath","statusPath"]){
      if(key==="statusPath"&&!Object.hasOwn(policy,key))continue;
      const path=policy[key],value=key==="valuePath",label=value?"回执值路径":"状态路径";
      if(typeof path!=="string"||!path.length||path.length>256)
        invalid(key,label+"须为 1 至 256 个字符。");
      if(/~(?![01])/.test(path)||path.includes("//")||path.endsWith("/"))
        invalid(key,label+"不能含空路径段。字段中的 ~ 和 / 请分别写成 ~0 和 ~1。");
      if(!path.startsWith("/structuredContent/")&&!(value&&/^\/content\/(?:0|[1-9][0-9]*)\/text$/.test(path)))
        invalid(key,value?"请使用 /content/0/text 等从 0 开始的整数索引，或 /structuredContent/ 下的字段。":"状态路径须指向 /structuredContent/ 下的字段。");
    }
    if(Object.hasOwn(policy,"statusPath")!==Object.hasOwn(policy,"expectedStatus"))
      throw Error("状态路径和期望状态须同时填写。");
    if(Object.hasOwn(policy,"expectedStatus")){
      const expected=policy.expectedStatus;
      if(typeof expected!=="string"||!expected.length||expected.length>128||expected!==expected.trim())
        invalid("expectedStatus","期望状态须为 1 至 128 个字符，首尾不能有空白。");
    }
    return structuredClone(policy);
  }
  function makeNode(type, id, x, y, name, config = {}) {
    const fields=Object.fromEntries(types[type].fields.map(f => [f.key, config[f.key] ?? f.value]));
    if(type==="variable"&&!Object.hasOwn(config,"scope"))delete fields.scope;
    if(type==="flowReturn"&&config.systemKey)fields.systemKey=config.systemKey;
    if(type==="prompt"&&config.requiredSystemKeys)fields.requiredSystemKeys=structuredClone(config.requiredSystemKeys);
    for(const key of ["agentRole","parallelGroup","origin"]) if(config[key]!=null) fields[key]=structuredClone(config[key]);
    if(type==="recall")fields.libraries=structuredClone(config.libraries||[]);
    if((type==="recall"||type==="knowledge")&&config.contentTags)fields.contentTags=structuredClone(config.contentTags);
    if (type==="function" || type==="api") {
      if (config.bindings!=null) fields.bindings=structuredClone(config.bindings);
    }
    if (type==="knowledge" && config.libraryId) {
      fields.libraryId=config.libraryId;
      fields.topK=String(config.topK || 5);
    }
    if(type==="llm"){
      if(config.outputSchema) fields.outputSchema=structuredClone(config.outputSchema);
      else if(fields.format==="structured") fields.outputSchema={type:"object",properties:{},required:[],additionalProperties:false};
      if(Object.hasOwn(config,"requiredTool")){
        if(typeof config.requiredTool!=="string"||!/^[A-Za-z0-9_.-]{1,128}$/.test(config.requiredTool))throw Error("所需 MCP 工具名称无效。");
        fields.requiredTool=config.requiredTool;
      }
      if(Object.hasOwn(config,"mcpTools")){
        const refs=config.mcpTools;
        const pattern=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\/[A-Za-z0-9_.-]{1,128}$/i;
        if(!Array.isArray(refs)||refs.length>16||new Set(refs).size!==refs.length||refs.some(r=>typeof r!=="string"||!pattern.test(r)))throw Error("MCP 工具引用无效。");
        fields.mcpTools=refs.slice();
      }
      for(const key of ["modelId","backupModelId"]){
        if(!Object.hasOwn(config,key))continue;
        if(typeof config[key]!=="string"||!/^(openai|deepseek|qwen|legacy)\/[A-Za-z0-9._:-]{1,128}$/.test(config[key]))
          throw Error(key==="modelId"?"模型编号无效。":"备用模型编号无效。");
        fields[key]=config[key];
      }
      if(Object.hasOwn(config,"toolCallMode")){
        if(!["compat","strict"].includes(config.toolCallMode))throw Error("工具调用模式无效。");
        fields.toolCallMode=config.toolCallMode;
      }
      if(fields.backupModelId){
        if(fields.toolCallMode!=="strict")throw Error("仅严格模式可设置备用模型。");
        if(fields.backupModelId===fields.modelId)throw Error("备用模型须与执行模型不同。");
      }
      if(Object.hasOwn(config,"reasoningEffort")){
        if(!["none","low","medium","high","xhigh","max"].includes(config.reasoningEffort))throw Error("推理强度无效。");
        fields.reasoningEffort=config.reasoningEffort;
      }
      if(Object.hasOwn(config,"fastMode")){
        if(typeof config.fastMode!=="boolean")throw Error("Fast 模式需要布尔值。");
        fields.fastMode=config.fastMode;
      }
    }
    if(Object.hasOwn(config,"toolPolicy")){
      if(type!=="llm")throw Error("只有大模型节点支持工具执行要求。");
      const policy=normalizeToolPolicy(config.toolPolicy,fields);
      if(policy)fields.toolPolicy=policy;
    }
    if(Object.hasOwn(config,"backupTriggers")){
      const triggers=config.backupTriggers;
      if(!fields.backupModelId||!Array.isArray(triggers)||!triggers.length||
          new Set(triggers).size!==triggers.length||triggers.some(v=>!["missingCall","invalidArguments","unavailable"].includes(v)))
        throw Error("请先配置备用模型，并检查额外切换条件是否有效、无重复。");
      if(triggers.includes("missingCall")&&!fields.toolPolicy)throw Error("漏调时切换备用模型需要设置工具执行要求。");
      if(triggers.includes("invalidArguments")&&!fields.mcpTools?.length)throw Error("参数错误时切换备用模型需要绑定工具。");
      fields.backupTriggers=triggers.slice();
    }
    if(Object.hasOwn(config,"allowFencedExamples")){
      if(config.allowFencedExamples!==true||fields.toolCallMode!=="strict"||fields.mcpTools?.length||fields.requiredTool||fields.toolPolicy)
        throw Error("仅未绑定工具的严格模式可允许代码示例。绑定工具前请关闭此选项。");
      fields.allowFencedExamples=true;
    }
    if(Object.hasOwn(config,"onError")) fields.onError=normalizeOnError(type,{...fields,onError:config.onError});
    return {
      id,
      type,
      x,
      y,
      name: name || types[type].title,
      config: fields
    };
  }
  function ports(type) {
    if (type === "end") return [];
    return type === "branch" ? [{
      id: "yes",
      label: "是"
    }, {
      id: "no",
      label: "否"
    }] : [{
      id: "next",
      label: "输出"
    }];
  }
  function edge(id, from, port, to) {
    return {
      id,
      from,
      port,
      to
    };
  }
  function basicExample(id) {
    if (id === "blank") return {
      version: 1,
      name: "未命名工作流",
      nodes: [makeNode("start", "start", 0, 0, "用户输入")],
      edges: []
    };
    if (id === "review") return {
      version: 1,
      name: "答复人工审核",
      nodes: [makeNode("start", "start", 0, 0, "用户输入", {
        sample: "门店周六几点开放？"
      }), makeNode("knowledge", "docs", 232, 0, "检索门店指南", {
        collection: "store"
      }), makeNode("llm", "model", 464, 0, "生成草稿"), makeNode("human", "review", 696, 0, "人工复核"), makeNode("end", "end", 928, 0, "返回答复")],
      edges: [edge("e1", "start", "next", "docs"), edge("e2", "docs", "next", "model"), edge("e3", "model", "next", "review"), edge("e4", "review", "next", "end")]
    };
    return {
      version: 1,
      name: "客服问题分流",
      nodes: [makeNode("start", "start", 0, 116, "用户输入"), makeNode("branch", "route", 235, 99, "判断订单问题"), makeNode("tool", "order", 480, 12, "查询订单"), makeNode("knowledge", "docs", 480, 220, "检索服务知识"), makeNode("llm", "model", 730, 116, "生成答复"), makeNode("end", "end", 966, 116, "返回结果")],
      edges: [edge("e1", "start", "next", "route"), edge("e2", "route", "yes", "order"), edge("e3", "route", "no", "docs"), edge("e4", "order", "next", "model"), edge("e5", "docs", "next", "model"), edge("e6", "model", "next", "end")]
    };
  }
  // 目录同时驱动两处入口和试运行输入。图实例在载入时独立复制。
  const link=(from,to,port="next")=>edge(from+"-"+port+"-"+to,from,port,to);
  const scenes=[
    {
      id:"support",group:"客户服务",name:"客服问题分流",icon:"branch",
      description:"分辨订单和售后问题，查询订单或检索知识后生成答复。",
      expected:"订单问题走查询工具，售后问题走知识检索，两条路都在结束节点返回模型答复。",
      inputs:[["查订单","请查一下订单 A1024 的物流进度。"],["问退货","签收后还能申请退货吗？"]],
      graph:basicExample("support")
    },{
      id:"review",group:"客户服务",name:"答复人工审核",icon:"human",
      description:"根据门店指南写出答复，交给审核人确认。",
      expected:"通过审核后输出草稿。拒绝时，请求日志记录审核结果。",
      inputs:[["营业时间","门店周六几点开放？"],["取件凭证","到店自提要出示什么凭证？"]],
      graph:basicExample("review")
    },{
      id:"refund-intake",group:"客户服务",name:"退款申请核验",icon:"human",
      description:"提取订单号并查询样例订单，匹配后交给人工复核。",
      expected:"A1024 通过复核后生成待处理的退款核验单。订单未匹配时直接输出补充资料提示。",
      inputs:[["已有订单","收到订单 A1024 后发现配件缺失，我想申请退款。"],["订单未匹配","我想申请订单 Z9999 的退款。"]],
      graph:{
        nodes:[
          makeNode("start","refund-input",0,0,"接收退款申请"),
          makeNode("text","extract-order",230,0,"提取订单号",{operation:"orderId"}),
          makeNode("tool","lookup-order",460,0,"查询样例订单",{tool:"order",argument:"{{text}}"}),
          makeNode("branch","order-found",690,0,"订单已匹配？",{field:"toolResult.found",operator:"equals",match:"true"}),
          makeNode("human","refund-review",920,-95,"复核申请",{message:"请核对订单 {{toolResult.orderId}}（{{toolResult.status}}）与申请原因：{{question}}"}),
          makeNode("end","refund-note",1150,-95,"输出退款核验单",{template:"退款核验单\n订单 {{toolResult.orderId}} · {{toolResult.status}}\n顾客申请：{{question}}\n人工复核通过，待售后处理。"}),
          makeNode("end","missing-order",920,95,"提示补充资料",{template:"未匹配到订单，请补充可查询的订单编号。"})
        ],
        edges:[link("refund-input","extract-order"),link("extract-order","lookup-order"),link("lookup-order","order-found"),link("order-found","refund-review","yes"),link("refund-review","refund-note"),link("order-found","missing-order","no")]
      }
    },{
      id:"pickup-guide",group:"客户服务",name:"门店自提指南",icon:"merge",
      description:"分别查询订单、营业时间和取件凭证，合成一张到店清单。",
      expected:"一份清单包含订单状态、南山店营业时间和取件要求，可以在日志里查看三路输入。",
      inputs:[["查询自提","我来取订单 B2048，想确认到店时间和取件凭证。"],["未提供订单号","我想去南山店自提，但还没找到订单号。"]],
      graph:{
        nodes:[
          makeNode("start","pickup-input",0,0,"接收到店咨询"),
          makeNode("tool","pickup-order",260,-155,"查询订单状态",{tool:"order",argument:"{{question}}"}),
          makeNode("tool","opening-hours",260,0,"查询营业时间",{tool:"hours",argument:"南山店"}),
          makeNode("knowledge","pickup-code",260,155,"查找取件凭证",{collection:"store",query:"自提 取件 凭证"}),
          makeNode("merge","pickup-list",550,0,"汇总三路资料",{separator:"bullet"}),
          makeNode("end","pickup-end",795,0,"输出到店清单",{template:"到店清单\n{{text}}"})
        ],
        edges:[link("pickup-input","pickup-order"),link("pickup-input","opening-hours"),link("pickup-input","pickup-code"),link("pickup-order","pickup-list"),link("opening-hours","pickup-list"),link("pickup-code","pickup-list"),link("pickup-list","pickup-end")]
      }
    },{
      id:"it-routing",group:"办公协作",name:"IT 工单分派",icon:"classify",
      description:"按关键词分出账号、办公网络和其他需求，生成相应的分派建议。",
      expected:"三组测试输入分别落到账号支持组、网络支持组和综合服务台。",
      inputs:[["账号锁定","登录企业邮箱时提示账号被锁定，需要重置密码。"],["网络中断","会议室的 Wi-Fi 连不上，投屏中断。"],["其他需求","希望在工位加一个显示器支架。"]],
      graph:{
        nodes:[
          makeNode("start","ticket-input",0,0,"接收工单"),
          makeNode("classify","ticket-type",225,0,"识别问题类型",{rules:"账号权限 = 账号, 密码, 权限\n办公网络 = 网络, Wi-Fi, 断网, 投屏",fallback:"其他需求"}),
          makeNode("branch","is-account",450,0,"账号问题？",{field:"category",operator:"equals",match:"账号权限"}),
          makeNode("end","account-desk",685,-120,"账号支持组",{template:"建议分派给账号支持组。\n工单：{{question}}"}),
          makeNode("branch","is-network",685,100,"网络问题？",{field:"category",operator:"equals",match:"办公网络"}),
          makeNode("end","network-desk",935,25,"网络支持组",{template:"建议分派给网络支持组。\n工单：{{question}}"}),
          makeNode("end","general-desk",935,200,"综合服务台",{template:"建议由综合服务台补充分类。\n工单：{{question}}"})
        ],
        edges:[link("ticket-input","ticket-type"),link("ticket-type","is-account"),link("is-account","account-desk","yes"),link("is-account","is-network","no"),link("is-network","network-desk","yes"),link("is-network","general-desk","no")]
      }
    },{
      id:"meeting-actions",group:"办公协作",name:"会议纪要转待办",icon:"llm",
      description:"把会议笔记按句整理，再用大模型提取行动项。",
      expected:"每项待办列出事项、负责人和截止时间。原文缺少的信息标为「待确认」。",
      inputs:[["发布复盘","发布复盘：林晓负责周三前补齐上手指南。客服组周五汇总首批反馈。灰度扩量时间下次讨论。"],["负责人待定","本周五前需要整理新版报价单。小周负责回访试用客户，回访截止时间待定。"]],
      graph:{
        nodes:[
          makeNode("start","meeting-input",0,0,"输入会议笔记"),
          makeNode("text","meeting-lines",235,0,"按句整理原文",{operation:"lines",source:"{{question}}"}),
          makeNode("llm","action-writer",470,0,"提取行动项",{instruction:"依据会议原文输出待办，每行写「事项｜负责人｜截止时间」。缺失项写「待确认」。保留原有日期表述，区分已决定的任务和仍待讨论的问题。",template:"会议原文：\n{{text}}",format:"plain"}),
          makeNode("end","meeting-end",705,0,"输出行动清单",{template:"会议行动清单\n{{text}}"})
        ],
        edges:[link("meeting-input","meeting-lines"),link("meeting-lines","action-writer"),link("action-writer","meeting-end")]
      }
    },{
      id:"notice-length",group:"内容与资料",name:"公告字数检查",icon:"text",
      description:"清理空白、统计正文字数，超过 40 字时停在连线断点。",
      expected:"短稿直接返回正文与字数。长稿在下游开始前暂停，可以查看计数并放行。",
      inputs:[["超长公告","本周六上午十点起，南山门店将分批更新自提区域的指引标识。已预约到店的顾客请先到服务台领取取件号码，再按现场提示前往对应窗口。"],["简短公告","周六十点开放自提，请带取件码。"]],
      graph:{
        nodes:[
          makeNode("start","notice-input",0,0,"输入公告草稿"),
          makeNode("text","tidy-copy",225,0,"清理多余空白",{operation:"trim",source:"{{question}}"}),
          makeNode("variable","store-copy",450,0,"保留清理后正文",{key:"body",value:"{{text}}"}),
          makeNode("tool","count-copy",675,0,"统计正文字数",{tool:"length",argument:"{{vars.body}}"}),
          makeNode("end","notice-end",930,0,"输出检查结果",{template:"正文字数：{{toolResult.count}}\n{{vars.body}}"})
        ],
        edges:[link("notice-input","tidy-copy"),link("tidy-copy","store-copy"),link("store-copy","count-copy"),{...link("count-copy","notice-end"),breakpoint:{mode:"condition",field:"toolResult.count",op:"gt",value:"40"}}]
      }
    },{
      id:"channel-copy",group:"内容与资料",name:"双渠道活动文案",icon:"prompt",
      description:"同一份活动简报经过两个大模型节点，分别写站内通知和门店海报。",
      expected:"结束节点汇集两份带渠道标题的草稿，每份都可以回到对应的大模型节点核对。",
      inputs:[["试香体验","南山店本周六上午十点举办春季试香体验，免费预约，每场十人。"],["读书分享","本周日下午三点在一楼阅读区举办读书分享会，请带一本想推荐的书。"]],
      graph:{
        nodes:[
          makeNode("start","brief-input",0,0,"输入活动简报"),
          makeNode("llm","inbox-copy",245,-95,"拟写站内通知",{instruction:"根据简报写一则不超过 80 字的站内通知，交代时间、地点和参加方式。仅使用已给事实。",template:"活动简报：{{question}}",format:"plain"}),
          makeNode("llm","poster-copy",245,95,"拟写门店海报",{instruction:"根据简报写门店海报草稿：先给一句标题，再用两行列出时间地点和参加方式。仅使用已给事实。",template:"活动简报：{{question}}",format:"plain"}),
          makeNode("prompt","inbox-label",475,-95,"标注通知稿",{template:"站内通知\n{{text}}"}),
          makeNode("prompt","poster-label",475,95,"标注海报稿",{template:"门店海报\n{{text}}"}),
          makeNode("merge","join-copy",710,0,"汇集两份草稿",{separator:"paragraph"}),
          makeNode("end","copy-end",940,0,"输出渠道文案")
        ],
        edges:[link("brief-input","inbox-copy"),link("brief-input","poster-copy"),link("inbox-copy","inbox-label"),link("poster-copy","poster-label"),link("inbox-label","join-copy"),link("poster-label","join-copy"),link("join-copy","copy-end")]
      }
    },{
      id:"doc-title",group:"内容与资料",name:"MCP 文档标题核验",icon:"tool",
      description:"让大模型调用 Microsoft Learn 文档读取工具，从返回的正文中提取标题。",
      expected:"结束节点返回实际文档标题，可在请求日志的「MCP 工具调用记录」核对 URL 参数和返回正文。",
      inputs:[["Microsoft Learn 文档","https://learn.microsoft.com/en-us/training/support/mcp"]],
      tool:"microsoft_docs_fetch",toolNode:"read-document",
      graph:{
        nodes:[
          makeNode("start","document-input",0,0,"输入文档链接"),
          makeNode("llm","read-document",255,0,"调用 MCP 读取文档",{instruction:"先调用已选的 Microsoft Learn 文档读取工具，传入用户给出的完整 URL。根据工具返回的文档正文，仅输出页面主标题。若读取失败或找不到标题，说明具体原因。",template:"要核验的文档 URL：{{question}}",format:"plain"}),
          makeNode("end","title-end",520,0,"返回文档标题")
        ],
        edges:[link("document-input","read-document"),link("read-document","title-end")]
      }
    },{
      id:"blank",group:"",name:"空白画布",icon:"plus",description:"从一个开始节点搭建工作流。",expected:"拖入后续节点并连接到结束节点，即可试运行。",inputs:[],graph:basicExample("blank")
    }
  ];
  function graphShape(graph){
    const nodes=graph.nodes.map(n=>[n.id,n.type]).sort();
    const edges=graph.edges.map(e=>[e.from,e.port,e.to]).sort();
    return JSON.stringify([nodes,edges]);
  }
  const byScene=new Map(scenes.map(s=>[s.id,s]));
  const byShape=new Map(scenes.map(s=>[graphShape(s.graph),s]));
  const sceneCatalog=scenes.map(({id,group,name,icon,description,expected,tool,inputs,graph})=>({
    id,group,name,icon,description,expected,tool,inputs:inputs.map(([label,text])=>({label,text})),
    nodes:graph.nodes.length,models:graph.nodes.filter(n=>n.type==="llm").length
  }));
  function example(id,toolRef,allowDraft=false){
    const scene=byScene.get(id)||byScene.get("support");
    const graph=structuredClone(scene.graph);
    graph.version=1;graph.name=graph.name||scene.name;
    if(scene.group&&scene.id!=="blank")graph.sourceScene=scene.id;
    const start=graph.nodes.find(n=>n.type==="start");
    if(scene.inputs.length)start.config.sample=scene.inputs[0][1];
    if(scene.tool){
      if(!(allowDraft&&!toolRef)&&(typeof toolRef!=="string"||toolRef.split("/")[1]!==scene.tool))throw Error("请选择已接入的 "+scene.tool+" 工具。");
      const node=graph.nodes.find(n=>n.id===scene.toolNode);
      node.config=makeNode(node.type,node.id,node.x,node.y,node.name,{...node.config,requiredTool:scene.tool,...(toolRef?{mcpTools:[toolRef]}:{})}).config;
    }
    return graph;
  }
  function exampleInputs(graph){
    const scene=byShape.get(graphShape(graph)),sample=graph.nodes.find(n=>n.type==="start")?.config.sample;
    const inputs=scene?.inputs||[];
    if(sample===inputs[0]?.[1])return inputs;
    return [...(sample?[["默认输入",sample]]:[]),...inputs.filter(([,text])=>text!==sample)];
  }
  function summary(node) {
    const c = node.config;
    switch (node.type) {
      case "recall": return (c.libraries||[]).length+" 个库 · "+(c.contentTags?.join("、")||"全部标签");
      case "converge": return "按出边规则与意图选路";
      case "flowSlot": return c.workflowId?"已绑定业务流程":"等待绑定";
      case "flowInput": case "flowOutput": case "flowReturn": return c.origin?"来源修订 "+c.origin.revision:"业务流程";
      case "start":
        return "question · 用户提问";
      case "end":
        return c.template;
      case "branch":
        return `${c.field} ${c.operator === "exists" ? "有内容" : c.operator === "equals" ? "= " + c.match : "包含 " + c.match}`;
      case "knowledge":
        return c.libraryId ? "混合检索 · 前 "+(c.topK||5)+" 条" : c.collection === "support" ? "客户服务知识库" : "门店指南";
      case "function":
        return c.functionVersion ? "Python · v"+c.functionVersion : "待选择函数版本";
      case "api":
        return c.apiId ? "HTTP · 已绑定接口" : "待选择接口";
      case "llm":
        return c.instruction;
      case "prompt":
        return c.template;
      case "classify":
        return c.rules.split("\n").filter(Boolean).length + " 条分类规则";
      case "merge":
        return "汇集已执行的上游文本";
      case "human":
        return c.message;
      case "tool":
        return {
          order: "lookup_order",
          hours: "get_store_hours",
          length: "count_characters"
        }[c.tool];
      case "variable":
        return `${variableNamespace(c)}.${c.key} ← ${c.value}`;
      case "text":
        return {
          trim: "清理空白",
          orderId: "提取订单号",
          lines: "按句分行"
        }[c.operation];
    }
  }
  window.FlowKit = {
    types,
    groups,
    ports,
    canInsertOnEdge(type) {
      return Object.hasOwn(types, type) && type !== "start" && ports(type).length === 1;
    },
    icon,
    makeNode,
    recoveryTypes,
    builtInRecovery,
    normalizeOnError,
    normalizeToolPolicy,
    variableNamespace,
    example,
    scenes:sceneCatalog,
    exampleInputs,
    summary
  };
})();
