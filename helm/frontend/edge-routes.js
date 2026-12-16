(() => {
  "use strict";
  const labels={rule:"规则",intent:"意图",default:"兜底",normal:"普通"};
  const operators={eq:"等于",ne:"不等于",contains:"包含",exists:"字段存在",gt:"大于",gte:"大于等于",lt:"小于",lte:"小于等于"};
  const rank={rule:0,intent:1,default:2};
  function normalize(r) {
    if(!r || !Object.hasOwn(rank,r.kind))throw Error("未知的连线路由类型。");
    if(r.kind==="default")return {kind:"default"};
    const priority=r.priority,field=r.field ?? (r.kind==="intent"?"intent":"");
    if(!Number.isInteger(priority)||priority<1||priority>9999)throw Error("优先级应为 1 至 9999 的整数。");
    if(!/^[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)*$/u.test(field)||field.length>256)throw Error("请填写来源节点输出中的字段。");
    if(r.kind==="intent"){
      if(typeof r.intent!=="string"||!r.intent.trim()||r.intent.length>100)throw Error("请填写意图标识。");
      return {kind:r.kind,field,intent:r.intent.trim(),priority,...(r.description?{description:String(r.description).slice(0,512)}:{})};
    }
    if(Number.isInteger(r.value)&&!Number.isSafeInteger(r.value))throw Error("数值超出安全整数范围，请把长编号设为文本。");
    if(r.op==="contains" && r.value==="")throw Error("包含规则需要非空值。");
    if(!Object.hasOwn(operators,r.op))throw Error("未知规则运算符。");
    if(r.op!=="exists" && (r.value===undefined || (r.value!==null && typeof r.value==="object")))throw Error("需要一个可比较的值。");
    if(["gt","gte","lt","lte"].includes(r.op)&&!Number.isFinite(r.value))throw Error("大小比较需要数值。");
    return {kind:"rule",field,op:r.op,...(r.op==="exists"?{}:{value:r.value}),priority};
  }
  function validate(edges){
    const groups=new Map();
    for(const e of edges){const id=e.from+"/"+e.port;if(!groups.has(id))groups.set(id,[]);groups.get(id).push(e);}
    for(const set of groups.values()){
      if(!set.some(e=>e.route))continue;
      if(set.some(e=>!e.route)||set.filter(e=>e.route.kind==="default").length!==1)throw Error("每组路由必须全部有类型，并且只有一条兜底边。");
      const keys=set.filter(e=>e.route.kind!=="default").map(e=>e.route.kind+":"+e.route.priority);
      if(new Set(keys).size!==keys.length)throw Error("同类路由的优先级不能重复。");
    }
  }
  function matches(r,data) {
    if(r.kind==="default")return true;
    const a=r.field.split(".").reduce((v,k)=>v!=null&&Object.hasOwn(v,k)?v[k]:undefined,data);
    if(a===undefined)return false;
    if(r.kind==="intent")return a===r.intent;
    if(r.op==="exists")return true;
    if(r.op==="contains")return (Array.isArray(a)||typeof a==="string"&&typeof r.value==="string")&&a.includes(r.value);
    if(r.op==="eq")return a===r.value;
    if(r.op==="ne")return a!==r.value;
    if(typeof a!=="number"||typeof r.value!=="number")return false;
    return {gt:a>r.value,gte:a>=r.value,lt:a<r.value,lte:a<=r.value}[r.op];
  }
  function choose(edges,data){
    if(!edges.some(e=>e.route))return edges;
    const sorted=[...edges].sort((a,b)=>rank[a.route.kind]-rank[b.route.kind] || (a.route.priority||0)-(b.route.priority||0));
    const hit=sorted.find(e=>matches(e.route,data));return hit?[hit]:[];
  }
  function title(r){
    if(!r)return "普通连线";
    if(r.kind==="default")return "兜底";
    if(r.kind==="intent"){
      const name=r.intent==="$binding"?"所选业务流程":r.description&&/^flow_[\da-f-]{36}$/i.test(r.intent)?r.description:r.intent;
      return "意图 · "+name;
    }
    return "规则 · "+r.field+" "+operators[r.op]+(r.op==="exists"?"":" "+r.value);
  }
  function editor(edge,save,{binding=false,creating=false}={}){
    const root=document.createElement("section");root.className="edge-route-form asset-section";
    const form=document.createElement("form");root.append(form);
    const make=(tag,txt)=>{const el=document.createElement(tag);if(txt!=null)el.textContent=txt;return el;};
    const label=(text,input)=>{const l=make("label");l.className="form-field";l.append(make("span",text),input);form.append(l);input.setAttribute("aria-label",text);return l;};
    const select=(entries,value)=>{const c=make("select");for(const [id,name] of Object.entries(entries))c.add(new Option(name,id));c.value=value;return c;};
    const r=edge.route||{}, kind=select(creating?{rule:"规则边",intent:"意图边"}:{normal:"普通连线",rule:"规则边",intent:"意图边",default:"兜底边"},r.kind||"normal");
    if(binding){
      form.append(make("strong","按所选业务流程生成意图边"));
      const help=make("p","模板会为每个已选业务流程生成一条意图边。具体标识、识别说明和优先级在相应的 Agent 主画布上编辑。");
      help.className="field-help";form.append(help);
    }else label("连线类型",kind);
    const names=make("div");form.append(names);
    function render(){
      names.replaceChildren();const k=kind.value;const controls={};
      const add=(key,text,input,value)=>{const wrapper=make("label");wrapper.className="form-field";wrapper.append(make("span",text),input);input.setAttribute("aria-label",text);if(value!=null)input.value=value;controls[key]=input;names.append(wrapper);return input;};
      if(k==="rule"||k==="intent"){
        add("field","来源输出字段",make("input"),r.field||(k==="intent"?"intent":"question"));
        if(k==="intent" && !binding){
          add("intent","意图标识",make("input"),r.intent||"");
          add("description","意图说明或示例问法",make("input"),r.description||"");
        }
        else if(k==="rule"){
          const op=add("op","比较方式",select(operators,r.op||"eq"));
          const value=add("value","比较值",make("input"),typeof r.value==="string"?r.value:r.value==null?"":JSON.stringify(r.value));
          const type=add("type","值类型",select({string:"文本",number:"数字",boolean:"布尔值",null:"空值"},r.value===null?"null":typeof r.value==="undefined"?"string":typeof r.value));
          const refresh=()=>{type.parentElement.hidden=op.value==="exists";value.parentElement.hidden=op.value==="exists"||type.value==="null";};
          op.onchange=()=>{if(["gt","gte","lt","lte"].includes(op.value))type.value="number";refresh();};type.onchange=refresh;refresh();
        }
        if(!binding){
          const pr=add("priority","同类优先级（数字越小越先匹配）",make("input"),r.priority||100);
          pr.type="number";pr.min="1";pr.max="9999";pr.step="1";
        }
      }
      const err=make("p");err.className="field-help";err.setAttribute("role","alert");
      const go=make("button",creating?"添加到画布":"应用连线配置");go.className="outline";go.type="submit";names.append(go,err);
      form.onsubmit=e=>{e.preventDefault();try{
        if(k==="normal"){save(null);return;}
        if(binding){save(normalize({...r,field:controls.field.value.trim()}));return;}
        let route={kind:k};
        if(k!=="default"){
          Object.assign(route,{priority:Number(controls.priority.value),field:controls.field.value.trim()});
          if(k==="intent"){route.intent=controls.intent.value;route.description=controls.description.value.trim();}
          else{
            route.op=controls.op.value;
            if(route.op!=="exists"){
              let val=controls.value.value;
              if(controls.type.value==="number"){if(!val.trim()||!Number.isFinite(Number(val)))throw Error("请填入数值。");val=Number(val);}
              if(controls.type.value==="boolean"){if(!["true","false"].includes(val.trim()))throw Error("请输入 true 或 false。");val=val.trim()==="true";}
              route.value=controls.type.value==="null"?null:val;
            }
          }
        }
        save(normalize(route));
      }catch(ex){err.textContent=ex.message;}};
    }
    kind.onchange=render;render();
    return root;
  }
  window.EdgeRoutes={normalize,validate,choose,title,editor};
})();
