async page => {
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/", report=[];
  const check=(ok,msg)=>{if(!ok)throw Error(msg);};
  const fixture=await page.request.get(base+"/fixture/refund");
  check(new URL(base).hostname==="127.0.0.1"&&new URL(base).port!=="8080"&&fixture.ok()&&fixture.headers()["content-type"]?.includes("application/json"),"请在隔离浏览器验收服务运行此用例");
  for(const [width,height,theme] of [[1280,720,"light"],[1440,900,"dark"]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height},colorScheme:theme});
    const p=await ctx.newPage(),errors=[],suffix=String(width)+"-"+Math.random().toString(16).slice(2,7);
    p.setDefaultTimeout(8000);
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.url().startsWith(root)&&r.status()>=400)errors.push(r.status()+" "+r.url());});
    const api=async(path,method="GET",data)=>{
      const r=await p.request.fetch(base+"/api/model-ui/v1"+path,{method,headers:{Origin:base,"Idempotency-Key":crypto.randomUUID()},data});
      if(!r.ok())throw Error(path+" "+r.status()+" "+await r.text());return r.json();
    };
    try{
      const businessName="退款办理 "+suffix, specialName="人工复核 "+suffix;
      const business=title=>({version:1,name:title,nodes:[{id:"s",type:"start",name:"输入",config:{},x:0,y:0},{id:"out",type:"end",name:"结果",config:{template:title},x:225,y:0}],edges:[{id:"e",from:"s",port:"next",to:"out"}]});
      const workflow=await api("/workflows","POST",{graph:business(businessName)}),manual=await api("/workflows","POST",{graph:business(specialName)});
      await p.goto(root+"knowledge.html");
      await p.locator("#new-library").click();await p.locator("#kb-name").fill("退款资料 "+suffix);await p.locator("#kb-lib-tags").fill("售后");await p.locator("#apply-dialog").click();
      await p.locator("#new-faq").click();await p.locator("#kb-question").fill("退款怎么办");await p.locator("#kb-answer").fill("这是已选的退款 FAQ。");await p.locator("#kb-chunk-tags").fill("退款");await p.locator("#apply-dialog").click();
      await p.getByRole("button",{name:/退款怎么办/}).waitFor();
      await p.locator("#import-table").click();
      await p.locator("#kb-file").setInputFiles({name:"退款说明.csv",mimeType:"text/csv",buffer:Buffer.from("主题,条款\n退款,保存申请日期")});
      await p.getByText("保存申请日期",{exact:true}).waitFor();
      await p.locator("#kb-import-tags").fill("退款");await p.locator("#apply-dialog").click();
      const table=p.locator(".kb-row").filter({hasText:"退款说明.csv"});
      await table.click();await p.locator("#kb-chunk-tags").fill("退款，表格");await p.locator("#apply-dialog").click();
      await table.filter({hasText:"退款 · 表格"}).waitFor();
      await p.locator("#search-tab").click();await p.locator("#test-query").fill("退款");await p.locator("#test-tags").fill("表格");
      await p.getByRole("button",{name:"运行检索"}).click();await p.locator(".kb-hit").filter({hasText:"退款说明.csv"}).waitFor();
      check(await p.locator(".kb-hit").count()===1,"表格标签应排除 FAQ");
      await p.goto(root+"agents.html");await p.locator("#new-agent").click();await p.locator("#create-name").fill("路由测试 "+suffix);await p.locator("#commit-create").click();await p.waitForURL(/\?agent=/);
      await p.locator("#ag-name").inputValue();await p.waitForFunction(()=>document.querySelector("#ag-name").value.length>0);
      await p.locator("#ag-persona").fill("使用资料回答测试问题。");await p.locator("#ag-opening").fill("您好，开始退款调试。");
      const kb=(await api("/knowledge-bases")).items.find(k=>k.name==="退款资料 "+suffix);
      const srv=await api("/mcp/servers","POST",{name:"工具 "+suffix,endpoint:base+"/fixture/test-mcp",tools:[{name:"echo",description:"测试工具",inputSchema:{type:"object",properties:{}}}]});
      await p.reload();await p.waitForFunction(()=>document.querySelector("#ag-name").value.length>0);
      await p.locator("#ag-persona").fill("使用资料回答测试问题。");await p.locator("#ag-opening").fill("您好，开始退款调试。");
      await p.waitForURL(/&session=/);
      const returnURL=p.url(),sessionId=await p.locator("#session-picker").inputValue();
      const draft="未发送的调试草稿 "+suffix;
      await p.locator("#chat-input").fill(draft);
      const messages=await p.locator("#chat-messages").innerText();
      const modal=p.locator("#ag-resource-dialog"),editor=modal.frameLocator("iframe");
      const back=modal.getByRole("button",{name:"返回 Agent",exact:true});
      const editButton=name=>p.getByRole("button",{name:"编辑"+name,exact:true});
      const scrollPosition=()=>p.locator("#config-side").evaluate(side=>side.scrollTop);
      for(const [label,item,name] of [["知识库",kb.id,kb.name],["MCP 工具",srv.id+"/echo","工具 "+suffix+" / echo"],["业务流程",workflow.id,businessName]]){
        await p.getByRole("navigation",{name:"配置分区"}).getByRole("button",{name:label,exact:true}).click();
        const pick=p.getByRole("combobox",{name:"选择"+label,exact:true});
        await pick.selectOption(item);
        await editButton(name).scrollIntoViewIfNeeded();
        const scrollTop=await scrollPosition();
        await editButton(name).click();
        await modal.waitFor();
        let updatedName=name;
        if(label==="知识库"){
          updatedName=name+" 校订";
          await editor.locator("#library-title").filter({hasText:name}).waitFor();
          await editor.locator("#rename-library").click();
          await editor.locator("#kb-name").fill(updatedName);
          await editor.locator("#apply-dialog").click();
          await editor.locator("#library-title").filter({hasText:updatedName}).waitFor();
        }else if(label==="MCP 工具"){
          await editor.locator("#definitions details[open] summary").filter({hasText:"echo"}).waitFor();
          const description=editor.getByLabel("用途说明");
          await description.fill("桌面窗口保存 "+suffix);
          const confirm=p.waitForEvent("dialog",{timeout:4000}).then(async d=>{check(d.type()==="confirm","缺少放弃工具修改的确认");await d.dismiss();});
          await Promise.all([confirm,back.click()]);
          check(await modal.isVisible()&&await description.inputValue()==="桌面窗口保存 "+suffix,"继续编辑时工具草稿丢失");
          await editor.locator("#save-server").click();
          await editor.getByText("服务已保存。",{exact:true}).waitFor();
        }else{
          updatedName=name+" 校订";
          const flowName=editor.locator("#flow-name");
          await editor.locator("#stage .edge-hit").first().waitFor({state:"attached"});
          check(await flowName.inputValue()===name,"编辑器未定位所选业务流程");
          await flowName.fill(updatedName);
          await flowName.press("Enter");
        }
        await back.click();
        await modal.waitFor({state:"hidden"});
        await p.waitForFunction(expected=>document.activeElement?.getAttribute("aria-label")==="编辑"+expected,updatedName);
        check(p.url()===returnURL&&ctx.pages().length===1,"离开了原 Agent 工作区");
        check(await p.locator("#ag-opening").inputValue()==="您好，开始退款调试。"&&await p.locator("#ag-persona").inputValue()==="使用资料回答测试问题。","资源编辑丢失 Agent 草稿");
        check(await p.locator("#session-picker").inputValue()===sessionId&&await p.locator("#chat-input").inputValue()===draft&&await p.locator("#chat-messages").innerText()===messages,"会话或输入草稿丢失");
        check(Math.abs(await scrollPosition()-scrollTop)<=2,"返回后配置区滚动位置变化 "+label);
        if(label==="MCP 工具")check((await api("/mcp/servers")).items.find(s=>s.id===srv.id).tools[0].description==="桌面窗口保存 "+suffix,"工具修改未持久化");
        if(label==="业务流程")check((await api("/workflows/"+workflow.id)).graph.name===updatedName,"立即返回后画布自动保存丢失");
        if(label==="知识库")check((await api("/knowledge-bases")).items.find(k=>k.id===kb.id).name===updatedName,"知识库修改未持久化");
        const remove=p.getByRole("button",{name:"删除"+updatedName+"绑定",exact:true});
        await remove.click();check(!(await remove.count()),"未移除"+name);await pick.selectOption(item);
      }
      await p.getByRole("combobox",{name:"选择业务流程",exact:true}).selectOption(manual.id);
      // 013 允许勾选前置工作流和待升级来源，路由规则及召回范围仍只在主画布编辑。
      const toggles=await p.locator("#config-side input[type=checkbox]").evaluateAll(all=>all.map(input=>({
        name:input.getAttribute("aria-label")||input.labels[0]?.innerText,
        binding:input.matches("#preprocessor-choices .ag-preprocessor-choice > input, #agent-sources .ag-source-line .ag-preprocessor-choice > input")
      })));
      check(toggles.every(item=>item.binding&&item.name),"配置页有未识别的编排选项 "+JSON.stringify(toggles));
      check(await p.locator("#content-tags, #lib-tag-filter, .ag-flow, #config-side .edge-route-form").count()===0,"配置页仍有编排字段");
      await p.locator("#save-agent").click();await p.getByText("已保存配置并生成主工作流。").waitFor();
      const aid=new URL(p.url()).searchParams.get("agent"), a=await api("/agents/"+aid);
      check(a.config.libraries.includes(kb.id)&&a.config.tools.includes(srv.id+"/echo")&&a.config.flows.length===2,"绑定未持久化");
      const edit=await ctx.newPage();edit.setDefaultTimeout(10000);
      edit.on("pageerror",e=>errors.push(e.message));
      await edit.goto(root+"?workflow="+a.workflowId);
      const original=(await api("/workflows/"+a.workflowId)).graph;
      const businessNode=original.nodes.find(n=>n.type==="flowInput"&&n.config.origin.workflowId===workflow.id);
      const specialNode=original.nodes.find(n=>n.type==="flowInput"&&n.config.origin.workflowId===manual.id);
      const intent=original.edges.find(e=>e.to===businessNode.id&&e.route?.kind==="intent");
      const path=id=>edit.locator('#stage .edge-hit[data-edge="'+id+'"]');
      const close=async()=>{if(await edit.locator("#close-panel").isVisible())await edit.locator("#close-panel").click();};
      const clickCaption=async id=>{
        await close();
        const drawer=edit.locator("#stage .canvas-drawer");
        if(!await drawer.evaluate(el=>el.open))await drawer.locator("summary").click();
        await drawer.getByRole("tab",{name:"画布操作"}).click();await drawer.locator('[data-cmd=fit]').click();
        await drawer.locator("summary").click();
        const points=await path(id).evaluate(path=>{
          const text=path.parentNode.querySelector("textPath"),matrix=text.getScreenCTM(),points=[];
          for(let i=0;i<text.getNumberOfChars();i++){
            const rect=text.getExtentOfChar(i),pt=new DOMPoint(rect.x+rect.width/2,rect.y+rect.height/2).matrixTransform(matrix);
            if(document.elementFromPoint(pt.x,pt.y)?.closest(".wire-group")===path.parentNode)points.push({x:pt.x,y:pt.y});
          }
          return points;
        });
        check(points.length,"路由标签未接收点击 "+id+" @"+width);
        const pt=points[0];await edit.mouse.click(pt.x,pt.y);
        await edit.locator("#inspector .edge-route-form").waitFor();
      };
      await clickCaption(intent.id);
      const form=edit.locator("#inspector .edge-route-form");
      await form.getByLabel("意图标识").fill("refund");await form.getByLabel("意图说明或示例问法").fill("客户查询退款");
      await form.getByText("应用连线配置").click();
      await edit.getByRole("button",{name:"添加规则边",exact:true}).click();
      await edit.getByLabel("目标节点",{exact:true}).selectOption(specialNode.id);
      await form.getByLabel("比较值",{exact:true}).fill("复核");await form.getByLabel("同类优先级",{exact:false}).fill("2");
      await form.getByRole("button",{name:"添加到画布"}).click();
      await edit.locator("#save-definition").click();await edit.waitForFunction(()=>document.querySelector("#save-state").textContent.includes("已保存"));
      const changed=(await api("/workflows/"+a.workflowId)).graph;
      const changedRule=changed.edges.find(e=>e.route?.kind==="rule"&&e.route.priority===2&&e.to===specialNode.id);
      check(changedRule&&changed.edges.find(e=>e.id===intent.id).route.intent==="refund","画布条件没有保存");
      await edit.reload();await path(changedRule.id).waitFor({state:"attached"});await close();
      await path(changedRule.id).focus();await edit.keyboard.press("Enter");
      check(await form.getByLabel("比较值",{exact:true}).inputValue()==="复核","键盘选择或重载失败");
      await close();await edit.goto(root+"?workflow="+a.workflowId+"&node=recall");
      await edit.getByLabel("召回内容标签",{exact:true}).fill("退款");await edit.getByRole("button",{name:"应用召回范围"}).click();
      await edit.locator("#save-definition").click();await edit.waitForFunction(()=>document.querySelector("#save-state").textContent.includes("已保存"));
      // 修改 Agent 人设后，画布中编辑的连线和召回条件应继续参与新会话。
      await p.locator("#ag-persona").fill("引用已绑定资料。");await p.locator("#save-agent").click();await p.getByText("已保存配置并生成主工作流。").waitFor();
      await p.reload();await p.getByRole("button",{name:"删除"+specialName+"绑定",exact:true}).waitFor();
      const oldSession=new URL(p.url()).searchParams.get("session");await p.locator("#new-session").click();await p.waitForFunction(old=>new URL(location.href).searchParams.get("session")!==old,oldSession);await p.getByText("您好，开始退款调试。",{exact:true}).waitFor();
      let href,r,d;
      for(const [message,kind] of [["退款需要复核","rule"],["查询退款","intent"]]){
        await p.locator("#chat-input").fill(message);
        const accepted=p.waitForResponse(res=>res.request().method()==="POST"&&res.url().endsWith("/turns"));
        await p.locator("#send-turn").click();const response=await accepted;check(response.ok(),"提交失败 "+await response.text());r=(await response.json()).runId;
        const trace=p.locator(".ag-trace").filter({has:p.locator('a[href*="'+r+'"]')});
        await trace.locator("summary").filter({hasText:"生成完成"}).waitFor({timeout:45000});await trace.locator("summary").click();
        href=await trace.getByRole("link",{name:/^查看请求 /}).getAttribute("href");d=await api("/runs/"+r+"/nodes/join");
        check(d.routing.kind===kind,"实际选边错误 "+d.routing.kind);
        const snap=await api("/runs/"+r);check(snap.graph.nodes.find(n=>n.id==="recall").config.contentTags.includes("退款"),"标签未保留");
        const call=await api("/runs/"+r+"/nodes/intent");
        check(call.modelCall.request.messages[0].content.includes('"id":"refund"'),"实际意图提示词未更新");
      }
      check((await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)),"Agent 页面横向溢出");
      await p.goto(new URL(href,root).href+"&nodeId=join");await p.getByText("连线路由决策",{exact:true}).waitFor();await p.locator("#replay-reset").click();await p.locator("#replay-next").click();
      check(!errors.length,"页面异常 "+errors.join("；"));
      report.push({width,height,theme,agent:a.id,routes:["rule","intent"],bindingOptions:toggles.map(item=>item.name),resourceEdits:3,sessionDraftAndFocus:true,taggedTable:true,session:true,edgeEdited:true,log:true,replay:true,errors});
    } finally {await ctx.close();}
  }
  return report;
}
