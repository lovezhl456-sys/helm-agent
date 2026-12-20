(() => {
  "use strict";
  const {arr,items,panel,row,grid,stack,small,badge,pair,note,facts,table,evidence,button,jump,tools,
    control,select,number,collection,edit,decision,id,asTime,short,str,label}=Quality;
  const Q=Quality;
  const sources={node:"节点返回",callback:"业务系统回传",query:"主动查询"};
  const statuses={pending:"待确认",succeeded:"已办结",failed:"失败",unknown:"无法验证",conflict:"结果冲突"};
  async function mappings({settings,policy,api}){
    const apis=items(await api.assets("/http-apis")).filter(a=>a.method==="GET");
    const mapped=collection("按业务动作配置",arr(policy.outcomeMappings),x=>{
      const map=collection("状态映射",Object.entries(x.statusMap||{accepted:"pending",credited:"succeeded"}).map(([key,status])=>({key,status})),
        entry=>grid(control("原始值","original",entry.key,{required:true}),select("对应状态","mapped",entry.status,statuses)),
        v=>[v.original,v.mapped]);
      const checks=Object.entries(sources).map(([key,name])=>control(name,key,(x.allowedSources||["node"]).includes(key),{type:"checkbox"}));
      const active=apis.find(a=>a.id===x.queryApiId&&a.revision===x.queryApiRevision);
      const target=select("只读查询接口","queryApiId",active?.id||"",[["","请选择 GET 接口"],...apis.map(a=>[a.id,a.name+" · 修订 "+a.revision])]);
      const fields=stack();
      function bind(){
        const service=apis.find(a=>a.id===target.input.value);
        fields.replaceChildren();
        if(!service){
          if(x.queryApiId)fields.append(note("原接口或修订不可用，请重新选择并核对操作号。","warn"));
          return;
        }
        const saved=service===active?x:{};
        const sources={operationId:"原业务操作号",actionType:"业务动作",runId:"请求 ID",sessionKey:"会话 ID"};
        const outputs=arr(service.outputs).filter(f=>!["object","array"].includes(f.type));
        const choices=list=>[["","请选择出参"],...list.map(f=>[f.name,f.name+" · "+f.path])];
        const original=(path,fallback)=>path?.replace(/^\$\.|^\//,"").replace(/^(payload|mapped|response|apiResult|result|data)\./,"")||fallback;
        fields.append(note("至少一个文本入参须传入原业务操作号。回执中的操作号必须与其一致。"),
          grid(...arr(service.inputs).map((f,i)=>select("入参 "+f.name+" · "+f.target,"binding"+i,
            saved.queryInputMapping?.[f.name]??(f.name==="operationId"?f.name:""),
            [["",f.required===false?"不传入":"请选择来源"],...Object.entries(f.type==="string"?sources:{})]))),
          grid(select("回执操作号","queryOperationIdField",saved.queryOperationIdField||original(x.operationIdPath,"operationId"),choices(outputs.filter(f=>f.type==="string"))),
            select("回执状态","queryStatusField",saved.queryStatusField||original(x.statusPath,"status"),choices(outputs))));
      }
      target.input.onchange=bind;bind();
      const query=stack(grid(target,number("查询间隔（秒）","intervalSec",x.intervalSec??60,1),
        number("等待时限（秒）","deadlineSec",x.deadlineSec??3600,1)),fields);
      query.hidden=!checks[2].input.checked;checks[2].input.onchange=()=>query.hidden=!checks[2].input.checked;
      const box=stack(grid(control("业务动作","actionType",x.actionType,{required:true,placeholder:"refund"}),
        control("调用目标 ID（可选）","targetId",x.targetId),
        control("操作号字段","operationIdPath",x.operationIdPath||"payload.operationId",{required:true}),
        control("状态字段","statusPath",x.statusPath||"payload.status",{required:true}),
        control("业务发生时间字段","eventTimePath",x.eventTimePath||"occurredAt")),row(...checks),query,map);
      box.readMap=map.read;return box;
    },(v,orig,line)=>{
      const allowed=Object.keys(sources).filter(k=>v[k]);
      if(!allowed.length)throw Error("请至少选择一种结果来源。");
      if(v.query&&!v.queryApiId)throw Error("请为主动查询选择只读接口。");
      const service=v.query?apis.find(a=>a.id===v.queryApiId):null;
      const inputs=Object.fromEntries(arr(service?.inputs).flatMap((f,i)=>v["binding"+i]?[[f.name,v["binding"+i]]]:[]));
      if(v.query&&!Object.values(inputs).includes("operationId"))throw Error("请将原业务操作号绑定到查询接口的文本入参。");
      if(v.query&&(!v.queryOperationIdField||!v.queryStatusField||v.queryOperationIdField===v.queryStatusField))
        throw Error("请为回执操作号和状态选择不同的出参。");
      const choices=line.firstChild.readMap();
      if(!choices.length||new Set(choices.map(x=>x[0])).size!==choices.length)throw Error("请核对状态映射，每个原始值须唯一。");
      return {...orig,actionType:v.actionType,targetId:v.targetId,operationIdPath:v.operationIdPath,statusPath:v.statusPath,eventTimePath:v.eventTimePath,
        statusMap:Object.fromEntries(choices),allowedSources:allowed,queryApiId:v.query?v.queryApiId:undefined,
        queryApiRevision:service?.revision,queryInputMapping:v.query?inputs:undefined,
        queryOperationIdField:v.query?v.queryOperationIdField:undefined,queryStatusField:v.query?v.queryStatusField:undefined,
        intervalSec:v.intervalSec,deadlineSec:v.deadlineSec};
    },"添加业务动作");
    edit("业务结果来源",[note("操作号用于关联同一次业务动作。同一订单中的多笔退款各自核对。"),mapped],
      ()=>api.save(settings.revision,{outcomeMappings:mapped.read()}),"保存映射");
  }
  Q.views.outcomes=async ctx=>{
    const {api,query}=ctx;
    if(query.outcomeId){
      const d=items(Q.scopeCheck(await api.list("/outcomes",{outcomeId:query.outcomeId}))).find(x=>x.outcomeId===query.outcomeId);
      if(!d)throw Error("该业务结果不存在或不属于当前 Agent。");
      const actions=[];
      if(d.status==="pending")actions.push(button("主动补查",()=>decision("补查业务状态",
        note("通过已登记的只读接口查询原操作的最终状态。"),reason=>api.write("/outcomes/"+id(d.outcomeId)+"/queries",
          {expectedRevision:d.revision,reason}),"确认补查"),"ws-primary"));
      Q.detailTitle("业务证据",actions);
      return stack(panel(d.actionType||"业务结果",row(badge(d.status),small("更新于 "+asTime(d.updatedAt))),
        facts([["操作号",d.operationId],["已确认状态",label(d.effectiveStatus||d.status)],["下次补查",asTime(d.nextQueryAt)],["所属实验",d.experimentId]]),
        row(d.runId?jump("返回请求","traffic",{runId:d.runId}):jump("关联请求","traffic",{outcomeId:d.outcomeId}),
          d.inspectionId?jump("原始巡检","inspection",{inspectionId:d.inspectionId}):null),
        d.status==="conflict"?note("来源给出了相互冲突的终态，请核对下面的原始回执。","warn"):null),
        panel("业务时间线",table(["来源","业务发生时间","接收时间","状态","证据"],arr(d.events).map(e=>[
          sources[e.source]||e.source||e.kind,asTime(e.occurredAt),asTime(e.receivedAt||e.createdAt),badge(e.status),
          stack(e.reason?note(e.reason,"warn"):null,e.late?small("迟到回执"):null,
            evidence(e.duplicate?"重复回执":"查看回执",e))]),"暂无业务回执"),evidence("判定依据",d.evidence||d.reason)));
    }
    tools(button("配置结果来源",()=>mappings(ctx),"ws-primary","tool"));
    const filters=Q.filter("outcomes",[["actionType","业务动作",{type:"search",placeholder:"如 refund"}],
      ["source","结果来源",{options:{"":"全部来源",...sources}}],["status","业务状态",{options:{"":"全部状态",...statuses}}],
      ["from","起始时间",{type:"datetime-local"}],["to","截止时间",{type:"datetime-local"}]]);
    const search=Q.filters("outcomes");
    const list=await Q.ledger("/outcomes",{runId:query.runId,...search},["业务动作 / 操作号","状态","结果来源","最近更新","请求"],
      d=>[pair(jump(d.actionType||"业务操作","outcomes",{outcomeId:d.outcomeId}),d.operationId||short(d.outcomeId)),
        badge(d.status),[...new Set(arr(d.events).map(e=>sources[e.source]||e.source||e.kind))].join("、")||label(d.source),asTime(d.updatedAt),
        d.runId?jump(short(d.runId),"traffic",{runId:d.runId}):small("待关联")],
      "暂无匹配的业务结果");
    return stack(panel("",filters),panel("业务操作",list));
  };
})();
