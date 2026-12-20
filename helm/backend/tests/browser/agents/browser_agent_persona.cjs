// 使用隔离数据库和模型替身，检查全部编辑入口以及发出的实际系统消息。
async page=>{
  const origin=new URL(page.url()).origin,web=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1",report=[];
  if(!(await page.request.get(origin+"/fixture/refund")).ok())throw Error("请使用隔离浏览器验收服务");
  const check=(value,message)=>{if(!value)throw Error(message);};
  for(const [width,theme] of [[1440,"light"],[375,"dark"]]){
    const ctx=await page.context().browser().newContext({viewport:{width,height:900},colorScheme:theme,hasTouch:width===375,isMobile:width===375});
    const p=await ctx.newPage(),errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    p.on("response",r=>{if(r.url().startsWith(web)&&r.status()>=400)errors.push(r.status()+" "+r.url());});
    const call=async(method,path,data,expect)=>{
      const r=await p.request.fetch(api+path,{method,headers:{Origin:origin},data});
      if(expect? r.status()!==expect : !r.ok())throw Error(path+" "+r.status()+" "+await r.text());
      return r.json();
    };
    try{
      const old="原来的人设。\n第二行保留。", id=crypto.randomUUID(), ap="/agents/"+id;
      await call("POST","/agents",{id,config:{name:"培训助手 "+width,persona:old}});
      await p.goto(web+"agents.html?agent="+id);
      const save=async()=>{
        const response=p.waitForResponse(r=>r.url().endsWith(ap)&&r.request().method()==="PUT");
        await p.locator("#save-agent").click();check((await response).ok(),"保存失败");
        await p.getByText("已保存配置并生成主工作流。",{exact:true}).waitFor();
      };
      await p.waitForFunction(v=>document.querySelector("#ag-persona").value===v,old);
      await p.locator("#ag-opening").fill("开始练习");await save();
      const legacy=(await call("GET",ap)).config;
      check(legacy.persona===old&&!legacy.personaModules,"保存开场白改变了原人设");

      const full=p.locator("#persona-fullscreen");
      await p.getByRole("button",{name:"全屏编辑"}).click();
      const bounds=await full.boundingBox();check(bounds&&bounds.x===0&&bounds.y===0&&bounds.width>=width-1&&bounds.height>=899,"没有铺满视口");
      await p.getByRole("button",{name:"选择模板",exact:true}).click();await p.locator("#persona-template-list").selectOption("培训教练");
      await p.locator("#persona-template-cancel").click();check(await full.locator("#ag-persona").inputValue()===old,"取消模板误改了正文");
      await p.getByRole("button",{name:"选择模板",exact:true}).click();await p.locator("#persona-template-apply").click();
      check(await full.getByLabel("人设名称",{exact:true}).inputValue()==="培训教练","模板没有填入模块");
      await full.getByLabel("职责与服务场景",{exact:true}).fill("第一步：解释退款政策。\n第二步：出一道练习题。");
      await full.getByLabel("技能与工作流",{exact:true}).fill("停用的内部草稿");
      await full.getByRole("button",{name:"技能与工作流",exact:true}).click();
      await full.getByLabel("语言风格",{exact:true}).fill("用师生对话的口吻。");
      check((await p.screenshot()).length>0,"页面未渲染");
      if(width===1440)await p.keyboard.press("Escape");else await full.getByRole("button",{name:"退出全屏"}).click();
      await full.waitFor({state:"hidden"});await save();await p.reload();
      await p.waitForFunction(()=>document.querySelector("#persona-field-name").value==="培训教练");
      const cfg=(await call("GET",ap)).config;
      check(!cfg.personaModules.skills.enabled&&cfg.personaModules.skills.text==="停用的内部草稿"&&!cfg.persona.includes("内部草稿"),"停用模块保存异常");
      const skill=p.getByRole("button",{name:"技能与工作流",exact:true});await skill.click();
      check(await p.getByLabel("技能与工作流",{exact:true}).inputValue()==="停用的内部草稿","重新启用丢失正文");
      await skill.click();await save();
      check(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"编辑器横向溢出");
      await p.locator("#persona-editor").scrollIntoViewIfNeeded();check((await p.screenshot()).length>0,"页面未渲染");
      if(width===375)await p.locator("#tab-chat").click();
      await p.locator("#chat-input").fill("请出一道练习题");
      const accepted=p.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/turns"));
      await p.locator("#send-turn").click();const rid=(await (await accepted).json()).runId;
      await p.locator(".ag-trace summary").filter({hasText:"生成完成"}).waitFor({timeout:45000});
      const system=(await call("GET","/runs/"+rid+"/nodes/answer")).modelCall.request.messages[0].content;
      check(system.includes(cfg.persona)&&system.includes("用师生对话的口吻。")&&!system.includes("停用的内部草稿"),"发出的系统提示词不符");
      if(width===1440){
        const large=p.locator("#ag-persona");
        await large.fill("一".repeat(20001));await p.locator("#save-agent").click();
        check((await p.locator("#persona-error").innerText()).includes("超出"),"编辑器未提示超限");
        check((await call("GET",ap)).config.persona===cfg.persona,"超限草稿覆盖已保存正文");
        const state=await call("GET",ap),mods=structuredClone(state.config.personaModules);
        for(const field of Object.values(mods))field.text="";
        mods.role.text="🌱".repeat(20000);
        const payload={...state.config,personaModules:mods};delete payload.persona;
        const max=await call("PUT",ap,{revision:state.revision,config:payload});
        const sid=new URL(p.url()).searchParams.get("session");
        const tail=await call("POST",ap+"/sessions/"+sid+"/turns",{id:crypto.randomUUID(),message:"检查边界"});
        const deadline=Date.now()+20000;
        let final;
        do{
          final=await call("GET","/runs/"+tail.runId);
          if(["failed","cancelled","succeeded"].includes(final.run.status))break;
          await p.waitForTimeout(150);
        }while(Date.now()<deadline);
        check(final.run.status==="succeeded","20,000 字运行失败："+JSON.stringify(final.error));
        const detail=await call("GET","/runs/"+tail.runId+"/nodes/answer");
        check(detail.modelCall?.request,"缺少 20,000 字运行回执 "+tail.runId);
        const longSystem=detail.modelCall.request.messages[0].content;
        check(longSystem.includes(mods.role.text),"20,000 字正文未完整送达");
        mods.role.text+="一";await call("PUT",ap,{revision:max.revision,config:payload},400);
        check((await call("GET",ap)).revision===max.revision,"超长修改污染修订");
        const flat=await call("PUT",ap,{revision:max.revision,config:{...max.config,persona:"旧客户端的新文本"}});
        check(flat.config.persona==="旧客户端的新文本"&&!flat.config.personaModules,"旧客户端保存了过期模块");
      }
      check(!errors.length,errors.join(" / "));report.push({width,theme,legacy:true,fullscreen:true,templates:true,reload:true,systemMessage:true});
    }finally{await ctx.close();}
  }
  return report;
}
