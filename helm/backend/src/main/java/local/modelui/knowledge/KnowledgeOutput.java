package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.StringJoiner;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

/** 试检、实时节点和回放共用相同排序与 UTF-8 预算。优先保留完整高排名条目。 */
public final class KnowledgeOutput {
    private KnowledgeOutput(){}

    public static String note(ObjectNode result,boolean many){
        var budget=many?result.path("recallBudget"):result.path("knowledge").path("budget");
        int removed=budget.path("excluded").size();
        return "命中 "+result.path("hits").size()+" 条"+(removed==0?"":"，超限整条排除 "+removed+" 条");
    }

    public static ObjectNode assemble(ObjectNode out,List<JsonNode> searches,int topK,JsonNode tags,boolean many){
        var candidates=new ArrayList<ObjectNode>();
        String clarification="";
        boolean codeOnly=false, ambiguous=false;
        for(var search:searches){
            String status=search.path("identifierStatus").asText();
            codeOnly|="codeOnly".equals(status);
            ambiguous|="ambiguous".equals(status);
            if(search.has("clarification"))clarification=search.path("clarification").asText();
            for(var hit:search.path("hits")){
                ObjectNode value=hit.deepCopy();
                if(many){
                    value.set("libraryId",search.get("libraryId"));
                    value.set("libraryName",search.get("libraryName"));
                    value.set("libraryRevision",search.get("revision"));
                }
                candidates.add(value);
            }
        }
        if(ambiguous||codeOnly&&candidates.size()>1){
            candidates.clear();
            clarification="该型号对应多条资料，请补充产品类别或具体问题。";
        }
        if(many)candidates.sort(Comparator.comparingDouble((ObjectNode h)->h.path("score").asDouble()).reversed()
                .thenComparing(h->h.path("id").asText()));
        if(candidates.size()>topK)candidates.subList(topK,candidates.size()).clear();

        ObjectNode info=many?J.obj():searches.get(0).deepCopy();
        info.remove("hits");
        if(many){
            out.set("contentTags",tags);
            out.set("recallBudget",info);
        }else out.set("knowledge",info);
        var budget=many?info:info.putObject("budget");
        String separator=many?"\n":"\n\n";
        int bytes=0;
        for(int i=0;i<candidates.size();i++){
            bytes+=GraphOps.bytes(candidates.get(i).path("text").asText())+(i==0?0:separator.length());
        }
        budget.put("limitBytes",GraphOps.TEXT_MAX).put("recordLimitBytes",GraphOps.RECORD_MAX)
                .put("requestedBytes",bytes).put("requestedHits",candidates.size());
        var excluded=budget.putArray("excluded");
        int count=candidates.size();
        while(true){
            boolean oversized=bytes>GraphOps.TEXT_MAX;
            if(!oversized){
                var ranked=out.putArray("hits");
                var texts=new StringJoiner(separator);
                var titles=new StringJoiner("；");
                for(int i=0;i<count;i++){
                    var h=candidates.get(i);
                    ranked.add(h.put("rank",i+1));
                    texts.add(h.path("text").asText());
                    titles.add(h.path("title").asText());
                }
                if(count==0&&!excluded.isEmpty())clarification="首条资料超过节点输出限制，请精简切片后重试。";
                String value=count==0?clarification:texts.toString();
                out.put("text",value);
                if(many)out.put("knowledgeText",value).put("hitCount",count);
                else out.put("reference",titles.toString());
                budget.put("selectedHits",count).put("usedBytes",GraphOps.bytes(value));
                if(GraphOps.bytes(J.json(out))<=GraphOps.RECORD_MAX)return out;
            }
            if(count==0)throw GraphOps.dataLimit();
            var dropped=candidates.get(--count);
            int size=GraphOps.bytes(dropped.path("text").asText());
            bytes-=size+(count==0?0:separator.length());
            var excludedHit=J.obj("id",dropped.get("id"),"title",dropped.get("title"),
                    "rank",count+1,"bytes",size,"reason",oversized?"text":"record");
            if(many)excludedHit.set("libraryId",dropped.get("libraryId"));
            excluded.insert(0,excludedHit);
        }
    }

    static ObjectNode trial(ObjectNode found,int topK){
        var out=assemble(J.obj(),List.of(found),topK,J.arr(),false);
        ObjectNode info=(ObjectNode)out.get("knowledge");
        info.set("hits",out.get("hits"));
        return info;
    }
}
