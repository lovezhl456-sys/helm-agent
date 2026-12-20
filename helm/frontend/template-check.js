(()=>{
  "use strict";
  const post=(path,data,headers={})=>ModelUIRequest("/template-check"+path,{method:"POST",headers:{"Content-Type":"application/json",...headers},body:JSON.stringify(data)});
  const check=(graph,binding={})=>post("",{graph,...binding});
  function risk(report){
    const modelNodes=report.nodes.filter(n=>n.type==="llm"),apis=report.nodes.filter(n=>n.type==="api");
    const parts=[];
    if(modelNodes.length)parts.push(modelNodes.length+" 个模型节点（"+[...new Set(modelNodes.map(n=>n.model||"默认模型"))].join("、")+"），可能产生费用");
    const backups=[...new Set(modelNodes.map(n=>n.backupModel).filter(Boolean))];
    if(backups.length){
      const causes=new Set(["正文被拦截"]);
      for(const model of modelNodes){
        if(model.backupTriggers?.includes("missingCall"))causes.add("工具漏调");
        if(model.backupTriggers?.includes("invalidArguments"))causes.add("参数格式错误");
        if(model.backupTriggers?.includes("unavailable"))causes.add("限流或网络故障");
      }
      parts.push("首轮"+[...causes].join("、")+"且工具未派发时，工作流可能将原始请求发送给备用模型 "+backups.join("、"));
    }
    if(modelNodes.some(n=>n.allowFencedExamples))parts.push("技术讲解节点允许显示合规的代码示例");
    if(modelNodes.some(n=>n.tools&&!n.toolPolicy))parts.push("可能调用 MCP 工具");
    const required=modelNodes.filter(n=>n.toolPolicy==="required"&&!n.toolBatchSize).length;
    const receipt=modelNodes.filter(n=>n.toolPolicy==="receipt").length;
    if(required)parts.push(required+" 个节点"+(required>1?"各":"")+"须成功调用 MCP 工具至少一次");
    for(const n of modelNodes)if(n.toolPolicy==="required"&&n.toolBatchSize)
      parts.push("「"+(n.name||n.id||"大模型")+"」须一次提交 "+n.toolBatchSize+" 次 MCP 工具调用，仅限一批");
    if(receipt)parts.push(receipt+" 个节点"+(receipt>1?"各":"")+"须调用一次 MCP 工具，并按业务回执校验答复全文");
    if(modelNodes.some(n=>n.hasObjects))parts.push("按清单逐项核对调用对象");
    if(modelNodes.some(n=>n.matchCount))parts.push("按上游来源核对参数");
    if(modelNodes.some(n=>n.hasAuthorization))parts.push("按授权规则限制可用工具");
    if(modelNodes.some(n=>n.hasOperation))parts.push("业务键跨运行去重，按配置可向只读工具查证原操作");
    if(modelNodes.some(n=>n.lockReply))parts.push("锁定最终答复为已核对的回执原文");
    if(apis.length)parts.push("真实接口 "+apis.map(n=>n.method||"未配置").join("、"));
    if(report.write)parts.push("工具或接口可能写入外部系统");
    if(!report.external)parts.push("无需外部调用");
    return parts.join(" · ");
  }
  function el(tag,text,cls){
    const n=document.createElement(tag);n.textContent=text??"";if(cls)n.className=cls;return n;
  }
  function blocked(row){
    const box=el("p","","tc-issue");box.append(el("strong",row.name+"　"),document.createTextNode(row.blocked+" "));
    const href=row.code?.startsWith("MCP")?"mcp.html":({llm:"models.html",api:"apis.html",knowledge:"knowledge.html",recall:"knowledge.html",function:"functions.html"})[row.type];
    if(href){
      const a=el("a","去处理 ↗");a.href="./"+href;a.target="_blank";a.rel="noopener";box.append(a);
    }
    return box;
  }
  async function confirm(report,{draft=false,count=1}={}){
    if(report.ready&&(!report.external||draft))return true;
    const popup=el("dialog","","tc-confirm"),heading=el("h2",report.ready?"确认外部调用":"依赖检查未通过");
    popup.setAttribute("aria-labelledby","tc-heading");heading.id="tc-heading";
    popup.append(heading,el("p",report.ready?("本次将执行 "+count+" 组输入。"+risk(report)):"尚未启动任何节点。修复下列问题后可重新检查。"));
    for(const row of report.nodes.filter(n=>n.blocked))popup.append(blocked(row));
    const cancel=el("button",report.ready?"取消":"返回","tc-action"),footer=el("footer");
    cancel.type="button";cancel.autofocus=true;cancel.onclick=()=>popup.close("cancel");footer.append(cancel);
    if(report.ready||draft){
      const go=el("button",draft?"仍保存草稿":"确认本次调用","tc-action tc-yes");
      go.type="button";go.onclick=()=>popup.close("yes");footer.append(go);
    }
    popup.append(footer);document.body.append(popup);
    return new Promise(resolve=>{
      popup.onclose=()=>{const accepted=popup.returnValue==="yes";popup.remove();resolve(accepted);};popup.showModal();
    });
  }
  async function prepare(graph,binding={},draft=false){
    const service=await ModelUIRequest("/health");
    if(!service.capabilities?.preflight)return null;
    const report=await check(graph,binding);
    if(!await confirm(report,{draft}))throw Error(draft?"已取消创建，输入已保留。":"未启动节点，请核对依赖或授权后重试。");
    return report;
  }
  function headers(report){
    return {"X-Preflight":report.token,...(report.external?{"X-External-Consent":"yes"}:{})};
  }
  window.TemplateChecks={check,confirm,prepare,headers,blocked,risk,
    run:(report,graph,input,key)=>post("/run",{graph,input},{...headers(report),"Idempotency-Key":key}),
    partial:(graph,input,selected)=>post("/partial",{graph,input,selected})};
})();
