(() => {
  "use strict";
  const {el,glyph,time,toast,link}=WorkspaceUI;
  const {params}=ModelWorkspace;
  const $=id=>document.getElementById(id);
  const views={}, menu=[
    ["巡检与证据"],["inspection","会话巡检","inspect"],["traffic","请求证据","history"],["outcomes","业务结果","check"],
    ["修复与回归"],["repairs","归因修复","tool"],["replay","控制变量回归","play"],["gates","知识与准入","knowledge"],
    ["实验与审批"],["versions","版本中心","stack"],["experiments","A/B 实验","branch"],["stages","阶段指标","stack"]
  ];
  const state={agent:"",view:"",generation:0,filters:{},query:{},agents:[]};
  const dialog=$("q-dialog"), form=$("q-form"), main=$("q-main");
  const texts={
    signal:"上游结束",timeout:"静默超时",created:"待申请",published:"已发布",preview:"隔离预览",confirmed:"已确认",needs_evidence:"待补证",generating:"生成中",warning:"风险提示",online:"线上",production:"线上",debug:"调试",replay:"回归",simulation:"模拟",stable:"稳定版",candidate:"候选版",
    pending:"待确认",checking:"深检中",running:"执行中",succeeded:"成功",success:"成功",failed:"失败",cancelled:"已取消",queued:"排队中",
    completed:"已完成",done:"已完成",draft:"草稿",approved:"已批准",rejected:"已驳回",ended:"已结束",closed:"已结束",
    reviewing:"复核中",reviewed:"已复核",skipped:"已跳过",waiting:"等待中",active:"生效中",pending_approval:"待审批",
    waiting_approval:"待审批",awaiting_confirmation:"待确认方案",rolled_back:"已回滚",rolledBack:"已回滚",canceling:"取消中",
    attributed:"已归因",attributing:"归因中",testing:"回归中",building:"构建中",blocked:"已拦截",pass:"通过",passed:"通过",
    fail:"未通过",unknown:"无法验证",unverifiable:"无法验证",conflict:"证据冲突",unavailable:"不可用",not_selected:"未入选",
    excluded:"未入组",applied:"已生效",pending_effect:"等待生效",pending_review:"待复核",awaiting_approval:"待审批",
    pending_apply:"等待生效",stopped:"已停流",invalidated:"已失效",superseded:"已失效",stale:"已过期",user_hash:"用户 ID 哈希",upstream:"上游分组",
    auto:"自动修复",confirm:"人工确认方案",risk:"风险",rule:"规则",random:"随机抽样",sample:"随机抽样",review:"人工复核",
    alert:"告警",rollback:"自动回滚",in_progress:"会话进行中",open:"会话进行中",matched:"入参相同",selected:"选中重跑",
    changed:"入参变化",missing:"历史缺失",different:"入参变化",history:"历史复用",executed:"重新执行",sandbox:"隔离服务",
    simulated:"大模型模拟",observe:"继续观察",hold:"暂缓放量",recommend:"建议放量",high:"高风险",medium:"中风险",low:"低风险",
    llm:"大模型",knowledge:"知识检索",api:"API",mcp:"MCP 工具",function:"Python 函数",model:"大模型",node:"节点返回",callback:"业务回传",query:"主动查询"
  };
  const label=x=>Object.hasOwn(texts,x)?texts[x]:String(x??"—");
  const arr=x=>Array.isArray(x)?x:[];
  const items=x=>arr(x?.items||x);
  const str=x=>typeof x==="object"&&x!==null||typeof x==="string"?ModelEvidence.stringify(x):String(x??"—");
  const short=x=>String(x||"").slice(0,8)||"—";
  const pct=x=>x==null||x===""?"—":Number(x)/100+"%";
  const bps=x=>x==null||x===""?undefined:Math.round(Number(x)*100);
  const asTime=v=>v&&Number.isFinite(new Date(v).getTime())?time(v):"—";
  const id=QualityApi.id;
  function box(cls,...children){
    const n=el("div",cls);
    for(const child of children.flat())if(child!=null&&child!==false)n.append(child);
    return n;
  }
  const row=(...c)=>box("q-row",...c);
  const stack=(...c)=>box("q-stack",...c);
  const grid=(...c)=>box("q-grid",...c);
  const small=s=>el("span","q-muted",s);
  const note=(s,kind="")=>el("p","q-note "+kind,s);
  const mono=v=>el("code","q-code",str(v));
  const pair=(a,b)=>box("q-pair",a,b!=null&&b!==""?small(b):null);
  const panel=(title,...body)=>box("q-panel",title?el("h2","",title):null,...body);
  const external=(text,url,cls="ws-link")=>Object.assign(link(text,url,cls),{target:"_blank",rel:"noopener"});
  function badge(code,text){
    const tone=/^(success|succeeded|completed|pass|approved|applied|recommend|stable|passed|done|history)$/.test(code)?"good":
      /^(failed|fail|error|blocked|conflict|rollback|rolled_back|high|rejected|stopped|hold|stale)$/.test(code)?"bad":
      /^(unknown|pending|review|pending_review|waiting_approval|simulated|excluded|awaiting_confirmation|pending_effect|missing)$/.test(code)?"warn":"";
    return el("span","q-badge "+tone,text??label(code));
  }
  function facts(pairs){
    const dl=el("dl","q-facts");
    for(const [key,value] of pairs){
      const dd=el("dd");
      dd.append(value instanceof Node?value:str(value));
      dl.append(el("dt","",key),dd);
    }
    return dl;
  }
  function summary(pairs){
    return box("q-summary",...pairs.map(([name,v,hint])=>box("q-stat",small(name),
      box("q-value",v??"—"),hint?small(hint):null)));
  }
  function details(name,...body){
    const node=el("details","q-details");
    const heading=el("summary");
    heading.append(name);
    node.append(heading,stack(...body));return node;
  }
  const evidence=(name,data)=>data==null?null:details(name,el("pre","q-evidence",str(data)));
  function answer(data){
    const text=(Array.isArray(data)?data:[data]).map(d=>typeof d==="string"?d:d?.text??d?.message??d?.content)
      .filter(d=>typeof d==="string"&&d.trim()).join("\n");
    return box("q-pair",el("div","q-reply",text||"没有可展示的答复正文"),typeof data==="object"?evidence("查看原始输出",data):null);
  }
  function table(headings,rows,empty="暂无记录"){
    if(!rows.length)return box("q-empty",glyph("file"),el("strong","",empty));
    const t=el("table","q-table"), h=t.createTHead().insertRow(),body=t.createTBody();
    for(const heading of headings){const th=el("th","",heading);th.scope="col";h.append(th);}
    for(const values of rows){
      const tr=body.insertRow();
      for(const val of values){
        const td=tr.insertCell();
        td.append(val instanceof Node?val:str(val));
      }
    }
    return box("q-scroll",t);
  }
  function notice(message,kind=""){
    const n=$("q-notice");n.hidden=!message;n.className="q-note "+kind;n.replaceChildren();
    if(message)n.append(message);
  }
  function alertError(error){
    if(error.name==="AbortError")return;
    const e=error.message||"请求失败，请稍后重试。";
    if(dialog.open)$("q-form-error").textContent=e;
    else notice(row(e,button("重新读取",refresh,"ws-link")),"bad");
  }
  function button(title,fn,cls="ws-secondary",icon){
    const b=el("button",cls);b.type="button";if(icon)b.append(glyph(icon));b.append(title);
    b.onclick=async e=>{
      if(b.disabled||b.hasAttribute("aria-busy"))return;
      // 原生 disabled 会立即移走键盘焦点，异步对话框关闭时就找不到触发按钮。
      const generation=state.generation;
      b.setAttribute("aria-busy","true");b.setAttribute("aria-disabled","true");
      try{await fn(e);}catch(err){if(generation===state.generation)alertError(err);}
      finally{b.removeAttribute("aria-busy");b.removeAttribute("aria-disabled");}
    };
    return b;
  }
  function jump(title,view,query={},cls="ws-link"){
    const a=link(title,url(view,query),cls);
    a.onclick=e=>{if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey){e.preventDefault();go(view,query,false,state.agent,a);}};
    return a;
  }
  function control(title,name,value="",options={}){
    const tag=options.options?"select":options.type==="textarea"?"textarea":"input";
    const input=el(tag);
    if(tag==="input")input.type=options.type||"text";
    if(tag==="textarea")input.rows=options.rows||3;
    input.name=name;input.autocomplete="off";
    if(tag==="select"){
      const pairs=Array.isArray(options.options)?options.options:Object.entries(options.options);
      for(const v of pairs){
        const [k,title]=Array.isArray(v)?v:[v,label(v)];
        input.add(new Option(title,k));
      }
    }
    if(input.type==="checkbox")input.checked=!!value;
    else if(tag!=="select"||[...input.options].some(o=>o.value===String(value)))input.value=value??"";
    for(const k of ["min","max","step","required","placeholder","disabled","readOnly","maxLength"])if(options[k]!=null)input[k]=options[k];
    const wrap=el("label",input.type==="checkbox"?"q-check":"q-field");
    if(input.type==="checkbox")wrap.append(input,title);
    else wrap.append(el("span","",title),input);
    wrap.input=input;return wrap;
  }
  const select=(title,name,value,options)=>control(title,name,value,{options});
  const number=(title,name,value,min=0,max=1e9,step=1)=>control(title,name,value,{type:"number",min,max,step});
  function collection(title,rows,render,read,addLabel="添加一项"){
    const list=stack();
    function append(item){
      const line=box("q-editor-row",render(item));
      line.orig=item;
      line.append(button("删除",()=>{line.remove();changed();},"ws-link q-danger","trash"));list.append(line);
    }
    for(const r of rows)append(r);
    const out=stack(row(el("h3","",title),button(addLabel,()=>{append({});changed();list.lastChild.querySelector("input,select")?.focus();},"ws-link","plus")),list);
    out.read=()=>[...list.children].map(line=>read(values(line),line.orig,line));return out;
  }
  function values(parent){
    const obj={};
    for(const n of parent.querySelectorAll("[name]")){
      if(!n.disabled)obj[n.name]=n.type==="checkbox"?n.checked:n.type==="number"?(n.value===""?undefined:Number(n.value)):n.value.trim();
    }
    return obj;
  }
  let composing=false,settling=false;
  document.addEventListener("compositionstart",()=>{composing=true;});
  document.addEventListener("compositionend",()=>{
    composing=false;settling=true;
    setTimeout(()=>{settling=false;},0);
  });
  document.addEventListener("submit",e=>{
    if(composing||settling){e.preventDefault();e.stopImmediatePropagation();}
  },true);
  function changed(){if(dialog.open&&!$("q-submit").hidden)dialog.dataset.dirty="yes";}
  function closeDialog(){
    if(dialog.dataset.busy==="yes")return;
    if(dialog.dataset.dirty==="yes"&&!confirm("放弃尚未保存的修改？"))return;
    dialog.close();
  }
  function fullScreen(on){
    const toggle=$("q-expand");
    dialog.classList.toggle("q-full",on);
    toggle.setAttribute("aria-pressed",String(on));
    toggle.title=on?"退出全屏":"全屏编辑";
    toggle.setAttribute("aria-label",toggle.title);
  }
  function edit(title,fields,save,submit="保存"){
    if(dialog.open)return;
    const opener=document.activeElement;
    $("q-dialog-title").textContent=title;$("q-fields").replaceChildren(...fields.filter(Boolean));
    $("q-form-error").replaceChildren();$("q-submit").textContent=submit;
    $("q-cancel").textContent=save?"取消":"关闭";$("q-submit").hidden=!save;
    dialog.dataset.busy="";dialog.dataset.dirty="";fullScreen(false);
    dialog.onclose=()=>{
      // 关闭事件可能晚于下一次键盘操作。用户已切换控件时，保留新焦点。
      const active=document.activeElement;
      if(!dialog.open&&opener?.isConnected&&(!active||active===document.body||dialog.contains(active))){
        opener.focus({preventScroll:true});
      }
    };
    form.onsubmit=async e=>{
      e.preventDefault();
      if(dialog.dataset.busy==="yes"||!save)return;
      dialog.dataset.busy="yes";$("q-submit").disabled=true;$("q-fields").inert=true;
      $("q-form-error").textContent="正在提交…";
      try{
        const result=await save(values($("q-fields")));
        if(result===false){$("q-form-error").textContent="";return;}
        dialog.close();
        if(typeof result==="function")await result();
        else await refresh();
      }catch(error){
        $("q-form-error").textContent=(error.status===409?"状态已变化。保留了当前输入，请核对最新记录。":"")+error.message;
        if(error.status===409)$("q-form-error").append(" ",external("查看最新记录",location.href));
      }finally{dialog.dataset.busy="";$("q-submit").disabled=false;$("q-fields").inert=false;}
    };
    dialog.showModal();$("q-fields").scrollTop=0;
    ($("q-fields").querySelector("input:not([disabled]),textarea,select")||$("q-close")).focus({preventScroll:true});
  }
  function decision(title,body,send,submit=title){
    edit(title,[body,control("处理说明","reason","",{type:"textarea",required:true,maxLength:2000})],
      ({reason})=>{if(!reason)throw Error("请填写处理说明。");return send(reason);},submit);
  }
  function rules(){return arr(state.policy?.selectedStandard?.items||state.policy?.versions?.find(v=>v.standardVersion===state.policy?.activeVersion)?.items);}
  function optionsForRules(){
    return [["","请选择评测项"],...rules().map(x=>[x.itemId,x.title||x.itemId])];
  }
  function saving(sections){
    if(state.policyError)throw Error("策略尚未读取完整，请重新连接后再保存。");
    return state.api.save(state.policy.revision,sections);
  }
  function allow(item,action){
    return !Array.isArray(item?.allowedActions)||item.allowedActions.includes(action);
  }
  function scopeCheck(data){
    for(const record of [data,data?.request,...items(data)])if(record?.agentId&&record.agentId!==state.agent)throw Error("该记录属于另一个 Agent，请切换后重新打开。");
    return data;
  }
  // 选择器独立翻页。调用方按稳定标识保存已选项，延迟响应不能覆盖新筛选。
  async function picker(ctx,path,title,render,extra={}){
    const search=control(title,"search"+path.slice(1),"",{type:"search",maxLength:256,placeholder:path==="/requests"?"输入原话或请求 ID":"输入完整或部分编号"});
    const info=small("");info.setAttribute("aria-live","polite");
    const prev=button("上一页",()=>load(index-1));
    const next=button("下一页",()=>load(index+1));
    const pager=row(search,prev,info,next);
    let index=0,cursors=[null],sequence=0,timer;
    async function load(i){
      if(ctx.generation!==state.generation)return;
      const ticket=++sequence;
      prev.hidden=next.hidden=true;info.textContent="正在查找…";
      const res=await ctx.api.list(path,{...extra,selection:1,q:search.input.value.trim(),limit:50,cursor:cursors[i]});
      if(ticket!==sequence||ctx.generation!==state.generation)return;
      let entries=items(scopeCheck(res));
      // 旧服务对选择器没有专用筛选，仍只能展示有效结果。
      if(res.total==null){
        if(path==="/replays")entries=entries.filter(x=>x.gateId&&x.status==="completed"&&!x.impactId);
        if(path==="/repairs")entries=entries.filter(x=>x.candidateId);
        if(path==="/requests")entries=entries.filter(x=>["succeeded","failed","cancelled"].includes(x.status));
      }
      index=i;
      cursors=cursors.slice(0,i+1);
      if(res.nextCursor)cursors.push(res.nextCursor);
      prev.hidden=i===0;next.hidden=!res.nextCursor;
      info.textContent=res.total==null?"第 "+(i+1)+" 页 · 旧服务仅提供分页":entries.length?"第 "+(i+1)+" 页 · 共 "+res.total+" 条":"没有匹配结果";
      render(entries);
    }
    search.input.oninput=()=>{
      clearTimeout(timer);++sequence;prev.hidden=next.hidden=true;
      info.textContent="正在查找…";
      timer=setTimeout(()=>load(0).catch(alertError),220);
    };
    search.input.onkeydown=e=>{
      if(e.key==="Enter"&&!e.isComposing){
        e.preventDefault();clearTimeout(timer);load(0).catch(alertError);
      }
    };
    await load(0);
    return pager;
  }
  // 浏览器历史只保留选择项和日期。关键词和手输编号仅留在当前文档，刷新后提示重新输入。
  const privateFilters=new Map();
  function filter(name,fields){
    const saved=history.state?.filter;
    const restore=saved?.agent===state.agent&&saved.name===name;
    const args=restore?{...saved.values,...privateFilters.get(saved.token)}:state.filters[name]||{};
    state.filters[name]=args;
    const f=el("form","q-filters");
    f.dataset.view=name;
    for(const [key,title,options] of fields){
      const input=options?.options?select(title,key,args[key],options.options):control(title,key,args[key],options);
      f.append(input);
    }
    const submit=el("button","ws-primary","查询");submit.type="submit";
    function apply(data){
      const filter={agent:state.agent,name,values:{}},text={};
      for(const [key,value] of Object.entries(data)){
        if(!value)continue;
        const control=f.elements.namedItem(key);
        if(control.tagName==="SELECT"||control.type==="datetime-local")filter.values[key]=value;
        else text[key]=value;
      }
      if(restore)privateFilters.delete(saved.token);
      if(Object.keys(text).length){
        filter.token=crypto.randomUUID();
        privateFilters.set(filter.token,text);
      }
      history.replaceState({filter},"",url(state.view));
      return render();
    }
    f.append(submit,button("重置",()=>apply({}),"ws-link"));
    if(restore&&saved.token&&!privateFilters.has(saved.token)){
      f.append(note("未保留手动输入的文字或编号。如需继续按原条件检索，请重新输入。","warn"));
    }
    f.onsubmit=e=>{e.preventDefault();apply(values(f));};
    return f;
  }
  function filters(name){
    const f={...state.filters[name]};
    for(const k of ["from","to"])if(f[k])f[k]=new Date(f[k]).toISOString();
    return f;
  }
  // 只记下实际点击的页游标。返回时按当前权限重读这一页，避免重放整段分页请求。
  const pageForLink=new WeakMap();
  async function ledger(path,args,heads,format,empty,transform=rows=>rows){
    const root=stack(),list=box(""),meta=small(""),generation=state.generation,gaps=box(""),unavailable=new Set();
    const source=typeof path==="string"?path:"unified",pages=new WeakMap();
    const saved=state.returnTo?.ledger;
    let rows=[],next,entry=saved?.source===source?saved.cursor:null;
    const more=button("加载更多",()=>load(next));
    const first=button("从第一页查看",()=>load(null,true),"ws-link");
    async function load(cursor,restart=false){
      const input={...args,cursor};
      const data=scopeCheck(await (typeof path==="function"?path(input):state.api.list(path,input)));
      if(generation!==state.generation)return;
      if(restart){rows=[];entry=null;unavailable.clear();gaps.replaceChildren();}
      for(const item of items(data)){pages.set(item,{source,cursor});rows.push(item);}
      next=data.nextCursor;more.hidden=!next;first.hidden=!entry;
      for(const source of data.unavailableSources||[])unavailable.add(source);
      const shown=transform(rows);meta.textContent="已显示 "+shown.length+" 条";
      if(unavailable.size)gaps.replaceChildren(row(note("部分来源未能读取 · "+[...unavailable].map(label).join("、"),"warn"),button("重新读取",refresh,"ws-link")));
      list.replaceChildren(table(heads,shown.map(format),unavailable.size?"可用来源中暂无匹配项，请在来源恢复后重试。":empty));root.data=data;
      const trs=list.querySelectorAll(".q-scroll > table > tbody > tr");
      trs.forEach((tr,i)=>tr.querySelectorAll("a[href]").forEach(a=>pageForLink.set(a,pages.get(shown[i]))));
    }
    root.append(gaps,list,row(meta,first,more));
    try{await load(entry);}
    catch(error){
      if(!entry||![400,409].includes(error.status)||generation!==state.generation)throw error;
      await load(null,true);
      gaps.append(note("之前的分页已失效，已返回第一页。","warn"));
    }
    return root;
  }
  function url(view,query={},agent=state.agent){
    return "./quality.html"+params({agent,view,...query});
  }
  function remember(active=document.activeElement){
    history.replaceState({...history.state,position:scrollY,focus:active?.getAttribute("href")||null,
      focusColumn:active?.closest("td")?.cellIndex,focusTop:active?.getBoundingClientRect().top,ledger:pageForLink.get(active)},"");
  }
  function go(view,query={},replace=false,agent=state.agent,active){
    if(!replace)remember(active);
    history[replace?"replaceState":"pushState"]({child:!replace},"",url(view,query,agent));
    return render();
  }
  function back(view){
    if(history.state?.child)history.back();else go(view,{},true);
  }
  function tools(...actions){
    $("q-tools").replaceChildren(...actions.filter(Boolean));
  }
  function detailTitle(name,actions=[]){
    const backButton=button("返回",()=>back(state.view),"ws-link q-back");
    backButton.prepend(glyph("right"));
    $("q-title").textContent=name;tools(backButton,...actions);
  }
  async function refresh(){remember();await render(true);}
  function watch(status){
    if(!["running","queued","testing","attributing","building","generating","canceling","checking"].includes(status))return;
    const generation=state.generation;
    const check=()=>{
      if(state.generation!==generation)return;
      if(document.hidden||dialog.open||main.querySelector("details[open]")||main.contains(document.activeElement)){
        state.timer=setTimeout(check,2000);return;
      }
      refresh();
    };
    state.timer=setTimeout(check,2000);
  }
  // 目录只请求一页。历史链接中的 Agent 可以不在这一页，须按 ID 独立取回授权范围内的条目。
  const agentPicker=$("q-agent"),agentQuery=$("q-agent-query"),agentCount=$("q-agent-count");
  const agentPrev=$("q-agent-prev"),agentNext=$("q-agent-next"),agentRetry=$("q-agent-retry");
  const directory={page:1,query:"",items:[],snapshot:null,ticket:0,timer:null};
  function agentLabel(a){return a.name+" · "+a.id.slice(-8);}
  async function loadDirectory(page=1,wanted=state.agent,fresh=false){
    clearTimeout(directory.timer);
    const key=++directory.ticket,query=agentQuery.value.trim();
    const same=!fresh&&directory.query===query;
    agentPicker.disabled=agentPrev.disabled=agentNext.disabled=true;
    agentRetry.hidden=true;agentCount.textContent="正在查找…";
    try{
      const response=await QualityApi.agentsPage({q:query,page,size:25,sort:"updated",
        snapshot:same&&directory.snapshot||"start"});
      if(key!==directory.ticket)return false;
      const choices=items(response);
      let active=choices.find(a=>a.id===wanted);
      if(wanted&&!active&&/^[0-9a-f-]{36}$/i.test(wanted)){
        const selected=await QualityApi.agentsPage({ids:wanted,size:1});
        if(key!==directory.ticket)return false;
        active=items(selected).find(a=>a.id===wanted);
      }
      const pinned=active&&!choices.includes(active);
      state.agents=pinned?[active,...choices]:choices;
      Object.assign(directory,{query,page:response.page,items:choices,snapshot:response.snapshot});
      const options=state.agents.map(a=>{
        const duplicate=state.agents.some(other=>other.id!==a.id&&agentLabel(other)===agentLabel(a));
        const option=new Option(duplicate?a.name+" · "+a.id:agentLabel(a),a.id);
        option.title=a.name+" · "+(a.path||"未分类")+" · "+a.id;
        return option;
      });
      if(wanted&&!active||!options.length){
        const missing=new Option(wanted?"当前 Agent 不可用":"没有匹配的 Agent","");
        missing.disabled=true;options.unshift(missing);
      }
      agentPicker.replaceChildren(...options);
      agentPicker.value=active?.id||(!wanted&&choices[0]?.id)||"";
      agentPicker.disabled=!state.agents.length;
      agentPicker.title=agentPicker.selectedOptions[0]?.title||"";
      agentCount.textContent=response.total?(response.pages>1?response.page+" / "+response.pages+" · ":"")+"共 "+response.total+" 个":"无匹配结果";
      agentPrev.hidden=agentNext.hidden=response.pages<2;
      agentPrev.disabled=response.page<=1;agentNext.disabled=response.page>=response.pages;
      if(wanted&&!active&&wanted===state.agent&&main.dataset.ready)await render();
      return true;
    }catch(error){
      if(key!==directory.ticket)return false;
      agentPrev.hidden=agentNext.hidden=true;agentRetry.hidden=false;
      agentCount.textContent=error.status===409?"目录已变化，请重试":error.message;
      if([401,403].includes(error.status)){
        clearTimeout(state.timer);++state.generation;QualityApi.reset();
        state.agents=[];agentPicker.replaceChildren();
        main.replaceChildren(note("成员权限已变化，请重新登录后刷新。","bad"));
        main.dataset.ready="error";
        $("q-release").replaceChildren();$("q-caption").textContent="";tools();
      }
      return false;
    }
  }
  async function render(restore=false){
    clearTimeout(state.timer);
    const generation=++state.generation;
    QualityApi.reset();
    const query=Object.fromEntries(new URLSearchParams(location.search));
    const prev=state.agent;
    state.agent=query.agent||agentPicker.value||state.agents[0]?.id||"";
    if(prev!==state.agent)state.filters={};
    state.query=query;state.view=Object.hasOwn(views,query.view)?query.view:"inspection";
    state.location=location.href;state.history=history.state;
    state.returnTo=restore?history.state:null;
    state.api=QualityApi.scope(state.agent);
    const name=menu.find(m=>m[0]===state.view)?.[1];
    const agent=state.agents.find(x=>x.id===state.agent);
    agentPicker.value=agent?state.agent:"";
    agentPicker.title=agentPicker.selectedOptions[0]?.title||"";
    $("q-title").textContent=name;$("q-caption").textContent=agent?.name||"";
    document.title=name+" · "+(agent?.name||"质量工作台")+" · Helm";
    if($("quality-home"))$("quality-home").href=url("inspection");
    $("q-edit").href="./agents.html"+params({agent:agent?.id});
    $("q-nav").replaceChildren(...menu.map(([key,title,icon])=>{
      if(!title)return el("h2","",key);
      const a=jump(title,key,{},"q-view");a.prepend(glyph(icon));
      if(key===state.view)a.setAttribute("aria-current","page");return a;
    }));
    $("q-release").replaceChildren();notice("");tools();
    main.removeAttribute("data-ready");
    main.replaceChildren(note("正在读取"+name+"…"));
    if(!agent){
      main.replaceChildren(panel(query.agent?"找不到此 Agent 或当前无权访问":"还没有 Agent",
        row(small("从 Agent 列表选择已保存的配置。"),external("打开 Agent 列表","./agents.html"))));
      main.dataset.ready="empty";return;
    }
    state.releases={};state.policy={revision:0,policy:{}};
    try{
      const versions=state.view==="versions";
      const context=await Promise.allSettled(versions?
        [state.api.get(state.api.agent+"/draft-preview"),Promise.resolve({})]:
        [state.api.releases(),state.api.policy()]);
      if(generation!==state.generation)return;
      if(context[0].status==="fulfilled")state.releases=scopeCheck(context[0].value);
      state.releaseError=context[0].reason;
      if(context[1].status==="fulfilled")state.policy=context[1].value;
      state.policyError=context[1].reason;
      const failed=context.filter(r=>r.status==="rejected");
      if(failed.length&&!versions)notice("部分配置读取失败 · "+failed.map(r=>r.reason.message).join(" / "),"bad");
      const release=state.releases.stableReleaseId;
      $("q-release").append(jump(state.releaseError?"版本状态不可用":release?"稳定版 "+short(release):"尚未登记稳定版",
        versions?"versions":"traffic",versions?{releaseId:release}:{releases:"1"}));
      const body=await views[state.view]({...state,policy:state.policy.policy||{},settings:state.policy,release});
      if(generation!==state.generation)return;
      main.replaceChildren(body);main.dataset.ready=state.view;
      const memory=history.state,anchor=main.querySelector("[data-q-target]");
      window.scrollTo(0,restore?memory?.position||0:0);
      if(restore&&memory?.focus){
        const target=[...document.links].find(a=>a.getAttribute("href")===memory.focus&&
          (memory.focusColumn==null||a.closest("td")?.cellIndex===memory.focusColumn));
        if(target){
          target.focus({preventScroll:true});
          if(Number.isFinite(memory.focusTop)){
            const scroller=target.closest(".q-scroll,.vr-list");
            if(scroller)scroller.scrollTop+=target.getBoundingClientRect().top-memory.focusTop;
            window.scrollBy(0,target.getBoundingClientRect().top-memory.focusTop);
          }
          target.scrollIntoView({block:"nearest",inline:"nearest"});
        }else if(memory.ledger)notice("之前查看的记录在此页已不可见，请重新查询。","warn");
      }else if(anchor){
        anchor.focus({preventScroll:true});
        anchor.scrollIntoView({block:"center"});
      }else if(!restore&&generation>1)$("q-title").focus({preventScroll:true});
    }catch(e){
      if(generation!==state.generation||e.name==="AbortError")return;
      main.replaceChildren(panel("读取失败",note(e.message,"bad"),row(button("重试",refresh),button("返回列表",()=>go(state.view)))));main.dataset.ready="error";
    }
  }
  async function init(restore=false){
    const requested=new URLSearchParams(location.search).get("agent")||state.agent;
    clearTimeout(state.timer);++state.generation;QualityApi.reset();
    agentQuery.disabled=true;
    main.removeAttribute("data-ready");main.replaceChildren(note("正在核对 Agent…"));
    const ok=await loadDirectory(directory.page,requested,true);
    agentQuery.disabled=false;
    if(!ok){
      if(agentRetry.hidden)return;
      main.dataset.ready="error";
      main.replaceChildren(panel("无法读取 Agent",note(agentCount.textContent,"bad"),button("重新连接",()=>init(true))));
      return;
    }
    if(!requested&&agentPicker.value){
      const url=new URL(location.href);
      url.searchParams.set("agent",agentPicker.value);history.replaceState(history.state,"",url);
    }
    return render(restore);
  }
  agentPicker.onchange=()=>{if(agentPicker.value)go(state.view,{},false,agentPicker.value);};
  agentQuery.oninput=()=>{
    clearTimeout(directory.timer);++directory.ticket;
    agentPicker.disabled=agentPrev.disabled=agentNext.disabled=true;
    directory.timer=setTimeout(()=>loadDirectory(),180);
  };
  agentQuery.onkeydown=async e=>{
    if(composing||e.isComposing)return;
    if(e.key==="Escape"&&agentQuery.value){
      e.stopPropagation();e.preventDefault();agentQuery.value="";await loadDirectory();return;
    }
    if(e.key!=="Enter")return;
    e.preventDefault();
    if(!await loadDirectory())return;
    if(directory.items.length===1&&directory.items[0].id!==state.agent){
      agentPicker.value=directory.items[0].id;
      agentPicker.dispatchEvent(new Event("change",{bubbles:true}));
    }
    agentPicker.focus();
  };
  agentPrev.onclick=()=>loadDirectory(directory.page-1);
  agentNext.onclick=()=>loadDirectory(directory.page+1);
  agentRetry.onclick=()=>main.dataset.ready==="error"?init(true):loadDirectory(1,state.agent,true);
  $("q-refresh").onclick=()=>{remember();init(true);};
  $("q-cancel").onclick=$("q-close").onclick=closeDialog;
  $("q-expand").onclick=()=>fullScreen(!dialog.classList.contains("q-full"));
  form.oninput=changed;
  dialog.oncancel=e=>{e.preventDefault();closeDialog();};
  document.addEventListener("keydown",e=>{
    if(composing||e.isComposing||e.keyCode===229)return;
    if(e.key==="Escape"&&!dialog.open&&history.state?.child){e.preventDefault();history.back();}
  });
  window.addEventListener("popstate",()=>{
    if(dialog.open){
      closeDialog();
      if(dialog.open){history.pushState(state.history,"",state.location);return;}
    }
    init(true);
  });
  window.addEventListener("pageshow",e=>{if(e.persisted)init(true);});
  window.addEventListener("online",()=>{
    if(!dialog.open&&(main.dataset.ready==="error"||state.policyError||!main.dataset.ready))init();
  });
  window.addEventListener("beforeunload",e=>{if(dialog.open&&dialog.dataset.dirty==="yes")e.preventDefault();});
  window.Quality={views,state,el,glyph,toast,box,row,stack,grid,small,note,mono,pair,panel,external,
    badge,facts,summary,details,evidence,answer,table,notice,button,jump,control,select,number,collection,
    values,edit,fullScreen,decision,allow,scopeCheck,picker,filter,filters,ledger,url,go,back,tools,detailTitle,refresh,watch,
    rules,optionsForRules,saving,id,arr,items,str,short,pct,bps,asTime,label,alertError};
  document.addEventListener("DOMContentLoaded",()=>init(),{once:true});
})();
