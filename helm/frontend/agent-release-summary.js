(() => {
  "use strict";
  const agent=new URLSearchParams(location.search).get("agent");
  const host=document.getElementById("config-side");
  if(!agent||!host)return;
  const {el,link}=WorkspaceUI,box=el("details","ag-release"),title=el("summary");
  box.append(title);
  function jump(text,view,args={}){
    const anchor=link(text,"./quality.html?"+new URLSearchParams({agent,view,...args}),"ws-link");
    anchor.target="_blank";anchor.rel="noopener";return anchor;
  }
  const short=x=>x?.slice(0,8);
  const pct=n=>n==null?"未知":n/100+"%";
  let ticket=0;
  async function refresh(){
    const token=++ticket;
    if(window.AgentPicker&&!await AgentPicker.health)return;
    try{
      const status=await ModelUIRequest("/quality/experiments?"+new URLSearchParams({agentId:agent,overview:1}));
      if(token!==ticket||status.agentId!==agent||typeof status.stableReleaseId!=="string")return;
      const e=status.occupying,p=e?.pendingApproval,last=status.latestPassed;
      const name=status.stableReleaseId?"线上稳定版 "+short(status.stableReleaseId):"尚未登记稳定版";
      const text=[name,e?(e.activeBps>0?"实验已生效 ":"当前实验流量 ")+pct(e.activeBps):null,
        e?.exposureTotal!=null?"曝光 "+e.exposureTotal+" 次":null,p?(p.status==="approved"?"待生效 ":"待批 ")+pct(p.targetBps):null];
      title.removeAttribute("title");title.textContent=text.filter(Boolean).join(" · ");
      box.replaceChildren(title);
      const add=(name,ref)=>{const line=el("p");line.append(name,"　",ref);box.append(line);};
      add("稳定版",jump(status.stableReleaseId||"查看登记条件","versions",{releaseId:status.stableReleaseId}));
      if(e)add(p?.status==="pending"?"待批候选":"实验候选",jump(e.candidateId+" · 曝光 "+e.exposureTotal+" 次","experiments",{experimentId:e.experimentId}));
      if(last)add("最近离线通过",jump(last.candidateId+" · "+last.sampleCount+" 条样本"+(last.stale?" · 已失效":""),"gates",{gateId:last.gateId}));
      box.append(el("small","","保存配置只更新调试主图。新报告通过不会替换已提交的申请。"));
      if(!box.isConnected)host.prepend(box);
    }catch(error){
      title.title=error.message;
      if(token!==ticket)return;
      title.textContent="线上状态暂不可查";
      box.replaceChildren(title,jump("打开发布记录核对","experiments"));
      if(!box.isConnected)host.prepend(box);
    }
  }
  refresh();
  window.addEventListener("focus",refresh);
})();
