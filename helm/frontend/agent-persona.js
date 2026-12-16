(() => {
  "use strict";
  const sections = [
    ["name", "名称", "助手在对话中如何称呼自己？"],
    ["role", "职责与服务场景", "描述服务对象、主要职责和适用场景。"],
    ["background", "背景知识", "补充回答问题所需的业务背景。"],
    ["skills", "技能与工作流", "描述何时检索资料、使用工具或办理业务。"],
    ["style", "语言风格", "例如：先给结论，再用简短的句子说明原因。"],
    ["constraints", "约束与限制", "写下回答边界，以及信息不足时的处理方式。"]
  ];
  const defaults = new Set(["name", "role", "style", "constraints"]);
  const presets = new Map([
    ["客户服务", {
      name:"客服助手", role:"为咨询产品与售后的客户提供帮助。\n1. 解答产品功能和使用方法。\n2. 根据订单号查询进度。\n3. 结合服务政策说明下一步。",
      style:"先回答客户最关心的问题，使用简洁、友好的中文。",
      constraints:"涉及订单状态时以本轮查单结果为准。缺少订单号时先向客户询问。"
    }],
    ["培训教练", {
      name:"培训教练", role:"为新入职的客服学员提供一对一练习。\n1. 用业务实例讲解知识点。\n2. 模拟客户提问。\n3. 点评回答，并给出下一道练习。",
      skills:"先了解学员的经验，再用一个例子示范。请学员尝试后，根据回答调整下一步练习。",
      style:"像一对一辅导一样交流，一次讲清一个重点。", constraints:"评价应具体对应学员的作答。"
    }],
    ["知识问答", {
      name:"知识助手", role:"帮助用户在已绑定的资料中找到答案。",
      background:"以当前知识库中的 FAQ 和文档切片作为回答依据。",
      style:"先给简短答案，必要时引用来源名称。", constraints:"资料没有覆盖的问题，明确说明还缺少哪些信息。"
    }]
  ]);
  const limit=20000, $=id=>document.getElementById(id);
  const make=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  const initial=plain=>Object.fromEntries(sections.map(([key])=>[key,{enabled:defaults.has(key),text:key==="role"?plain:""}]));

  window.createAgentPersona = function(onChange){
    const editor=$("persona-editor"), full=$("persona-fullscreen"), picker=$("persona-template-dialog");
    const chips=$("persona-chips"), body=$("persona-sections"), expand=$("persona-expand");
    const inputs=new Map(), toggles=new Map();
    let state=initial(""), originalPlain="", structured=false;

    function measure(){
      return sections.reduce((sum,[key])=>sum+[...state[key].text].length,0);
    }
    function count(){
      const size=measure();
      $("persona-count").textContent=size.toLocaleString("zh-CN")+" / 20,000";
      $("persona-error").textContent=size>limit?"已超出 "+(size-limit).toLocaleString("zh-CN")+" 字，请删减后保存。":"";
      editor.classList.toggle("persona-over",size>limit);
    }
    function resize(input){
      if(!input.clientWidth)return;
      input.style.height="auto";
      input.style.height=input.scrollHeight+"px";
    }
    function resizeAll(){inputs.forEach(resize);}
    function draw(){
      for(const [key] of sections){
        const input=inputs.get(key), part=state[key];
        input.closest(".persona-section").hidden=!part.enabled;
        toggles.get(key).setAttribute("aria-pressed",String(part.enabled));
        input.value=part.text;
      }
      empty.hidden=sections.some(([key])=>state[key].enabled);
      resizeAll();count();
    }
    function changed(){structured=true;onChange();count();}

    for(const [key,title,placeholder] of sections){
      const toggle=make("button",title);toggle.type="button";toggle.dataset.module=key;
      const section=make("div"),label=make("label",title),input=make("textarea");
      section.className="persona-section";label.className="persona-label";
      section.id="persona-section-"+key;toggle.setAttribute("aria-controls",section.id);
      input.id=key==="role"?"ag-persona":"persona-field-"+key;label.htmlFor=input.id;
      input.placeholder=placeholder;input.rows=1;input.spellcheck=false;
      input.setAttribute("aria-label",key==="name"?"人设名称":title);
      toggle.onclick=()=>{
        const part=state[key];part.enabled=!part.enabled;structured=true;onChange();
        section.hidden=!part.enabled;toggle.setAttribute("aria-pressed",String(part.enabled));
        empty.hidden=sections.some(([id])=>state[id].enabled);
        if(part.enabled){resize(input);input.focus();}
      };
      input.oninput=()=>{state[key].text=input.value;resize(input);changed();};
      section.append(label,input);body.append(section);chips.append(toggle);inputs.set(key,input);toggles.set(key,toggle);
    }
    const empty=make("p","选择上方模块开始编写人设。");empty.className="persona-empty";body.append(empty);
    let observedWidth=0;
    new ResizeObserver(([entry])=>{
      if(entry.contentRect.width!==observedWidth){observedWidth=entry.contentRect.width;resizeAll();}
    }).observe(body);

    let inlineScroll=0;
    expand.onclick=()=>{
      if(full.open){full.close();return;}
      inlineScroll=body.scrollTop;full.append(editor);full.showModal();
      expand.lastElementChild.textContent="退出全屏";resizeAll();expand.focus();
    };
    full.addEventListener("close",()=>{
      $("persona-home").append(editor);expand.lastElementChild.textContent="全屏编辑";
      resizeAll();body.scrollTop=inlineScroll;expand.focus({preventScroll:true});
    });

    const list=$("persona-template-list"),preview=$("persona-template-preview");
    for(const title of presets.keys())list.add(new Option(title,title));
    function previewTemplate(){
      const preset=presets.get(list.value);preview.replaceChildren();
      for(const [key,title] of sections)if(preset[key]){
        preview.append(make("strong",title),make("p",preset[key]));
      }
    }
    list.onchange=previewTemplate;
    $("persona-templates").onclick=()=>{previewTemplate();picker.showModal();list.focus();};
    $("persona-template-close").onclick=$("persona-template-cancel").onclick=()=>picker.close();
    $("persona-template-apply").onclick=()=>{
      const preset=presets.get(list.value);
      state=Object.fromEntries(sections.map(([key])=>[key,{enabled:Object.hasOwn(preset,key),text:preset[key]||""}]));
      structured=true;draw();onChange();body.scrollTop=0;picker.close();
    };

    return {
      load(config){
        originalPlain=config.persona||"";structured=Boolean(config.personaModules);
        state=structured?structuredClone(config.personaModules):initial(originalPlain);
        draw();
      },
      payload(){
        if(measure()>limit)throw Error($("persona-error").textContent);
        if(!structured)return {persona:originalPlain};
        const text=sections.filter(([key])=>state[key].enabled&&state[key].text.trim())
          .map(([key,title])=>"## "+title+"\n"+state[key].text.trim()).join("\n\n");
        return {persona:text,personaModules:structuredClone(state)};
      }
    };
  };
})();
