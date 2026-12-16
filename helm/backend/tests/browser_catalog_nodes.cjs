async page=>{
  // 在 browser_fixture.py --agent 的独立临时库，通过真实 HTTP 创建测试数据。
  const base=new URL(page.url()).origin,root=base+"/practice/model-ui/";
  const check=(ok,message)=>{if(!ok)throw Error(message);};
  check(/^http:\/\/127\.0\.0\.1:\d+$/.test(base)&&!/:8080$|:8794$/.test(base),"只允许隔离站点");
  const fixture=await page.request.get(base+"/fixture/refund");
  check(fixture.ok()&&fixture.headers()["content-type"].includes("application/json"),"需要隔离验收服务");
  const service=base+"/api/model-ui/v1";
  const api=async(path,method="GET",data)=>{
    const r=await page.request.fetch(service+path,{method,data,headers:{Origin:base,"Idempotency-Key":crypto.randomUUID()}});
    if(!r.ok())throw Error(path+" "+r.status()+" "+await r.text());return r.json();
  };
  check((await api("/health")).capabilities?.catalog,"目录未启用");
  const suffix=crypto.randomUUID().slice(-8), report=[],errors=[], full=[];
  const books=[];
  for(let i=1;i<=22;i++)books.push(await api("/knowledge-bases","POST",{name:"绘图"+String(i).padStart(2,"0")+suffix,tags:[i===22?"门店":"网店"]}));
  const a=books[21],b=books[0];
  const scene=name=>api("/catalog/knowledge/scenes","POST",{name:name+suffix});
  const s1=await scene("退货"),s2=await scene("换货");
  for(const [lib,scenes] of [[a,[s1.id,s2.id]],[b,[s2.id]]])
    await api("/catalog/knowledge/items/"+lib.id+"/scenes","PUT",{scenes,expected:[]});
  const category=await api("/catalog/knowledge/categories","POST",{name:"零售"+suffix});
  await api("/catalog/knowledge/assign","POST",{items:[{id:a.id,expected:""}],categoryId:category.id});
  const id=crypto.randomUUID(),fnPath="/functions/"+id;
  const draft=v=>({name:"退款合计"+suffix,code:"def main(inputs): return {'amount':"+v+"}",
    inputSchema:{type:"object",properties:{value:{type:"string"}},required:[]},
    outputSchema:{type:"object",properties:{amount:{type:"integer"}},required:["amount"]}});
  const draftOnly=await api("/functions","POST",{id:crypto.randomUUID(),draft:{...draft(1),name:"未发布"+suffix}});
  const fn=await api("/functions","POST",{id,draft:draft(1)});
  const first=await api(fnPath+"/publish","POST",{revision:fn.revision});
  const second=await api(fnPath,"PUT",{revision:first.revision,draft:draft(2)});
  await api(fnPath+"/publish","POST",{revision:second.revision});
  const create=(name,nodes=[])=>{
    const all=[["start","start",{}],...nodes,["end","end",{template:"完成"}]];
    return api("/workflows","POST",{graph:{version:1,name:name+suffix,
      nodes:all.map(([id,type,config],i)=>({id,type,config,x:i*235,y:100,name:id})),
      edges:all.slice(1).map(([to],i)=>({id:"e"+i,from:all[i][0],port:"next",to}))}});
  };
  const target=await create("售后"),graph=await create("资源引用",[
    ["kb","knowledge",{libraryId:a.id,query:"{{question}}",topK:"3",contentTags:["退货"]}],
    ["fn","function",{functionId:id,functionVersion:"1",bindings:{value:{source:"literal",value:"保留"}}}],
    ["slot","flowSlot",{workflowId:target.id,inputTemplate:"{{question}}" }],
    ["pool","recall",{libraries:[a.id],contentTags:["换货"],topK:"3",query:"{{question}}"}]
  ]);
  page.setDefaultTimeout(4600);
  page.on("pageerror",e=>errors.push(e.message));
  page.on("response",r=>{
    if(r.url().startsWith(base)&&r.status()>=400)errors.push(r.status()+" "+r.url());
    if(["/functions","/knowledge-bases"].some(path=>r.url()===service+path))full.push(r.url());
  });
  const panel=page.locator("#inspector .asset-picker");
  const combo=name=>page.getByRole("combobox",{name,exact:true});
  const option=(name,value)=>combo(name).locator('option[value="'+value+'"]');
  const button=name=>page.getByRole("button",{name,exact:true});
  const open=async node=>{
    await page.goto(root+"?workflow="+graph.id+"&node="+node);
    await panel.locator(".asset-controls .field-help").filter({hasText:/共|没有/}).waitFor();
    check(!await panel.evaluate(el=>el.scrollWidth>el.clientWidth+2),"选择器溢出 "+node);
  };
  const search=async(name,value)=>{
    const input=page.getByRole("searchbox",{name,exact:true});
    await input.fill(value);await input.press("Enter");
    await panel.locator("select:enabled").last().waitFor();
  };
  const count=async n=>panel.getByText(new RegExp("共 "+n+" 项")).waitFor();
  const selected=async name=>panel.locator(".asset-selected-row a").filter({hasText:name}).waitFor();
  for(const [width,height] of [[1280,800],[1920,1080]])for(const colorScheme of ["light","dark"]){
    await page.setViewportSize({width,height});await page.emulateMedia({colorScheme});
    await open("kb");await selected(a.name);
    const start=Date.now();
    await search("搜索知识库",suffix);await count(22);
    await panel.getByRole("button",{name:"下一页"}).click();
    await panel.getByText(/2 \/ 2 页/).waitFor();
    const ms=Date.now()-start;
    await search("搜索知识库"," "+b.id.toUpperCase()+" ");await count(1);
    await option("选择知识库",b.id).waitFor({state:"attached"});await selected(a.name);
    await button("清除筛选").click();
    await panel.locator("summary").click();
    await combo("知识库场景").selectOption(s1.id);await count(1);
    await combo("知识库场景").selectOption(s2.id);await count(2);
    await search("按库标签筛选","门店");await count(1);
    await search("搜索知识库分类",category.name);await combo("知识库分类").selectOption(category.id);
    await panel.locator("select[aria-label=选择知识库]:enabled").waitFor();await count(1);
    check(await page.getByLabel("召回内容标签",{exact:true}).inputValue()==="退货","管理场景改变召回范围");
    await open("fn");await selected(fn.name);
    await search("搜索函数",draftOnly.name);await panel.getByText("没有匹配项").waitFor();await selected(fn.name);
    check(await combo("执行版本").inputValue()==="1","筛选升级了固定版本");
    await search("搜索函数",id);await count(1);await option("选择函数",id).waitFor({state:"attached"});
    await open("slot");await selected(target.name);await panel.locator("summary").click();
    await combo("工作流类型").selectOption("ordinary");await search("搜索业务工作流",target.id);await count(1);
    await combo("工作流类型").selectOption("agent");await panel.getByText("没有匹配项").waitFor();await selected(target.name);
    report.push({width,colorScheme,searchAndNextMs:ms});
  }
  const before=await api("/workflows/"+graph.id);
  check(before.revision===graph.revision,"浏览候选意外修改工作流");
  await open("pool");await selected(a.name);await search("搜索知识库",b.id);await count(1);
  await combo("知识库（可多选）").selectOption(b.id);await selected(b.name);
  await button("应用召回范围").click();await page.locator("#save-definition").click();
  await page.locator("#save-state").filter({hasText:"已保存"}).waitFor();
  await page.reload();await selected(a.name);await selected(b.name);
  const saved=(await api("/workflows/"+graph.id)).graph.nodes;
  const cfg=id=>saved.find(n=>n.id===id).config;
  check(cfg("fn").functionVersion==="1"&&cfg("fn").bindings.value.value==="保留","固定版本或入参丢失");
  check(cfg("kb").libraryId===a.id&&cfg("kb").contentTags.join()==="退货","选库筛选改变绑定");
  check(cfg("pool").libraries.join()===[a.id,b.id].join()&&cfg("pool").contentTags.join()==="换货","多库绑定未保留");
  check(cfg("slot").workflowId===target.id,"工作流绑定丢失");
  check(!errors.length&&!full.length,"浏览器错误或全目录请求 "+JSON.stringify({errors,full}));
  return {report,errors,full,persisted:true};
}
