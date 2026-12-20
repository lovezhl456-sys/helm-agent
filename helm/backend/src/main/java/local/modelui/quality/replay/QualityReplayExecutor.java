package local.modelui.quality.replay;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.WorkflowDefaults;
import local.modelui.execution.ApprovalActions;
import local.modelui.execution.NodeExecution;
import local.modelui.execution.NodeFallback;
import local.modelui.execution.ReceiptLock;
import local.modelui.quality.data.RecoveryData;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.GraphRoutes;
import local.modelui.workflow.NodeFields;

/** 各侧独立上下文，按拓扑序执行实际到达的节点。并行支路依靠调用标识匹配。 */
final class QualityReplayExecutor {
    private final QualityReplayMatcher ctx;
    private final QualityReplayAssets assets;
    private final QualityReplayModel models;
    private final Map<String,JsonNode> values=new LinkedHashMap<>();
    private final Set<String> taken=new LinkedHashSet<>();
    private final ArrayNode steps=J.arr(), outputs=J.arr();

    QualityReplayExecutor(QualityReplayMatcher ctx){
        this.ctx=ctx;assets=new QualityReplayAssets(ctx);models=new QualityReplayModel(ctx);
    }

    ObjectNode execute(ObjectNode release) {
        ObjectNode graph=(ObjectNode)release.path("graph");
        JsonNode request=ctx.history.path("request");
        ObjectNode profile=release.path("profile").deepCopy();
        if(request.has("conversation"))profile.set("conversation",request.get("conversation"));
        // 空对象是有证据的空会话。缺失副本时不得从当前发布包或后续轮次推断。
        profile.remove("sessionVariables");
        for(var step:ctx.history.path("steps")){
            if("start".equals(step.path("type").asText())&&step.path("output").path("session").isObject()){
                profile.set("sessionVariables",step.path("output").path("session").deepCopy());
                break;
            }
        }
        ObjectNode result=J.obj("outputs",outputs,"steps",steps,"sessionSnapshotAvailable",profile.has("sessionVariables"));
        String question=request.path("input").asText();
        int ordinal=-1;
        for(var item:GraphOps.order(graph)){
            ordinal++;
            ctx.check();
            var node=(ObjectNode)item;
            var id=node.path("id").asText();
            String type=node.path("type").asText();
            List<JsonNode> prior=new ArrayList<>();
            for(var edge:graph.path("edges"))if(id.equals(edge.path("to").asText())&&taken.contains(edge.path("id").asText()))
                prior.add(values.get(edge.path("from").asText()));
            if(prior.isEmpty()&&!type.equals("start"))continue;
            ObjectNode step=steps.addObject().put("nodeId",id).put("type",type);
            try {
                var in=GraphOps.inputs(prior,question,profile);
                ObjectNode input=in.context();
                NodeFields.attachSources(node,graph,values,taken,input);
                if("llm".equals(type)&&node.path("config").has("agentRole")&&profile.has("conversation"))
                    input.set("conversation",profile.get("conversation"));
                var execution=new NodeExecution(graph,node,input,prior,question,ordinal,ReceiptLock.current(profile,values));
                NodeFallback.Action action=execution.carry(taken);
                if(action!=null)step.put("carried",true);
                if(action==null){
                    if("api".equals(type))ApprovalActions.verify(ctx.q.db(),execution,values,taken);
                    try {
                        var evaluated=switch(type){
                            case "human" -> approval(node,input,in.recorded());
                            case "llm" -> models.execute(node,input,profile);
                            case "function" -> assets.function(node,input);
                            case "api" -> assets.api(node,input);
                            case "recall" -> assets.knowledge(node,input);
                            case "knowledge" -> node.path("config").hasNonNull("libraryId")?assets.knowledge(node,input):GraphOps.deterministic(node,input,prior,ordinal);
                            default -> GraphOps.deterministic(node,input,prior,ordinal);
                        };
                        action=execution.checked(evaluated);
                    } catch(ApiError error) {
                        // 与在线执行一致，明确的工具执行要求不能被节点的预设答复覆盖。
                        if (profile.path("nodes").path(id).has("toolPolicy")) throw error;
                        action=execution.recover(error);
                        if(action==null)throw error;
                        step.set("error",error.data());
                    }
                }
                ctx.check();
                ObjectNode out=action.step().output();out.remove("nodes");
                JsonNode diagnostic=execution.ownDiagnostic(action);
                if(diagnostic!=null){
                    step.put("note",execution.note(action));
                    if(!step.has("error"))step.set("error",diagnostic);
                }else if(prior.size()>1)step.put("note",execution.note(action));
                if(action.terminal())out.put("terminal",true);
                else route(graph,node,action.step().port(),out);
                GraphOps.outputLimit(out);values.put(id,out);
                step.put("status","succeeded").set("output",out);
                if(action.terminal()){
                    outputs.removeAll();
                    outputs.add(execution.reply(action));
                    break;
                }
                if("end".equals(type)){
                    var end=J.obj("id",id,"name",node.get("name"),"text",out.get("text"));
                    if(out.has("endValue"))end.set("value",out.get("endValue"));outputs.add(end);
                }
            } catch(ApiError e) {
                step.put("status","failed").set("error",e.data());
                result.set("error",e.data());
                break;
            }
        }
        result.set("edgeIds",J.tree(taken));
        if (!result.has("error")) {
            try { ReceiptLock.verify(profile,values,outputs); }
            catch (ApiError conflict) { result.set("error",conflict.data()); }
        }
        if (result.has("error") && ReceiptLock.current(profile,values)!=null) outputs.removeAll();
        if(outputs.isEmpty()&&!result.has("error"))result.set("error",J.obj("code","NODE_DEAD_END","message","本次回放未到达结束节点。"));
        return result;
    }

    private GraphOps.Step approval(ObjectNode node,ObjectNode input,JsonNode recorded){
        for(var old:ctx.history.path("steps"))if(old.path("nodeId").equals(node.path("id"))
            &&old.path("output").path("approved").asBoolean()&&old.path("input").equals(recorded)){
            if(old.path("output").has(WorkflowDefaults.APPROVED_ACTIONS))
                input.set(WorkflowDefaults.APPROVED_ACTIONS,old.path("output").get(WorkflowDefaults.APPROVED_ACTIONS));
            return new GraphOps.Step(input.put("approved",true),"next","沿用原批准记录");
        }
        throw new ApiError(422,"REPLAY_APPROVAL_MISSING","该人工节点缺少相同输入的批准记录。");
    }

    private void route(JsonNode graph,ObjectNode node,String port,ObjectNode out){
        String source=node.path("id").asText();
        var candidates=GraphRoutes.nextEdges(graph,node,port);
        var scope=out.deepCopy();var names=scope.putObject("nodes");
        names.set(source,out);
        Queue<String> queue=new ArrayDeque<>();queue.add(source);
        while(!queue.isEmpty()){
            String current=queue.remove();
            for(var e:graph.path("edges")){
                String from=e.path("from").asText();
                if(!current.equals(e.path("to").asText())||!taken.contains(e.path("id").asText())||names.has(from))continue;
                names.set(from,values.get(from));queue.add(from);
            }
        }
        var decision=J.obj();
        var selected=candidates.stream().noneMatch(e->e.has("route"))?candidates:
            ctx.q.db().read(c->GraphRoutes.select(c,graph,candidates,scope,decision));
        for(var e:selected){
            taken.add(e.path("id").asText());
            if(!decision.isEmpty()){
                var target=RecoveryData.node(graph,e.path("to").asText());
                var trace=J.obj("kind",decision.get("kind"),"edgeId",e.get("id"),"condition",e.get("route"),
                    "targetNode",target.get("id"),"targetName",target.get("name"));
                if(target.path("config").has("origin"))trace.set("workflow",target.path("config").get("origin"));
                if("default".equals(decision.path("kind").asText())&&decision.has("missingInput"))trace.set("missingInput",decision.get("missingInput"));
                out.set("routeDecision",trace);
            }
        }
    }
}
