package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.*;
import java.util.*;
import static local.modelui.QualityRecovery.*;

/** 白名单转换。审批前和构建时分别用独立副本验证，不对线上资源执行保存。 */
final class QualityChangeSet {
    final ObjectNode graph, profile, config;
    private final ObjectNode base;
    private final Connection c;
    QualityChangeSet(Connection c,ObjectNode base) {
        this.c=c;this.base=base;
        graph=base.path("graph").deepCopy();
        profile=base.path("profile").isObject()?base.path("profile").deepCopy():J.obj();
        config=base.path("config").isObject()?base.path("config").deepCopy():J.obj();
    }
    static ApiError invalid(){return new ApiError(422,"CHANGE_INVALID","修改范围不受支持，或源节点与变更类型不匹配。");}
    private static void check(boolean ok){if(!ok)throw invalid();}

    ArrayNode apply(JsonNode supplied)throws Exception{
        check(supplied.isArray()&&!supplied.isEmpty()&&supplied.size()<=32);
        ArrayNode list=J.arr();
        int chunks=0;boolean intent=false;
        for(JsonNode input:supplied){
            check(input.isObject());
            ObjectNode p=(ObjectNode)input;
            String kind=required(p,"objectKind");
            String edgeId=p.path("edgeId").asText("");
            JsonNode path=p.path("nodePath");
            String id=p.path("nodeId").asText(path.isArray()&&!path.isEmpty()?path.path(path.size()-1).asText():"");
            String resource=p.path("resourceId").asText("");
            String field=p.path("fieldPath").asText("");
            if(field.startsWith("config."))field=field.substring(7);
            if(field.startsWith("route."))field=field.substring(6);
            JsonNode after=p.has("after")?p.get("after"):p.get("targetRevision");
            if(after==null)after=p.get("version");
            check(after!=null&&!after.isNull());
            ObjectNode edge=edgeId.isEmpty()?null:QualityCandidates.find(graph.path("edges"),edgeId);
            if(!edgeId.isEmpty()) {check(edge!=null);id=edge.path("from").asText();}
            if(id.isEmpty())id=resolveId(kind,resource);
            var node=QualityCandidates.node(graph,id);check(node!=null);
            ObjectNode cfg=(ObjectNode)node.path("config");String type=node.path("type").asText();
            JsonNode origin=cfg.path("origin");
            long revision=origin.path("revision").asLong(base.path("workflowRevision").asLong());
            JsonNode before=null;
            ObjectNode change=J.obj("nodeId",id,"nodePath",J.arr(id),"objectKind",kind);
            if(edge!=null)change.put("edgeId",edgeId);
            if(origin.isObject())change.set("origin",origin);
            switch(kind){
                case "persona" -> {
                    check("answer".equals(cfg.path("agentRole").asText()) && (field.isEmpty()||Set.of("persona","personaModules").contains(field)));
                    field=field.isEmpty()?"persona":field;
                    String original=config.path("persona").asText("");
                    before=config.get(field);
                    ObjectNode validated=J.obj();
                    AgentPersona.apply(validated,J.obj(field,after),config);
                    config.remove("personaModules");config.setAll(validated);
                    String prior=cfg.path("instruction").asText();
                    String replacement=validated.path("persona").asText();
                    cfg.put("instruction",original.isEmpty()||!prior.contains(original)?replacement+"\n"+prior:prior.replace(original,replacement));
                    revision=base.path("agentRevision").asLong(revision);
                    resource=base.path("agentId").asText();
                }
                case "prompt" -> {
                    check(Set.of("llm","prompt").contains(type) && Set.of("instruction","template").contains(field)
                        && cfg.has(field)&&after.isTextual()&&!after.asText().isBlank());
                    change.put("nodeType",type);
                    before=cfg.get(field);cfg.set(field,after);
                }
                case "intentEdge","ruleEdge" -> {
                    boolean useIntent=kind.equals("intentEdge");
                    check(edge!=null && edge.path("route").path("kind").asText().equals(useIntent?"intent":"rule"));
                    check((useIntent?Set.of("priority","description","field","intent"):Set.of("priority","op","field","value")).contains(field));
                    ObjectNode route=(ObjectNode)edge.path("route");before=route.get(field);route.set(field,after);
                    edge.set("route",GraphRoutes.normalize(route,edgeId));
                    intent |= useIntent;
                }
                case "workflow" -> {
                    if(edge!=null){
                        check(Set.of("to","from","port").contains(field)&&after.isTextual());
                        before=edge.get(field);edge.set(field,after);
                    }else{
                        if(resource.isBlank())resource=origin.path("workflowId").asText("");
                        check(Set.of("revision","workflowRevision","").contains(field)&&!resource.isBlank()
                            &&resource.equals(origin.path("workflowId").asText()));
                        field="workflowRevision";before=origin.get("revision");
                        upgradeWorkflow(resource,after.asLong());
                    }
                }
                case "api" -> {
                    check("api".equals(type));resource=required(cfg,"apiId");revision=cfg.path("apiRevision").asLong();
                    if(field.isEmpty())field="apiRevision";
                    if("bindings".equals(field)){
                        check(after.isObject());before=cfg.get(field);cfg.set(field,after);
                    }else if("outputs".equals(field)){
                        ObjectNode def=cfg.has("qualityApiDefinition")?cfg.get("qualityApiDefinition").deepCopy():api(c,resource,revision);
                        before=def.get("outputs");def.set("outputs",after);
                        var clean=HttpAssetsDefinition.normalize(def);
                        def.set("outputs",clean.get("outputs"));cfg.set("qualityApiDefinition",def);
                    }else{
                        check(field.equals("apiRevision"));
                        var desired=api(c,resource,after.asLong());
                        check(HttpAssetsDefinition.origin(desired.path("url").asText()).equals(HttpAssetsDefinition.origin(api(c,resource,revision).path("url").asText())));
                        before=J.tree(revision);cfg.remove("qualityApiDefinition");cfg.put("apiRevision",after.asText());
                    }
                }
                case "python" -> {
                    check("function".equals(type));resource=required(cfg,"functionId");revision=cfg.path("functionVersion").asLong();
                    if(field.isEmpty())field="functionVersion";
                    if("code".equals(field)){
                        var def=cfg.has("qualityFunctionDefinition")?(ObjectNode)cfg.get("qualityFunctionDefinition").deepCopy():function(c,resource,revision);
                        before=def.get("code");def.set("code",after);cfg.set("qualityFunctionDefinition",Functions.definition(def));
                    }else{
                        check(field.equals("functionVersion"));function(c,resource,after.asLong());
                        before=J.tree(revision);cfg.remove("qualityFunctionDefinition");cfg.put("functionVersion",after.asText());
                    }
                }
                case "mcp" -> {
                    check("llm".equals(type));
                    String name=p.path("toolName").asText("");
                    String[] specified=resource.split("/",2);
                    String server=specified[0];
                    if(specified.length==2){
                        check(!specified[1].isBlank()&&(name.isBlank()||name.equals(specified[1])));
                        name=specified[1];
                    }
                    String found=null;
                    for(var ref:cfg.path("mcpTools")){
                        String[] parts=ref.asText().split("/",2);
                        if(parts.length==2&&(server.isEmpty()||parts[0].equals(server))&&(name.isEmpty()||parts[1].equals(name))){
                            if(found!=null)throw invalid();found=ref.asText();
                        }
                    }
                    check(found!=null);
                    resource=found.split("/",2)[0];name=found.split("/",2)[1];
                    change.put("toolName",name);
                    var info=profile.path("mcpPinned").path(resource);
                    check(info.isObject());revision=info.path("revision").asLong();
                    var pinned=(ObjectNode)info;
                    if(field.isEmpty())field="revision";
                    if("description".equals(field)){
                        String expected=p.path("expectedToolUse").asText("call");
                        check(Set.of("call","skip").contains(expected));
                        change.put("expectedToolUse",expected);
                    }else check(!p.hasNonNull("expectedToolUse"));
                    if(field.equals("revision")){
                        var next=Db.one(c,"SELECT endpoint,revision,tools FROM mcp_servers WHERE id=?",resource);
                        check(next!=null&&next.path("revision").asLong()==after.asLong()&&next.path("endpoint").equals(pinned.path("endpoint")));
                        before=J.tree(revision);pinned.put("revision",after.asLong());pinned.set("tools",McpRegistry.definitions(J.parse(next.path("tools").asText())));
                        ((ObjectNode)profile.path("mcpRevisions")).put(resource,after.asLong());
                    }else{
                        check(Set.of("description","inputSchema").contains(field));
                        if("inputSchema".equals(field))QualityToolEvidence.checkSchema(after);
                        ObjectNode chosen=null;
                        for(JsonNode tool:pinned.path("tools"))if(name.equals(tool.path("name").asText()))chosen=(ObjectNode)tool;
                        check(chosen!=null);before=chosen.get(field);chosen.set(field,after);
                        pinned.set("tools",McpRegistry.definitions(pinned.get("tools")));
                    }
                }
                case "knowledge" -> {
                    check(Set.of("recall","knowledge").contains(type));
                    if(p.hasNonNull("chunkId")||field.equals("content")){
                        check(++chunks==1&&QualityKnowledgeImpact.uses(cfg,resource));
                        if(after.hasNonNull("tableImportId")){
                            check(field.equals("content")&&(!p.hasNonNull("chunkId")||p.path("tableImport").asBoolean()));
                            var batch=KnowledgeBatch.resolve(c,resource,after);
                            check(!batch.changes.isEmpty());
                            revision=batch.revision;
                            // chunkId 是首条变更的定位入口，发布范围由服务器核验的整批提交决定。
                            change.put("tableImport",true).put("chunkId",batch.changes.get(0).id());
                            before=batch.prior();after=batch.description(after);
                            break;
                        }
                        boolean fresh=!p.hasNonNull("chunkId")||p.path("newFaq").asBoolean();
                        if(fresh&&p.hasNonNull("chunkId")&&Db.one(c,"SELECT 1 FROM kb_chunks WHERE id=?",required(p,"chunkId"))!=null)throw stale();
                        var chunk=fresh?J.obj("id",p.path("chunkId").asText(QualityStore.id()),"kind","faq","content","{}","revision",0)
                            :QualityKnowledgeImpact.chunk(c,resource,required(p,"chunkId"));
                        revision=chunk.path("revision").asLong();
                        change.put("newFaq",fresh).set("chunkId",chunk.get("id"));field="content";
                        before=fresh?J.obj():((ObjectNode)J.parse(chunk.path("content").asText())).put("active",chunk.path("active").asInt(1)==1);
                        after=QualityKnowledgeImpact.edited(chunk,after);
                        if(fresh&&!after.path("active").asBoolean())throw ApiError.invalid("新增 FAQ 须启用后验证检索命中。");
                        check(fresh||!before.equals(after));
                    }else{
                        check(Set.of("contentTags","topK","query").contains(field));
                        before=cfg.get(field);
                        if(field.equals("contentTags"))cfg.set(field,KnowledgeTags.parse(after));
                        else if(field.equals("topK"))cfg.put("topK",String.valueOf(Knowledge.top(after)));
                        else {check(after.isTextual());cfg.set(field,after);}
                    }
                }
                default -> throw invalid();
            }
            if(p.hasNonNull("sourceRevision") && p.path("sourceRevision").asLong()!=revision)throw stale();
            if(resource.isBlank())resource=origin.path("workflowId").asText(base.path("workflowId").asText());
            change.put("resourceId",resource).put("fieldPath",field).put("sourceRevision",revision);
            change.set("before",before);change.set("after",after);
            change.put("beforeRef",digest(change.path("before"))).put("afterRef",digest(after));
            list.add(change);
        }
        // 同一服务可同时改修订、说明和参数。覆盖核验使用该候选最终冻结的定义。
        for(JsonNode item:list)if("mcp".equals(item.path("objectKind").asText())){
            var pin=profile.path("mcpPinned").path(required(item,"resourceId"));
            JsonNode tool=QualityToolEvidence.definition(pin,required(item,"toolName"));
            check(tool!=null);
            String field=required(item,"fieldPath");
            check(field.equals("revision")?pin.path("revision").asLong()==item.path("after").asLong():
                tool.path(field).equals(item.path("after")));
            var edit=(ObjectNode)item;
            edit.set("targetRevision",pin.get("revision"));edit.put("toolDefinitionDigest",digest(tool));
        }
        if(intent)AgentTemplate.prepareRun(c,base.path("workflowId").asText(),graph,true);
        GraphOps.parse(graph);
        requirePaths();
        return list;
    }

    private String resolveId(String kind,String resource) {
        for(JsonNode n:graph.path("nodes")){
            JsonNode cfg=n.path("config");
            boolean match=switch(kind){
                case "persona","prompt" -> "answer".equals(cfg.path("agentRole").asText());
                case "knowledge" -> QualityKnowledgeImpact.uses(cfg,resource);
                case "api" -> resource.equals(cfg.path("apiId").asText("-"));
                case "python" -> resource.equals(cfg.path("functionId").asText("-"));
                case "mcp" -> {boolean yes=false;for(var t:cfg.path("mcpTools"))yes|=t.asText().startsWith(resource+"/")||t.asText().equals(resource);yield yes;}
                case "workflow" -> resource.equals(cfg.path("origin").path("workflowId").asText("-"));
                default -> false;
            };
            if(match)return n.path("id").asText();
        }
        throw invalid();
    }

    // 复用已有的展开器，按原实例命名空间替换子树，避免重编译不相关流程。
    private void upgradeWorkflow(String resource,long target)throws SQLException {
        if(Workflows.current(c,resource).path("revision").asLong()!=target)throw stale();
        var entries=new ArrayList<JsonNode>();
        for(var n:graph.path("nodes")){
            if("flowInput".equals(n.path("type").asText())
                &&resource.equals(n.path("config").path("origin").path("workflowId").asText()))entries.add(n);
        }
        check(!entries.isEmpty());
        for(var input:entries)replaceInstance(resource,input);
    }
    private void replaceInstance(String resource,JsonNode input)throws SQLException{
        String start=required(input,"id"),suffix="n_"+required(input.path("config").path("origin"),"nodeId");
        check(start.endsWith(suffix)&&start.length()>suffix.length());
        String prefix=start.substring(0,start.length()-suffix.length());
        var old=new HashMap<String,JsonNode>();
        Set<String> ancestry=new LinkedHashSet<>(Set.of(required(base,"workflowId")));
        for(var n:graph.path("nodes")){
            var cfg=n.path("config");
            String id=required(n,"id");
            if(id.startsWith(prefix))old.put(id,n);
            else if("flowInput".equals(n.path("type").asText())&&cfg.hasNonNull("origin")){
                String part="n_"+cfg.path("origin").path("nodeId").asText();
                if(id.endsWith(part)&&prefix.startsWith(id.substring(0,id.length()-part.length())))
                    ancestry.add(required(cfg.path("origin"),"workflowId"));
            }
        }
        ObjectNode fresh=J.obj("nodes",J.arr(),"edges",J.arr());
        String[] group=AgentTemplate.expand(c,fresh,resource,prefix,input.path("x").asDouble(),input.path("y").asDouble(),
            ancestry,input.path("config").path("inputTemplate").asText("{{question}}"));
        var toFreeze=J.arr();
        for(var n:fresh.path("nodes")){
            String id=n.path("id").asText();
            var cfg=(ObjectNode)n.path("config");
            JsonNode previous=old.containsKey(id)?old.get(id).path("config"):J.obj();
            if(cfg.hasNonNull("apiId")){
                if(cfg.path("apiId").equals(previous.path("apiId"))&&previous.hasNonNull("apiRevision")){
                    cfg.set("apiRevision",previous.get("apiRevision"));
                    if(previous.hasNonNull("qualityApiDefinition"))cfg.set("qualityApiDefinition",previous.get("qualityApiDefinition"));
                }else toFreeze.add(n);
            }
            if(cfg.hasNonNull("functionId")&&previous.hasNonNull("qualityFunctionDefinition")
                &&cfg.path("functionId").equals(previous.path("functionId"))
                &&cfg.path("functionVersion").equals(previous.path("functionVersion")))
                cfg.set("qualityFunctionDefinition",previous.get("qualityFunctionDefinition"));
        }
        if(!toFreeze.isEmpty())HttpAssets.freeze(c,J.obj("nodes",toFreeze));
        ArrayNode nodes=graph.withArray("nodes"),edges=graph.withArray("edges");
        for(int i=nodes.size()-1;i>=0;i--)if(old.containsKey(nodes.get(i).path("id").asText()))nodes.remove(i);
        for(int i=edges.size()-1;i>=0;i--){
            var e=(ObjectNode)edges.get(i);
            String from=e.path("from").asText(),to=e.path("to").asText();
            if(old.containsKey(from)&&old.containsKey(to)){edges.remove(i);continue;}
            if(to.equals(start))e.put("to",group[0]);
            if(from.equals(prefix+"result"))e.put("from",group[1]);
        }
        nodes.addAll(fresh.withArray("nodes"));edges.addAll(fresh.withArray("edges"));
    }
    private void requirePaths(){
        Set<String> reached=new HashSet<>();
        for(JsonNode n:GraphOps.order(graph)){
            String id=n.path("id").asText(), type=n.path("type").asText();
            if(!type.equals("start")&&!reached.contains(id))throw invalid().node(id);
            Set<String> outlets=new HashSet<>();
            for(var e:graph.path("edges"))if(e.path("from").asText().equals(id)){
                outlets.add(e.path("port").asText());reached.add(e.path("to").asText());
            }
            if(!type.equals("end")&&(outlets.isEmpty()||type.equals("branch")&&outlets.size()!=2))throw invalid().node(id);
        }
    }

    static ObjectNode api(Connection c,String id,long rev)throws SQLException{
        var row=Db.one(c,"SELECT definition FROM http_asset_versions WHERE id=? AND revision=?",id,rev);
        if(row==null)throw stale();
        return (ObjectNode)Checks.decoded(row,"definition");
    }
    static ObjectNode function(Connection c,String id,long version)throws SQLException{
        var row=Db.one(c,"SELECT content FROM function_versions WHERE function_id=? AND version=?",id,version);
        if(row==null)throw stale();
        return (ObjectNode)Checks.decoded(row,"content");
    }
    static ArrayNode upgrades(Connection c,JsonNode release)throws SQLException{
        ArrayNode result=J.arr();
        for(JsonNode n:release.path("graph").path("nodes")){
            JsonNode cfg=n.path("config");
            if(cfg.hasNonNull("apiId"))upgrade(c,result,"api",cfg.path("apiId").asText(),cfg.path("apiRevision").asLong(),n);
            if(cfg.hasNonNull("functionId"))upgrade(c,result,"python",cfg.path("functionId").asText(),cfg.path("functionVersion").asLong(),n);
            JsonNode origin=cfg.path("origin");
            if(origin.hasNonNull("workflowId")&&"flowInput".equals(n.path("type").asText()))upgrade(c,result,"workflow",origin.path("workflowId").asText(),origin.path("revision").asLong(),n);
            for(var tool:cfg.path("mcpTools")){
                String[] parts=tool.asText().split("/",2);
                String server=parts[0];
                int previous=result.size();
                upgrade(c,result,"mcp",server,release.path("profile").path("mcpPinned").path(server).path("revision").asLong(),n);
                if(result.size()>previous&&parts.length==2)((ObjectNode)result.get(previous)).put("toolName",parts[1]);
            }
        }
        return result;
    }
    private static void upgrade(Connection c,ArrayNode result,String kind,String id,long rev,JsonNode node)throws SQLException{
        String sql=switch(kind){
            case "api" -> "SELECT revision FROM http_asset_heads WHERE id=? AND archived=0";
            case "python" -> "SELECT latest AS revision FROM functions WHERE id=?";
            case "mcp" -> "SELECT revision FROM mcp_servers WHERE id=?";
            default -> "SELECT revision FROM workflows WHERE id=? AND deleted_ms IS NULL";
        };
        var row=Db.one(c,sql,id);
        if(row!=null&&row.path("revision").asLong()>rev)result.add(J.obj("objectKind",kind,"resourceId",id,
            "sourceRevision",rev,"targetRevision",row.get("revision"),"nodeId",node.get("id")));
    }
}
