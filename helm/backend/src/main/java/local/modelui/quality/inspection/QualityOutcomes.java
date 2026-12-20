package local.modelui.quality.inspection;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.HistoryPolicy;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityStore;
import local.modelui.quality.runtime.QualityRuntime;
import local.modelui.quality.traffic.QualityRisk;

import static local.modelui.quality.data.QualityData.agent;
import static local.modelui.quality.data.QualityData.at;
import static local.modelui.quality.data.QualityData.base;
import static local.modelui.quality.data.QualityData.conflict;
import static local.modelui.quality.data.QualityData.contains;
import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.failure;
import static local.modelui.quality.data.QualityData.matches;
import static local.modelui.quality.data.QualityData.millis;
import static local.modelui.quality.data.QualityData.owned;
import static local.modelui.quality.data.QualityData.range;
import static local.modelui.quality.data.QualityData.redact;
import static local.modelui.quality.data.QualityData.required;
import static local.modelui.quality.data.QualityData.text;
import static local.modelui.quality.data.QualityStore.get;
import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.list;
import static local.modelui.quality.data.QualityStore.page;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;
import static local.modelui.quality.retention.OutcomeRetention.expireEvent;

/** 节点与业务回执按动作和业务操作号归并，保留业务时点与收到回执的时点。 */
public final class QualityOutcomes {
    private final QualityRuntime q;
    private final String owner=id();
    private static final Set<String> STATES=Set.of("pending","succeeded","failed","unknown","conflict");
    private static final Set<String> FINAL=Set.of("succeeded","failed","conflict");
    public QualityOutcomes(QualityRuntime q){this.q=q;}

    private static void saveEvent(Connection c,ObjectNode outcome,ObjectNode event)throws SQLException{
        if(outcome!=null&&outcome.path("contentExpired").asBoolean())expireEvent(event,Db.now());
        save(c,"outcome_events",event);
    }

    public ObjectNode handle(int op,ObjectNode b){
        return switch(op){
            case 15 -> q.db().tx(c->ingest(c,b));
            case 16 -> q.db().tx(c->schedule(c,b));
            case 17 -> q.db().read(c->search(c,b));
            default -> throw ApiError.invalid("业务结果操作无效。");
        };
    }
    static void validate(Connection c,JsonNode rule)throws SQLException{
        required(rule,"actionType");required(rule,"operationIdPath");required(rule,"statusPath");
        if(!rule.path("statusMap").isObject()||rule.path("statusMap").isEmpty())throw invalid("请定义业务状态映射。");
        for(var entry:rule.path("statusMap").properties())if(entry.getKey().isBlank())throw invalid("业务原始状态不能为空。");
        for(var value:rule.path("statusMap"))if(!STATES.contains(value.asText()))throw invalid("未知的业务状态。");
        if(rule.has("allowedSources")&&(!rule.path("allowedSources").isArray()||rule.path("allowedSources").isEmpty()))throw invalid("请选择至少一种证据来源。");
        range(rule,"intervalSec",1,31536000);range(rule,"deadlineSec",1,31536000);
        for(String k:List.of("url","queryUrl","secret","headers","auth","credentials"))if(rule.has(k))throw invalid("请选择已经登记的只读接口。");
        if(!text(rule,"queryApiId").isEmpty()||contains(rule.path("allowedSources"),"query"))checkApi(c,rule);
    }
    private static ApiError invalid(String message){return new ApiError(422,"MAPPING_INVALID",message);}
    private record QueryBinding(Map<String,String> inputs,String operationField,String statusField){
        ObjectNode arguments(JsonNode row){
            ObjectNode args=J.obj();
            for(var pair:inputs.entrySet()){
                String value=text(row,pair.getValue());
                if(value.isBlank())throw invalid("补查缺少入参 "+pair.getKey()+" 的业务值。");
                args.put(pair.getKey(),value);
            }
            return args;
        }
        boolean sent(JsonNode response,String operation){
            for(var pair:inputs.entrySet())if(pair.getValue().equals("operationId")
                &&!operation.equals(response.path("request").path("parameters").path(pair.getKey()).textValue()))return false;
            return true;
        }
    }
    private static String outputField(JsonNode rule,String key,String path){
        // 老映射通常使用 payload.operationId 或 response.status。补查始终读取接口映射后的字段。
        String selected=text(rule,key);
        if(!selected.isBlank())return selected;
        return text(rule,path).replaceFirst("^\\$\\.","").replaceFirst("^(payload|mapped|response|apiResult|result|data)\\.","")
            .replaceFirst("^/","");
    }
    private static QueryBinding checkApi(Connection c,JsonNode rule)throws SQLException{
        String api=text(rule,"queryApiId");long revision=rule.path("queryApiRevision").asLong(0);
        var v=Db.one(c,"SELECT v.definition FROM http_asset_versions v JOIN http_asset_heads h ON h.id=v.id AND h.revision=v.revision WHERE h.archived=0 AND v.id=? AND v.revision=?",api,revision);
        if(v==null)throw new ApiError(422,"UNSAFE_TARGET","请绑定可用的只读接口与当前修订。");
        ObjectNode cfg=(ObjectNode)Checks.decoded(v,"definition");
        if(!"GET".equals(text(cfg,"method")))throw new ApiError(422,"UNSAFE_TARGET","主动补查需要能回传操作号和状态的 GET 接口。");
        JsonNode mapping=rule.path("queryInputMapping");
        if(!mapping.isMissingNode()&&!mapping.isObject())throw invalid("请按接口入参名称配置补查取值。");
        Map<String,String> inputs=new LinkedHashMap<>();
        for(var field:cfg.path("inputs")){
            String key=text(field,"name");
            String source=mapping.has(key)?text(mapping,key):mapping.isMissingNode()&&key.equals("operationId")?key:"";
            if(source.isBlank()&&!field.path("required").asBoolean(true)&&!mapping.has(key))continue;
            if(!Set.of("operationId","actionType","runId","sessionKey").contains(source)||!"string".equals(text(field,"type")))
                throw invalid("请为补查入参 "+key+" 指定可用的文本来源。");
            inputs.put(key,source);
        }
        for(var entry:mapping.properties())if(!inputs.containsKey(entry.getKey()))throw invalid("补查入参不存在，请核对接口修订。");
        if(!inputs.containsValue("operationId"))throw invalid("补查接口必须传入原业务操作号，请绑定文本入参。");
        String operation=outputField(rule,"queryOperationIdField","operationIdPath");
        String status=outputField(rule,"queryStatusField","statusPath");
        String operationPath="",statusPath="";
        for(var field:cfg.path("outputs")){
            String name=text(field,"name"),type=text(field,"type"),path=text(field,"path");
            if(operation.equals(name)&&"string".equals(type))operationPath=path;
            if(status.equals(name)&&!Set.of("object","array").contains(type))statusPath=path;
        }
        if(operationPath.isBlank())throw invalid("补查接口必须回传文本操作号，请核对操作号出参。");
        if(statusPath.isBlank())throw invalid("补查接口必须回传业务状态，请核对状态出参。");
        if(pointer(operationPath).equals(pointer(statusPath)))throw invalid("操作号和状态必须来自不同的响应字段。");
        return new QueryBinding(inputs,operation,status);
    }
    private static String pointer(String path){return path.startsWith("/")?path:"/"+path.replace('.','/');}
    private static boolean allowed(JsonNode rule,String kind,String source){
        var values=rule.path("allowedSources");
        if(values.isMissingNode())return true;
        if(contains(values,kind))return true;
        boolean named=!contains(values,"node")&&!contains(values,"query")&&!contains(values,"callback");
        return named&&(kind.equals("node")||contains(values,source));
    }
    private static ObjectNode operation(Connection c,String agent,String action,String op)throws SQLException{
        return doc(Db.one(c,"SELECT doc FROM quality_outcomes WHERE agent_id=? AND json_extract(doc,'$.actionType')=? AND json_extract(doc,'$.operationId')=?",agent,action,op));
    }
    private static JsonNode field(JsonNode payload,String path){
        JsonNode direct=at(payload,path);
        if(!direct.isMissingNode())return direct;
        String stripped=path.replaceFirst("^payload\\.","");
        for(JsonNode value:List.of(payload,payload.path("payload"),payload.path("mapped"),payload.path("apiResult"),
                payload.path("response"),payload.path("result"),payload.path("data"))){
            JsonNode candidate=at(value,stripped);
            if(!candidate.isMissingNode())return candidate;
        }
        return direct;
    }
    private static String status(JsonNode rule,JsonNode payload){
        String code=field(payload,text(rule,"statusPath")).asText("");
        if(code.isBlank())return "";
        return rule.path("statusMap").path(code).asText("");
    }
    private ObjectNode ingest(Connection c,ObjectNode b)throws Exception{
        String a=agent(c,b),action=required(b,"actionType"),op=required(b,"operationId"),event=required(b,"eventId"),source=required(b,"_source");
        if(b.path("simulated").asBoolean()||Set.of("replay","debug").contains(text(b,"trafficSource"))||"simulated".equals(text(b,"resultSource")))
            throw new ApiError(403,"SOURCE_DENIED","模拟回执仅用于回归。");
        if(!b.path("payload").isObject())throw invalid("请提供业务返回字段。");
        String digest=J.hash(J.arr(action,op,b.get("sourceVersion"),b.get("occurredAt"),b.get("payload")));
        var previous=doc(Db.one(c,"SELECT doc FROM quality_outcome_events WHERE agent_id=? AND json_extract(doc,'$.source')=? AND json_extract(doc,'$.eventId')=?",a,"callback/"+source,event));
        if(previous!=null){
            if(!text(previous,"digest").equals(digest))throw new ApiError(409,"IDEMPOTENCY_CONFLICT","同一来源事件已有不同证据。");
            return J.obj("duplicate",true,"accepted",true,"outcomeId",previous.get("parentId"),"status",previous.get("status"));
        }
        var result=operation(c,a,action,op);
        JsonNode rule=result==null?null:result.get("mapping");
        if(rule==null)for(var candidate:PolicySnapshots.get(c,a).path("outcomeMappings"))
            if(action.equals(text(candidate,"actionType")))rule=candidate;
        if(rule==null||!allowed(rule,"callback",source)||(rule.has("sourceIds")&&!contains(rule.path("sourceIds"),source)))
            throw new ApiError(403,"SOURCE_DENIED","业务动作或回传方未获授权。");
        JsonNode payload=b.get("payload");
        // 已签名的回传信封本身带有必填操作号。正文若另附编号，两处必须一致。
        JsonNode receivedOperation=field(payload,text(rule,"operationIdPath"));
        if(!receivedOperation.isMissingNode()&&!op.equals(receivedOperation.asText("")))
            throw invalid("回执操作号为空或与主体不一致。");
        String mapped=status(rule,payload);
        if(mapped.isEmpty())throw invalid("业务状态未映射。");
        long at=millis(b.get("occurredAt"),Db.now());
        var incoming=event(a,result==null?null:text(result,"id"),action,op,event,"callback/"+source,mapped,
                at,b.path("sourceVersion").asLong(),payload);
        incoming.put("digest",digest);
        if(result!=null&&Db.now()>=result.path("deadlineMs").asLong(Long.MAX_VALUE))incoming.put("late",true);
        saveEvent(c,result,incoming);
        if(result!=null)reconcile(c,result);
        return J.obj("accepted",true,"duplicate",false,"outcomeId",incoming.get("parentId"),
                "status",result==null?"unmatched":result.get("status"));
    }
    private static ObjectNode event(String a,String parent,String action,String op,String event,String source,
                                    String state,long happened,long version,JsonNode payload){
        var row=base(a,parent,state,"recordId");
        row.put("actionType",action).put("operationId",op).put("eventId",event).put("source",source)
                .put("occurredAt",Db.stamp(happened)).put("eventMs",happened).put("sourceVersion",version).put("receivedAt",Db.stamp(Db.now()));
        row.set("payload",redact(payload));
        if(!source.startsWith("callback/"))row.put("digest",J.hash(row.get("payload")));
        return row;
    }
    private static ObjectNode schedule(Connection c,ObjectNode b)throws SQLException{
        for(String k:List.of("url","queryUrl","queryApiId","queryApiRevision","queryInputMapping","queryOperationIdField",
            "queryStatusField","headers","values","method","secret","operationId"))
            if(b.has(k))throw new ApiError(422,"UNSAFE_TARGET","请使用该业务操作已绑定的接口。");
        var row=owned(c,"outcomes",required(b,"outcomeId"),text(b,"agentId"));
        if(!text(row,"status").equals("pending")||row.path("deadlineMs").asLong()<=Db.now())throw conflict("业务已结束或已超过核验期限。");
        var rule=row.path("mapping");
        if(!allowed(rule,"query","query"))throw new ApiError(422,"UNSAFE_TARGET","此动作未开放主动查询。");
        checkApi(c,rule).arguments(row);
        if(!Set.of("scheduled","running").contains(text(row,"queryStatus"))){
            QualityStore.check(row,b);
            row.put("queryStatus","scheduled").put("queryId",id()).put("dueMs",Db.now());
            if(!row.path("contentExpired").asBoolean())row.put("queryReason",text(b,"reason"));
            save(c,"outcomes",row);
        }
        return J.obj("queryId",row.get("queryId"),"status",row.get("queryStatus"),"outcomeId",row.get("id"));
    }
    private static ObjectNode search(Connection c,ObjectNode b)throws SQLException{
        String a=agent(c,b);
        var rows=list(c,"outcomes",a,null);var selected=J.arr();
        for(int i=rows.size()-1;i>=0;i--){
            var row=(ObjectNode)rows.get(i);
            if(!matches(row,b,"outcomeId","runId","actionType","status","operationId","experimentId","stageId"))continue;
            var events=list(c,"outcome_events",a,text(row,"id"));
            boolean match=text(b,"source").isBlank();
            for(var ev:events){
                String source=text(ev,"source");
                if(source.startsWith("callback/")){
                    ((ObjectNode)ev).put("sourceId",source.substring(9)).put("source","callback");
                }
                if(text(b,"source").equals(text(ev,"source")))match=true;
            }
            if(!match)continue;
            row.set("events",events);row.remove("mapping");
            var insp=Db.one(c,"SELECT id FROM quality_inspections WHERE parent_id=?",text(row,"sessionKey"));
            if(insp!=null)row.set("inspectionId",insp.get("id"));
            selected.add(row);
        }
        return page(selected,b);
    }

    // 先把本轮已有的节点回执落库，再把已结束会话交给深检。补充归档由 scan 扫描。
    void capture(Connection c,ObjectNode request,ObjectNode detail,ObjectNode policy)throws Exception{
        if(policy.path("outcomeMappings").isEmpty())return;
        for(String table:List.of("calls","steps"))for(var entry:detail.path(table)){
            if(table.equals("calls")&&(Set.of("simulated","sandbox","history").contains(text(entry,"resultSource"))
                    ||!entry.path("selectedAttempt").asBoolean(true)&&!"unknown".equals(text(entry,"status"))))continue;
            project(c,request,(ObjectNode)entry,policy);
        }
    }
    private static void project(Connection c,ObjectNode request,ObjectNode input,ObjectNode policy)throws Exception{
        String inputId=text(input,"id");
        if(get(c,"outcome_inputs",inputId)!=null)return;
        for(var mapping:policy.path("outcomeMappings"))node(c,request,input,mapping,policy.path("revision").asLong());
        save(c,"outcome_inputs",J.obj("id",inputId,"agentId",request.get("agentId"),"parentId",request.get("runId"),"status","linked"));
    }
    public void scan(){
        for(String table:List.of("calls","steps")){
            String sql="SELECT e.doc,r.doc AS request FROM quality_"+table+" e JOIN quality_requests r ON e.parent_id=r.id "+
                    "WHERE r.state IN ('succeeded','failed','cancelled') AND json_extract(r.doc,'$.trafficSource')='online'"+
                    " AND EXISTS (SELECT 1 FROM quality_outcome_rules cfg WHERE cfg.agent_id=e.agent_id)"+
                    " AND NOT EXISTS(SELECT 1 FROM quality_outcome_inputs i WHERE i.id=e.id)";
            var rows=q.db().read(c->{
                // MySQL 将 JSON 布尔值直接转为有符号整数时会把 true 读成 0，使用已规范化的生成列。
                String selected=Db.mysql(c)?"e.selected_attempt":"json_extract(e.doc,'$.selectedAttempt')";
                String filter=table.equals("calls")?
                    " AND json_extract(e.doc,'$.resultSource') NOT IN ('simulated','sandbox','history') AND (coalesce("+selected+",1)=1 OR e.state='unknown')":"";
                return Db.all(c,sql+filter+" ORDER BY e.created_ms,e.rowid LIMIT 80");
            });
            if(rows.isEmpty())continue;
            q.db().tx(c->{
                for(var rec:rows){
                    ObjectNode input=(ObjectNode)Checks.decoded(rec,"doc"),request=(ObjectNode)Checks.decoded(rec,"request");
                    var policy=PolicySnapshots.atTime(c,text(request,"agentId"),millis(request.get("occurredAt"),Db.now()));
                    project(c,request,input,policy);
                }
                return null;
            });
        }
    }

    private static void node(Connection c,ObjectNode request,ObjectNode input,JsonNode rule,long revision)throws Exception{
        if(!text(rule,"nodeId").isEmpty()&&!text(rule,"nodeId").equals(text(input,"nodeId")))return;
        if(!text(rule,"targetId").isEmpty()&&!text(rule,"targetId").equals(text(input,"targetId")))return;
        JsonNode payload=input.hasNonNull("result")?input.path("result"):input.path("output");
        String op=field(payload,text(rule,"operationIdPath")).asText(text(input,"operationId"));
        if(op.isBlank()&&text(input,"status").equals("unknown")){
            JsonNode params=input.path("input");
            for(var wrapper:List.of(params,params.path("values"),params.path("arguments"))){
                op=field(wrapper,text(rule,"operationIdPath")).asText("");
                if(!op.isBlank())break;
            }
        }
        if(op.isBlank())return;
        String a=text(request,"agentId"),action=text(rule,"actionType");
        String mapped=allowed(rule,"node","node")&&!text(input,"status").equals("unknown")?status(rule,payload):"";
        var row=operation(c,a,action,op);
        if(row==null){
            row=base(a,text(request,"runId"),"pending","outcomeId");
            row.put("operationId",op).put("actionType",action).put("policyRevision",revision);
            row.set("mapping",rule);
            for(String key:List.of("sessionKey","runId","releaseId"))row.set(key,request.get(key));
            row.set("callId",input.get("callId"));row.set("nodeId",input.get("nodeId"));
            for(String key:List.of("experimentId","stageId","arm"))row.set(key,request.path("assignment").get(key));
            long now=Db.now(),deadline=now+1000L*rule.path("deadlineSec").asLong(3600);
            long due=text(rule,"queryApiId").isEmpty()?deadline:Math.min(deadline,now+1000L*rule.path("intervalSec").asLong(60));
            row.put("deadlineMs",deadline).put("dueMs",due).put("nextQueryAt",Db.stamp(due));
            // scan 与写入之间可能已完成清理，不能信任异步读取的旧快照。
            if(Db.one(c,"SELECT id FROM quality_requests WHERE id=? AND json_extract(doc,'$.contentExpired') IS NOT NULL",
                    text(request,"runId"))!=null)row.put("contentExpired",true).put("expiredAtMs",now);
            save(c,"outcomes",row);
            for(var pending:Db.all(c,"SELECT doc,created_ms FROM quality_outcome_events WHERE agent_id=? AND json_extract(doc,'$.actionType')=? AND json_extract(doc,'$.operationId')=? AND parent_id IS NULL",a,action,op)){
                ObjectNode evidence=(ObjectNode)Checks.decoded(pending,"doc");
                if(pending.path("created_ms").asLong()<=now-HistoryPolicy.WINDOW_MS)expireEvent(evidence,now);
                evidence.set("parentId",row.get("id"));saveEvent(c,row,evidence);
            }
        }
        if(!mapped.isBlank()){
            long when=millis(request.get("terminalMs"),Db.now());
            String tp=text(rule,"eventTimePath");
            if(!tp.isEmpty())try{when=millis(field(payload,tp),when);}catch(ApiError ignored){}
            var ev=event(a,text(row,"id"),action,op,text(input,"id")+"/"+action,"node",mapped,when,0,payload);
            // 同一操作号可能跨请求重试，不能把后一次请求的正文挂在前一次的时钟上。
            if(!text(row,"runId").equals(text(request,"runId")))ev.remove("payload");
            saveEvent(c,row,ev);
        }
        reconcile(c,row);
    }

    private static int priority(JsonNode mapping,JsonNode event){
        String source=text(event,"source");String channel=source.startsWith("callback/")?"callback":source;
        return mapping.path("sourcePriority").path(source).asInt(mapping.path("sourcePriority").path(channel).asInt(0));
    }

    private static void reconcile(Connection c,ObjectNode result)throws Exception{
        String a=text(result,"agentId");
        var history=list(c,"outcome_events",a,text(result,"id"));
        JsonNode chosen=null;
        boolean conflict=false;
        for(JsonNode event:history){
            if(!FINAL.contains(text(event,"status")))continue;
            if(chosen==null){chosen=event;continue;}
            int candidate=priority(result.path("mapping"),event),accepted=priority(result.path("mapping"),chosen);
            if(candidate<accepted)continue;
            int comparison=Long.compare(event.path("eventMs").asLong(),chosen.path("eventMs").asLong());
            if(text(event,"source").equals(text(chosen,"source"))&&event.path("sourceVersion").asLong()>0&&chosen.path("sourceVersion").asLong()>0)
                comparison=Long.compare(event.path("sourceVersion").asLong(),chosen.path("sourceVersion").asLong());
            if(candidate>accepted||comparison>0){chosen=event;conflict=false;}
            else if(comparison==0&&!text(chosen,"status").equals(text(event,"status")))conflict=true;
        }
        String effective=chosen==null?(Db.now()>=result.path("deadlineMs").asLong()?"unknown":"pending"):
                conflict?"conflict":text(chosen,"status");
        String prior=text(result,"status");
        if(!prior.equals(effective)){
            result.withArray("history").add(J.obj("status",prior,"replacedAt",Db.stamp(Db.now()),"evidenceId",result.get("evidenceId")));
        }
        result.put("status",effective).put("effectiveStatus",effective);
        if(chosen!=null){
            result.set("evidenceId",chosen.get("id"));result.set("confirmedAt",chosen.get("occurredAt"));
        }
        if(!effective.equals("pending")){
            result.remove(List.of("dueMs","nextQueryAt","queryWorker"));
            result.put("queryStatus","stopped");
        }
        save(c,"outcomes",result);
        var inspection=doc(Db.one(c,"SELECT doc FROM quality_inspections WHERE parent_id=?",text(result,"sessionKey")));
        if(inspection!=null&&!prior.equals(effective)){
            ObjectNode current=inspection.withObject("/outcomeStatuses");
            current.put(text(result,"id"),effective);
            save(c,"inspections",inspection);
            var request=get(c,"requests",text(result,"runId"));
            if(request!=null){
                long at=millis(request.get("occurredAt"),Db.now());
                var standard=PolicySnapshots.active(c,a,at);
                if(standard!=null)QualityRisk.metrics(c,inspection,request,standard,PolicySnapshots.atTime(c,a,at));
            }
        }
    }

    private static final String DUE="""
        SELECT doc FROM quality_outcomes WHERE state='pending'
        AND (json_extract(doc,'$.dueMs')<=? OR json_extract(doc,'$.deadlineMs')<=?
             OR (json_extract(doc,'$.queryStatus')='running' AND json_extract(doc,'$.queryWorker')<>?))
        ORDER BY json_extract(doc,'$.dueMs') LIMIT 1
        """;
    public void query(){
        var next=q.db().read(c->Db.one(c,DUE,Db.now(),Db.now(),owner));
        if(next==null)return;
        var row=q.db().tx(c->{
            var v=doc(Db.one(c,DUE,Db.now(),Db.now(),owner));
            if(v==null)return null;
            if(Db.now()>=v.path("deadlineMs").asLong()){reconcile(c,v);return null;}
            JsonNode rule=v.path("mapping");
            if(!allowed(rule,"query","query")||text(rule,"queryApiId").isEmpty()){
                v.set("dueMs",v.get("deadlineMs"));v.remove("nextQueryAt");save(c,"outcomes",v);return null;
            }
            if(!text(v,"queryStatus").equals("scheduled"))v.put("queryId",id());
            v.put("queryWorker",owner).put("queryStatus","running").put("dueMs",Db.now()+120000);
            return save(c,"outcomes",v);
        });
        if(row==null)return;
        JsonNode rule=row.path("mapping");
        ObjectNode response;
        QueryBinding binding=null;
        try{
            binding=q.db().read(c->checkApi(c,rule));
            response=q.apis().debug(text(rule,"queryApiId"),J.obj("revision",rule.get("queryApiRevision"),"values",binding.arguments(row)));
        }catch(Exception ex){response=J.obj("ok",false,"error",failure(ex));}
        final ObjectNode resp=response;
        final QueryBinding api=binding;
        q.db().tx(c->{
            var current=require(c,"outcomes",text(row,"id"));
            if(!text(current,"queryId").equals(text(row,"queryId")))return null;
            boolean superseded=FINAL.contains(text(current,"status"));
            if(!superseded&&!owner.equals(text(current,"queryWorker")))return null;
            String expected=text(row,"operationId");
            JsonNode values=resp.path("mapped");
            String actual=api==null?"":values.path(api.operationField()).asText("");
            String code=api==null?"":values.path(api.statusField()).asText("");
            String mapped=rule.path("statusMap").path(code).asText("");
            String reason="";
            if(api==null||!resp.path("ok").asBoolean())reason=resp.path("error").path("message").asText("接口未返回有效回执。");
            else if(!api.sent(resp,expected))reason="请求未携带原业务操作号。";
            else if(actual.isBlank())reason="补查回执缺少业务操作号。";
            else if(!expected.equals(actual))reason="补查回执操作号与原操作不一致。";
            else if(code.isBlank()||mapped.isBlank())reason="补查回执缺少可识别的业务状态。";
            else if(superseded)reason="补查返回前已经收到终态回执，仅保留本次查询证据。";
            if(!reason.isEmpty())mapped="unknown";
            long when=Db.now();
            if(!text(rule,"eventTimePath").isEmpty())try{when=millis(field(resp.path("mapped"),text(rule,"eventTimePath")),when);}catch(ApiError ignored){}
            var evidence=event(text(row,"agentId"),text(row,"id"),text(row,"actionType"),expected,
                    text(row,"queryId"),"query",mapped,when,0,resp);
            evidence.set("queryApiId",rule.get("queryApiId"));evidence.set("queryApiRevision",rule.get("queryApiRevision"));
            evidence.put("returnedOperationId",actual).put("late",superseded||Db.now()>=current.path("deadlineMs").asLong());
            if(!reason.isEmpty())evidence.put("reason",reason);
            saveEvent(c,current,evidence);
            if(superseded)return null;
            current.remove("queryWorker");current.put("queryStatus","done");
            long due=Math.min(current.path("deadlineMs").asLong(),Db.now()+1000L*rule.path("intervalSec").asLong(60));
            current.put("dueMs",due).put("nextQueryAt",Db.stamp(due));
            reconcile(c,current);return null;
        });
    }
}
