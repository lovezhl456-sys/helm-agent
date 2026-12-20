(function(){
  "use strict";
  const scenes=FlowKit.scenes;
  const byId=new Map(scenes.map(scene=>[scene.id,scene]));
  const groups=[...new Set(scenes.map(scene=>scene.group).filter(Boolean))];
  function options(select){
    select.replaceChildren(new Option(byId.get("blank").name,"blank"));
    for(const group of groups){
      const section=document.createElement("optgroup");section.label=group;
      for(const scene of scenes.filter(s=>s.group===group))section.append(new Option(scene.name,scene.id));
      select.append(section);
    }
  }
  class Preview{
    constructor(host,change){
      this.host=host;this.change=change;this.version=0;this.ready=false;
      host.innerHTML=`<h3 data-part="name"></h3><p data-part="description"></p><p class="scene-meta" data-part="meta"></p>
        <dl><dt data-part="sampleLabel">默认测试输入</dt><dd class="scene-sample" data-part="sample"></dd>
        <dt>预期结果</dt><dd data-part="expected"></dd></dl>
        <div class="scene-binding" data-part="binding" hidden><label>文档读取工具<select data-part="tool"></select></label>
        <p data-part="status" role="status"></p><a href="./mcp.html" target="_blank" rel="noopener">配置 MCP 工具 ↗</a>
        <button type="button" data-part="retry">重新读取</button></div>`;
      this.ui=Object.fromEntries([...host.querySelectorAll("[data-part]")].map(el=>[el.dataset.part,el]));
      this.ui.tool.onchange=()=>{this.ready=!!this.ui.tool.value;this.change();};
      this.ui.retry.onclick=()=>this.select(this.id);
    }
    async select(id){
      const scene=byId.get(id),ui=this.ui,version=++this.version;
      this.id=id;this.ready=!scene.tool;
      ui.name.textContent=scene.name;ui.description.textContent=scene.description;
      ui.meta.textContent=scene.nodes+" 个节点 · "+(scene.models?(scene.models+" 个大模型节点"):"内置节点")+(scene.tool?" · MCP":"");
      ui.sampleLabel.hidden=ui.sample.hidden=!scene.inputs.length;ui.sample.textContent=scene.inputs[0]?.text||"";
      ui.expected.textContent=scene.expected;ui.binding.hidden=!scene.tool;
      ui.tool.replaceChildren();ui.tool.disabled=true;ui.status.textContent="";ui.retry.hidden=true;this.change();
      if(!scene.tool)return;
      if(!/^https?:$/.test(location.protocol)){ui.status.textContent="请从本机工作台打开此场景以连接 MCP 服务。";return;}
      ui.status.textContent="正在读取已登记的文档工具…";
      try{
        const {items}=await ModelWorkspace.servers();if(this.version!==version)return;
        const choices=items.filter(s=>s.tools.some(t=>t.name===scene.tool&&t.inputSchema?.properties?.url?.type==="string"));
        if(!choices.length){
          ui.status.textContent="请先接入提供 "+scene.tool+" 的 MCP 服务，然后重新读取。";ui.retry.hidden=false;return;
        }
        if(choices.length>1)ui.tool.add(new Option("请选择服务",""));
        for(const server of choices)ui.tool.add(new Option(server.name+" / "+scene.tool,server.id+"/"+scene.tool));
        const requested=new URLSearchParams(location.search).get("tool");
        if(requested&&[...ui.tool.options].some(o=>o.value===requested))ui.tool.value=requested;
        ui.tool.disabled=false;ui.status.textContent="";this.ready=!!ui.tool.value;this.change();
      }catch(e){if(this.version===version){ui.status.textContent=e.message;ui.retry.hidden=false;}}
    }
    graph(){
      if(!this.ready)throw Error("请先选择场景所需的文档读取工具。");
      return FlowKit.example(this.id,this.ui.tool.value);
    }
  }
  function bindEditor({apply,locked,beforeCreate}){
    const dialog=document.querySelector("#templates"),open=document.querySelector("#open-templates");
    const find=q=>dialog.querySelector(q),menu=find("#template-list"),select=find("#scene-select");
    const load=find("#load-scene"),create=find("#create-scene"),closeButton=find("#close-templates"),error=find("#scene-error");
    const online=/^https?:$/.test(location.protocol);
    let busy=false,request=null;
    const preview=new Preview(find("#scene-preview"),sync);
    function sync(){
      for(const b of menu.querySelectorAll("[data-scene]")){b.setAttribute("aria-pressed",b.dataset.scene===preview.id);b.disabled=busy;}
      select.disabled=closeButton.disabled=busy;
      load.disabled=create.disabled=busy||locked()||!preview.ready;
      create.hidden=!online;
    }
    function pick(id){if(busy)return;select.value=id;error.textContent="";void preview.select(id);}
    options(select);
    for(const group of [...groups,""]){
      if(group){const heading=document.createElement("h3");heading.textContent=group;menu.append(heading);}
      for(const s of scenes.filter(s=>s.group===group)){
        const b=document.createElement("button");b.type="button";b.className="scene-row";b.dataset.scene=s.id;
        b.innerHTML=FlowKit.icon(s.icon);b.append(document.createTextNode(s.name));b.onclick=()=>pick(s.id);menu.append(b);
      }
    }
    select.onchange=()=>pick(select.value);
    open.onclick=()=>{if(locked())return;pick(preview.id||"refund-intake");dialog.showModal();};
    closeButton.onclick=()=>dialog.close();
    dialog.addEventListener("click",e=>{if(e.target===dialog&&!busy)dialog.close();});
    dialog.addEventListener("cancel",e=>{if(busy)e.preventDefault();});
    load.onclick=()=>{
      if(busy||locked())return;
      try{if(apply(preview.graph()))dialog.close();}catch(e){error.textContent=e.message;}
    };
    create.onclick=async()=>{
      if(busy||locked()||!preview.ready)return;
      busy=true;error.textContent="";sync();preview.host.inert=true;
      try{
        const graph=preview.graph(),fingerprint=JSON.stringify(graph);
        if(request?.fingerprint!==fingerprint)request={fingerprint,key:crypto.randomUUID()};
        if(preview.id!=="blank")await window.TemplateChecks?.prepare(graph,{},true);
        await beforeCreate();
        const result=await ModelWorkspace.create(graph,request.key);
        location.assign(ModelWorkspace.workflowURL(result.id));
        dialog.close();request=null;
      }catch(e){error.textContent=e.message;}
      finally{busy=false;preview.host.inert=false;sync();}
    };
  }
  window.ModelScenarios={options,Preview,bindEditor};
})();
