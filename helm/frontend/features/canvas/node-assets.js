(() => {
  "use strict";
  const element = (tag, text, cls) => {
    const out = document.createElement(tag);
    if (text != null) out.textContent = text;
    if (cls) out.className = cls;
    return out;
  };
  const button = (title, action) => {
    const b = element("button", title, "asset-action");
    b.type = "button";
    b.addEventListener("click", action);
    return b;
  };
  const select = options => {
    const out = element("select");
    for (const [key,title] of options) out.add(new Option(title,key));
    return out;
  };
  const label = (title,input) => {
    const box = element("label", null, "asset-label");
    box.append(element("span",title),input);
    return box;
  };
  function recovery(box,graph,node,workflowId,apply) {
    const builtin=FlowKit.builtInRecovery(node.config.origin?.workflowId||workflowId);
    if (!builtin&&!FlowKit.recoveryTypes.has(node.type)) return;
    const section=element("section",null,"asset-section");
    section.append(element("h3","异常处理"));
    box.append(section);
    if(node.config.toolPolicy){
      section.append(element("p","当前工具执行要求生效时，节点遇错即停。切回自动后恢复原异常处理设置。","field-help"));
      return;
    }
    if (builtin) {
      section.append(element("p",builtin,"field-help"));
      return;
    }
    if (node.config.requiredSystemKeys) {
      section.append(element("p","此节点汇合已启用的前置工作流，内置改写和情绪结果采用各自的降级规则。","field-help"));
      return;
    }
    if (node.config.parallelGroup==="agent_general"&&node.config.origin?.workflowId) {
      const source=element("a","编辑来源前置工作流");
      source.href=ModelWorkspace.workflowURL(node.config.origin.workflowId,node.config.origin.nodeId);
      section.append(source);
      return;
    }
    const options=[["auto","使用节点默认策略"],["stop","停止并报告错误"],["reply","返回指定答复并结束本轮"]];
    if (node.type==="llm"&&!node.config.mcpTools?.length) options.push(["value","使用替代输出并继续"]);
    const mode=select(options);
    const saved=node.config.onError;
    mode.value=saved?.mode||"auto";
    const fields=element("div"),error=element("p",null,"error-box");
    error.setAttribute("role","alert");
    error.hidden=true;
    const isAgent=graph.nodes.some(n=>n.config.agentRole==="intent"&&!n.config.origin);
    let editor;
    function render() {
      fields.replaceChildren();
      error.hidden=true;
      editor=null;
      if (mode.value==="auto") {
        let text="执行异常时，工作流报告节点错误。";
        if (isAgent) {
          if (node.config.agentRole==="intent"&&!node.config.origin) text="识别异常时进入可用的兜底路径，缺少安全路径时返回澄清问题。";
          else if (node.type==="knowledge"||node.type==="recall") text="知识检索异常时，后续节点收到空检索结果。";
          else text="业务节点异常时，系统以降级答复结束本轮。";
        }
        fields.append(element("p",text,"field-help"));
        return;
      }
      if (mode.value==="stop") return;
      editor=element("textarea");
      editor.rows=3;
      if (mode.value==="reply") {
        editor.maxLength=2000;
        editor.value=saved?.mode==="reply"?saved.text:"";
        fields.append(label("异常时给用户的答复",editor));
      } else {
        const json=node.config.format==="structured";
        editor.value=saved?.mode==="value"?(json?JSON.stringify(saved.value,null,2):saved.value):"";
        editor.placeholder=({structured:"填写符合当前输出字段的 JSON 对象",json:'{"answer":"已收到"}',list:"- 已收到"})[node.config.format]||"填写下游节点将收到的文本";
        fields.append(label(json?"结构化替代输出（JSON）":"替代输出文本",editor));
      }
    }
    mode.addEventListener("change",render);
    const commit=button("应用异常处理",()=>{
      try {
        let policy;
        if (mode.value==="reply") policy={mode:"reply",text:editor.value};
        if (mode.value==="stop") policy={mode:"stop"};
        if (mode.value==="value") {
          let value=editor.value;
          if (node.config.format==="structured") {
            try { value=window.ModelUIParse(value); }
            catch (e) { throw Error(e.code==="UNSAFE_INTEGER"?e.message:"请填写完整、有效的 JSON 对象。"); }
          }
          policy={mode:"value",value};
        }
        if (policy) policy=FlowKit.normalizeOnError(node.type,{...node.config,onError:policy});
        apply(policy);
      } catch(e) {
        error.textContent=e.message;
        error.hidden=false;
      }
    });
    section.append(label("发生异常时",mode),fields,commit,error);
    render();
  }
  const entries = {function:["functions","函数","functions.html"],api:["http-apis","接口","apis.html"],knowledge:["knowledge-bases","知识库","knowledge.html"]};
  const pending = new Map();
  async function library(type) {
    if (!pending.has(type)) pending.set(type, window.ModelUIRequest("/"+entries[type][0]).then(data=>data.items)
      .finally(()=>pending.delete(type)));
    return pending.get(type);
  }
  let catalogReady;
  function supportsCatalog(){
    if(!window.ModelUIRequest)return Promise.resolve(false);
    return catalogReady??=ModelUIRequest("/health").then(h=>h.capabilities?.catalog===true,()=>false);
  }
  function fetchShared(path){
    if(!pending.has(path))pending.set(path,ModelUIRequest(path).finally(()=>pending.delete(path)));
    return pending.get(path);
  }
  const validId=id=>/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id);
  function directory(kind,query){
    return fetchShared("/catalog/"+kind+"/items"+ModelWorkspace.params(query));
  }
  async function selectedItems(kind,ids){
    const valid=Array.from(ids).filter(validId);
    return valid.length?(await directory(kind,{ids:valid.join(","),size:100})).items:[];
  }
  // 选择结果和候选页完全分开。切换页、分类、场景不会替换原绑定或升级函数。
  async function resourcePicker(section,kind,title,ids,selectOne,placeholder){
    const prefix="/catalog/"+kind;
    const selected=new Map(Array.from(ids).filter(Boolean).map(id=>[id,null]));
    const multiple=!selectOne;
    const workflow=kind==="workflows",knowledge=kind==="knowledge";
    const assetTitle=title.replace(/^选择/,"").split("（")[0];
    const picker=element("div",null,"asset-picker"),search=element("input");
    const more=element("details"),filters=element("div",null,"asset-controls");
    const category=select([["","全部分类"],["none","未分类"]]);
    const categoryText=element("input"),status=element("span","","field-help"),chosen=select([]);
    const selectedList=element("div",null,"asset-selection"),pages=element("div",null,"asset-controls");
    const error=element("div","","error-box"),scenes=select([["","全部场景"],["none","未指定场景"]]);
    const sceneChips=element("div",null,"asset-inline"),activeScenes=new Map(),tag=element("input");
    const type=select([["","全部类型"],["agent","Agent 工作流"],["ordinary","普通工作流"]]);
    const current=new URLSearchParams(location.search).get("workflow");
    let queryId=0,page=1,snapshot,searchTimer,categoryId=0,categoryTimer;
    let categoryPage=1;
    const reset=button("清除筛选",()=>{
      search.value=category.value=categoryText.value=type.value=tag.value="";
      clearTimeout(categoryTimer);if(more.open)void categories();
      activeScenes.clear();showScenes();
      void load();search.focus();
    });
    const prev=button("上一页",()=>load(page-1)),next=button("下一页",()=>load(page+1));
    const catPrev=button("上页分类",()=>categories(categoryPage-1)),catNext=button("下页分类",()=>categories(categoryPage+1));
    const emptyText=placeholder||"请选择"+title;
    search.type=categoryText.type="search";search.maxLength=categoryText.maxLength=256;
    search.placeholder=knowledge?"搜索库名、库标签或完整 ID":"搜索名称或完整 ID";
    search.setAttribute("aria-label","搜索"+assetTitle);
    categoryText.placeholder="搜索分类名称";categoryText.setAttribute("aria-label","搜索"+assetTitle+"分类");
    tag.type="search";tag.maxLength=48;tag.placeholder="精确匹配库标签";tag.setAttribute("aria-label","按库标签筛选");
    category.setAttribute("aria-label",assetTitle+"分类");chosen.setAttribute("aria-label",title);
    scenes.setAttribute("aria-label","知识库场景");type.setAttribute("aria-label","工作流类型");
    error.hidden=filters.hidden=reset.hidden=true;error.setAttribute("role","alert");
    chosen.disabled=prev.disabled=next.disabled=true;
    status.setAttribute("aria-live","polite");
    pages.append(prev,status,next);
    const options=element("div",null,"asset-filters");
    more.append(element("summary",knowledge?"分类与场景":workflow?"分类与类型":"按分类筛选"),options);
    options.append(categoryText,category,filters);
    filters.append(catPrev,catNext);
    if(workflow)options.append(type);
    if(knowledge)options.append(scenes,sceneChips,tag);
    picker.append(search,more,reset,label(title,chosen),pages,selectedList,error);section.append(picker);
    function fail(e){error.textContent=e.message;error.hidden=false;}
    function showScenes(){
      sceneChips.replaceChildren();
      scenes.options[0].text=activeScenes.size?"继续添加场景（匹配任一）":"全部场景";
      for(const [id,name] of activeScenes){
        const chip=button(name+" ×",()=>{activeScenes.delete(id);showScenes();void load();scenes.focus();});
        chip.setAttribute("aria-label","移除场景"+name);
        sceneChips.append(chip);
      }
    }
    scenes.onchange=()=>{
      const option=scenes.selectedOptions[0];
      if(option.value==="none"||activeScenes.has("none"))activeScenes.clear();
      if(option.value)activeScenes.set(option.value,option.text);
      scenes.value="";showScenes();void load();
    };
    function selection(){
      selectedList.replaceChildren();
      for(const [id,item] of selected){
        const row=element("div",null,"asset-selected-row");
        const name=item?.name||"引用不可用";
        const ref=item?element("a",name):element("span",name);
        if(item){
          ref.href=workflow?ModelWorkspace.workflowURL(id):"./"+kind+".html?"+(knowledge?"library":"function")+"="+id;
          ref.target="_blank";ref.rel="noopener";
        }
        const remove=button("移除",()=>{
          if(!multiple){selectOne("");return;}
          selected.delete(id);selection();chosen.focus();
        });
        remove.setAttribute("aria-label","移除"+name);
        row.append(ref);if(item)row.append(element("small",id,"field-help"));row.append(remove);
        selectedList.append(row);
      }
    }
    function listen(input,fn,debounce){
      input.oninput=()=>debounce(fn,200);
      input.onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();debounce(fn,0);}};
    }
    async function categories(target=1){
      const ticket=++categoryId;
      const categorySearch=categoryText.value.trim();
      try{
        const data=await fetchShared(prefix+"/categories"+ModelWorkspace.params({q:categorySearch,browse:categorySearch?"":"all",page:target,size:50}));
        if(ticket!==categoryId||!picker.isConnected)return;
        const active=category.value,oldLabel=category.selectedOptions[0]?.text;
        categoryPage=data.page;
        category.replaceChildren(new Option("全部分类",""),new Option("未分类","none"));
        for(const r of data.items)category.add(new Option(r.path,r.id));
        if(active&&active!=="none"&&!data.items.some(r=>r.id===active))category.add(new Option(oldLabel,active));
        category.value=active;
        filters.hidden=!data.more&&categoryPage===1;
        catPrev.disabled=categoryPage===1;catNext.disabled=!data.more;
      }catch(e){if(ticket===categoryId)fail(e);}
    }
    let loaded=false;
    more.ontoggle=async()=>{
      if(!more.open||loaded)return;
      loaded=true;
      void categories();
      if(knowledge)try{
        const data=await fetchShared(prefix+"/scenes");
        for(const r of data.items)scenes.add(new Option(r.name,r.id));
      }catch(e){loaded=false;fail(e);}
    };
    listen(categoryText,()=>categories(),(fn,ms)=>{categoryId++;clearTimeout(categoryTimer);categoryTimer=setTimeout(fn,ms);});
    async function load(target){
      clearTimeout(searchTimer);
      const ticket=++queryId;
      chosen.disabled=prev.disabled=next.disabled=true;
      error.hidden=true;status.textContent="读取中…";
      const params={q:search.value.trim(),page:target||1,size:20,category:category.value,
        snapshot:target&&snapshot?snapshot:"start"};
      if(workflow){params.kind="scenario";params.type=type.value;if(validId(current))params.exclude=current;}
      if(kind==="functions")params.published="true";
      if(knowledge){params.scene=[...activeScenes.keys()].join(",");params.tag=tag.value.trim();}
      reset.hidden=!(params.q||params.category||params.scene||params.type||params.tag||categoryText.value);
      try{
        const [data,visible]=await Promise.all([directory(kind,params),selectedItems(kind,selected.keys())]);
        if(ticket!==queryId||!picker.isConnected)return;
        page=data.page;snapshot=data.snapshot;
        const valid=new Map(visible.map(item=>[item.id,item]));
        for(const id of selected.keys())selected.set(id,valid.get(id)||null);
        selection();
        const rows=new Map(data.items.filter(r=>!workflow||r.id!==current&&r.kind!=="general"&&r.kind!=="agentTemplate").map(r=>[r.id,r]));
        const start=multiple?"添加知识库…":emptyText;
        chosen.replaceChildren(new Option(start,""));
        for(const item of rows.values()){
          const group=workflow?(item.type==="agent"?"Agent":"普通")+" · ":"";
          chosen.add(new Option(item.name+" · "+group+item.path+" · "+item.id.slice(-8),item.id));
        }
        if(!multiple&&selected.size){
          const [id,item]=selected.entries().next().value;
          if(item&&!rows.has(id))chosen.add(new Option(item.name+" · 已选",id));
          chosen.value=item?id:"";
        }
        chosen.disabled=false;prev.disabled=page<=1;next.disabled=page>=data.pages;
        status.textContent=data.total?"共 "+data.total+" 项 · "+page+" / "+data.pages+" 页":"没有匹配项";
        chosen.onchange=()=>{
          const value=chosen.value,item=rows.get(value);
          if(!multiple){
            if(value&&(!item||selected.has(value)))return;
            selectOne(value,item);
          }else{
            chosen.value="";
            if(!item||selected.has(value))return;
            if(selected.size>=16){fail(Error("最多选择 16 个知识库。"));return;}
            selected.set(value,item);selection();
          }
        };
      }catch(e){
        if(ticket!==queryId)return;
        if(target&&e.code==="PAGE_EXPIRED"){await load();fail(e);return;}
        if(e.status===403||e.status===404){
          chosen.replaceChildren();
          for(const id of selected.keys())selected.set(id,null);
          selection();
        }
        status.textContent="读取失败";fail(e);
        error.append(button("重试",()=>load(target)));
      }
    }

    for(const input of [search,tag])listen(input,()=>load(),(fn,ms)=>{
      queryId++;chosen.disabled=prev.disabled=next.disabled=true;
      clearTimeout(searchTimer);searchTimer=setTimeout(fn,ms);
    });
    category.onchange=type.onchange=()=>load();
    await load();
    return selected;
  }
  function ancestors(graph,node) {
    const seen = new Set(), queue = [node.id];
    for (let i=0;i<queue.length;i++) for (const edge of graph.edges) {
      if (edge.to===queue[i] && !seen.has(edge.from)) {seen.add(edge.from);queue.push(edge.from);}
    }
    return graph.nodes.filter(n=>seen.has(n.id));
  }
  const fields = (schema, prefix, write) => {
    for (const [key, child] of Object.entries(schema?.properties || {})) {
      const path = prefix+"."+key;
      write(path,child.type);
      if (child.type==="object") fields(child,path,write);
      if (child.type==="array") {write(path+".0",child.items.type);fields(child.items,path+".0",write);}
    }
  };
  async function populate(control, graph, node) {
    const parents = ancestors(graph,node);
    const catalogs = {};
    await Promise.all(["function","api"].filter(t=>parents.some(p=>p.type===t)).map(async t=>{
      try {
        if(t==="function"&&await supportsCatalog()){
          const ids=new Set(parents.filter(n=>n.type==="function").map(n=>n.config.functionId).filter(validId));
          catalogs[t]=(await Promise.all([...ids].map(id=>fetchShared("/functions/"+id).catch(()=>null)))).filter(Boolean);
        }else catalogs[t]=await library(t);
      } catch {catalogs[t]=[];}
    }));
    for (const p of parents) {
      const group=element("optgroup"); group.label=p.name+" · "+p.id;
      const add=(key,type)=>group.append(new Option(key+" · "+type,"nodes."+p.id+"."+key));
      add("text","string");
      if (p.type==="start") add("question","string");
      if (p.type==="variable" && p.config.key) add(window.FlowKit.variableNamespace(p.config)+"."+p.config.key,"string");
      if (p.type==="classify") add("category","string");
      if (p.type==="llm" && p.config.format==="structured") {
        add("structured","object");fields(p.config.outputSchema,"structured",add);
      }
      if (p.type==="knowledge") {
        add("reference","string");
        if(p.config.libraryId){
          add("hits","array");add("hits.0","object");
          for(const k of ["text","title","source","kind"])add("hits.0."+k,"string");
          for(const k of ["line","keywordScore","semanticScore","score"])add("hits.0."+k,"number");
          add("knowledge","object");
        }
      }
      if(p.type==="function") {
        add("result","object");
        const version=catalogs.function.find(item=>item.id===p.config.functionId)?.versions?.find(v=>String(v.version)===p.config.functionVersion);
        fields(version?.outputSchema,"result",add);
      }
      if(p.type==="api") {
        add("apiResult","object");
        for (const f of catalogs.api.find(item=>item.id===p.config.apiId)?.outputs||[]) add("apiResult."+f.name,f.type);
      }
      control.append(group);
    }
  }
  function variableOptions(graph,node) {
    const pick=select([["","选择上游变量"],["question","工作流输入 · question"],["text","上游文本 · text"]]);
    pick.className="asset-vars";pick.setAttribute("aria-label","选择上游变量");
    const parents=ancestors(graph,node);
    if(graph.workflowType!=="general"){
      const system=element("optgroup");system.label="系统变量";
      const options=new Map([
        ["system.rewrite","多轮改写"],["system.emotion","情绪识别"],["system.emotion.label","情绪类型"],
        ["system.emotion.intensity","情绪强度"],["system.emotion.reason","识别依据"]
      ]);
      for(const n of parents){
        const key=n.config.systemKey;
        if(n.type==="flowReturn"&&key&&!options.has("system."+key))options.set("system."+key,n.name);
      }
      for(const [path,title] of options)system.append(new Option(title+" · "+path,path));
      pick.append(system);
    }
    for(const [scope,title] of [["session","会话变量"],["message","消息变量"]]){
      const candidates=scope==="session"?graph.nodes:parents;
      const keys=new Set(candidates.filter(p=>p.type==="variable"&&p.config.scope===scope&&p.config.key).map(p=>p.config.key));
      if(!keys.size)continue;
      const group=element("optgroup");group.label=title;
      for(const key of keys)group.append(new Option(scope+"."+key,scope+"."+key));
      pick.append(group);
    }
    return {pick,ready:populate(pick,graph,node)};
  }
  function variables(box,input,graph,node,template) {
    const {pick}=variableOptions(graph,node);
    pick.addEventListener("change",()=>{
      if (!pick.value) return;
      if(template) input.setRangeText("{{"+pick.value+"}}",input.selectionStart,input.selectionEnd,"end");
      else input.value=pick.value;
      input.dispatchEvent(new Event("input",{bubbles:true}));input.focus();pick.value="";
    });
    box.append(pick);
  }
  function prompt(box,input,graph,node) {
    const controls=element("div",null,"asset-inline");
    variables(controls,input,graph,node,true);
    controls.append(button("全屏编辑",()=>{
      const title=box.querySelector("span")?.textContent || "提示词";
      const modal=element("dialog",null,"asset-modal");
      const heading=element("div",null,"asset-inline");
      const area=element("textarea");
      area.value=input.value;area.setAttribute("aria-label",title+"全屏编辑");
      const start=input.selectionStart, end=input.selectionEnd;
      heading.append(element("h2",title),button("收起",()=>modal.close()));
      modal.append(heading);variables(modal,area,graph,node,true);modal.append(area);
      area.oninput=()=>{input.value=area.value;input.dispatchEvent(new Event("input",{bubbles:true}));};
      modal.onclose=()=>{const from=area.selectionStart,to=area.selectionEnd;modal.remove();input.focus();input.setSelectionRange(from,to);};
      document.body.append(modal);modal.showModal();area.focus();area.setSelectionRange(start,end);
    }));
    box.append(controls);
  }

  const blankSchema=()=>({type:"object",properties:{},required:[],additionalProperties:false});
  const types=["string","number","integer","boolean","object","array"];
  const titles=["文本","数值","整数","布尔","对象","数组"];
  function mergeExamples(a,b,path) {
    if (a.type!==b.type) {
      if ([a.type,b.type].every(t=>["integer","number"].includes(t))) return {type:"number"};
      throw Error("示例数组在 "+path+" 包含不同类型，请统一类型或手动定义。");
    }
    if(a.type==="array")return {type:"array",items:mergeExamples(a.items,b.items,path+"[]")};
    if(a.type!=="object")return a;
    const result=blankSchema();
    result.required=a.required.filter(k=>b.required.includes(k));
    for (const k of new Set([...Object.keys(a.properties),...Object.keys(b.properties)])) {
      const left=a.properties[k],right=b.properties[k];
      result.properties[k]=left&&right?mergeExamples(left,right,path+"."+k):left||right;
    }
    return result;
  }
  function fromExample(value) {
    if (value===null) throw Error("null 无法推断字段类型，请改用一个有值的示例。");
    if (Array.isArray(value)) {
      if(!value.length) throw Error("示例数组至少需要一个元素，或在字段树中手动添加。");
      return {type:"array",items:value.map(fromExample).reduce((a,b)=>mergeExamples(a,b,"[]"))};
    }
    if (typeof value==="object") {
      const schema=blankSchema();
      for(const [key,v] of Object.entries(value)) {
        if(!validKey(key)) throw Error("字段名称无效："+key);
        schema.properties[key]=fromExample(v);schema.required.push(key);
      }
      return schema;
    }
    return {type:Number.isInteger(value)?"integer":typeof value};
  }
  const validKey=k=>/^[\p{L}_][\p{L}\p{N}_-]{0,95}$/u.test(k) && !["__proto__","prototype","constructor"].includes(k);
  function schema(box,node,change) {
    const wrap=element("section",null,"asset-section");
    const heading=element("h3","输出字段");
    const note=element("p",null,"field-help"),err=element("p",null,"error-box");err.hidden=true;
    const tree=element("div",null,"asset-tree");
    const build=(definition,name,required,mode,depth)=>{
      const row=element("div",null,"asset-schema-row"), line=element("div",null,"asset-schema-line");
      const key=element("input");key.placeholder="字段名";key.setAttribute("aria-label","字段名");key.value=name;
      const type=select(types.map((t,i)=>[t,titles[i]]));type.value=definition.type;type.setAttribute("aria-label","字段类型");
      const req=element("input");req.type="checkbox";req.checked=required;
      const desc=element("input");desc.placeholder="字段说明";desc.value=definition.description||"";desc.setAttribute("aria-label","字段说明");
      const nested=element("div",null,"asset-nested");
      if(mode==="property") line.append(key,type,label("必填",req),button("移除",()=>row.remove()));
      if(mode==="item") line.append(element("span","元素类型"),type);
      if(mode!=="root") row.append(line,desc);
      row.append(nested);
      const refreshChildren=def=>{
        nested.replaceChildren();
        if(type.value==="object"){
          const children=element("div");
          for(const [k,v] of Object.entries(def.properties||{})) children.append(build(v,k,(def.required||[]).includes(k),"property",depth+1));
          nested.append(children,button("添加字段",()=>{if(depth<12) children.append(build({type:"string"},"",true,"property",depth+1));}));
        } else if(type.value==="array") nested.append(build(def.items||{type:"string"},"",false,"item",depth+1));
      };
      type.onchange=()=>refreshChildren({});
      refreshChildren(definition);
      row.read=()=>{
        const val={type:type.value};
        if(desc.value.trim()) val.description=desc.value.trim();
        if(type.value==="object"){
          val.properties=Object.create(null);val.required=[];val.additionalProperties=false;
          for(const child of nested.firstChild.children){
            const [k,f,must]=child.read();
            if(!validKey(k) || Object.hasOwn(val.properties,k)) throw Error("请检查空白、重复或无效的字段名："+k);
            val.properties[k]=f;if(must) val.required.push(k);
          }
        }
        if(type.value==="array") val.items=nested.firstChild.read()[1];
        return [key.value.trim(),val,req.checked];
      };
      return row;
    };
    const render=s=>tree.replaceChildren(build(s,"",false,"root",0));
    render(node.config.outputSchema||blankSchema());
    const importer=element("details"),sample=element("textarea");sample.placeholder='{"eligible":true,"amount":50}';sample.setAttribute("aria-label","示例 JSON");
    const attempt=action=>{try{action();err.hidden=true;}catch(e){err.textContent=e.message;err.hidden=false;}};
    importer.append(element("summary","从示例 JSON 导入"),sample,button("生成字段树",()=>attempt(()=>{
      const s=fromExample(window.ModelUIParse(sample.value));if(s.type!=="object")throw Error("示例最外层应为对象。");render(s);importer.open=false;
    })));
    const cfg=node.config;
    const allRequired=s=>s.type==="array"?allRequired(s.items):s.type!=="object"||s.additionalProperties===false && Object.keys(s.properties).length===(s.required||[]).length && Object.values(s.properties).every(allRequired);
    note.textContent="正在读取模型的输出能力…";
    window.ModelUIRequest("/model-capabilities").then(info=>{
      const native=info.nativeSchema[cfg.modelId||info.defaultModel] && allRequired(cfg.outputSchema||blankSchema());
      note.textContent=native?"使用模型原生结构约束，服务端逐字段校验。":"使用提示词描述结构，服务端逐项校验类型和必填字段。";
    }).catch(()=>{note.textContent="暂时无法读取模型能力，实际约束方式可在运行记录中查看。";});
    wrap.append(heading,note,importer,tree,button("应用输出字段",()=>attempt(()=>change({outputSchema:tree.firstChild.read()[1]}))),err);
    box.append(wrap);
  }
  function bindingEditor(box,graph,node,inputs,change) {
    const obsolete=Object.keys(node.config.bindings||{}).filter(k=>!inputs.some(f=>f.name===k));
    if(obsolete.length)box.append(element("p","需要移除的旧绑定："+obsolete.join("、"),"field-help"));
    if(!inputs.length && !obsolete.length)return;
    const list=element("div",null,"asset-bindings"),alert=element("p",null,"field-help");
    const readers=[];
    for(const f of inputs) {
      const config=node.config.bindings?.[f.name]||{};
      const card=element("div",null,"asset-binding"),mode=select([["variable","上游变量"],["literal","固定值"]]);
      mode.value=config.source||"variable";
      const path=element("input");path.placeholder="字段路径";
      const value=element("textarea");value.rows=2;value.placeholder=f.type==="string"?"输入文本":"输入 JSON 值";
      path.value=config.path||"";value.value=config.value===undefined?"":f.type==="string"?config.value:JSON.stringify(config.value);
      const varArea=element("div");varArea.append(path);variables(varArea,path,graph,node,false);
      const redraw=()=>{varArea.hidden=mode.value!=="variable";value.hidden=mode.value!=="literal";};
      mode.onchange=redraw;redraw();
      card.append(element("strong",f.name+" · "+f.type+(f.required?" · 必填":"")),mode,varArea,value);
      readers.push(()=>{
        if(mode.value==="variable")return path.value.trim()?{source:"variable",path:path.value.trim()}:null;
        if(!value.value && f.type!=="string")return null;
        return {source:"literal",value:f.type==="string"?value.value:window.ModelUIParse(value.value)};
      });
      list.append(card);
    }
    list.append(button("应用输入映射",()=>{
      try {
        const bindings=Object.create(null);
        inputs.forEach((f,i)=>{const bind=readers[i]();if(bind)bindings[f.name]=bind;else if(f.required)throw Error("请填写 "+f.name);});
        change({bindings});
      } catch(e){alert.textContent=e.message;}
    }),alert);
    box.append(list);
  }
  async function resource(box,graph,node,change) {
    const [,title,url]=entries[node.type], section=element("section",null,"asset-section"), link=element("a","管理"+title);
    link.href="./"+url;link.target="_blank";link.rel="noopener";
    section.append(link);box.append(section);
    try {
      const cfg=node.config, isFunction=node.type==="function",isKnowledge=node.type==="knowledge";
      const idKey=isFunction?"functionId":isKnowledge?"libraryId":"apiId";
      const choose=(value,target)=>{
        if(value===(cfg[idKey]||""))return;
        const update={[idKey]:value};
        if(isFunction)update.functionVersion=target?String(target.latestVersion):"";
        if(!isKnowledge)update.bindings={};
        change(update);
      };
      const placeholder=isKnowledge?"使用内置示例库":"请选择"+title;
      let asset;
      if((isFunction||isKnowledge)&&await supportsCatalog()){
        const selected=await resourcePicker(section,isFunction?"functions":"knowledge","选择"+title,[cfg[idKey]],choose,placeholder);
        asset=selected.get(cfg[idKey]);
        if(asset&&isFunction)asset=await fetchShared("/functions/"+asset.id);
      }else{
        const items=await library(node.type);
        if(!section.isConnected)return;
        const options=items.filter(i=>!isFunction || i.versions?.length).map(i=>[i.id,i.name]);
        const chosen=select([["",placeholder],...options]);
        if(cfg[idKey]&&!options.some(([id])=>id===cfg[idKey]))chosen.add(new Option("引用已停用 · "+cfg[idKey],cfg[idKey]));
        chosen.value=cfg[idKey]||"";chosen.setAttribute("aria-label","选择"+title);
        section.append(label("选择"+title,chosen));
        chosen.onchange=()=>choose(chosen.value,items.find(i=>i.id===chosen.value));
        asset=items.find(i=>i.id===cfg[idKey]);
      }
      if(!asset||!section.isConnected)return;
      if(isKnowledge){
        const top=element("input");top.type="number";top.min="1";top.max="10";top.value=cfg.topK||5;
        top.onchange=()=>{if(top.reportValidity())change({topK:top.value});};
        const tags=element("input");tags.value=(cfg.contentTags||[]).join("，");
        tags.placeholder="按任一标签召回，留空不限";
        section.append(label("最多返回条数",top),label("召回内容标签",tags),
          button("应用召回范围",()=>change({contentTags:readTags(tags)})));
        return;
      }
      let inputs=asset.inputs||[];
      if(isFunction){
        const versions=select(asset.versions.map(v=>[String(v.version),"v"+v.version]));versions.value=cfg.functionVersion;
        versions.onchange=()=>{
          const selected=asset.versions.find(v=>String(v.version)===versions.value);
          const previous=asset.versions.find(v=>String(v.version)===cfg.functionVersion);
          const oldTypes=previous?.inputSchema.properties||{}, newTypes=selected.inputSchema.properties;
          const dropped=Object.keys(cfg.bindings||{}).filter(k=>!newTypes[k] || oldTypes[k]?.type!==newTypes[k]?.type);
          const missing=(selected.inputSchema.required||[]).filter(k=>!Object.hasOwn(cfg.bindings||{},k)||dropped.includes(k));
          const bindings=Object.fromEntries(Object.entries(cfg.bindings||{}).filter(([k])=>!dropped.includes(k)));
          if(dropped.length || missing.length) {
            section.querySelector(".asset-version-change")?.remove();
            const notice=element("div",null,"asset-version-change");
            const version=versions.value;
            notice.append(element("p",["切换至 v"+version,dropped.length?"移除旧绑定："+dropped.join("、"):"",missing.length?"需填写："+missing.join("、"):""].filter(Boolean).join("。"),"field-help"),
              button("确认切换版本",()=>change({functionVersion:version,bindings})),
              button("取消",()=>{versions.value=cfg.functionVersion;notice.remove();}));
            section.append(notice);
          } else change({functionVersion:versions.value,bindings});
        };
        section.append(label("执行版本",versions));
        if(String(asset.latestVersion)!==cfg.functionVersion)section.append(element("p","可手动升级至 v"+asset.latestVersion,"field-help"));
        const inputSchema=asset.versions.find(v=>String(v.version)===cfg.functionVersion)?.inputSchema;
        inputs=Object.entries(inputSchema?.properties||{}).map(([name,s])=>({name,type:s.type,required:inputSchema.required?.includes(name)}));
      }
      bindingEditor(section,graph,node,inputs,change);
    } catch(e){section.append(element("p",title+"目录读取失败："+e.message,"error-box"));}
  }
  const readTags=input=>[...new Set(input.value.split(/[,，、]/).map(v=>v.trim()).filter(Boolean))];
  async function composition(box,node,change){
    const area=element("section",null,"asset-section");box.append(area);
    try{
      if(node.type==="flowSlot" && node.config.agentRole==="flow"){
        area.append(element("p","由 Agent 的流程选择填入。","field-help"));return;
      }
      if(node.type==="flowSlot"){
        if(await supportsCatalog()){
          await resourcePicker(area,"workflows","业务工作流",[node.config.workflowId],workflowId=>change({workflowId}));
          return;
        }
        let page,cursor="",choices=[["","请选择业务工作流"]];
        do{page=await ModelWorkspace.list({limit:100,cursor});choices.push(...page.items.filter(w=>w.kind!=="general").map(w=>[w.id,w.name]));cursor=page.nextCursor;}while(cursor);
        const pick=select(choices);pick.value=node.config.workflowId;pick.onchange=()=>change({workflowId:pick.value});area.append(label("业务工作流",pick));return;
      }
      const paged=await supportsCatalog();
      const catalogs=paged?null:await library("knowledge");
      const tags=element("input");tags.value=(node.config.contentTags||[]).join("，");
      const contentTags=()=>readTags(tags);
      if(node.config.agentRole==="resources"){
        const ids=node.config.libraries||[];
        const resources=paged?await selectedItems("knowledge",ids):catalogs;
        const names=ids.map(id=>resources.find(k=>k.id===id)?.name||id);
        area.append(element("p",names.length?"已绑定知识库："+names.join("、"):"知识库由 Agent 的资源选择提供。","field-help"),
          label("召回内容标签",tags),element("p","多个标签匹配任一；留空会检索所绑定库的全部有效 FAQ 和切片。","field-help"),
          button("应用召回范围",()=>change({contentTags:contentTags()})));
        return;
      }
      if(paged){
        const selected=await resourcePicker(area,"knowledge","知识库（可多选）",node.config.libraries||[],null);
        area.append(label("内容标签（逗号分隔）",tags),
          button("应用召回范围",()=>change({libraries:[...selected.keys()],contentTags:contentTags()})));
        return;
      }
      const picked=element("select");picked.multiple=true;
      catalogs.forEach(k=>{const opt=new Option(k.name,k.id);opt.selected=node.config.libraries?.includes(k.id);picked.add(opt);});
      area.append(label("知识库（可多选）",picked),label("内容标签（逗号分隔）",tags),
        button("应用召回范围",()=>change({libraries:[...picked.selectedOptions].map(o=>o.value),contentTags:contentTags()})));
    }catch(e){area.append(element("p",e.message,"error-box"));}
  }
  window.NodeAssets={variables,variableOptions,prompt,schema,resource,composition,blankSchema,recovery};
})();
