(function () {
  "use strict";

  const {
    types,
    ports,
    makeNode
  } = window.FlowKit;
  const has = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
  const validId = value => typeof value === "string" && /^[\w-]+$/.test(value);
  const tokens = text => String(text).split(/[,，、|]/).map(v => v.trim().toLowerCase()).filter(Boolean);
  const id = prefix => prefix + "-" + (crypto.randomUUID?.() || crypto.getRandomValues(new Uint32Array(4)).join("-"));
  function topological(graph) {
    const incoming = new Map(graph.nodes.map(n => [n.id, []]));
    const outgoing = new Map(graph.nodes.map(n => [n.id, []]));
    for (const edge of graph.edges) {
      incoming.get(edge.to).push(edge);
      outgoing.get(edge.from).push(edge);
    }
    const remaining = new Map([...incoming].map(([key, edges]) => [key, edges.length]));
    const order = graph.nodes.filter(n => remaining.get(n.id) === 0).map(n => n.id);
    for (let i = 0; i < order.length; i++) {
      for (const edge of outgoing.get(order[i])) {
        const left = remaining.get(edge.to) - 1;
        remaining.set(edge.to, left);
        if (left === 0) order.push(edge.to);
      }
    }
    if (order.length !== graph.nodes.length) throw new Error("这条连线会形成循环。请连接到后续节点。");
    return {
      incoming,
      outgoing,
      order
    };
  }
  const comparisons={gte:"≥",gt:">",lte:"≤",lt:"<",eq:"=",ne:"≠",exists:"存在"};
  function breakpointRule(rule){
    if(rule?.mode==="always")return {mode:"always"};
    const {field,op,value=""}=rule||{};
    if(rule?.mode!=="condition"||typeof field!=="string"||!has(comparisons,op)||typeof value!=="string"||
       !field.split(".").every(k=>/^[\p{L}_$][\p{L}0-9_$]*$|^\d+$/u.test(k)&&!["__proto__","constructor","prototype"].includes(k)))
      throw Error("请填写有效的字段路径，例如 vars.amount。");
    if(op!=="exists"&&!value.trim())throw Error("请填写比较值。");
    if(!["exists","eq","ne"].includes(op)&&(!/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim())||!Number.isFinite(Number(value))))
      throw Error("大小比较需要有限数值。");
    return {mode:"condition",field,op,value:op==="exists"?"":value.trim()};
  }
  function breakpointMatches(rule,data){
    if(rule.mode==="always")return true;
    const actual=read(data,rule.field),v=rule.value;
    if(actual===undefined)return false;
    if(rule.op==="exists")return true;
    if(rule.op==="eq"||rule.op==="ne"){
      if(actual!==null&&typeof actual==="object")return false;
      const equal=typeof actual==="number"?actual===Number(v):String(actual)===v;
      return rule.op==="eq"?equal:!equal;
    }
    return typeof actual==="number"&&({gte:actual>=Number(v),gt:actual>Number(v),lte:actual<=Number(v),lt:actual<Number(v)})[rule.op];
  }
  function validateGraph(raw) {
    if (!raw || raw.version !== 1 || !Array.isArray(raw.nodes) || !Array.isArray(raw.edges)) throw new Error("工作流 JSON 需要 version、nodes 和 edges。");
    if (has(raw,"workflowType")&&raw.workflowType!=="general")throw new Error("工作流类型无效。");
    if (raw.workflowType==="general"&&(!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(raw.outputKey)||typeof raw.outputKey!=="string"||["constructor","prototype"].includes(raw.outputKey)))throw new Error("通用工作流需要有效的系统变量名。");
    const nodes = raw.nodes.map(n => {
      if (!n || !validId(n.id) || !has(types, n.type) || !Number.isFinite(n.x) || !Number.isFinite(n.y)) throw new Error("节点类型、编号或坐标无效。");
      const config = n.config ?? {};
      if (typeof config !== "object" || Array.isArray(config)) throw new Error("节点配置应为对象。");
      for (const field of types[n.type].fields) {
        if (!has(config, field.key)) continue;
        const value = config[field.key];
        if (typeof value !== "string" || field.choices && !field.choices.some(([key]) => key === value)) throw new Error(`「${types[n.type].title}」的「${field.label}」配置无效。`);
      }
      return makeNode(n.type, n.id, n.x, n.y, typeof n.name === "string" ? n.name.trim() : "", config);
    });
    if(raw.workflowType==="general"&&nodes.some(n=>n.config.toolPolicy))
      throw Error("通用前置工作流不能执行 MCP 工具。");
    const byId = new Map(nodes.map(n => [n.id, n]));
    if (byId.size !== nodes.length) throw new Error("节点编号重复。");
    if (nodes.filter(n => n.type === "start").length !== 1) throw new Error("每个工作流需要一个开始节点。");
    const seenIds = new Set(),
      seenPairs = new Set();
    const edges = raw.edges.map(e => {
      if (!e || !validId(e.id) || seenIds.has(e.id)) throw new Error("连线编号无效或重复。");
      const from = byId.get(e.from),
        to = byId.get(e.to);
      if (!from || !to) throw new Error("连线引用了不存在的节点。");
      if (from === to) throw new Error("节点不能连接到自身。");
      if (to.type === "start" || !ports(from.type).some(p => p.id === e.port)) throw new Error("这两个端口无法连接。");
      const pair = JSON.stringify([e.from, e.port, e.to]);
      if (!e.route && seenPairs.has(pair)) throw new Error("这两个端口已经连接。");
      seenIds.add(e.id);
      if(!e.route)seenPairs.add(pair);
      if(has(e,"points")&&(!Array.isArray(e.points)||e.points.length>64||e.points.some(p=>!Number.isFinite(p?.x)||!Number.isFinite(p?.y))))throw Error("每条线最多可设 64 个有效的转向点。");
      return {
        id: e.id,
        from: e.from,
        port: e.port,
        to: e.to,
        ...(e.points?.length?{points:e.points.map(({x,y})=>({x,y}))}:{}),
        ...(has(e,"route")?{route:EdgeRoutes.normalize(e.route)}:{}),
        ...(has(e,"breakpoint")?{breakpoint:breakpointRule(e.breakpoint)}:{})
      };
    });
    const graph = {
      version: 1,
      name: typeof raw.name === "string" && raw.name.trim() ? raw.name.trim() : "未命名工作流",
      ...(raw.sourceScene?{sourceScene:raw.sourceScene}:{}),
      ...(raw.workflowType==="general"?{workflowType:raw.workflowType,outputKey:raw.outputKey}:{}),
      nodes,
      edges
    };
    topological(graph);
    return graph;
  }
  function read(context, path) {
    let result = context;
    for (const key of String(path).trim().split(".")) {
      if (result == null || typeof result !== "object" || !has(result, key)) return undefined;
      result = result[key];
    }
    return result;
  }
  function expand(template, context) {
    return String(template).replace(/\{\{\s*([\w.\-]+)\s*\}\}/g, (_, key) => {
      const value = read(context, key);
      if (value === undefined) {
        if (/^(session|message|system)(?:\.|$)/.test(key)) return key.includes(".")?"":"{}";
        throw Object.assign(new Error(`找不到上游字段「${key}」。请检查模板或连线。`),{code:"TEMPLATE_FIELD_MISSING"});
      }
      return typeof value === "object" ? JSON.stringify(value) : String(value);
    });
  }
  const knowledge = {
    support: [{
      keywords: ["退货", "退款", "退换", "换货", "售后"],
      title: "售后与退换货",
      text: "签收后 7 天内可申请退货。请在订单详情里提交申请，并保留商品包装。"
    }, {
      keywords: ["物流", "快递", "配送", "发货"],
      title: "配送说明",
      text: "发货后可在订单详情查看物流进度；如超过 48 小时未更新，可联系人工客服核实。"
    }, {
      keywords: ["门店", "自提", "营业", "周六", "周末"],
      title: "门店自提",
      text: "南山门店周一至周六 10:00–18:00 开放自提，到店请出示取件码。"
    }],
    store: [{
      keywords: ["营业", "开放", "几点", "时间", "周六", "周末", "门店"],
      title: "南山店营业时段",
      text: "南山店周一至周六 10:00–18:00 营业，周日休息。"
    }, {
      keywords: ["取件", "自提", "证件", "提货"],
      title: "自提凭证",
      text: "到店自提请出示订单取件码，店员核对后交付商品。"
    }]
  };
  const orders = {
    A1024: {
      status: "已发货",
      detail: "快递已到达深圳分拨中心。"
    },
    B2048: {
      status: "待自提",
      detail: "可凭取件码前往南山门店。"
    }
  };
  function orderNumber(text) {
    // 和服务端一样拒绝截断编号，多个不同编号交给用户澄清。
    const matches = String(text).match(/(?<![A-Za-z0-9_\p{Pd}])[A-Za-z][0-9]{4,}(?![A-Za-z0-9_\p{Pd}])/gu) || [];
    const ids = new Set(matches.map(s => s.toUpperCase()));
    return ids.size === 1 ? ids.values().next().value : "";
  }
  function joinInputs(inputs) {
    if (inputs.length === 1) return {
      ...inputs[0],
      vars: {
        ...inputs[0].vars
      }
    };
    // 文本仍按入线顺序拼接。变量按本次图确定的实际写入序号选择，不能让旧快照覆盖更新。
    const vars={}, stamps={};
    for (const input of inputs) for (const [key,value] of Object.entries(input.vars||{})) {
      const ordinal=input._scopeWrites?.vars?.[key]??-1;
      const previous=has(stamps,key)?stamps[key]:-1;
      if (ordinal===previous&&has(vars,key)&&vars[key]!==value)throw Error("无法确定变量 vars."+key+" 的写入顺序，请核对后重新运行。");
      if(ordinal>=previous){vars[key]=value;stamps[key]=ordinal;}
    }
    const joined=Object.assign({}, ...inputs, {vars,text:inputs.map(x=>x.text).join("\n")});
    if(Object.keys(stamps).length)joined._scopeWrites={vars:stamps};
    return joined;
  }
  function mergeNote(note,inputs,order){
    const sources=new Map();
    for(const input of inputs)for(const [key,seq] of Object.entries(input._scopeWrites?.vars||{})){
      if(!sources.has(key))sources.set(key,new Set());
      sources.get(key).add(seq);
    }
    const labels=note?[note]:[];
    for(const key of [...sources.keys()].sort()){
      const writers=[...sources.get(key)].sort((a,b)=>a-b).map(i=>order[i]);
      if(writers.length>1)labels.push("vars."+key+" 采用 "+writers.pop()+"，覆盖 "+writers.join("、"));
    }
    return labels.join(" · ");
  }
  function delay(ms, signal) {
    if (!ms || signal.aborted) return Promise.resolve();
    return new Promise(resolve => {
      const timer = setTimeout(done, ms);
      function done() {
        clearTimeout(timer);
        signal.removeEventListener("abort", done);
        resolve();
      }
      signal.addEventListener("abort", done, {
        once: true
      });
    });
  }
  function ensureActive(signal) {
    if (signal.aborted) throw new DOMException("运行已停止。", "AbortError");
  }
  async function execute(node, context, inputs, hooks) {
    const c = node.config;
    const result = {
      ...context
    };
    let port = "next",
      note = "";
    if (["function","api","recall","flowSlot","flowInput","flowOutput","flowReturn"].includes(node.type) || node.type==="knowledge" && c.libraryId || node.type==="llm" && c.format==="structured") throw Error("此节点需要后端执行，请在试运行面板选择后端。");
    switch (node.type) {
      case "converge":
        result.intent=context.structured?.intent || context.intent || "other";
        if(context.knowledgeText!=null)result.text=context.knowledgeText;
        break;
      case "start":
        break;
      case "end":
        result.text = expand(c.template, context);
        break;
      case "prompt":
        result.text = expand(c.template, context);
        break;
      case "llm":
        {
          if(c.mcpTools?.length)throw Error("此节点使用 MCP 工具，请选择后端执行。");
          const prompt = expand(c.template, context),
            instruction = expand(c.instruction, context);
          result.modelRequest = {
            instruction,
            prompt,
            format: c.format
          };
          if (hooks.model) {
            result.text = String(await hooks.model({
              ...result.modelRequest,
              context,
              signal: hooks.signal
            }));
            note = "模型适配器已返回";
          } else {
            const base = String(context.text);
            result.text = c.format === "json" ? JSON.stringify({
              answer: base
            }, null, 2) : c.format === "list" ? base.split(/(?<=[。！？])\s*/).filter(Boolean).map(s => "• " + s).join("\n") : base;
            note = "本地模型示例";
          }
          break;
        }
      case "knowledge":
        {
          const query = expand(c.query, context).toLowerCase();
          const matches = knowledge[c.collection].map(doc => ({
            doc,
            score: doc.keywords.filter(k => query.includes(k)).length
          })).filter(row => row.score).sort((a, b) => b.score - a.score);
          const hit = matches[0]?.doc;
          result.reference = hit?.title || "";
          result.text = hit?.text || "示例知识库未找到相关条目，请补充问题或联系人工客服。";
          note = hit ? "命中 1 条资料" : "未命中";
          break;
        }
      case "classify":
        {
          let category = c.fallback;
          for (const line of c.rules.split("\n").filter(v => v.trim())) {
            const index = line.search(/[=＝]/);
            if (index <= 0 || !tokens(line.slice(index + 1)).length) throw new Error("每条分类规则应写成「分类 = 关键词, 关键词」。");
            if (tokens(line.slice(index + 1)).some(k => context.text.toLowerCase().includes(k))) {
              category = line.slice(0, index).trim();
              break;
            }
          }
          result.category = category;
          note = category;
          break;
        }
      case "branch":
        {
          const value = read(context, c.field);
          if (value === undefined && c.operator !== "exists")
            throw Object.assign(new Error(`找不到判断字段「${c.field}」。`),{code:"NODE_INPUT_MISSING"});
          const text = String(value ?? "").toLowerCase();
          const yes = c.operator === "exists" ? text.trim().length > 0 : c.operator === "equals" ? text === c.match.trim().toLowerCase() : tokens(c.match).some(k => text.includes(k));
          port = yes ? "yes" : "no";
          note = yes ? "命中「是」分支" : "命中「否」分支";
          break;
        }
      case "merge":
        {
          const texts = inputs.map(input => input.text);
          result.text = c.separator === "bullet" ? texts.map(s => "• " + s).join("\n") : texts.join(c.separator === "paragraph" ? "\n\n" : "\n");
          note = `合并 ${texts.length} 路`;
          break;
        }
      case "human":
        {
          if (!hooks.approve) throw new Error("此节点需要人工确认。");
          const approved = await hooks.approve(node, context, expand(c.message, context));
          ensureActive(hooks.signal);
          if (!approved) throw new Error("审核人已拒绝本次结果。");
          result.approved = true;
          note = "已通过";
          break;
        }
      case "tool":
        {
          const argument = expand(c.argument, context);
          if (c.tool === "hours") {
            result.toolResult = {
              store: "南山店",
              hours: "周一至周六 10:00–18:00"
            };
            result.text = "南山店营业时间为周一至周六 10:00–18:00。";
          } else if (c.tool === "length") {
            const count = Array.from(argument).length;
            result.toolResult = {
              count
            };
            result.text = String(count);
          } else {
            const number = orderNumber(argument);
            const found = orders[number];
            result.toolResult = {
              orderId: number,
              found: !!found,
              ...found
            };
            result.text = found ? `订单 ${number} ${found.status}，${found.detail}` : number ? `未找到订单 ${number}，请核对订单号。` : "请提供订单号，例如 A1024。";
          }
          note = {
            order: "lookup_order",
            hours: "get_store_hours",
            length: "count_characters"
          }[c.tool];
          break;
        }
      case "variable":
        {
          if(window.FlowKit.variableNamespace(c)!=="vars")throw Error("会话变量和消息变量请通过后端执行。");
          if (!/^[A-Za-z_]\w*$/.test(c.key) || ["__proto__", "constructor", "prototype"].includes(c.key)) throw new Error("变量名须以字母或下划线开头，可包含字母、数字和下划线。");
          result.vars = {
            ...context.vars,
            [c.key]: expand(c.value, context)
          };
          result._scopeWrites={vars:{...context._scopeWrites?.vars,[c.key]:hooks.ordinal}};
          note = `vars.${c.key}`;
          break;
        }
      case "text":
        {
          const value = expand(c.source, context);
          result.text = c.operation === "orderId" ? orderNumber(value) : c.operation === "lines" ? value.split(/(?<=[。！？.!?])\s*/).filter(Boolean).join("\n") : value.trim().replace(/[ \t]+/g, " ");
          break;
        }
    }
    return {
      context: result,
      port,
      note
    };
  }
  async function executeLocal(node, context, inputs, hooks) {
    try {
      return await execute(node,context,inputs,hooks);
    } catch (error) {
      ensureActive(hooks.signal);
      const policy=node.config.onError;
      if (!["TEMPLATE_FIELD_MISSING","NODE_INPUT_MISSING"].includes(error.code) || !["reply","value"].includes(policy?.mode)) throw error;
      const terminal=policy.mode==="reply", value=terminal?policy.text:policy.value;
      const degradation={nodeId:node.id,code:error.code,message:error.message,mode:policy.mode,value};
      const output=terminal?{question:context.question,terminal:true}:{...context};
      output.text=value;
      output.degradation=degradation;
      return {context:output,terminal,port:"next",note:"异常降级 · "+(terminal?"返回指定答复":"使用替代输出")};
    }
  }
  async function runGraph(raw, question, options = {}) {
    const graph = validateGraph(raw);
    if (graph.nodes.some(n=>n.type==="llm"&&!n.config.agentRole&&n.config.toolCallMode==="strict"))
      throw Error("严格模式需要后端执行，请在试运行面板切换执行方式。");
    if (graph.nodes.some(n=>n.config.toolPolicy))
      throw Error("工具执行要求需要后端校验，请在试运行面板切换执行方式。");
    if(graph.edges.some(e=>e.route))EdgeRoutes.validate(graph.edges);
    if (!String(question ?? "").trim()) throw new Error("请输入测试问题。");
    if (!graph.nodes.some(n => n.type === "end")) throw new Error("请先添加并连接一个结束节点。");
    const {
      incoming,
      outgoing,
      order
    } = topological(graph);
    const byId = new Map(graph.nodes.map(n => [n.id, n]));
    const values = new Map(),
      taken = new Set(),
      outputs = [];
    const signal = options.signal || new AbortController().signal;
    const report = (node, state, extra = {}) => options.onNode?.({
      id: node.id,
      state,
      ...extra
    });
    function sourcesFor(key) {
      const named=Object.create(null),queue=[key];
      for(const id of queue)for(const e of incoming.get(id)){
        if(taken.has(e.id)&&!Object.hasOwn(named,e.from)){named[e.from]=values.get(e.from);queue.push(e.from);}
      }
      return named;
    }
    for (const [ordinal,key] of order.entries()) {
      ensureActive(signal);
      const node = byId.get(key);
      const arrived=incoming.get(key).filter(e=>taken.has(e.id));
      for(const edge of arrived){
        const payload=values.get(edge.from);
        if(edge.breakpoint&&breakpointMatches(edge.breakpoint,payload))await options.onBreakpoint?.(edge,payload);
        ensureActive(signal);
      }
      const inputs=arrived.map(e=>values.get(e.from));
      if (node.type !== "start" && !inputs.length) {
        report(node, "skipped");
        continue;
      }
      const context = node.type === "start" ? {
        question: String(question),
        text: String(question),
        vars: {}
      } : joinInputs(inputs);
      const recordedInput = inputs.length > 1 ? inputs : context;
      report(node, "running", {
        input: recordedInput
      });
      try {
        await delay(options.pace ?? 260, signal);
        ensureActive(signal);
        let nodeInput=context;
        if (Object.values(node.config).some(field=>typeof field==="string"&&field.includes("nodes."))) {
          nodeInput={...context,nodes:sourcesFor(key)};
        }
        const value = await executeLocal(node, nodeInput, inputs, {
          ...options,
          ordinal,
          signal
        });
        if(inputs.length>1)value.note=mergeNote(value.note,inputs,order);
        ensureActive(signal);
        delete value.context.nodes;
        if (value.terminal) {
          report(node,"done",{input:recordedInput,output:value.context,degraded:true,note:value.note});
          return [{id:key,name:node.name,text:value.context.text,degradation:value.context.degradation,terminal:true}];
        }
        const outgoingPort=outgoing.get(key).filter(e=>e.port===value.port);
        let scope=value.context;
        if(outgoingPort.some(e=>e.route?.field?.startsWith("nodes."))){
          const named=sourcesFor(key);named[key]=value.context;
          scope={...scope,nodes:named};
        }
        const next=outgoingPort.some(e=>e.route)?EdgeRoutes.choose(outgoingPort,scope):outgoingPort;
        if(next[0]?.route){
          const chosen=next[0],target=byId.get(chosen.to);
          value.context.routeDecision={kind:chosen.route.kind,edgeId:chosen.id,condition:chosen.route,targetNode:target.id,targetName:target.name,...(target.config.origin?{workflow:target.config.origin}:{})};
        }
        if (node.type !== "end" && !next.length) {
          const port = node.type === "branch" ? value.port === "yes" ? "「是」" : "「否」" : "输出";
          throw new Error(`${port}端口尚未连接，请接到下游节点。`);
        }
        values.set(key, value.context);
        if (node.type === "end") outputs.push({
          id: key,
          name: node.name,
          text: value.context.text
        });
        report(node, "done", {
          input: recordedInput,
          output: value.context,
          degraded: value.context.degradation?.nodeId===key,
          note: value.note
        });
        for (const edge of next) {
          taken.add(edge.id);
          options.onEdge?.(edge.id);
        }
      } catch (error) {
        report(node, signal.aborted ? "stopped" : "failed", {
          input: recordedInput,
          error: error.message
        });
        throw error;
      }
    }
    if (!outputs.length) throw new Error("本次执行未到达结束节点。");
    return outputs;
  }
  Object.assign(window.FlowKit, {
    id,
    topological, validateGraph, breakpointRule, breakpointMatches, comparisons,
    runGraph
  });
})();
