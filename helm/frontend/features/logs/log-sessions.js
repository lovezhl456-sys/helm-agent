// 日志中的历史会话只读。打开空列表时也不创建调试会话。
const {el,action,time,link,badge}=WorkspaceUI;
const {params,logURL}=ModelWorkspace;
const $=id=>document.getElementById(id);
const query=new URLSearchParams(location.search);
const picker=$("session-agent"),search=$("session-q"),list=$("session-list"),body=$("session-turns");
let agent=query.get("agentId")||query.get("agent")||"",selected=query.get("session")||"";
let directoryId=0,listId=0,turnId=0,timer;

function route(id){
  return logURL({view:"sessions",agentId:agent,session:id});
}
function path(){
  return "/agents/"+encodeURIComponent(agent)+"/sessions";
}
function failed(host,error,retry){
  host.replaceChildren(el("p","ws-error",error.message),action("重新读取","ws-link",retry));
}
function updateContext(){
  $("session-requests").href=logURL({agentId:agent});
  $("session-online").href="./quality.html"+params({view:"inspection",agent});
  history.replaceState(null,"",route(selected));
  document.dispatchEvent(new Event("helm-context"));
}
function turnView(turn,index){
  const card=el("article","session-turn"),head=el("div","session-turn-head");
  const open=link("请求详情 ↗",logURL({runId:turn.runId,focusRun:turn.runId,agentId:agent}),"ws-link");
  open.target="_blank";open.rel="noopener";
  const status=badge(turn.status);
  status.prepend("运行");
  head.append(el("strong","","第 "+(index+1)+" 轮"),status,el("span","ws-muted",time(turn.createdAt)));
  if(turn.degradedCount)head.append(el("span","ws-muted","有降级记录"));
  head.append(open);
  const reply=turn.outputs?.map(o=>o.text).filter(Boolean).join("\n");
  const question=el("p","",turn.question||"没有输入记录");
  const answer=el("p",turn.error?"ws-error":"",reply||turn.error?.message||"尚无答复记录");
  question.prepend(el("b","","调试输入"));
  answer.prepend(el("b","",turn.error&&!reply?"运行错误":"助手答复"));
  card.append(head,question,answer);
  return card;
}
async function openSession(id){
  const ticket=++turnId;
  selected=id;updateContext();
  let current;
  for(const a of list.querySelectorAll("a")){
    a.tabIndex=a.dataset.session===id?0:-1;
    if(a.dataset.session===id){a.setAttribute("aria-current","true");current=a;}
    else a.removeAttribute("aria-current");
  }
  if(!current&&list.firstElementChild)list.firstElementChild.tabIndex=0;
  current?.scrollIntoView({block:"nearest"});
  $("session-title").textContent="会话内容";
  $("turn-count").textContent="正在读取…";
  body.replaceChildren();
  try{
    if(!/^[0-9a-f-]{36}$/i.test(id))throw Error("请检查会话编号，或从列表中重新选择。");
    const session=await ModelUIRequest(path()+"/"+encodeURIComponent(id));
    if(ticket!==turnId)return;
    if(session.agentId!==agent||session.id!==id)throw Error("返回的会话与当前选择不一致。");
    const turns=session.turns||[];
    $("session-title").textContent=time(session.createdAt)+" · 调试会话";
    $("turn-count").textContent=turns.length+" 轮";
    if(!current)body.append(el("p","ws-muted","此链接指向最近 50 项之外的会话。"));
    if(session.readOnly)body.append(el("p","ws-error","部分历史记录已过期，仅展示仍可读取的内容。"));
    if(session.opening)body.append(el("p","ws-muted","开场白　"+session.opening));
    body.append(...turns.map(turnView));
    if(!turns.length)body.append(el("p","ws-muted",session.readOnly?"没有留存的对话轮次。":"本次会话还没有发送消息。"));
    body.scrollTop=0;
  }catch(e){
    if(ticket!==turnId)return;
    $("turn-count").textContent="读取失败";
    failed(body,e,()=>openSession(id));
  }
}
function choice(s){
  const a=link("",route(s.id),"session-choice");
  a.dataset.session=s.id;
  a.append(el("strong","",time(s.createdAt)+(s.readOnly?" · 历史不完整":"")),el("small","",s.id));
  a.onclick=e=>{
    if(e.ctrlKey||e.altKey||e.shiftKey||e.metaKey||e.button!==0)return;
    e.preventDefault();openSession(s.id);
  };
  return a;
}
async function sessions(){
  const ticket=++listId;
  ++turnId;updateContext();
  list.replaceChildren();body.replaceChildren();$("turn-count").textContent="";
  $("session-title").textContent="会话内容";
  $("session-count").textContent=agent?"正在读取…":"";
  if(!agent){list.append(el("p","ws-muted","请选择有权查看的 Agent。"));return;}
  try{
    if(!/^[0-9a-f-]{36}$/i.test(agent))throw Error("请从列表中重新选择 Agent。");
    const {items}=await ModelUIRequest(path());
    if(ticket!==listId)return;
    list.replaceChildren(...items.map(choice));
    $("session-count").textContent="最近 "+items.length+" 个";
    if(!items.length)list.append(el("p","ws-muted","此 Agent 暂无调试会话。"));
    const id=selected||items[0]?.id;
    if(id)await openSession(id);
  }catch(e){
    if(ticket!==listId)return;
    $("session-count").textContent="读取失败";failed(list,e,sessions);
  }
}
function option(item){
  return new Option(item.name+" · "+item.id.slice(0,8),item.id);
}
async function agents(start=false){
  const ticket=++directoryId;
  const hint=$("agent-matches"),q=search.value.trim();
  picker.disabled=true;hint.textContent="正在查找 Agent…";
  try{
    const data=await ModelUIRequest("/catalog/agents/items"+params({q,size:50}));
    if(ticket!==directoryId)return;
    const options=data.items.map(option);
    if(agent&&!options.some(o=>o.value===agent)){
      const kept=picker.selectedOptions[0];
      options.unshift(kept?.value===agent?kept:new Option("当前 Agent · "+agent.slice(0,8),agent));
    }
    picker.replaceChildren(...options);
    if(!agent&&start)agent=picker.value;
    picker.value=agent;
    picker.disabled=!options.length;
    hint.textContent=data.pages>1?"仅列出前 50 项，可输入名称或完整编号查找。":
      q?"匹配 "+data.total+" 个 Agent"+(agent&&!data.items.some(a=>a.id===agent)?"，保留当前选择。":""):"";
    if(start)await sessions();
  }catch(e){
    if(ticket!==directoryId)return;
    if([401,403].includes(e.status)){
      ++listId;++turnId;picker.replaceChildren();list.replaceChildren();body.replaceChildren();
      $("session-title").textContent="会话内容";$("session-count").textContent=$("turn-count").textContent="";
    }
    failed(hint,e,()=>agents(start));
  }
}
$("session-view").hidden=false;
list.onkeydown=e=>{
  const row=e.target.closest(".session-choice");
  if(!row||e.altKey||e.shiftKey||e.ctrlKey||e.metaKey)return;
  const next={ArrowUp:row.previousElementSibling,ArrowDown:row.nextElementSibling,Home:list.firstElementChild,End:list.lastElementChild}[e.key];
  if(!next)return;
  e.preventDefault();next.focus();openSession(next.dataset.session);
};
picker.onchange=()=>{agent=picker.value;selected="";sessions();};
search.oninput=()=>{
  ++directoryId;clearTimeout(timer);
  timer=setTimeout(()=>agents(!agent),180);
};
$("sessions-refresh").onclick=()=>{clearTimeout(timer);agents(true);};
agents(true);
