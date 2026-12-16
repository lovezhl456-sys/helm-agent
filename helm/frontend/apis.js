(function(){
  "use strict";
  const $=id=>document.getElementById(id);
  const ui=window.WorkspaceUI;
  const request=window.ModelUIRequest;
  const access=ResourceForms.permissions("apis");
  const types=["string","integer","number","boolean","object","array"];
  const labels={string:"文本",integer:"整数",number:"数值",boolean:"布尔值",object:"对象",array:"数组",path:"路径",query:"查询",header:"请求头",body:"JSON 请求体"};
  const send=(path,method,body)=>request("/http-apis"+path,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  let items=[],asset=null,draftId=crypto.randomUUID(),dirty=false,busy=false,choices=[];
  let sampleEdited=false,listError=null;
  const list=$("api-list"),search=$("api-search");
  window.addEventListener("beforeunload",event=>{
    if(dirty){event.preventDefault();event.returnValue=true;}
  });
  const debugWindow=connectAssetDebugDialog($("api-debug-dialog"),$("open-api-debug"),$("api-form"),$("api-example"),()=>{
    if(!sampleEdited)$("api-example").value=example(collect("api-inputs"));
    if(!busy)resetReceipt();
    const hint=$("api-call-risk");
    if(hint)hint.textContent=asset?asset.name+" · "+asset.method+" · r"+asset.revision+" · 将向已保存端点发出真实请求。"+(["GET","HEAD"].includes(asset.method)?"请使用测试数据。":"可能写入外部系统，请确认已获授权。"):"请先保存接口。";
    buttons();
  });
  function example(inputs){
    return JSON.stringify(Object.fromEntries(inputs.filter(f=>f.name).map(f=>[f.name,{string:"",boolean:false,integer:0,number:0,array:[],object:{}}[f.type]])),null,2);
  }
  function status(message,error=false){$("api-status").textContent=message;$("api-status").dataset.error=String(error);}
  function input(value,options){
    const n=document.createElement(options?"select":"input");
    if(options)for(const v of options)n.add(new Option(labels[v]||v,v));
    n.value=value;return n;
  }
  function labelled(title,control){const label=ui.el("label","",title);label.append(control);return label;}
  function focusField(control,block="nearest"){
    control.focus({preventScroll:true});
    control.scrollIntoView({block});
  }
  function field(output,data={}){
    const row=ui.el("div","api-field");const props={};
    function prop(key,title,value,options){const n=input(value,options);n.dataset.field=key;row.append(labelled(title,n));props[key]=n;}
    prop("name","字段名",data.name||"");
    prop("type","数据类型",data.type||"string",types);
    if(output)prop("path","响应路径",data.path||"");
    else{prop("in","参数位置",data.in||"query",["query","path","header","body"]);prop("target","接口参数名",data.target||"");}
    if(!output){
      // 仅跟随本次新建时的自动填充。已保存或用户手改的接口参数名不随字段重命名。
      let linked=!data.target;
      props.target.addEventListener("input",()=>{linked=!props.target.value.trim();});
      props.name.addEventListener("change",()=>{if(linked)props.target.value=props.name.value.trim();});
    }
    const check=document.createElement("input");check.type="checkbox";check.dataset.field="required";check.checked=data.required!==false;
    const label=labelled("必填",check);label.className="required-flag";row.append(label);
    const del=ui.action("移除","ws-link",()=>{
      const adjacent=row.nextElementSibling||row.previousElementSibling;
      row.remove();changed();
      focusField(adjacent?.querySelector('[data-field="name"]')||$(output?"api-add-out":"api-add-in"));
    });
    del.setAttribute("aria-label","移除字段");row.append(del);
    $(output?"api-outputs":"api-inputs").append(row);
    return props.name;
  }
  function collect(id){
    return Array.from($(id).children,row=>Object.fromEntries(Array.from(row.querySelectorAll("[data-field]"),n=>[n.dataset.field,n.type==="checkbox"?n.checked:n.value.trim()])));
  }
  function authView(){
    const auth=$("api-auth").value;
    $("api-header-wrap").hidden=auth!=="apiKey";$("api-secret-wrap").hidden=auth==="none";
    $("api-secret").placeholder=asset?.credentialConfigured?"保留现有凭据，或输入新值":"仅保存于服务端";
  }
  function changed(keepReceipt){dirty=true;status("");if(keepReceipt!==true)resetReceipt();buttons();}
  function buttons(){
    const edit=access.can("edit",asset?.id), debug=access.can("debug",asset?.id);
    $("api-fields").disabled=busy||!edit;$("api-new").disabled=busy||!access.can("edit");
    $("api-save").disabled=!!listError||list.hasAttribute("aria-busy");
    $("open-api-debug").disabled=!debug;
    $("api-pick").disabled=!edit;
    $("api-example").disabled=busy;
    $("api-send").disabled=busy||!asset||dirty||!debug;
    $("api-version").textContent=dirty?"有未保存修改":asset?"修订 "+asset.revision:"草稿";
    $("api-debug-context").textContent=($("api-name").value.trim()||"新建接口")+" · "+$("api-version").textContent;
    $("api-debug-hint").textContent=asset&&!dirty?asset.method+" "+asset.url+" · 将发送一次真实请求":"保存当前接口配置后，可向目标服务发送真实请求。";
  }
  function resetReceipt(){
    $("api-mapped").hidden=true;$("api-mapped-fields").replaceChildren();$("api-raw").hidden=true;$("api-raw").open=false;
    $("api-receipt").textContent="";$("api-debug-status").textContent="";$("api-response-fields").hidden=true;choices=[];
  }
  function showReceipt(receipt){
    const fields=$("api-mapped-fields");
    for(const [name,value] of Object.entries(receipt.mapped||{})){
      const text=typeof value==="string"&&value.length?value:JSON.stringify(value,null,2);
      fields.append(ui.el("dt","",name),ui.el("dd","",text));
    }
    $("api-mapped").hidden=!fields.childElementCount;
    $("api-receipt").textContent=JSON.stringify(receipt,null,2);
    $("api-raw").hidden=false;
  }
  async function loadList(){
    $("api-count").textContent="读取中…";
    list.setAttribute("aria-busy","true");
    buttons();
    list.replaceChildren();
    try{items=(await request("/http-apis")).items;listError=null;}
    catch(error){access.denied(error);listError=error;}
    list.removeAttribute("aria-busy");
    if(!listError&&!asset&&!access.can("edit")&&items.length)edit(items[0]);
    else {buttons();renderList();}
  }
  function renderList(){
    if(list.hasAttribute("aria-busy"))return;
    list.replaceChildren();
    if(listError){
      $("api-count").textContent="读取失败";
      const issue=ui.el("p","ws-muted",listError.message);
      issue.setAttribute("role","alert");
      list.append(issue,ui.action("重试读取接口","ws-link",()=>{search.focus();loadList();}));
      return;
    }
    const q=search.value.toLowerCase().trim();
    const visible=items.filter(d=>(d.name+" "+d.url).toLowerCase().includes(q));$("api-count").textContent=String(visible.length);
    $("api-detached").hidden=!asset||visible.some(d=>d.id===asset.id);
    for(const d of visible){
      const btn=ui.action("","server-item",()=>{
        if(busy)return;
        if(d.id!==asset?.id){
          if(!canLeave())return;
          edit(d);
        }
        if(access.can("edit",asset?.id))focusField($("api-name"));
        else list.querySelector("[aria-current]")?.focus();
      });
      if(asset?.id===d.id)btn.setAttribute("aria-current","true");
      btn.append(ui.el("strong","",d.name),ui.el("small","",d.method+" · 修订 "+d.revision),ui.el("small","",d.url));list.append(btn);
    }
    if(!visible.length)list.append(ui.el("p","ws-muted",q?"没有匹配的接口":"尚未配置接口"));
    list.querySelector("[aria-current]")?.scrollIntoView({block:"nearest"});
  }
  function canLeave(){return !dirty||confirm("当前编辑尚未保存，放弃这些修改？");}
  function edit(d){
    if(!d||d.id!==draftId){
      debugWindow.resetFocus();
      $("api-form").scrollTop=0;
    }
    ResourceImpact.mount($("api-heading"),"apis",d?.id);
    asset=d;draftId=d?.id||crypto.randomUUID();dirty=false;
    access.describe(d?.id);
    $("api-heading").textContent=d?.name||"新建接口";
    $("api-name").value=d?.name||"";$("api-url").value=d?.url||"";$("api-method").value=d?.method||"GET";$("api-timeout").value=d?.timeoutMs||8000;
    $("api-auth").value=d?.auth.mode||"none";$("api-auth-header").value=d?.auth.header||"X-API-Key";$("api-secret").value="";authView();
    $("api-inputs").replaceChildren();$("api-outputs").replaceChildren();
    (d?.inputs||[]).forEach(f=>field(false,f));(d?.outputs||[]).forEach(f=>field(true,f));
    $("api-archive").hidden=!d;status("");resetReceipt();
    const clash=d?.outputs?.find(f=>ui.apiOutputError(f.name));
    if(clash)status("旧出参 "+clash.name+" 仅可通过 apiResult."+clash.name+" 读取。编辑时请改名，保留响应路径并同步更新引用。",true);
    sampleEdited=false;$("api-example").value=example(d?.inputs||[]);
    buttons();renderList();
  }
  function definition(){
    const mode=$("api-auth").value;
    return {name:$("api-name").value.trim(),url:$("api-url").value.trim(),method:$("api-method").value,timeoutMs:Number($("api-timeout").value),
      auth:mode==="apiKey"?{mode,header:$("api-auth-header").value}:{mode}, inputs:collect("api-inputs"),outputs:collect("api-outputs")};
  }
  async function save(e){
    e.preventDefault();if(busy||!access.can("edit",asset?.id)||$("api-save").disabled)return;
    function reject(control,msg){status(msg,true);ResourceForms.mark(control,$("api-status"));}
    for(const [key,label] of [["api-name","接口名称"],["api-url","请求地址"]]){
      if(!$(key).value.trim())return reject($(key),"请输入"+label+"。");
    }
    for(const key of ["api-inputs","api-outputs"]){
      const names=new Set();
      for(const row of $(key).children){
        const field=name=>row.querySelector('[data-field="'+name+'"]');
        const name=field("name").value.trim();
        if(!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name))return reject(field("name"),"字段名请用字母或下划线开头，仅包含字母、数字和下划线。");
        if(names.has(name))return reject(field("name"),"字段名重复，请更换。");
        names.add(name);
        if(field("path")&&!field("path").value.trim())return reject(field("path"),"请填写响应路径，根路径用 $。");
        if(field("target")&&!field("target").value.trim())return reject(field("target"),"请填写接口参数名。");
      }
    }
    for(const name of $("api-outputs").querySelectorAll('[data-field="name"]')){
      const error=ui.apiOutputError(name.value.trim());
      if(error)return reject(name,error);
    }
    busy=true;buttons();
    try{
      const payload={definition:definition()};if(asset)payload.revision=asset.revision;else payload.id=draftId;
      if($("api-secret").value&&payload.definition.auth.mode!=="none")payload.secret=$("api-secret").value;
      if(asset&&!await ResourceImpact.change("apis",asset.id,payload.definition.url!==asset.url?"更换端点":"更新接口定义"))return;
      const saved=await send(asset?"/"+asset.id:"",asset?"PUT":"POST",payload);
      const old=items.findIndex(d=>d.id===saved.id);if(old<0)items.unshift(saved);else items[old]=saved;
      const custom=sampleEdited?$("api-example").value:null;
      edit(saved);if(custom!==null){$("api-example").value=custom;sampleEdited=true;}
      status("已保存修订 "+saved.revision+"。");
    }catch(err){
      access.denied(err);status(err.message,true);
      if(err.status===409&&asset){
        const savedId=asset.id;
        $("api-status").append(" ",ui.action("重新载入接口","ws-link",async()=>{
          if(busy||!canLeave())return;
          busy=true;
          try{await loadList();}finally{busy=false;buttons();}
          if(!listError&&asset?.id===savedId){
            const current=items.find(d=>d.id===savedId);
            if(current)edit(current);else status("接口已归档，当前草稿仍保留。",true);
          }
        }));
      }
    }finally{busy=false;buttons();if(document.activeElement===document.body)$("api-save").focus({preventScroll:true});}
  }
  async function archive(){
    if(busy||!asset)return;
    busy=true;buttons();
    try{if(!await ResourceImpact.change("apis",asset.id,"归档接口"))return;await send("/"+asset.id,"DELETE",{revision:asset.revision});items=items.filter(d=>d.id!==asset.id);edit(null);status("接口已归档。");}
    catch(err){access.denied(err);status(err.message,true);}finally{busy=false;buttons();}
  }
  function paths(val,path="$",name="result",depth=0){
    if(val===null||choices.length>=240||depth>12)return;
    const type=Array.isArray(val)?"array":Number.isInteger(val)?"integer":typeof val;
    choices.push({path,type,name});
    if(typeof val==="object"){
      for(const [k,v] of Object.entries(val)){
        const next=(path==="$"?"":path)+"/"+k.replaceAll("~","~0").replaceAll("/","~1");
        paths(v,next,/^[A-Za-z_][A-Za-z0-9_]*$/.test(k)?k:"field",depth+1);
        if(choices.length>=240)break;
      }
    }
  }
  async function debug(){
    if(busy||dirty||!asset||!access.can("debug",asset.id))return;
    resetReceipt();let values;
    $("api-debug-status").dataset.error="true";
    try{values=window.ModelUIParse($("api-example").value);}catch(error){$("api-debug-status").textContent=error.code==="UNSAFE_INTEGER"?error.message:"样例参数不是有效 JSON。";ResourceForms.mark($("api-example"),$("api-debug-status"));return;}
    if(!values||typeof values!=="object"||Array.isArray(values)){$("api-debug-status").textContent="样例参数需要 JSON 对象。";ResourceForms.mark($("api-example"),$("api-debug-status"));return;}
    $("api-debug-status").dataset.error="false";
    busy=true;buttons();$("api-debug-status").textContent="等待接口响应…";
    try{
      const receipt=await send("/"+asset.id+"/debug","POST",{revision:asset.revision,values});
      $("api-debug-status").dataset.error=String(!receipt.ok);
      $("api-debug-status").textContent=receipt.ok?"成功 · HTTP "+receipt.status+" · "+receipt.elapsedMs+" ms":(receipt.error?.message||"请求失败")+"（"+({notSent:"未发送",received:"已收到响应",unknown:"对端结果未知"}[receipt.delivery]||"未知")+"）";
      showReceipt(receipt);
      if(receipt.response!=null){paths(receipt.response);const select=$("api-response-path");select.replaceChildren();choices.forEach((p,i)=>select.add(new Option(p.path+" · "+(labels[p.type]||p.type),String(i))));$("api-response-fields").hidden=!choices.length;}
    }catch(err){access.denied(err);$("api-debug-status").textContent=err.message;$("api-debug-status").dataset.error="true";}finally{busy=false;buttons();}
  }
  $("api-example").oninput=()=>{sampleEdited=true;resetReceipt();};
  $("api-pick").onclick=()=>{
    const picked=choices[Number($("api-response-path").value)];
    if(!picked)return;
    const base=ui.apiOutputError(picked.name)?picked.name+"Value":picked.name;
    const used=new Set(collect("api-outputs").map(f=>f.name));
    let name=base;
    for(let i=2;used.has(name);i++)name=base+i;
    field(true,{...picked,name});changed(true);
    $("api-debug-status").textContent="已添加出参 "+name+"，返回编辑后可保存。";
  };
  $("api-form").onsubmit=save;$("api-form").addEventListener("input",changed);$("api-form").addEventListener("change",changed);
  $("api-auth").addEventListener("change",authView);$("api-new").onclick=()=>{if(canLeave()){edit(null);focusField($("api-name"));}};
  $("api-add-in").onclick=()=>{focusField(field(false),"center");changed();};
  $("api-add-out").onclick=()=>{focusField(field(true),"center");changed();};
  $("api-archive").onclick=archive;$("api-send").onclick=debug;search.oninput=renderList;
  $("api-show-all").onclick=()=>{search.value="";renderList();search.focus();};
  buttons();
  access.load().then(()=>{edit(null);loadList();});
})();
