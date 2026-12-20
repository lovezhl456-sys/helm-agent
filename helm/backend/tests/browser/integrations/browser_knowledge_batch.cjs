async page=>{
  const origin=new URL(page.url()).origin,base=origin+"/practice/model-ui/",api=origin+"/api/model-ui/v1";
  const check=(ok,message)=>{if(!ok)throw Error(message);};
  check(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin)&&!/:8080$|:8794$/.test(origin),"只允许隔离服务");
  const meta=await (await page.request.get(origin+"/fixture/quality")).json();
  check(meta.fixture==="knowledge-protected-011","需要专用临时知识库");
  const $=s=>page.locator(s), responses=[], errors=[],reports=[];
  async function cancelEdit(field){
    const before=await $(field).inputValue();
    for(const leave of [false,true]){
      const prompt=page.waitForEvent("dialog").then(async dialog=>{
        check(dialog.type()==="confirm","丢弃编辑前未确认");
        await (leave?dialog.accept():dialog.dismiss());
      });
      await Promise.all([prompt,$("#cancel-dialog").click()]);
      if(!leave)check(await $("#kb-dialog").isVisible()&&await $(field).inputValue()===before,"取消放弃时草稿丢失");
    }
    await $("#kb-dialog").waitFor({state:"hidden"});
  }
  page.setDefaultTimeout(6000);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",res=>{if(res.status()>=400)responses.push([res.status(),new URL(res.url()).pathname]);});
  page.on("console",m=>{if(m.type()==="error"&&!m.text().includes("Failed to load resource"))errors.push(m.text());});
  const path="/knowledge-bases/"+meta.libraryId;
  const read=async path=>{const r=await page.request.get(api+path);check(r.ok(),path+" "+r.status());return r.json();};
  const kb=base+"knowledge.html?library="+meta.libraryId;
  const fit=async()=>check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&
    [...document.querySelectorAll("dialog[open]")].every(d=>d.scrollWidth<=d.clientWidth+1)),"出现横向溢出");
  await page.setViewportSize({width:1366,height:768});
  await page.goto(kb);
  await $("#kb-guard").getByText("2 个发布版本",{exact:false}).waitFor();
  await fit();
  await $("#search-tab").click();
  await $("#test-query").fill("门店怎样换货");
  await $("#test-query").press("Enter");
  const faq=$(".kb-hit").filter({hasText:"联系门店"}).first();
  await faq.locator("button").click();
  await $("#kb-answer").fill("先与商家确认");
  await $("#apply-dialog").click();
  await $(".kb-compare").waitFor();
  check((await $(".kb-compare").innerText()).includes("联系门店"),"必须显示旧答案");
  await fit();
  await $("#kb-answer").fill("更正答案");
  check(!await $(".kb-compare").count()&&await $("#apply-dialog").isVisible(),"内容变化后应恢复可编辑");
  await cancelEdit("#kb-answer");
  await $("#chunks-tab").click();
  await $('[data-chunk-id="'+meta.chunkId+'"]').first().click();
  await $("#kb-text").fill("修改正文");
  await $("#apply-dialog").click();
  await $(".kb-compare").waitFor();
  await cancelEdit("#kb-text");
  reports.push("FAQ 与单行预览保留草稿，取消不写");
  await $(".theme-button").click();
  await $("#import-table").click();
  async function load(text){
    await $("#kb-file").setInputFiles({name:"换货政策.csv",mimeType:"text/csv",buffer:Buffer.from("编号,问题,答案\n"+text)});
    await $("#kb-identity").waitFor();
    await $("#kb-identity").selectOption("编号");
    await $("#kb-replace").check();
  }
  await load("C,门店换货,任意门店\nC,尺码问题,新答复\n");
  await $("#apply-dialog").click();
  await $("#dialog-error").filter({hasText:/重复|唯一/}).waitFor();
  await load("C,门店换货,任意门店\nA,尺码问题,新答复\n");
  await $("#apply-dialog").click();
  await $(".kb-diff summary").click();
  check(await $(".kb-diff .kb-compare").count()===3,"逐行对照齐全");
  check((await $(".kb-diff").innerText()).includes("换货"),"需要保留标签信息");
  await fit();
  await $("#apply-dialog").click();
  await $("#dialog-error").filter({hasText:"请确认重新启用"}).waitFor();
  await $("#kb-reactivate").check();
  await $("#apply-dialog").click();
  const repair=$("#dialog-error a").filter({hasText:"查看修复任务"});
  await repair.waitFor();
  check(await $("#apply-dialog").isHidden(),"完成后不可重复提交");
  reports.push("重复身份冲突更正、重新启用确认、整批转候选");
  const link=new URL(await repair.getAttribute("href"),kb);
  const repairId=link.searchParams.get("repairId");
  await $("#cancel-dialog").click();
  await page.setViewportSize({width:1920,height:1080});
  const wait=async(fn,pred)=>{const t=Date.now();for(;;){
    const value=await fn();if(pred(value))return value;
    if(Date.now()-t>40000)throw Error(JSON.stringify(value).slice(0,700));
    await new Promise(resolve=>setTimeout(resolve,300));
  }};
  const job=await wait(()=>read("/quality/repairs/"+repairId),d=>d.status==="completed");
  const change=job.knowledgeChangeId;
  await wait(()=>read("/quality/knowledge-changes/"+change+"/impact"),d=>d.canPublish);
  check((await read(path+"/chunks")).revision===4,"批准前不能改变库");
  await page.goto(link.href);
  await page.getByText("知识影响与发布",{exact:true}).first().click();
  await page.getByText("逐行变更 · 3",{exact:true}).click();
  await fit();
  await page.getByRole("button",{name:"统一发布",exact:true}).click();
  await $("#q-fields textarea").fill("隔离验收核对两引用方与三处变更");
  await $("#q-submit").click();
  await wait(()=>read(path+"/chunks"),d=>d.revision===5);
  reports.push("核对两个实际版本并统一批准");
  await page.goto(kb+"&chunk="+meta.chunkId+"&chunkRevision=1");
  await $("#kb-dialog .kb-note").filter({hasText:"来源已更新"}).waitFor();
  check((await $("#kb-text").inputValue()).includes("新答复"),"按保留的切片 ID 读回");
  await page.goto(kb+"&chunk="+meta.removed+"&chunkRevision=1");
  await $("#kb-notice").filter({hasText:/删除|不存在|不可用/}).waitFor();
  check(await $("#kb-dialog").isHidden(),"已删来源不得跳到同名切片");
  reports.push("按原版本与原身份回跳，删除后不串行");
  const unexpected=responses.filter(([status,p])=>!(
      (status===409&&p.startsWith(api.split(origin)[1]+path+"/chunks/"))||
      (status===400&&p.endsWith(path+"/import-preview"))||
      (status===404&&p.endsWith(path+"/chunks/"+meta.removed))));
  check(!unexpected.length&&!errors.length,JSON.stringify({unexpected,errors}));
  return {reports,responses,errors};
}
