(()=>{
  const {el,action}=WorkspaceUI,$=id=>document.getElementById("model-"+id);
  let data;
  function draw(){
    if(!data)return;
    const q=$("search").value.trim().toLowerCase(),rows=(data.models||[]).filter(m=>m.id.toLowerCase().includes(q));
    $("rows").replaceChildren(...rows.map(m=>{
      const row=el("div","ri-model"),name=el("strong","",m.id);
      row.append(name,el("span","ri-tag",m.configured?(m.id===data.defaultModel?"已配置 · 默认":"已配置"):"未配置密钥"),
        el("span","",m.reasoningEfforts?.length?"推理强度　"+m.reasoningEfforts.join(" / "):"推理强度使用模型默认值"),
        el("span","",m.fastSupported?"可用 Fast":"标准模式"),el("span","ri-model-action"));
      ResourceImpact.mount(row.lastElementChild,"models",m.id);
      return row;
    }));
    $("info").textContent=data?.modelConfigError||(!rows.length?(q?"没有匹配的模型。":"未读取到可用的模型定义。"):"共 "+rows.length+" 个模型");
    if(!rows.length&&q)$("info").append(action("清除筛选","ws-link",()=>{$("search").value="";draw();$("search").focus();}));
  }
  async function load(){
    if($("refresh").disabled)return;
    data=null;$("refresh").disabled=true;
    $("rows").replaceChildren();$("info").textContent="正在核对模型配置…";
    try{data=await ModelUIRequest("/health");draw();}
    catch(e){
      data=null;
      $("info").replaceChildren(el("span","ws-error","模型读取失败。"+e.message),
        action("重新查询","ws-link",()=>{$("search").focus();load();}));
    }finally{$("refresh").disabled=false;}
  }
  $("refresh").onclick=load;$("search").oninput=draw;load();
})();
