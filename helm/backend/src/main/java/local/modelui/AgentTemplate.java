package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 模板是工作流管理里的独立画布。只有生成 / 同步时才绑定资源并展开被引用的工作流。 */
final class AgentTemplate {
    static final String ID="ae000008-0000-4000-8000-000000000001";
    static final String VERSION="1";
    private static final Pattern PLACEHOLDER=Pattern.compile("(\\{\\{[\\s\\p{Z}]*nodes\\.)([A-Za-z0-9_-]+)(?=\\.)");
    private AgentTemplate(){}
    static ObjectNode ensure(Connection c)throws Exception{
        if(Db.one(c,"SELECT id FROM workflows WHERE id=?",ID)==null){
            try(InputStream input=AgentTemplate.class.getResourceAsStream("/nodes/agent-template.json")){
                if(input==null)throw new IllegalStateException("缺少 Agent 工作流模板");
                write(c,ID,GraphOps.draft(J.M.readTree(input)),null);
            }
        }
        return Workflows.current(c,ID);
    }
    static void write(Connection c,String id,ObjectNode graph,ObjectNode existing)throws SQLException{
        String hash=J.hash(graph),name=graph.path("name").asText();
        long now=Db.now();
        if(existing==null) {
            Db.exec(c,"INSERT INTO workflows(id,name,revision,graph_json,graph_hash,create_hash,created_ms,updated_ms) VALUES(?,?,1,?,?,?,?,?)",id,name,graph,hash,hash,now,now);
        } else if(!hash.equals(existing.path("graph_hash").asText())) {
            Db.exec(c,"UPDATE workflows SET name=?,graph_json=?,graph_hash=?,updated_ms=?,revision=revision+1 WHERE id=?",name,graph,hash,now,id);
        }
    }
    private static ApiError bad(String message){return new ApiError(422,"AGENT_TEMPLATE_INVALID",message);}
    static String prefix(String id){return "w"+UUID.nameUUIDFromBytes(id.getBytes(StandardCharsets.UTF_8)).toString().replace("-","").substring(0,16)+"_";}
    static ObjectNode generate(Connection c,JsonNode template,JsonNode config,String owner)throws SQLException{
        return generate(c,template,config,owner,new AgentSources(J.obj(),J.obj()));
    }
    static ObjectNode generate(Connection c,JsonNode template,JsonNode config,String owner,AgentSources frozen)throws SQLException{
        ObjectNode graph=GraphOps.parse(template);
        var roles=new HashMap<String,ObjectNode>();
        Set<String> selectedFlows=new HashSet<>();
        config.path("flows").forEach(f->selectedFlows.add(f.path("workflowId").asText()));
        for(JsonNode n:graph.path("nodes")){
            // 只有下面由服务端展开的子流程才有来源，不能把模板里的标记带入授权基线。
            ((ObjectNode)n.path("config")).remove("origin");
            String role=n.path("config").path("agentRole").asText("");
            if("flowSlot".equals(n.path("type").asText())&&!"flow".equals(role))
                requireSelected(selectedFlows,n.path("config").path("workflowId").asText(),"业务流程",n.path("id").asText());
            if(!role.isEmpty()&&roles.putIfAbsent(role,(ObjectNode)n)!=null)throw bad("模板绑定位置重复："+role);
        }
        Map<String,String> required=Map.of("intent","llm","answer","llm","resources","recall","flow","flowSlot");
        for(var r:required.entrySet())if(!roles.containsKey(r.getKey())||!roles.get(r.getKey()).path("type").asText().equals(r.getValue()))
            throw bad("模板缺少正确的绑定位置："+r.getKey());
        var recall=roles.get("resources");var intent=roles.get("intent");var slot=roles.get("flow");
        requireParallelJoin(graph,recall,intent);

        var ic=(ObjectNode)intent.path("config");
        String instruction=ic.path("instruction").asText();
        if(!instruction.contains("$AGENT_INTENTS"))throw bad("意图节点的系统提示词须含 $AGENT_INTENTS。");

        var ac=(ObjectNode)roles.get("answer").path("config");
        if(!ac.path("instruction").asText().contains("$AGENT_PERSONA"))throw bad("答复节点的系统提示词须含 $AGENT_PERSONA。");
        ac.put("instruction",ac.path("instruction").asText().replace("$AGENT_PERSONA",config.path("persona").asText()));
        if(!config.path("tools").isEmpty())ac.set("mcpTools",config.path("tools").deepCopy());else ac.remove("mcpTools");
        if(config.hasNonNull("modelId")&&!config.path("modelId").asText().isBlank()){
            ac.set("modelId",config.get("modelId"));ic.set("modelId",config.get("modelId"));
        }
        var rc=(ObjectNode)recall.path("config");
        rc.set("libraries",config.path("libraries").deepCopy());
        if(rc.path("contentTags").isEmpty())rc.set("contentTags",config.path("contentTags").deepCopy());
        graph.put("name",config.path("name").asText()+" · Agent");
        List<JsonNode> incoming=new ArrayList<>(),outgoing=new ArrayList<>();String slotId=slot.path("id").asText();
        ArrayNode edges=(ArrayNode)graph.get("edges"),nodes=(ArrayNode)graph.get("nodes");
        for(int i=edges.size()-1;i>=0;i--){var e=edges.get(i);
            if(slotId.equals(e.path("to").asText()))incoming.add(edges.remove(i));
            else if(slotId.equals(e.path("from").asText()))outgoing.add(edges.remove(i));
        }
        for(var e:incoming)if(!e.has("route"))throw bad("业务流程入口应通过规则或意图边选择。");
        if(incoming.stream().noneMatch(e->"intent".equals(e.path("route").path("kind").asText()) && "$binding".equals(e.path("route").path("intent").asText()))||outgoing.isEmpty())throw bad("流程绑定位置须有意图入线和出线。");
        for(int i=0;i<nodes.size();i++)if(nodes.get(i).equals(slot)){nodes.remove(i);break;}
        var ancestry=new LinkedHashSet<>(List.of(owner,ID));
        List<JsonNode> original=new ArrayList<>();nodes.forEach(original::add);
        double slotX=slot.path("x").asDouble(),laneY=slot.path("y").asDouble(),right=slotX;
        for(JsonNode f:config.path("flows")){
            int before=nodes.size();
            String id=f.path("workflowId").asText(),ns=prefix(id);
            String input=f.path("inputTemplate").asText(slot.path("config").path("inputTemplate").asText("{{question}}"));
            var group=frozen.restore(graph,id,ns,slotX,laneY,input);
            if(group==null)group=expand(c,graph,id,ns,slotX,laneY,ancestry,input);
            for(int i=before;i<nodes.size();i++){var added=nodes.get(i);right=Math.max(right,added.path("x").asDouble());laneY=Math.max(laneY,added.path("y").asDouble());}
            laneY+=180;
            for(JsonNode e:incoming){
                ObjectNode copy=e.deepCopy();copy.put("id",ns+e.path("id").asText()).put("to",group[0]);
                if("intent".equals(copy.path("route").path("kind").asText()) && "$binding".equals(copy.path("route").path("intent").asText())){
                    var r=(ObjectNode)copy.path("route");r.put("intent",f.path("intent").asText());
                    r.put("priority",f.path("priority").asInt());
                    r.put("description",f.path("description").asText());
                    if(f.has("rule")){
                        ObjectNode rule=copy.deepCopy();rule.put("id",ns+"rule_"+e.path("id").asText());rule.set("route",f.get("rule"));edges.add(rule);
                    }
                }
                edges.add(copy);
            }
            for(JsonNode e:outgoing){ObjectNode copy=e.deepCopy();copy.put("id",ns+e.path("id").asText()).put("from",group[1]);edges.add(copy);}
        }
        for(var n:original)if(n.path("x").asDouble()>slotX)((ObjectNode)n).put("x",n.path("x").asDouble()+right-slotX);
        expandExplicit(c,graph,ancestry,frozen);
        GeneralWorkflows.prepend(c,graph,config,ancestry,frozen);
        return GraphOps.parse(graph);
    }

    private static String intentOptions(JsonNode graph,String intentNode){
        var choices=new LinkedHashMap<String,String>();
        var pending=new ArrayDeque<String>();
        var seen=new HashSet<String>();
        pending.add(intentNode);
        while(!pending.isEmpty()){
            String source=pending.removeFirst();
            if(!seen.add(source))continue;
            for(var edge:graph.path("edges")){
                if(!source.equals(edge.path("from").asText()))continue;
                var route=edge.path("route");
                if("intent".equals(route.path("kind").asText())){
                    String id=route.path("intent").asText();
                    choices.putIfAbsent(id,route.path("description").asText(id));
                }else if(!edge.has("route")&&"next".equals(edge.path("port").asText())){
                    // 汇合与选边之间可以有分流函数和变量节点。遇到路由边即停在本层。
                    pending.addLast(edge.path("to").asText());
                }
            }
        }
        var options=J.arr();choices.forEach((id,description)->options.add(J.obj("id",id,"description",description)));
        return J.json(options);
    }

    /** 保存的画布保留提示词模板，只在本次运行的快照内展开当时的意图边。 */
    static void prepareRun(Connection c,String workflow,ObjectNode graph,boolean agentChat)throws SQLException{
        ObjectNode rootIntent=null,rootRecall=null;
        boolean hasIntent=false;
        for(JsonNode n:graph.path("nodes")){
            var cfg=n.path("config");
            if("intent".equals(cfg.path("agentRole").asText()))hasIntent=true;
            if(cfg.has("origin"))continue;
            if("intent".equals(cfg.path("agentRole").asText()))rootIntent=(ObjectNode)n;
            if("resources".equals(cfg.path("agentRole").asText()))rootRecall=(ObjectNode)n;
        }
        if(agentChat && (rootIntent==null || rootRecall==null))throw bad("Agent 主图须保留知识召回与意图识别。");
        if(!hasIntent)return;
        var owner=workflow==null?null:Db.one(c,"SELECT template_graph,config FROM agents WHERE workflow_id=?",workflow);
        if(agentChat){
            requireParallelJoin(graph,rootRecall,rootIntent);
        }
        for(JsonNode n:graph.path("nodes")){
            ObjectNode cfg=(ObjectNode)n.path("config");
            if(!"intent".equals(cfg.path("agentRole").asText()))continue;
            String prompt=cfg.path("instruction").asText(), options=intentOptions(graph,n.path("id").asText());
            if(!prompt.contains("$AGENT_INTENTS") && owner!=null && !cfg.has("origin")){
                for(JsonNode templateNode:Checks.decoded(owner,"template_graph").path("nodes")){
                    JsonNode tc=templateNode.path("config");
                    if(!"intent".equals(tc.path("agentRole").asText()))continue;
                    String template=tc.path("instruction").asText();int marker=template.indexOf("$AGENT_INTENTS");
                    if(marker<0)continue;
                    String prefix=template.substring(0,marker),suffix=template.substring(marker+"$AGENT_INTENTS".length());
                    // 旧版主图在保存时已把数组写入提示词；仅替换原模板中的那段数组。
                    if(prompt.startsWith(prefix)&&prompt.endsWith(suffix)&&prompt.length()>=prefix.length()+suffix.length()){
                        String old=prompt.substring(prefix.length(),prompt.length()-suffix.length()).strip();
                        if(old.startsWith("[")&&old.endsWith("]"))prompt=template;
                    }
                }
            }
            cfg.put("instruction",prompt.contains("$AGENT_INTENTS")?prompt.replace("$AGENT_INTENTS",options):prompt+"\n本轮画布的候选意图："+options);
        }
    }
    static void checkWorkflowResources(Connection c,String workflow,JsonNode graph)throws SQLException{
        if(workflow==null)return;
        var owner=Db.one(c,"SELECT id FROM agents WHERE workflow_id=?",workflow);
        if(owner!=null)checkResources(c,owner.path("id").asText(),graph);
    }

    static void checkManagedPrefix(Connection c,String workflow,JsonNode graph)throws SQLException{
        var bound=Db.one(c,"SELECT a.config,b.graph_json AS baseline FROM agents a LEFT JOIN agent_graph_bases b ON b.workflow_id=a.workflow_id WHERE a.workflow_id=?",workflow);
        if(bound==null)return;
        var selected=Checks.decoded(bound,"config").path("preprocessors");
        if(selected.isEmpty())return;
        if(!bound.hasNonNull("baseline"))throw bad("Agent 缺少前置流程生成基线，请先同步主图。");
        GeneralWorkflows.checkPrefix(graph,Checks.decoded(bound,"baseline"),selected);
    }

    static void checkResources(Connection c,String agent,JsonNode graph)throws SQLException{
        var owner=Agents.row(c,agent);
        JsonNode bound=Checks.decoded(owner,"config");
        Set<String> libraries=new HashSet<>(),tools=new HashSet<>(),flows=new HashSet<>();
        bound.path("libraries").forEach(v->libraries.add(v.asText()));
        bound.path("tools").forEach(v->tools.add(v.asText()));
        bound.path("flows").forEach(v->flows.add(v.path("workflowId").asText()));
        // 只认可上一次服务端生成的节点实例。不要取业务流程最新修订替换已固定的快照。
        String workflow=owner.path("workflow_id").asText();
        var saved=Db.one(c,"SELECT graph_json FROM agent_graph_bases WHERE workflow_id=?",workflow);
        JsonNode template=Checks.decoded(owner,"template_graph");
        JsonNode baseline=saved!=null?Checks.decoded(saved,"graph_json"):generate(c,template,bound,workflow);
        GeneralWorkflows.checkPrefix(graph,baseline,bound.path("preprocessors"));
        Set<String> namespaces=new HashSet<>();
        for(String flow:flows)namespaces.add(prefix(flow));
        bound.path("preprocessors").forEach(f->namespaces.add(prefix(f.asText())));
        for(var slot:template.path("nodes")){
            String target=slot.path("config").path("workflowId").asText();
            if("flowSlot".equals(slot.path("type").asText())&&flows.contains(target))
                namespaces.add(prefix(slot.path("id").asText()+target));
        }
        Map<String,JsonNode> inherited=new HashMap<>();
        for(var n:baseline.path("nodes"))if(n.path("config").has("origin"))
            inherited.put(n.path("id").asText(),n);
        for(JsonNode n:graph.path("nodes")){
            var cfg=n.path("config");
            String id=n.path("id").asText();
            JsonNode original=inherited.get(id);
            if(cfg.has("origin")||original!=null){
                if(namespaces.stream().noneMatch(id::startsWith))
                    throw bad("此节点不属于 Agent 绑定的业务流程。").node(id);
                checkOrigin(n,original);
                continue;
            }
            for(JsonNode ref:cfg.path("mcpTools"))requireSelected(tools,ref.asText(),"MCP 工具",id);
            for(JsonNode ref:cfg.path("libraries"))requireSelected(libraries,ref.asText(),"知识库",id);
            if(cfg.hasNonNull("libraryId"))requireSelected(libraries,cfg.path("libraryId").asText(),"知识库",id);
            if("flowSlot".equals(n.path("type").asText()))requireSelected(flows,cfg.path("workflowId").asText(),"业务流程",id);
        }
    }

    private static void checkOrigin(JsonNode node,JsonNode original){
        String id=node.path("id").asText();
        var cfg=node.path("config");
        if(original==null||!node.path("type").equals(original.get("type"))||!cfg.has("origin"))
            throw bad("节点来源与 Agent 生成的子流程不一致，请重新绑定流程。").node(id);
        var prior=original.path("config");
        for(String key:List.of("workflowId","revision","nodeId"))
            if(!prior.path("origin").path(key).asText().equals(cfg.path("origin").path(key).asText()))
                throw bad("节点来源或修订与已绑定的子流程不一致。").node(id);
        // 允许修改布局、提示词和删减工具。新增或替换资源必须在来源流程中完成，再由 Agent 重新绑定。
        for(String key:List.of("mcpTools","libraries")){
            var allowed=new HashSet<String>();
            prior.path(key).forEach(ref->allowed.add(ref.asText()));
            for(var ref:cfg.path(key))requireSelected(allowed,ref.asText(),"子流程资源",id);
        }
        for(String key:List.of("libraryId","apiId","functionId","functionVersion","workflowId","systemKey","requiredSystemKeys"))
            if(!cfg.path(key).equals(prior.path(key)))
                throw bad("请在原业务流程中修改资源并重新绑定。").node(id);
    }
    private static void requireSelected(Set<String> selected,String value,String kind,String node){
        if(!selected.contains(value))throw bad("请先在 Agent 中绑定"+kind+"："+value).node(node);
    }
    private static void requireParallelJoin(JsonNode g,JsonNode recall,JsonNode intent){
        String group=recall.path("config").path("parallelGroup").asText("");
        if(group.isEmpty()||!group.equals(intent.path("config").path("parallelGroup").asText()))throw bad("召回和意图节点须属于同一并行组。");
        Set<String> ri=new HashSet<>(),ii=new HashSet<>(),ro=new HashSet<>(),io=new HashSet<>();
        String r=recall.path("id").asText(),i=intent.path("id").asText();
        for(var edge:g.path("edges")){
            String from=edge.path("from").asText(),to=edge.path("to").asText();
            if(r.equals(to)||i.equals(to)){
                if(edge.has("route"))throw bad("召回与意图识别必须有普通入线。");
                (r.equals(to)?ri:ii).add(from);
            }
            if(r.equals(from))ro.add(to);if(i.equals(from))io.add(to);
        }
        if(ri.size()!=1||!ri.equals(ii)||ro.size()!=1||!ro.equals(io))throw bad("召回、意图须从同一节点并行启动，并连接同一个汇合节点。");
        String start=ri.iterator().next(),join=ro.iterator().next();
        boolean startOk=false,joinOk=false;
        for(var n:g.path("nodes")){
            if(n.path("id").asText().equals(start)){
                String type=n.path("type").asText();
                startOk="start".equals(type)||GeneralWorkflows.JOIN.equals(start)&&"prompt".equals(type)
                        &&!n.path("config").path("requiredSystemKeys").isEmpty();
            }
            if(n.path("id").asText().equals(join))joinOk=n.path("type").asText().equals("converge");
        }
        for(var edge:g.path("edges")){
            String a=edge.path("from").asText(),b=edge.path("to").asText();
            if(a.equals(start)&&!Set.of(r,i).contains(b)||b.equals(join)&&!Set.of(r,i).contains(a))
                throw bad("模板的入口只启动知识召回和意图识别，决策在两路汇合后进行。");
        }
        if(!startOk||!joinOk)throw bad("模板须从开始节点启动两路，并汇入汇合节点。");
    }

    /** 普通业务画布也可引用其他工作流，生成时固定其修订并递归展开。 */
    static void expandExplicit(Connection c,ObjectNode graph,Set<String> ancestors)throws SQLException{
        expandExplicit(c,graph,ancestors,null);
    }
    private static void expandExplicit(Connection c,ObjectNode graph,Set<String> ancestors,AgentSources frozen)throws SQLException{
        ArrayNode nodes=(ArrayNode)graph.get("nodes"),edges=(ArrayNode)graph.get("edges");
        List<JsonNode> slots=new ArrayList<>();
        for(JsonNode n:nodes)if("flowSlot".equals(n.path("type").asText()))slots.add(n);
        for(JsonNode slot:slots){
            String slotId=slot.path("id").asText(),target=slot.path("config").path("workflowId").asText("");
            if(target.isEmpty())throw bad("请先为「"+slot.path("name").asText()+"」选择业务工作流。").node(slotId);
            String ns=prefix(slotId+target),input=slot.path("config").path("inputTemplate").asText("{{question}}");
            double x=slot.path("x").asDouble(),y=slot.path("y").asDouble();
            String[] group=frozen==null?null:frozen.restore(graph,target,ns,x,y,input);
            if(group==null)group=expand(c,graph,target,ns,x,y,ancestors,input);
            for(var e:edges){var edge=(ObjectNode)e;
                if(slotId.equals(edge.path("to").asText()))edge.put("to",group[0]);
                if(slotId.equals(edge.path("from").asText()))edge.put("from",group[1]);
            }
            for(int i=0;i<nodes.size();i++)if(nodes.get(i).equals(slot)){nodes.remove(i);break;}
            renameReferences(graph,Map.of(slotId,group[1]));
        }
    }
    static String[] expand(Connection c,ObjectNode dest,String ref,String ns,double x,double y,Set<String> ancestors,String inputTemplate)throws SQLException{
        return expand(c,dest,ref,ns,x,y,ancestors,inputTemplate,false);
    }
    static String[] expandGeneral(Connection c,ObjectNode dest,String ref,String ns,double x,double y,Set<String> ancestors)throws SQLException{
        return expand(c,dest,ref,ns,x,y,ancestors,"{{question}}",true);
    }
    private static String[] expand(Connection c,ObjectNode dest,String ref,String ns,double x,double y,Set<String> ancestors,String inputTemplate,boolean general)throws SQLException{
        if(ancestors.contains(ref))throw bad("业务流程形成循环引用："+String.join(" → ",ancestors)+" → "+ref);
        if(ancestors.size()>12)throw bad("业务流程嵌套层数过多。");
        ObjectNode source=Workflows.current(c,Checks.uuid(ref));
        ObjectNode child=GraphOps.parse(Checks.decoded(source,"graph_json"));
        if(GeneralWorkflows.isGeneral(child)!=general)throw GeneralWorkflows.invalid("通用工作流为 Agent 前置工作流，不能作为场景子流程引用。");
        var agent=Db.one(c,"SELECT a.id,b.workflow_id AS baseline FROM agents a LEFT JOIN agent_graph_bases b ON b.workflow_id=a.workflow_id WHERE a.workflow_id=?",ref);
        if(agent!=null){
            if(!agent.hasNonNull("baseline"))throw bad("嵌套 Agent 缺少生成基线，请先同步其主图。");
            checkResources(c,agent.path("id").asText(),child);
        }
        var in=new HashSet<String>();var out=new HashMap<String,Set<String>>();
        for(var edge:child.path("edges")){
            in.add(edge.path("to").asText());out.computeIfAbsent(edge.path("from").asText(),k->new HashSet<>()).add(edge.path("port").asText());
        }
        for(var n:child.path("nodes")){
            String id=n.path("id").asText(),type=n.path("type").asText(),origin=n.path("config").path("origin").path("workflowId").asText();
            if(!origin.isEmpty()&&ancestors.contains(origin))throw bad("业务流程间接引用了祖先工作流："+origin);
            // 普通工作流从当前已保存的真实版本展开，不沿用导入 JSON 自报的来源。
            if(agent==null)((ObjectNode)n.path("config")).remove("origin");
            Set<String> outputs=out.getOrDefault(id,Set.of());
            if(!type.equals("start")&&!in.contains(id)||!type.equals("end")&&outputs.isEmpty()||type.equals("branch")&&!outputs.containsAll(Set.of("yes","no")))
                throw bad("所选业务流程中有未连接的节点或出口："+n.path("name").asText()).node(id);
        }
        var trail=new LinkedHashSet<>(ancestors);trail.add(ref);expandExplicit(c,child,trail);
        ArrayNode nodes=(ArrayNode)dest.get("nodes"),edges=(ArrayNode)dest.get("edges");
        int count=nodes.size()+child.path("nodes").size()+1;
        if(count>128)throw bad("展开「"+source.path("name").asText()+"」后共 "+count+" 个节点（含返回），最多 128 个，超出 "+(count-128)+" 个。");
        Map<String,String> ids=new HashMap<>();
        for(JsonNode n:child.path("nodes"))ids.put(n.path("id").asText(),ns+"n_"+n.path("id").asText());
        renameReferences(child,ids);
        String entry=null,exit=ns+"result";double minX=Double.POSITIVE_INFINITY,minY=Double.POSITIVE_INFINITY;
        for(var n:child.path("nodes")){minX=Math.min(minX,n.path("x").asDouble());minY=Math.min(minY,n.path("y").asDouble());}
        double maxX=x;
        for(JsonNode n:child.path("nodes")){
            ObjectNode local=n.deepCopy();String oldId=n.path("id").asText(),id=ids.get(oldId);
            local.put("id",id).put("x",x+n.path("x").asDouble()-minX).put("y",y+n.path("y").asDouble()-minY);
            maxX=Math.max(maxX,local.path("x").asDouble());
            var cfg=(ObjectNode)local.path("config");
            if(!cfg.has("origin"))cfg.set("origin",J.obj("workflowId",ref,"revision",source.get("revision"),"nodeId",oldId));
            if(cfg.has("parallelGroup"))cfg.put("parallelGroup",ns+cfg.path("parallelGroup").asText());
            if(n.path("type").asText().equals("start")){entry=id;local.put("type","flowInput").put("name","进入 · "+source.path("name").asText());cfg.put("inputTemplate",inputTemplate);}
            if(n.path("type").asText().equals("end")){
                local.put("type","flowOutput");
                edges.add(J.obj("id",ns+"end_"+oldId,"from",id,"port","next","to",exit));
            }
            nodes.add(local);
        }
        for(JsonNode e:child.path("edges")){ObjectNode local=e.deepCopy();
            for(JsonNode point:local.path("points"))((ObjectNode)point).put("x",point.path("x").asDouble()+x-minX).put("y",point.path("y").asDouble()+y-minY);
            local.put("id",ns+"e_"+e.path("id").asText()).put("from",ids.get(e.path("from").asText())).put("to",ids.get(e.path("to").asText()));edges.add(local);}
        nodes.add(J.obj("id",exit,"type","flowReturn","name",source.path("name").asText()+" · 返回","x",maxX+210,"y",y,"config",J.obj("origin",J.obj("workflowId",ref,"revision",source.get("revision"),"nodeId","return"))));
        return new String[]{entry,exit};
    }
    private static String remap(String value,Map<String,String> ids){
        String[] pieces=value.split("\\.",3);
        return pieces.length==3 && pieces[0].equals("nodes") && ids.containsKey(pieces[1])?"nodes."+ids.get(pieces[1])+"."+pieces[2]:value;
    }
    static void renameReferences(ObjectNode g,Map<String,String> ids){
        for(JsonNode edge:g.path("edges")){
            if(edge.path("route") instanceof ObjectNode route && route.path("field").isTextual())
                route.put("field",remap(route.get("field").asText(),ids));
        }
        for(JsonNode n:g.path("nodes")){
            ObjectNode cfg=(ObjectNode)n.path("config");
            for(String key:List.of("template","inputTemplate","instruction","query","message","argument","value","source")){
                if(!cfg.path(key).isTextual())continue;
                Matcher m=PLACEHOLDER.matcher(cfg.get(key).asText());StringBuffer out=new StringBuffer();
                while(m.find())m.appendReplacement(out,Matcher.quoteReplacement(m.group(1)+ids.getOrDefault(m.group(2),m.group(2))));
                m.appendTail(out);cfg.put(key,out.toString());
            }
            if(cfg.path("field").isTextual())cfg.put("field",remap(cfg.path("field").asText(),ids));
            for(JsonNode b:cfg.path("bindings"))if("variable".equals(b.path("source").asText()))((ObjectNode)b).put("path",remap(b.path("path").asText(),ids));
        }
    }
}
