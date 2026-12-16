package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.*;
import org.springframework.stereotype.Service;

@Service
final class Agents {
    private final Db db;
    private final Runs runs;
    Agents(Db db,Runs runs){
        this.db=db;this.runs=runs;
        if(db.engine().equals("mysql"))return;
        db.tx(c->{
            Db.exec(c,"CREATE TABLE IF NOT EXISTS agents(id TEXT PRIMARY KEY,workflow_id TEXT NOT NULL UNIQUE REFERENCES workflows(id),config TEXT NOT NULL,revision INTEGER NOT NULL,template_revision INTEGER NOT NULL,template_graph TEXT NOT NULL,applied_revision INTEGER NOT NULL,create_hash TEXT NOT NULL,updated_ms INTEGER NOT NULL)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS agent_graph_bases(workflow_id TEXT PRIMARY KEY REFERENCES workflows(id), graph_json TEXT NOT NULL)");
            Db.exec(c,"INSERT OR IGNORE INTO agent_graph_bases SELECT w.id,w.graph_json FROM agents a JOIN workflows w ON w.id=a.workflow_id WHERE a.applied_revision=w.revision");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS agent_sessions(id TEXT PRIMARY KEY,agent_id TEXT NOT NULL REFERENCES agents(id),opening TEXT NOT NULL,created_ms INTEGER NOT NULL)");
            Db.exec(c,"CREATE INDEX IF NOT EXISTS sessions_by_agent ON agent_sessions(agent_id,created_ms)");
            Db.exec(c,"CREATE INDEX IF NOT EXISTS degraded_events_by_run ON run_events(run_id,node_id) WHERE kind='node.degraded'");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS agent_turns(id TEXT PRIMARY KEY,session_id TEXT NOT NULL REFERENCES agent_sessions(id),run_id TEXT NOT NULL UNIQUE REFERENCES runs(id) ON DELETE CASCADE,agent_revision INTEGER NOT NULL)");
            Db.exec(c,"CREATE INDEX IF NOT EXISTS turns_by_session ON agent_turns(session_id)");
            AgentScopes.install(c);
            AgentHistory.install(c);
            return null;
        });
    }
    static ApiError conflict(String message){return new ApiError(409,"AGENT_CONFLICT",message);}
    static ObjectNode row(Connection c,String id)throws SQLException{
        var row=Db.one(c,"SELECT * FROM agents WHERE id=?",Checks.uuid(id));
        if(row==null)throw new ApiError(404,"AGENT_NOT_FOUND","Agent 不存在。");return row;
    }
    private static String text(JsonNode obj,String key,int max,boolean empty){
        var n=obj.path(key);if(empty&&n.isMissingNode())return "";
        if(!n.isTextual()||n.asText().length()>max||(!empty&&n.asText().isBlank()))throw ApiError.invalid(key+" 需要有效文本，最多 "+max+" 字。");
        return n.asText().strip();
    }
    private static ArrayNode values(JsonNode cfg,String key){
        var a=cfg.path(key);if(a.isMissingNode())return J.arr();
        if(!a.isArray())throw ApiError.invalid(key+" 需要列表。");
        if(a.size()>16)throw ApiError.invalid(key+" 已选 "+a.size()+" 项，最多 16 项，超出 "+(a.size()-16)+" 项。");
        return (ArrayNode)a;
    }
    private static ObjectNode config(Connection c,JsonNode raw,JsonNode previous,JsonNode canvas,AgentSources frozen)throws SQLException{
        if(!raw.isObject())throw ApiError.invalid("需要 Agent 配置。");
        var cfg=J.obj("name",text(raw,"name",100,false),"opening",text(raw,"opening",2000,true),
                "contentTags",KnowledgeTags.parse(raw.has("contentTags")?raw.path("contentTags"):previous.path("contentTags")));
        AgentPersona.apply(cfg,raw,previous);
        String model=raw.path("modelId").asText("");
        if(!model.isBlank())cfg.put("modelId",model);
        var libs=cfg.putArray("libraries");var registered=new HashSet<String>();
        for(JsonNode ref:values(raw,"libraries")){
            String id=Checks.uuid(ref.asText());
            if(Db.one(c,"SELECT id FROM kb_libraries WHERE id=?",id)==null)throw ApiError.invalid("绑定知识库已失效："+id);
            if(registered.add(id))libs.add(id);
        }
        var tools=cfg.putArray("tools");registered.clear();
        for(JsonNode ref:values(raw,"tools")){
            String val=ref.asText();String[] pair=val.split("/",2);
            var server=pair.length==2?Db.one(c,"SELECT tools FROM mcp_servers WHERE id=?",Checks.uuid(pair[0])):null;
            boolean found=false;
            if(server!=null)for(JsonNode t:J.parse(server.path("tools").asText()))if(t.path("name").asText().equals(pair[1]))found=true;
            if(!found)throw ApiError.invalid("所选 MCP 工具已失效："+val);
            if(registered.add(val))tools.add(val);
        }
        var enabled=values(raw.has("preprocessors")?raw:previous,"preprocessors");
        if(!enabled.isEmpty()){
            var preprocessors=cfg.putArray("preprocessors");
            var resultKeys=new HashMap<String,String>();
            var workflowIds=new HashSet<String>();
            for(JsonNode ref:enabled){
                String id=Checks.uuid(ref.asText());
                if(GeneralWorkflows.builtIn(id))GeneralWorkflows.ensure(c);
                String output=frozen.outputKey(c,id);
                String prior=resultKeys.putIfAbsent(output,id);
                if(!workflowIds.add(id)||prior!=null)
                    throw GeneralWorkflows.invalid("系统变量 system."+output+" 冲突，请核对前置流程 "+prior+" 与 "+id+"。");
                preprocessors.add(id);
            }
        }
        var byId=new HashMap<String,JsonNode>();
        for(JsonNode oldFlow:previous.path("flows"))byId.put(oldFlow.path("workflowId").asText(),oldFlow);
        var occupied=new HashSet<Integer>();
        for(JsonNode edge:canvas.path("edges"))
            if("intent".equals(edge.path("route").path("kind").asText()))occupied.add(edge.path("route").path("priority").asInt());
        for(JsonNode f:values(raw,"flows")){
            JsonNode hint=f.has("intent")?f:byId.get(f.path("workflowId").asText());
            if(hint!=null)occupied.add(hint.path("priority").asInt());
        }
        int freePriority=10;
        var intents=new HashSet<String>();var workflows=new HashSet<String>();var flows=cfg.putArray("flows");
        for(JsonNode f:values(raw,"flows")){
            String id=Checks.uuid(f.path("workflowId").asText());
            JsonNode workflow;
            try{workflow=Workflows.current(c,id);}
            catch(ApiError e){
                if(e.status==404&&byId.containsKey(id))throw conflict("业务流程 "+id+" 已失效，请先替换或解除绑定。原主图未更改。");
                throw e;
            }
            if(GeneralWorkflows.isGeneral(Checks.decoded(workflow,"graph_json")))
                throw GeneralWorkflows.invalid("通用工作流应在 Agent 的前置工作流中启用。");
            if(!f.has("intent")){
                JsonNode prior=byId.get(id);
                if(prior!=null)f=prior;
                else{
                    while(occupied.contains(freePriority))freePriority+=10;
                    f=J.obj("workflowId",id,"intent","flow_"+id,"description",workflow.get("name"),"priority",freePriority);
                    occupied.add(freePriority);
                }
            }
            String intent=text(f,"intent",100,false);
            if(!workflows.add(id)||intent.equals("other")||!intents.add(intent))throw ApiError.invalid("业务流程或意图标识重复，other 为兜底标识。");
            var rawPriority=f.path("priority");
            if(!rawPriority.isIntegralNumber()||!rawPriority.canConvertToInt()||rawPriority.asInt()<1||rawPriority.asInt()>9999)throw ApiError.invalid("意图优先级必须为 1 到 9999。");
            var binding=J.obj("workflowId",id,"intent",intent,"description",text(f,"description",512,true),"priority",rawPriority);
            if(f.has("inputTemplate"))binding.put("inputTemplate",text(f,"inputTemplate",2000,false));
            if(f.hasNonNull("rule")){
                var rule=GraphRoutes.normalize(f.get("rule"),id);
                if(!"rule".equals(rule.path("kind").asText()))throw ApiError.invalid("业务规则应配置为规则边。");
                binding.set("rule",rule);
            }
            flows.add(binding);
        }
        return cfg;
    }
    ObjectNode template(){return db.tx(c->Workflows.definition(AgentTemplate.ensure(c)));}
    ObjectNode list(String query){
        String term=Checks.keyword(query).toLowerCase(Locale.ROOT);
        return db.read(c->J.obj("items",Db.all(c,"SELECT id,workflow_id AS workflowId,json_extract(config,'$.name') AS name,revision,template_revision AS templateRevision,updated_ms AS updatedAt FROM agents WHERE instr(lower(json_extract(config,'$.name')),?)>0 ORDER BY updated_ms DESC,id",term)));
    }
    private static ObjectNode view(Connection c,ObjectNode row)throws SQLException{
        var master=Workflows.current(c,AgentTemplate.ID);var graph=Workflows.current(c,row.path("workflow_id").asText());
        return J.obj("id",row.get("id"),"config",Checks.decoded(row,"config"),"revision",row.get("revision"),"templateId",AgentTemplate.ID,
                "templateRevision",row.get("template_revision"),"latestTemplateRevision",master.get("revision"),"workflowId",graph.get("id"),
                "workflowRevision",graph.get("revision"),"appliedRevision",row.get("applied_revision"),
                "sources",AgentSources.load(c,row).list(c));
    }
    ObjectNode get(String id){return db.read(c->view(c,row(c,id)));}
    ObjectNode save(String id,JsonNode body,boolean create,boolean sync){
        return save(id,body,create,sync,false);
    }
    ObjectNode save(String id,JsonNode body,boolean create,boolean sync,boolean preview){
        Checks.uuid(id);
        return db.tx(c->{
            ObjectNode old=Db.one(c,"SELECT * FROM agents WHERE id=?",id);
            ObjectNode master=AgentTemplate.ensure(c);
            if(!create&&old==null)throw new ApiError(404,"AGENT_NOT_FOUND","Agent 不存在。");
            var previous=old==null?null:Workflows.current(c,old.path("workflow_id").asText());
            var frozen=AgentSources.load(c,old);
            var selection=body.path("adoptSources");
            frozen.select(c,selection,body.path("config"));
            ObjectNode cfg=config(c,body.path("config"),old==null?J.obj():Checks.decoded(old,"config"),
                    previous==null?J.obj():Checks.decoded(previous,"graph_json"),frozen);
            String digest=body.path("categoryId").asText("").isEmpty()?J.hash(cfg):J.hash(J.arr(cfg,body.get("categoryId")));
            if(create&&old!=null){
                if(!old.path("create_hash").asText().equals(digest))throw conflict("该创建编号已被使用。");
                return view(c,old);
            }
            String workflow=create?UUID.nameUUIDFromBytes(("agent/"+id).getBytes(StandardCharsets.UTF_8)).toString():old.path("workflow_id").asText();
            long templateRevision=create||sync?master.path("revision").asLong():old.path("template_revision").asLong();
            JsonNode base=create||sync?Checks.decoded(master,"graph_json"):Checks.decoded(old,"template_graph");
            boolean replace=sync && previous!=null && body.path("replaceWorkflowRevision").isIntegralNumber()
                    && body.path("replaceWorkflowRevision").asLong()==previous.path("revision").asLong();
            if(!create){
                boolean same=Checks.decoded(old,"config").equals(cfg);
                if(preview&&Checks.positive(body.path("revision"))!=old.path("revision").asLong())throw conflict("Agent 已更新，请重新载入。");
                if(!sync&&same&&selection.isEmpty()){
                    if(preview)return AgentSources.preview(old,previous,cfg,(ObjectNode)Checks.decoded(previous,"graph_json"),templateRevision,selection,false);
                    return view(c,old);
                }

                if(sync && previous.path("revision").asLong()!=old.path("applied_revision").asLong() && !replace)
                    throw conflict("主画布已有独立编辑。请先查看，再明确同步当前修订。");
            }
            ObjectNode generated=AgentTemplate.generate(c,base,cfg,workflow,frozen);
            ObjectNode graph=generated;
            if(!create && !replace){
                var recorded=Db.one(c,"SELECT graph_json FROM agent_graph_bases WHERE workflow_id=?",workflow);
                JsonNode original=recorded!=null?Checks.decoded(recorded,"graph_json"):
                        AgentTemplate.generate(c,Checks.decoded(old,"template_graph"),Checks.decoded(old,"config"),workflow);
                graph=AgentGraphEdits.merge(original,Checks.decoded(previous,"graph_json"),generated);
            }
            GeneralWorkflows.checkPrefix(graph,generated,cfg.path("preprocessors"));
            if(!create&&(preview||body.has("previewKey")||!selection.isEmpty())){
                var comparison=AgentSources.preview(old,previous,cfg,graph,templateRevision,selection,replace);
                if(preview)return comparison;
                if(!comparison.path("previewKey").equals(body.get("previewKey")))
                    throw conflict("主图或来源已变化，请重新预览后确认。");
            }
            if(!create && Checks.positive(body.path("revision"))!=old.path("revision").asLong()){
                boolean done=Checks.decoded(old,"config").equals(cfg) && old.path("template_revision").asLong()==templateRevision
                        && previous.path("graph_hash").asText().equals(J.hash(graph)) && old.path("applied_revision").asLong()==previous.path("revision").asLong();
                if(done)return view(c,old);
                throw conflict("Agent 已更新，请重新载入。");
            }
            AgentTemplate.write(c,workflow,graph,previous);
            Db.exec(c,"INSERT INTO agent_graph_bases VALUES(?,?) ON CONFLICT(workflow_id) DO UPDATE SET graph_json=excluded.graph_json",workflow,generated);
            long applied=Workflows.current(c,workflow).path("revision").asLong();
            if(!create && !cfg.path("opening").equals(Checks.decoded(old,"config").path("opening")))
                Db.exec(c,"UPDATE agent_sessions SET opening=? WHERE agent_id=? AND NOT EXISTS(SELECT 1 FROM agent_turns t WHERE t.session_id=agent_sessions.id) AND NOT EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=agent_sessions.id)",cfg.path("opening").asText(),id);
            if(create){
                Db.exec(c,"INSERT INTO agents VALUES(?,?,?,1,?,?,?,?,?)",id,workflow,cfg,templateRevision,base,applied,digest,Db.now());
                ResourceCatalog.onCreate(c,"agents",id,body);
            }
            else if(!Checks.decoded(old,"config").equals(cfg)||old.path("template_revision").asLong()!=templateRevision||old.path("applied_revision").asLong()!=applied)
                Db.exec(c,"UPDATE agents SET config=?,revision=revision+1,template_revision=?,template_graph=?,applied_revision=?,updated_ms=? WHERE id=?",cfg,templateRevision,base,applied,Db.now(),id);
            return view(c,row(c,id));
        });
    }
    private static ObjectNode session(Connection c,String agent,String id)throws SQLException{
        var r=Db.one(c,"SELECT s.*,EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=s.id) AS read_only FROM agent_sessions s WHERE s.id=? AND s.agent_id=?",Checks.uuid(id),Checks.uuid(agent));
        if(r==null)throw new ApiError(404,"SESSION_NOT_FOUND","找不到这个 Agent 的会话。");return r;
    }
    ObjectNode newSession(String agent,String id){
        return db.tx(c->{var cfg=Checks.decoded(row(c,agent),"config");
            Db.exec(c,"INSERT OR IGNORE INTO agent_sessions VALUES(?,?,?,?)",Checks.uuid(id),agent,cfg.path("opening").asText(),Db.now());return sessionView(c,agent,id);});
    }
    ObjectNode sessions(String agent){
        return db.read(c->{
            row(c,agent);
            var items=Db.all(c,"""
                SELECT s.id,s.created_ms AS createdAt,
                       EXISTS(SELECT 1 FROM agent_expired_turns x WHERE x.session_id=s.id) AS readOnly
                FROM agent_sessions s WHERE s.agent_id=? ORDER BY s.created_ms DESC,s.id DESC LIMIT 50
                """,Checks.uuid(agent));
            for(var item:items)((ObjectNode)item).put("readOnly",item.path("readOnly").asBoolean());
            return J.obj("items",items);
        });
    }
    ObjectNode sessionView(String agent,String id){return db.read(c->sessionView(c,agent,id));}
    private static ObjectNode sessionView(Connection c,String agent,String id)throws SQLException{
        var s=session(c,agent,id);var msgs=J.arr();
        var rows=Db.all(c,"""
            SELECT t.agent_revision,r.*,
                   (SELECT e.payload_json FROM run_events e WHERE e.run_id=r.id AND e.seq=r.last_seq AND e.kind='run.succeeded') AS terminal_receipt,
                   (SELECT count(*) FROM run_events e WHERE e.run_id=r.id AND e.kind='node.degraded') AS degraded_count
            FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? ORDER BY t.rowid
            """,s.path("id").asText());
        for(var r:rows){
            if(TeamAccess.current()!=null)TeamAccess.graph(Checks.decoded(r,"graph_json"));
            var o=Runs.summary(r);o.set("question",r.get("input_text"));o.set("agentRevision",r.get("agent_revision"));
            if(r.path("degraded_count").asInt()>0)o.set("degradedCount",r.get("degraded_count"));
            o.set("outputs",Checks.decoded(r,"outputs_json"));o.set("error",Checks.decoded(r,"error_json"));
            if(r.hasNonNull("terminal_receipt")){
                JsonNode receipt=Checks.decoded(r,"terminal_receipt");
                if(receipt.has("sessionWrites"))o.set("sessionWrites",receipt.get("sessionWrites"));
            }
            if(!r.hasNonNull("terminal_ms"))o.set("activeNodes",Db.all(c,"SELECT node_id AS id,node_name AS name,status FROM run_nodes WHERE run_id=? AND status IN ('running','waiting_approval') ORDER BY ordinal",r.path("id").asText()));
            var decision=Db.one(c,"SELECT payload_json FROM run_events WHERE run_id=? AND kind='route.decided' ORDER BY seq LIMIT 1",r.get("id").asText());
            if(decision!=null)o.set("decision",Checks.decoded(decision,"payload_json"));
            msgs.add(o);
        }
        return J.obj("id",s.get("id"),"agentId",s.get("agent_id"),"opening",s.get("opening"),"turns",msgs,
                "createdAt",s.get("created_ms"),"readOnly",s.path("read_only").asBoolean());
    }
    record Turn(String agent,String session,long agentRevision){}
    static ObjectNode previous(Connection c,String id,String session,String input)throws SQLException{
        var last=Db.one(c,"SELECT t.session_id,r.* FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.id=?",id);
        if(last==null)return null;
        if(!session.equals(last.path("session_id").asText())||!input.equals(last.path("input_text").asText()))throw conflict("该消息编号已用于其他内容。");
        return Runs.summary(last);
    }
    static void attachConversation(Connection c,Turn turn,ObjectNode profile)throws SQLException{
        if(row(c,turn.agent).path("revision").asLong()!=turn.agentRevision)throw conflict("Agent 已更新，请重新发送。");
        session(c,turn.agent,turn.session);
        AgentHistory.ensureWritable(c, turn.session);
        TeamEvidence.checkSession(c,turn.session);
        if(Db.one(c,"SELECT 1 FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? AND r.terminal_ms IS NULL",turn.session)!=null)
            throw conflict("上一轮还在执行，请等待结果或取消。");
        var history=J.arr();var rows=Db.all(c,"SELECT r.input_text,r.outputs_json FROM agent_turns t JOIN runs r ON r.id=t.run_id WHERE t.session_id=? AND r.status='succeeded' ORDER BY t.rowid DESC LIMIT 6",turn.session);
        for(int i=rows.size()-1;i>=0;i--){
            var r=rows.get(i);String response=Checks.decoded(r,"outputs_json").path(0).path("text").asText("");
            for(var msg:List.of(J.obj("role","user","content",r.path("input_text").asText()),J.obj("role","assistant","content",response))){
                String content=msg.path("content").asText();msg.put("content",content.substring(0,Math.min(content.length(),1500)));history.add(msg);
            }
        }
        profile.set("conversation",history);
    }
    Reply send(String agent,String rawSession,JsonNode body){
        String session=Checks.uuid(rawSession);
        String message=text(body,"message",12000,false),key=Checks.uuid(body.path("id").asText());
        ObjectNode a=db.read(c->{session(c,agent,session);return row(c,agent);});
        ObjectNode old=db.read(c->{
            ObjectNode prior=previous(c,key,session,message);
            if(prior==null)AgentHistory.ensureWritable(c,session);
            return prior;
        });
        if(old!=null)return new Reply(200,old);
        var w=db.read(c->Workflows.current(c,a.path("workflow_id").asText()));
        return runs.submit(key,J.obj("workflowId",w.get("id"),"workflowRevision",w.get("revision"),"input",message,"graph",Checks.decoded(w,"graph_json")),
                new Turn(agent,session,a.path("revision").asLong()));
    }
}
