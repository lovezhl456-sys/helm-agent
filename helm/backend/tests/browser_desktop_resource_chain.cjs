async (page, {origin = new URL(page.url()).origin, capture = async () => {}} = {}) => {
  const fixture = await page.request.get(origin + "/fixture/authoring");
  if (!fixture.ok() || !fixture.headers()["content-type"]?.includes("application/json")) {
    throw Error("请使用 browser_fixture.py 的 --authoring 隔离服务。");
  }
  const {endpoint} = await fixture.json();
  if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)||!/^http:\/\/127\.0\.0\.1:\d+\/mcp$/.test(endpoint))
    throw Error("仅在本机隔离运行库和模拟工具服务上验收");
  const context = await page.context().browser().newContext({
    viewport: {width: 1280, height: 800}, colorScheme: "light"
  });
  const p = await context.newPage();
  const errors = [];
  p.setDefaultTimeout(12000);
  p.on("pageerror", error => errors.push(error.message));
  p.on("response", r => { if (r.status() >= 400) errors.push(r.status() + " " + new URL(r.url()).pathname); });
  const suffix = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", hourCycle: "h23",
    hour: "2-digit", minute: "2-digit", second: "2-digit", fractionalSecondDigits: 3
  }).format(new Date());
  const title = "退款文档核对 · " + suffix;
  const question = "退款流程应该查哪份参考文档？";
  const url = "https://learn.microsoft.com/en-us/training/support/mcp";
  const route = "退款路径核对";
  const expected = "隔离验收文档标题";
  const root = origin + "/practice/model-ui/";
  const $ = s => p.locator(s);
  function check(value, message) { if (!value) throw Error(message); }
  async function idOf(path, name) {
    const response = await p.request.get(origin + "/api/model-ui/v1/" + path);
    const record = (await response.json()).items.find(item => item.name === name);
    check(record?.id, "未找到刚保存的资源：" + name);
    return record.id;
  }
  async function recordBlock(name) {
    const pre = $("#record-body details").filter({has: p.getByText(name, {exact: true})}).locator("pre");
    await pre.waitFor({state: "attached"});
    return JSON.parse(await pre.textContent());
  }
  async function inspect(nodeId, label) {
    await $('#request-path [data-node-id="' + nodeId + '"]').click();
    await $("#record-title").filter({hasText: label}).waitFor();
    return recordBlock("节点输出");
  }
  try {
    await p.goto(root + "knowledge.html");
    const library = title + " · 参考资料";
    await $("#new-library").click();
    await $("#kb-name").fill(library);
    await $("#apply-dialog").click();
    await $("#library-title").filter({hasText: library}).waitFor();
    await $("#new-faq").click();
    await $("#kb-question").fill(question);
    await $("#kb-answer").fill(url);
    await $("#apply-dialog").click();
    await $(".kb-row").filter({hasText: question}).waitFor();
    await $("#search-tab").click();
    await $("#test-query").fill(question);
    await $("#search-panel button").click();
    await $(".kb-hit").filter({hasText: url}).waitFor();
    await capture(p, "knowledge");
    const libraryId = await idOf("knowledge-bases", library);

    await p.goto(root + "apis.html");
    const api = title + " · 查流程";
    await $("#api-new").click();
    await $("#api-name").fill(api);
    await $("#api-url").fill(origin + "/fixture/refund");
    await $("#api-add-out").click();
    await $('#api-outputs [data-field="name"]').fill("routeName");
    await $('#api-outputs [data-field="path"]').fill("/name");
    await $("#api-save").click();
    await $("#api-version").filter({hasText: "修订 1"}).waitFor();
    await $("#open-api-debug").click();
    await $("#api-send").click();
    await $("#api-debug-status").filter({hasText: "成功"}).waitFor();
    await $("#api-mapped").filter({hasText: "routeName"}).filter({hasText: route}).waitFor();
    check(JSON.parse(await $("#api-receipt").textContent()).mapped.routeName === route, "接口响应映射错误");
    await capture(p, "api");
    await p.keyboard.press("Escape");
    const apiId = await idOf("http-apis", api);

    await p.goto(root + "functions.html");
    const name = title + " · 组合检索词";
    const schema = fields => ({
      type: "object", properties: Object.fromEntries(fields.map(k => [k,{type:"string"}])),
      required: fields, additionalProperties: false
    });
    await $("#new-function").click();
    await $("#fn-name").fill(name);
    await $("#fn-code").fill("def main(inputs):\n    return {'query': inputs['route'] + ' ' + inputs['url']}");
    await $("#input-schema").fill(JSON.stringify(schema(["route","url"])));
    await $("#output-schema").fill(JSON.stringify(schema(["query"])));
    await $("#open-function-test").click();
    await $("#sample").fill(JSON.stringify({route, url}));
    await $("#test-function").click();
    await $("#test-result").filter({hasText: route}).waitFor();
    check(JSON.parse(await $("#test-result").textContent()).query === route + " " + url, "Python 试算失败");
    await capture(p, "function");
    await p.keyboard.press("Escape");
    await p.getByRole("button", {name: "保存草稿", exact: true}).click();
    await $("#status").filter({hasText: "已保存"}).waitFor();
    await $("#publish").click();
    await $("#status").filter({hasText: "v1"}).waitFor();
    const functionId = await idOf("functions", name);

    await p.goto(root + "mcp.html");
    const server = title + " · 文档服务";
    await $("#new-server").click();
    await $("#server-name").fill(server);
    await $("#server-url").fill(endpoint.replace(/\/mcp$/, "/documents-mcp"));
    await $("#server-token").fill("test-mcp-credential");
    await $("#discover").click();
    await $("#definitions summary").filter({hasText: "microsoft_docs_fetch"}).waitFor();
    await $("#save-server").click();
    await $("#server-status").filter({hasText: "服务已保存"}).waitFor();
    await $("#server-search").fill("microsoft_docs_fetch");
    await p.getByRole("button", {name: server+" / microsoft_docs_fetch", exact:true}).click();
    await $("#definitions details[open]").waitFor();
    await capture(p, "mcp");
    const serverId = await idOf("mcp/servers", server);

    await p.goto(root + "workflows.html");
    await $("#new-workflow").click();
    await $("#workflow-name").fill(title);
    await $("#commit-workflow").click();
    await p.waitForURL(/workflow=/);
    await $("#stage .wf-node").first().waitFor();
    const steps = [
      ["s","start","用户问题",{}],
      ["kb","knowledge","检索参考文档",{libraryId,query:"{{question}}",topK:"1"}],
      ["api","api","查询退款流程",{apiId,bindings:{}}],
      ["fn","function","组合检索词",{functionId,functionVersion:"1",bindings:{
        route:{source:"variable",path:"nodes.api.apiResult.routeName"},url:{source:"variable",path:"nodes.kb.text"}
      }}],
      ["model","llm","读取文档标题",{modelId:"deepseek/deepseek-flash",format:"plain",template:"请读取 {{nodes.fn.result.query}}",instruction:"使用绑定的文档工具读取并返回标题。",mcpTools:[serverId+"/microsoft_docs_fetch"]}],
      ["end","end","返回核对结果",{template:"{{nodes.api.apiResult.routeName}}｜{{nodes.model.text}}"}]
    ];
    const graph = {version:1,name:title,
      nodes:steps.map(([id,type,name,config],i)=>({id,type,name,config,x:50+i*265,y:160})),
      edges:steps.slice(1).map(([to],i)=>({id:"e"+i,from:steps[i][0],port:"next",to}))
    };
    await $("#import-file").setInputFiles({name:"退款文档核对.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify(graph))});
    await $('#stage .wf-node[data-id="model"]').waitFor({state:"attached"});
    await $("#save-definition").click();
    await $("#save-state").filter({hasText:"已保存"}).waitFor();
    await p.goto(root + "workflows.html");
    await $("#workflow-q").fill(title);
    await $("#workflow-q").press("Enter");
    await p.reload();
    const card = $(".flow-card").filter({has: p.getByRole("link",{name:title,exact:true})});
    await card.waitFor();
    check(await $("#workflow-q").inputValue() === title, "重载后工作流筛选丢失");
    await capture(p, "workflow");
    await card.getByRole("link",{name:"打开画布"}).click();
    await $('#stage .wf-node[data-id="end"]').waitFor({state:"attached"});
    await $("#open-run").click();
    await $("#test-input").fill(question);
    const health=await (await p.request.get(origin+"/api/model-ui/v1/health")).json();
    const preflight=health.capabilities?.preflight;
    const submitted = p.waitForResponse(r=>new URL(r.url()).pathname.endsWith(preflight?"/template-check/run":"/runs") && r.request().method()==="POST");
    await $("#run-button").click();
    if(preflight)await p.getByRole("button",{name:"确认本次调用",exact:true}).click();
    const {runId} = await (await submitted).json();
    check(runId, "画布未受理请求");
    await $(".result-box").filter({hasText: route+"｜"+expected}).waitFor({timeout:30000});

    await capture(p, "canvas");
    await $("#editor-logs").click();
    await $("#back-requests").click();
    await $("#log-q").fill(runId);
    await $("#log-q").press("Enter");
    const matching = $("#log-rows tr").filter({hasText:runId});
    await capture(p, "requests");
    await matching.locator("a.request-id").click();
    await $("#request-path li").first().waitFor();
    const path = await $("#request-path [data-node-id]").evaluateAll(els=>els.map(el=>el.dataset.nodeId));
    check(path.join() === steps.map(s=>s[0]).join(), "实际执行路径不符：" + path);
    const recalled = await inspect("kb", "检索参考文档");
    check(recalled.hits[0].text === url, "知识库切片不一致");
    const mapped = await inspect("api", "查询退款流程");
    check(mapped.apiResult.routeName === route, "运行时 API 输出不一致");
    const computed = await inspect("fn", "组合检索词");
    check(computed.result.query === route+" "+url && Number(computed.functionCall.version)===1, "运行的函数版本或跨节点输入不一致");
    await inspect("model", "读取文档标题");
    const events = await recordBlock("MCP 工具调用记录");
    const dispatched = events.find(e=>e.kind==="mcp.started"), returned = events.find(e=>e.kind==="mcp.succeeded");
    check(dispatched?.data.arguments.url === url && returned?.data.result.content[0].text === "# "+expected+"\n示例文档正文。","MCP 请求参数或返回值不符");
    await capture(p, "tool-log");
    const end = await inspect("end", "返回核对结果");
    check(end.text === route+"｜"+expected, "结束节点结果不符");
    await $("#replay-reset").click();
    await $("#replay-next").click();
    await $("#replay-position").filter({hasText:"用户问题"}).waitFor();
    check(!errors.length, errors.join("\n"));
    return {runId, path, functionVersion:computed.functionCall.version, toolArgument:dispatched.data.arguments, output:end.text, replay:true, errors};
  } catch (error) {
    const status = (await p.locator('[role="status"]:visible').allTextContents()).join(" ");
    throw Error(p.url()+"\n"+status+"\n"+errors.join("\n")+"\n"+error.stack);
  } finally {
    await context.close();
  }
}
