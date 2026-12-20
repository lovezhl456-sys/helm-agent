async page=>{
  // 用浏览器拦截的测试数据复现故障与长列表。任何非读取请求都不得到达真实服务。
  const root=new URL("/practice/model-ui/",page.url());
  if(root.hostname!=="127.0.0.1")throw Error("请使用本地 Helm 页面");
  const $=s=>page.locator(s),check=(ok,why)=>{if(!ok)throw Error(why);};
  const attempts=[],errors=[],positions=[];
  const onError=e=>errors.push(e.message);
  const ids=i=>"df95abc0-0110-4000-9001-"+String(i).padStart(12,"0");
  const mock=async route=>{
    const request=route.request(),url=new URL(request.url()),path=url.pathname.replace("/api/model-ui/v1","");
    if(request.method()!=="GET"||url.origin!==root.origin){
      attempts.push(request.method()+" "+path);
      return route.abort();
    }
    if(!url.pathname.startsWith("/api/model-ui/v1/"))return route.fallback();
    if(fail===path){
      fail="";
      return route.fulfill({status:503,json:{error:{message:"模拟读取失败"}}});
    }
    const json=body=>route.fulfill({json:body});
    if(path==="/health")return json({models:[],capabilities:{}});
    if(path==="/functions/runtime")return json({available:true,python:"3.12",packages:{numpy:"2",pandas:"2"},timeoutSeconds:8});
    if(path==="/functions")return json({items:[]});
    if(path==="/knowledge-bases")return json({items:[{id:ids(1),name:"知识示例",tags:[],chunkCount:1}]});
    if(path==="/knowledge-bases/"+ids(1))return json({id:ids(1),revision:1,name:"知识示例",tags:[],chunkCount:1,
      chunks:[{id:ids(2),revision:1,active:true,kind:"faq",title:"已保存问题",text:"已保存答案",tags:[]}]});
    if(path==="/http-apis"||path==="/mcp/servers"){
      const items=Array.from({length:78},(_,i)=>({
        id:ids(i+1),name:"示例 "+(i+1)+" · <页面> & 验收",revision:1,method:"GET",auth:{mode:"none"},
        url:"https://example.invalid/"+i,endpoint:"https://example.invalid/mcp/"+i,
        inputs:[{name:"sample",type:"string",in:"query",target:"sample"}],outputs:[],
        tools:[{name:"sample",description:"工具",inputSchema:{type:"object"}}]
      }));
      return json({items});
    }
    throw Error("未模拟读取 "+path);
  };
  const visible=el=>el.evaluate(e=>{
    const r=e.getBoundingClientRect();
    return r.top>=0&&r.bottom<=innerHeight&&e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
  });
  const focused=el=>el.evaluate(e=>document.activeElement===e);
  async function confirm(action,expected,accept=false){
    const dialog=page.waitForEvent("dialog",{timeout:3000}).then(async d=>{
      const type=d.type();
      await (accept?d.accept():d.dismiss());
      check(type===expected,"确认类型不匹配 "+type);
    });
    await Promise.all([dialog,action()]);
  }
  let fail="";
  page.on("pageerror",onError);
  await page.route("**/*",mock);
  try{
    for(const [module,path,list,search,name,detach,reset,add,input,remove] of [
      ["apis","/http-apis","#api-list","#api-search","#api-name","#api-detached","#api-show-all","#api-add-in","#api-inputs .api-field:last-child input[data-field=name]","#api-inputs .api-field:last-child button"],
      ["mcp","/mcp/servers","#servers","#server-search","#server-name","#server-detached","#server-show-all","#add-tool","#definitions details:last-child input[data-key=name]","#definitions details:last-child button"]
    ]){
      fail=path;
      await page.goto(new URL(module+".html",root).href);
      const retry=$(list+" button").filter({hasText:"重试"});
      await retry.waitFor();
      await $(search).fill("示例");
      check(await visible(retry),"读取失败被误报为空");
      await retry.click();
      const rows=$(list+" .server-item");
      await rows.nth(77).waitFor({state:"attached"});
      await $(search).fill("");
      for(const index of [0,39,77]){
        const row=rows.nth(index);
        if(index===39)await row.press("Enter");else await row.click();
        const title=await row.locator("strong").innerText();
        check(await $(name).inputValue()===title&&await visible(row)&&await visible($(name))&&await visible($(search)),module+" 第 "+(index+1)+" 项未同屏");
        const p=await row.boundingBox();
        positions.push({module,index:index+1,y:Math.round(p.y),pageY:await page.evaluate(()=>scrollY)});
      }
      await $(search).fill("没有匹配的名字");
      check(await $(detach).isVisible()&&await rows.count()===0,"缺少编辑对象说明");
      await $(reset).click();
      check(await $(detach).isHidden()&&await visible(rows.last()),"清空筛选未回到已选项");
      await $(add).click();
      check(await focused($(input))&&await visible($(input)),module+" 新增字段不在焦点或视野内");
      await $(remove).click();
      check(await page.evaluate(()=>document.activeElement!==document.body),"移除后焦点丢失");
      await $(name).fill("暂存中的文字");
      await confirm(()=>$(module==="apis"?"#api-new":"#new-server").click(),"confirm");
      check(await $(name).inputValue()==="暂存中的文字","取消切换后草稿丢失");
      await confirm(()=>$(".helm-nav .hn-group>a").first().click({noWaitAfter:true}),"beforeunload");
      check(await $(name).inputValue()==="暂存中的文字","取消离开后草稿丢失");
      await confirm(()=>$(module==="apis"?"#api-new":"#new-server").click(),"confirm",true);
    }
    fail="/functions/runtime";
    await page.goto(new URL("functions.html",root).href);
    await $("#fn-list button").filter({hasText:"重试"}).click();
    await $("#runtime").filter({hasText:"Python"}).waitFor();
    check(await $("#fn-name").isEnabled(),"重试读取函数未恢复可编辑状态");
    await page.goto(new URL("knowledge.html",root).href);
    await $("#new-faq").click();await $("#kb-question").fill("填写问题");await $("#kb-answer").fill("填写答案");
    for(const action of [()=>page.keyboard.press("Escape"),()=>$("#close-dialog").click(),()=>$("#cancel-dialog").click()]){
      await confirm(action,"confirm");
      check(await $("#kb-dialog").isVisible()&&await $("#kb-answer").inputValue()==="填写答案","取消放弃后 FAQ 丢失");
    }
    await confirm(()=>page.keyboard.press("Escape"),"confirm",true);
    await $("#kb-dialog").waitFor({state:"hidden"});
    check(await focused($("#new-faq")),"关闭 FAQ 后焦点未返回");
    fail="/knowledge-bases/"+ids(1);
    await $("#chunk-filter").fill("不命中");
    await $("#kb-notice").filter({hasText:"上次结果"}).waitFor();
    check(await $("#chunks").evaluate(e=>e.inert),"过期切片仍能操作");
    await $("#kb-notice button").click();
    await $("#chunks").filter({hasText:"没有匹配"}).waitFor();
    check(await $("#chunks").evaluate(e=>!e.inert),"重试后未解除只读状态");
    check(!attempts.length&&!errors.length,JSON.stringify({attempts,errors}));
    return {positions,attempts,errors};
  }finally{await page.unroute("**/*",mock);page.off("pageerror",onError);}
}
