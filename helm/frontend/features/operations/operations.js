(()=>{
  "use strict";
  const {el,link,time,duration}=WorkspaceUI;
  const $=id=>document.getElementById(id);
  const board=$("status-board"),refresh=$("refresh"),interval=$("interval");
  const number=value=>value==null?"—":value.toLocaleString("zh-CN");
  const reason={lane_limit:"分类容量已满",total_limit:"总容量已满",active_limit:"执行名额已满",suspended_limit:"挂起名额已满",agent_suspended_limit:"单个 Agent 挂起名额已满"};
  const states={serving:"可写",verify:"只读核验",maintenance:"维护停写",lost:"写入权失效"};
  const recovery={idle:"正常",manual:"人工处理",waiting_database:"等待数据库",occupied:"其他实例持锁",maintenance:"维护中",
    superseded:"已由其他实例接管",checking:"核对写入权",restart:"准备重启"};
  const age=ms=>ms>=3600000?Math.floor(ms/3600000)+" 小时 "+Math.floor(ms%3600000/60000)+" 分":duration(ms);
  const note=text=>el("p","",text);
  function metric(label,value,caption,bad=false){
    const cell=el("div");
    cell.append(el("span","",label),el("strong",bad?"is-bad":"",number(value)),el("small","",caption));
    return cell;
  }
  function pair(key,value,bad=false){
    const group=el("span");
    group.append(el("small","",key),el("strong",bad?"is-bad":"",value));
    return group;
  }
  function table(id,caption,columns,rows){
    const t=el("table"),head=t.createTHead().insertRow(),body=t.createTBody();
    t.setAttribute("aria-label",caption);
    for(const label of columns){const c=el("th","",label);c.scope="col";head.append(c);}
    for(const row of rows){const line=body.insertRow();for(const v of row)line.insertCell().textContent=v;}
    $(id).replaceChildren(t);
  }
  function lane(title,data,workers,branches,limit){
    const box=el("div","op-lane"),header=el("header");
    header.append(el("h3","",title),el("small","",workers+" 个执行线程 · "+branches+" 个分支线程"),
      el("strong",data.total>=limit?"is-bad":"",data.total+" / "+limit));
    const bar=el("div","op-bar"),fill=el("b");
    fill.style.width=Math.min(100,100*data.total/limit)+"%";
    bar.append(fill);
    const counts=el("div","op-counts");
    for(const [label,count] of [["执行中",data.running],["排队",data.queued],["待审批",data.approvals],
      ["断点",data.breakpoints],["超时",data.overdue],["累计拒绝",data.rejected]]){
      const group=el("span","",label);
      group.append(el("b",label==="超时"&&count?"is-bad":"",number(count)));
      counts.append(group);
    }
    box.append(header,bar,counts,el("footer","","最长排队 "+(data.queued?age(data.oldestQueuedMs):"—")+
      "　·　最长挂起 "+(data.suspended?age(data.oldestWaitingMs):"—")));
    return box;
  }
  function render({asOfMs,capacity:c,database:d,retrieval:r,lastDay:x,dependencies:s}){
    const l=c.limits,b=c.background;
    const alerts=$("warnings"),items=[];
    const warn=(text,path,action)=>{
      const row=el("div","",text);
      if(path)row.append(link(action,path,"ws-link"));
      items.push(row);
    };
    if(d.writer!=="serving")warn("当前数据库"+(states[d.writer]||"状态未知")+"。"+(recovery[d.recovery]||"请核对写入权")+"。");
    if(s.inputSources==null)warn("受信来源配置无法读取，请检查服务配置。");
    else if(!s.inputSources&&s.activeExperiments){
      const target=s.experiment;
      const href=target?"./quality.html"+ModelWorkspace.params({agent:target.agentId,view:"experiments",experimentId:target.experimentId}):"./overview.html#traffic";
      warn("有生效中的实验，尚未配置可接收线上请求的受信来源。",href,target?"查看实验":"查看实验流量");
    }
    if(c.online.overdue+c.debug.overdue)warn("有 "+(c.online.overdue+c.debug.overdue)+" 个审批或断点等待超时，仍需人工处理。","#waiting","查看等待详情");
    if(!r.available)warn("知识检索依赖缺失，请检查本地语义模型。");
    if(s.modelConfigError||!s.configuredModels)warn("当前模型配置不可用。","./models.html","查看配置");
    alerts.replaceChildren(...items);alerts.hidden=!items.length;
    $("stats").replaceChildren(metric("受理请求",x.accepted,"含线上和调试"),
      metric("受信入口",x.onlineAccepted,"业务 "+x.business+" · 验收 "+x.acceptance+" · 影子 "+(x.shadow??0)+" · 未标注 "+(x.unspecified??x.onlineAccepted-x.business-x.acceptance)),
      metric("实验曝光",x.exposures,x.decisionPurpose==="acceptance"?"隔离验收模拟 · A、B 请求":"实际执行的业务 A、B 请求"),
      metric("执行失败",x.failed,"另有 "+number(x.cancelled)+" 条取消",x.failed>0),
      metric("调用结果未知",x.unknownCalls,"线上调用流水",x.unknownCalls>0),
      metric("业务结果待核对",x.unconfirmedOutcomes,"结果未知或冲突",x.unconfirmedOutcomes>0));
    $("capacity").textContent="共占用 "+c.total+" / "+l.total;
    const suspended=c.online.approvals+c.online.breakpoints;
    $("operations-waiting").textContent="查看线上待处理"+(suspended?" · "+number(suspended):"");
    $("queues").replaceChildren(lane("线上",c.online,l.onlineWorkers,l.onlineBranches,l.lane),
      lane("调试",c.debug,l.debugWorkers,l.debugBranches,l.lane));
    const policies=$("admission");
    policies.replaceChildren(note("每类最多 "+l.active+" 个排队或执行名额。线上挂起预留上限 "+(l.onlineSuspended??l.suspended)+
      "，单个 Agent 最多 "+(l.agentSuspended??l.suspended)+"，调试挂起预留上限 "+l.suspended+
      "。审批或断点超过 "+age(l.waitTimeoutMs)+" 只提醒。含审批或断点的流程会预留挂起名额。累计拒绝从本次启动算起。"));
    if(c.retention)policies.append(note("运行正文保留 "+c.retention.days+" 天 · 到期待清理 "+c.retention.pending+
      " 条"+(c.retention.pending?" · 最久逾期 "+age(c.retention.oldestOverdueMs):"")+"。清理后保留步骤与状态，原文不能回放。"));
    for(const [label,depth] of [["线上",c.online],["调试",c.debug]]){
      if(depth.rejected){
        const values=Object.entries(depth.rejectionReasons).map(([key,n])=>(reason[key]||"容量受限")+" "+n+" 次");
        const last=depth.lastRejected;
        policies.append(note(label+" · "+values.join("，")+"。最近一次 "+time(last.atMs)+(last.agentId?" · Agent "+last.agentId:"")));
      }
      for(const a of depth.agents||[]){
        if(a.agentId)policies.append(note(label+" · Agent "+a.agentId+"，"+a.total+" 个未结束，"+a.overdue+" 个超时"));
      }
      for(const row of depth.overdueRuns||[]){
        const route=ModelWorkspace.logURL({runId:row.runId});
        policies.append(link(label+" · "+(row.kind==="approval"?"审批":"断点")+" · "+row.runId+" · "+age(row.waitingMs),route,"ws-link"));
      }
    }
    $("since").textContent=time(c.sinceMs)+" 启动后";
    table("timings","最近的分位耗时",["环节","样本","P50","P95","P99","最大"],[
      ["线上排队",c.online.queueMs],["线上执行",c.online.executionMs],["调试排队",c.debug.queueMs],
      ["调试执行",c.debug.executionMs],["写锁等待",d.lockWaitMs],["持有写锁",d.writeMs],
      ["混合检索",r.searchMs],["向量编码",r.encodeMs]
    ].filter(v=>v[1]).map(([title,t])=>[title,number(t.sampleSize),...[t.p50,t.p95,t.p99,t.max].map(duration)]));
    table("jobs","后台队列及并发配置",["任务","排队","处理中","并发","最长排队"],[
      ["深度巡检",b.review,l.reviewWorkers],["回归测试",b.replay,l.replayWorkers],["归因修复",b.repair,1],["归档",b.archive,1]
    ].map(([title,j,count])=>[title,j.queued,j.running,count||"暂停",j.queued?age(j.oldestQueuedMs):"—"]));
    $("writer").textContent=(d.engine==="mysql"?"MySQL":"SQLite")+" · "+(states[d.writer]||"状态未知");
    $("writer").className=d.writer==="serving"?"is-good":"is-bad";
    $("database").replaceChildren(pair("失去写入权时",d.onLoss==="restart"?"核验后重启":"人工处理"),
      pair("写入代次",d.epoch??"—"),pair("最近续租",time(d.lastRenewMs)),pair("写锁超时 / 连接超时",number(d.lockTimeouts)+" / "+number(d.poolTimeouts)));
    $("services").replaceChildren(pair("线上接入来源",s.inputSources==null?"读取失败":s.inputSources+" 个",s.inputSources==null),
      pair("已配置模型",s.modelConfigError?"配置错误":s.configuredModels+" 个",s.modelConfigError),
      pair("MCP 服务 / API",s.mcpServers+" / "+s.activeApis),pair("函数环境",s.functionReady?"已就绪":"不可用",!s.functionReady),
      pair("知识编码进程",r.available?r.workers+" / "+r.limit:"不可用",!r.available),pair("实验生效中",s.activeExperiments+" 个"),pair("模型回执未知 · 24 小时",x.unknownModels+" 次",x.unknownModels>0));
    $("retrieval").replaceChildren(note(r.model),note((r.persistent?"常驻模式":"单次模式")+"，启动 "+r.starts+" 次，忙碌拒绝 "+r.busy+" 次，编码失败 "+r.failures+" 次。"),
      note("复用查询向量 "+r.queryHits+" 次，命中索引 "+r.indexHits+" 次。驻留 "+r.indexes+" 份索引，估算占用 "+(r.indexBytes/1048576).toFixed(1)+" MiB。"),
      note("此页只检查本地依赖与配置，不向模型或工具发请求。"));
    $("stamp").textContent="全工作区 · 更新于 "+time(asOfMs);
    board.hidden=false;delete board.dataset.stale;
  }
  let loading=false,timer;
  function schedule(){
    clearTimeout(timer);
    if(interval.value!=="0"&&!document.hidden)timer=setTimeout(load,Number(interval.value)*1000);
  }
  async function load(){
    if(loading)return;
    loading=true;refresh.disabled=true;board.setAttribute("aria-busy","true");
    const error=$("problem");
    try{
      render(await ModelUIRequest("/operations",{signal:AbortSignal.timeout(12000)}));
      error.hidden=true;
    }catch(e){
      const denied=e.status===401||e.status===403;
      if(denied||board.hidden){board.hidden=true;$("stamp").textContent="未获取运行状态";}
      else board.dataset.stale="true";
      error.textContent=(denied?"请使用具备管理权限的成员身份查看工作区运行状态。":
        (e.name==="TimeoutError"?"读取超时，请稍后刷新。":e.message||"读取失败，请重新刷新。"))+
        (board.hidden?"":" 下方仍是上次读取的数据。");
      error.hidden=false;
      if(denied){
        interval.value="0";
        $("operations-waiting").textContent="查看线上待处理";
        for(const id of ["warnings","stats","admission","queues","timings","jobs","database","retrieval","services","capacity","writer","since"])$(id).replaceChildren();
      }
    }finally{
      board.removeAttribute("aria-busy");loading=false;refresh.disabled=false;schedule();
    }
  }
  $("warnings").addEventListener("click",e=>{if(e.target.closest('a[href="#waiting"]'))$("waiting").open=true;});
  refresh.onclick=load;interval.onchange=schedule;
  document.addEventListener("visibilitychange",()=>{if(!document.hidden&&interval.value!=="0")load();else schedule();});
  load();
})();
