(() => {
  "use strict";
  const $=id=>document.getElementById(id),{el,action,empty}=WorkspaceUI;
  const titles={view:"查看",edit:"编辑",debug:"调试",review:"质检",apply:"申请发布",register:"登记稳定版",publishKnowledge:"发布共享知识",approve:"批准放量",withdraw:"撤销实验",stop:"紧急停流",manage:"管理成员",evidence:"查看受限证据"};
  const kinds={agents:"Agent",workflows:"工作流",knowledge:"知识库",functions:"函数",apis:"API",mcp:"MCP 工具",models:"模型"};
  const events={...titles,grant:"更新授权",revoke:"撤权",login:"登录",enable:"启用团队",separation:"审批规则",rotate:"换密钥",invite:"邀请成员",handover:"交接",reject:"驳回申请",receipt:"查看已完成回执",rollback:"自动回滚",PUT:"更新",POST:"提交",DELETE:"删除",PATCH:"修改",GET:"查看"};
  const tabs={members:"成员与授权",tasks:"待办交接",history:"操作记录",profile:"我的权限"};
  const taskTypes={approval:"放量申请",repair:"修复单",inspection:"巡检",batch:"回归批次",gate:"准入报告"};
  async function api(path,method="GET",body){
    try{
      return await ModelUIRequest("/team"+path,{method,...(body?{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})});
    }catch(error){
      if(error.status===401&&state?.authenticated){
        state=null;user=null;
        for(const dialog of document.querySelectorAll("dialog[open]"))dialog.close();
        $("team-home").hidden=true;
        location.reload();
      }
      throw error;
    }
  }
  let user,state,admin=false,all=[],activeTab,cursor,editing,taskVersion=0,focusBefore;
  let taskRead=0,auditRead=0;
  function note(text=""){
    $("message").hidden=!text;$("message").textContent=text;
  }
  function handler(fn,to=note){
    return async e=>{
      e?.preventDefault();
      const button=e?.submitter||e?.currentTarget;
      if(button?.tagName==="BUTTON")button.disabled=true;
      try{await fn(e);}catch(err){to(err.message);}
      finally{if(button?.tagName==="BUTTON")button.disabled=false;}
    };
  }
  function cell(label,detail){
    const d=el("div");d.append(el("strong","",label));
    if(detail)d.append(el("small","",detail));return d;
  }
  function show(dialog){
    focusBefore=document.activeElement;dialog.showModal();
  }
  function permitted(row){return row.actions.map(k=>titles[k]).filter(Boolean).join("、")||"未授予操作权限";}
  function objects(row){
    return Object.entries(row.resources).filter(([,v])=>v.length).map(([k,v])=>kinds[k]+" · "+(v.includes("*")?"全部":v.length+" 项")).join("，")||"未指定业务对象";
  }
  function differences(saved,draft){
    const panel=el("div","tm-differences");
    const add=(label,now,mine)=>{
      if(now===mine)return;
      panel.append(el("strong","",label),el("span","",now||"无"),el("span","",mine||"无"));
    };
    panel.append(el("strong","","对照项"),el("strong","","最新修订 "+saved.revision),el("strong","","我的输入"));
    add("成员名称",saved.name,draft.name);
    add("状态",saved.active?"启用":"停用",draft.active?"启用":"停用");
    add("权限",permitted({...saved,actions:[...saved.actions].sort()}),permitted({...draft,actions:[...draft.actions].sort()}));
    const ids=v=>v?.includes("*")?"全部":[...v||[]].sort().join("、");
    for(const [k,label] of Object.entries(kinds))add(label,ids(saved.resources[k]),ids(draft.resources[k]));
    if(panel.children.length===3)panel.append(el("span","","授权内容一致，修订已变更。"));
    return panel;
  }
  function renderMembers(){
    const q=$("member-search").value.trim().toLowerCase(),host=$("member-list");
    const matches=all.filter(m=>[m.name,m.id].some(s=>s.toLowerCase().includes(q)));
    host.replaceChildren();
    for(const m of matches){
      const line=el("div","tm-row"),text=cell(m.name,m.id);
      text.append(el("small","", (m.active?"已启用":"已停用")+" · 修订 "+m.revision));
      const edit=action("编辑权限","ws-link",()=>editMember(m));
      edit.setAttribute("aria-label","编辑 "+m.name+" 的权限");edit.dataset.id=m.id;
      line.append(text,el("div","",permitted(m)),el("div","tm-muted",objects(m)),edit);host.append(line);
    }
    if(!matches.length)host.append(empty("没有符合条件的成员","请更换姓名或成员编号。"));
  }
  async function members(){
    const rows=await api("/members");all=rows.items;
    $("actor").replaceChildren(new Option("全部成员",""),new Option("风险巡检","system"),...all.map(m=>new Option(m.name,m.id)));
    renderMembers();
  }
  function readMember(){
    const actions=Object.keys(titles).filter(k=>$("action-"+k).checked),resources={};
    for(const k of Object.keys(kinds)){
      if($("all-"+k).checked)resources[k]=["*"];
      else{
        const ids=$("ids-"+k).value.trim().split(/[\s,，、]+/).filter(Boolean);
        if(ids.includes("*"))throw Error("全部对象请使用明确的勾选框。");
        if(ids.length)resources[k]=Array.from(new Set(ids));
      }
    }
    const result={actions,resources,name:$("member-name").value.trim(),active:$("active").checked,reason:$("reason").value.trim(),rotate:$("rotate").checked};
    if(editing)result.revision=editing.revision;
    return result;
  }
  function preview(){
    try{
      const m=readMember();
      $("grant-preview").textContent=m.active?permitted(m)+"。"+objects(m)+"。":"停用后，将拒绝该成员后续请求，历史归属仍保留。";
    }catch(e){$("grant-preview").textContent=e.message;}
  }
  function toggle(label,id,on){
    const l=el("label"),input=el("input");input.id=id;input.type="checkbox";input.checked=on;l.append(input,label);return l;
  }
  let scopeType,scopePage=1,scopeTerm="",requestNumber=0;
  const chosen=new Set();
  function scopeSummary(){
    $("scope-size").textContent="已选 "+chosen.size+" 项";
    $("scope-clear").disabled=!chosen.size;
  }
  async function scopeResults(page){
    const turn=++requestNumber;
    const box=$("scope-options");
    $("scope-prev").disabled=$("scope-next").disabled=true;
    $("scope-page").textContent="正在查找…";
    box.replaceChildren();
    try{
      const data=await api("/objects?"+new URLSearchParams({kind:scopeType,page,q:scopeTerm}));
      if(turn!==requestNumber||!$("scope-modal").open)return;
      scopePage=data.page;
      $("scope-page").textContent="第 "+scopePage+" 页";
      $("scope-prev").disabled=scopePage===1;$("scope-next").disabled=!data.more;
      if(!data.items.length)box.append(empty(scopeTerm?"没有匹配的对象":"暂无可选对象",scopeTerm?"换个名称或编号试试。":"创建资源后再来授权。"));
      for(const item of data.items){
        const label=el("label","tm-choice"),check=el("input");
        check.type="checkbox";check.checked=chosen.has(item.id);
        check.onchange=()=>{if(check.checked)chosen.add(item.id);else chosen.delete(item.id);scopeSummary();};
        label.append(check,cell(item.name,item.name===item.id?"":item.id));box.append(label);
      }
      box.scrollTop=0;
    }catch(e){if(turn===requestNumber){$("scope-page").textContent="未能读取";box.append(el("p","ws-error",e.message));}}
  }
  function selectObjects(k){
    scopeType=k;scopeTerm=$("scope-query").value="";chosen.clear();
    for(const id of readMember().resources[k]||[])chosen.add(id);
    $("scope-title").textContent="选择"+kinds[k];
    scopeSummary();$("scope-modal").showModal();$("scope-query").focus();void scopeResults(1);
  }
  $("scope-search").onsubmit=e=>{e.preventDefault();scopeTerm=$("scope-query").value.trim();void scopeResults(1);};
  $("scope-prev").onclick=()=>scopeResults(scopePage-1);
  $("scope-next").onclick=()=>scopeResults(scopePage+1);
  $("scope-clear").onclick=()=>{chosen.clear();scopeSummary();$("scope-options").querySelectorAll("input").forEach(el=>el.checked=false);};
  $("scope-apply").onclick=()=>{
    $("ids-"+scopeType).value=[...chosen].join("，");
    $("scope-modal").close();preview();
  };
  $("scope-modal").onclose=()=>{requestNumber++;$("choose-"+scopeType)?.focus();};
  function editMember(m){
    editing=m;$("member-error").textContent="";
    $("member-title").textContent=m?"编辑授权 · "+m.name+" · 修订 "+m.revision:"邀请成员";
    $("member-name").value=m?.name||"";$("active").checked=m?.active??true;
    $("reason").value="";$("rotate").checked=false;$("rotate-row").hidden=!m;
    $("actions").replaceChildren(...Object.entries(titles).map(([k,v])=>toggle(v,"action-"+k,!!m?.actions.includes(k))));
    $("scopes").replaceChildren();
    for(const [k,v] of Object.entries(kinds)){
      const ids=m?.resources[k]||[],all=ids.includes("*"),label=toggle("全部"+v,"all-"+k,all);
      const field=el("input");field.id="ids-"+k;field.value=all?"":ids.join("，");field.disabled=all;
      field.placeholder=v+"编号，多个用逗号分隔";field.setAttribute("aria-label",v+"编号");
      const pick=action("选择","ws-link",handler(()=>selectObjects(k),msg=>$("member-error").textContent=msg));
      pick.setAttribute("aria-label","选择"+v);pick.id="choose-"+k;pick.disabled=all;
      label.firstChild.onchange=()=>{field.disabled=pick.disabled=label.firstChild.checked;};
      $("scopes").append(label,field,pick);
    }
    preview();show($("member-modal"));$("member-name").focus();
  }
  $("member-form").oninput=preview;
  $("member-form").onsubmit=handler(async()=>{
    const body=readMember();
    const r=await api(editing?"/members/"+editing.id:"/members",editing?"PUT":"POST",body);
    $("member-modal").close();
    if(r.accessKey){
      $("secret").type="password";$("secret").value=r.accessKey;$("copy").textContent="复制密钥";$("reveal").textContent="显示密钥";
      show($("key-modal"));
    }
    note("权限已保存。受影响成员需要重新登录。");
    if(editing?.id===user.id){if(!r.accessKey)location.reload();return;}
    await members();
    if(!r.accessKey)$("member-list").querySelector('[data-id="'+r.id+'"]')?.focus();
  },async msg=>{
    const host=$("member-error");host.textContent=msg;
    if(editing){
      try{
        const row=(await api("/members")).items.find(m=>m.id===editing.id);
        if(row&&row.revision!==editing.revision){
          const compare=differences(row,readMember());
          const confirm=action("保留我的输入，按最新修订重新核对","ws-link",()=>{
            editing=row;$("member-title").textContent="核对授权 · 修订 "+row.revision;
            confirm.replaceWith(el("p","","尚未保存。请核对两列差异，确认后再保存。"));
            $("commit").focus({preventScroll:true});
          });
          host.append(compare,confirm);
          confirm.focus();host.scrollIntoView({block:"nearest"});
        }
      }catch{}
    }
  });
  $("key-modal").onclose=()=>{$("secret").value="";if(editing?.id===user.id)location.reload();else $("invite").focus();};
  $("reveal").onclick=()=>{const field=$("secret");field.type=field.type==="password"?"text":"password";$("reveal").textContent=field.type==="password"?"显示密钥":"隐藏密钥";};
  $("copy").onclick=handler(async()=>{await navigator.clipboard.writeText($("secret").value);$("copy").textContent="已复制";},()=>{$("secret").type="text";$("secret").select();});
  $("save-policy").onclick=handler(async()=>{
    state.settings=await api("/policy","PUT",{separate:$("separate").checked,revision:state.settings.revision});
    note("规则已更新。已提交的受保护申请保留原限制。");
  });
  function memberName(id){return id==="system"?"风险巡检":all.find(m=>m.id===id)?.name||id;}
  async function tasks(){
    const read=++taskRead,list=$("task-list"),data=await api("/tasks");
    if(read!==taskRead)return;
    list.replaceChildren();
    for(const row of data.items){
      const line=el("div","tm-row");
      const object=cell(taskTypes[row.kind],row.id);
      if(row.experimentId){
        const params=new URLSearchParams({agent:row.agent_id,view:"experiments",experimentId:row.experimentId,approvalId:row.id});
        const link=WorkspaceUI.link("查看申请","./quality.html?"+params,"ws-link");
        link.target="_blank";link.rel="noopener";object.append(link);
      }
      line.append(object,cell("对象修订 "+row.object_revision,row.evidence_id),cell(row.owner,row.note));
      if(admin||row.owner_id===user.id)line.append(action("交接","ws-link",()=>handover(row)));
      list.append(line);
    }
    if(!data.items.length)list.append(empty("还没有交接记录","选择已有任务或放量申请，明确接手人和说明。"));
  }
  async function availability(){
    const key=$("task-id").value.trim();
    $("reviewer-choices").replaceChildren();$("review-availability").textContent="";
    if($("task-kind").value!=="approval"||!key)return;
    try{
      const data=await api("/approvals/"+encodeURIComponent(key)+"/reviewers");
      if(key!==$("task-id").value.trim()||$("task-kind").value!=="approval")return;
      $("reviewer-choices").replaceChildren(...data.items.map(m=>new Option(m.name,m.id)));
      $("review-availability").textContent=!data.pending||data.blocked?data.reason:"可审批的成员有 "+data.items.map(m=>m.name).join("、");
    }catch(e){if(key===$("task-id").value.trim())$("review-availability").textContent=e.message;}
  }
  function handover(item){
    $("task-kind").value=item?.kind||"approval";$("task-id").value=item?.id||"";
    $("task-kind").disabled=$("task-id").readOnly=!!item;
    $("task-revision").value=item?.object_revision||"";
    $("task-owner").value="";$("handover-note").value="";$("handover-error").textContent="";
    taskVersion=item?.revision||0;show($("task-modal"));void availability();
  }
  $("task-id").onchange=$("task-kind").onchange=availability;
  $("task-form").onsubmit=handler(async()=>{
    const key=encodeURIComponent($("task-id").value.trim());
    await api("/tasks/"+key,"PUT",{kind:$("task-kind").value,ownerId:$("task-owner").value.trim(),revision:taskVersion,
      objectRevision:Number($("task-revision").value),note:$("handover-note").value.trim()});
    $("task-modal").close();await tasks();
  },msg=>$("handover-error").textContent=msg);
  async function historyRows(append=false){
    const read=++auditRead;
    const options=new URLSearchParams();
    if(append&&cursor)options.set("cursor",cursor);
    if($("actor").value)options.set("memberId",$("actor").value);
    if($("object-id").value.trim())options.set("objectId",$("object-id").value.trim());
    for(const [field,k,add] of [["since","from",0],["until","to",1]]){
      if(!$(field).value)continue;
      const d=new Date($(field).value+"T00:00:00");d.setDate(d.getDate()+add);options.set(k,d.getTime());
    }
    const result=await api("/audit?"+options),list=$("audit-list");
    if(read!==auditRead)return;
    cursor=result.nextCursor;
    $("more").hidden=!cursor;
    if(!append){list.replaceChildren();list.scrollTop=0;}
    for(const r of result.items){
      const line=el("div","tm-audit");
      line.append(el("span","",new Date(r.created_ms).toLocaleString()),cell(memberName(r.member_id),r.member_id),
        cell(events[r.action]||r.action,r.object_id),el("span","",r.reason),
        el("span",r.result>=400?"ws-error":"",r.result>=400?"拒绝 "+r.result:"完成 "+r.result));
      list.append(line);
    }
    if(!list.children.length)list.append(empty("没有符合条件的操作","请调整对象编号或日期。"));
  }
  async function tab(key){
    ++taskRead;++auditRead;
    activeTab=key;
    history.replaceState(null,"","./team.html?view="+key);
    for(const k of Object.keys(tabs))$(k).hidden=key!==k;
    for(const b of $("team-tabs").children){if(key===b.dataset.key)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");}
    try{
      if(key==="tasks")await tasks();
      if(key==="history")await historyRows();
    }catch(e){if(key===activeTab)note(e.message);}
  }
  async function start(){
    const health=await ModelUIRequest("/health");
    if(!health.capabilities?.team){
      $("personal").hidden=false;$("team-context").textContent="当前服务未启用团队身份";return;
    }
    state=await api("/session");
    if(!state.authenticated){
      $("signin").hidden=false;$("team-context").textContent="需要成员身份";$("access-key").focus();return;
    }
    user=state.member;admin=user.actions.includes("manage");
    $("logout").hidden=$("team-home").hidden=false;$("invite").hidden=!admin;
    $("team-context").textContent=user.name+" · "+user.id;
    $("separate").checked=!!state.settings.separate;
    $("profile-info").replaceChildren(cell(user.name,user.id),el("p","",permitted(user)),el("p","",objects(user)));
    const keys=admin?Object.keys(tabs):["tasks","profile"];
    for(const key of keys){
      const button=action(tabs[key],"",()=>tab(key));button.dataset.key=key;$("team-tabs").append(button);
    }
    if(admin)await members();
    const query=new URLSearchParams(location.search),requested=query.get("view");
    await tab(keys.includes(requested)?requested:keys[0]);
    if(requested==="tasks"&&query.get("approval")){
      const route=await api("/approvals/"+encodeURIComponent(query.get("approval"))+"/reviewers");
      if(!route.canTransfer)return note(route.pending?"这份申请应由当前负责人或成员管理员交接。":route.reason);
      handover({id:route.approvalId,kind:"approval",object_revision:route.revision,revision:route.taskRevision});
      $("task-owner").focus();
    }
  }
  function sessionChanged(){
    // 让同一站点已打开的画布撤下旧成员的编辑内容。通知中不含成员信息和凭据。
    try{localStorage.setItem("model-ui.team.changed",JSON.stringify(crypto.randomUUID()));}catch{}
    location.reload();
  }
  $("signin").onsubmit=handler(async()=>{
    try{await api("/session","POST",{accessKey:$("access-key").value});sessionChanged();}
    finally{$("access-key").value="";}
  });
  $("logout").onclick=handler(async()=>{await api("/session","DELETE");sessionChanged();});
  $("invite").onclick=()=>editMember(null);$("new-task").onclick=()=>handover(null);
  $("member-search").oninput=()=>{renderMembers();$("member-list").scrollTop=0;};
  $("audit-filter").onsubmit=handler(()=>historyRows());
  $("more").onclick=handler(()=>historyRows(true));$("refresh-tasks").onclick=handler(tasks);
  for(const button of document.querySelectorAll("[data-close]"))button.onclick=()=>button.closest("dialog").close();
  start().catch(error=>note(error.message));
})();
