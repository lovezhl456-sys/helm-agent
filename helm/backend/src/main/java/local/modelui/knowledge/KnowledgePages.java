package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.quality.references.KnowledgeReferences;

/** 单库内容翻页。只缓存短期、有序的编号，正文与状态始终在当前读事务内取得。 */
final class KnowledgePages {
    private record View(String library, String principal, Map<String,String> filters, long revision, long expires, List<String> ids) {}
    private final Map<String,View> views = new LinkedHashMap<>(16, .75f, true);
    private int weight;

    private static ApiError expired() {
        return new ApiError(409,"PAGE_EXPIRED","知识库分页已失效，请按原条件重新查询。");
    }

    private synchronized View find(String key,String library,Map<String,String> filters) {
        View v=views.get(key);
        if(v==null||!v.principal.equals(TeamAccess.scope())||!v.library.equals(library)||!v.filters.equals(filters)||v.expires<=Db.now())throw expired();
        return v;
    }

    private synchronized void remember(String key,View value) {
        // 限制缓存的条目和编号总量，空查询也有上限。
        views.put(key,value);
        weight+=value.ids.size();
        var iterator=views.values().iterator();
        while(views.size()>96||weight>200_000){
            weight-=iterator.next().ids.size();
            iterator.remove();
        }
    }

    private static List<String> matching(Connection c,String id,Map<String,String> filters)throws SQLException{
        String q=Checks.keyword(filters.get("q")).toLowerCase(Locale.ROOT);
        String source=Checks.keyword(filters.get("source")).toLowerCase(Locale.ROOT);
        String kind=filters.getOrDefault("kind",""),active=filters.getOrDefault("active","");
        String sort=filters.getOrDefault("sort","id");
        if(!Set.of("","table","faq").contains(kind)||!Set.of("","true","false").contains(active)
                ||!Set.of("id","source").contains(sort))throw ApiError.invalid("切片筛选或排序无效。");
        var where=new StringBuilder("SELECT k.id FROM kb_chunks k WHERE library_id=?");
        var args=new ArrayList<Object>();
        args.add(id);
        if(!kind.isEmpty()){where.append(" AND k.kind=?");args.add(kind);}
        if(!active.isEmpty()){where.append(" AND k.active=?");args.add(Boolean.parseBoolean(active)?1:0);}
        if(!source.isEmpty()){
            where.append(" AND (instr(lower(k.source),?)>0 OR instr(lower(k.sheet),?)>0)");
            args.add(source);args.add(source);
        }
        var tags=J.arr();
        for(String tag:filters.getOrDefault("tags","").split("[,，、]"))if(!tag.isBlank())tags.add(tag.strip());
        KnowledgeTags.filter(c,where,args,RecallOptions.tags(tags));
        if(!q.isEmpty()){
            if(q.matches("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")){
                where.append(" AND k.id=?");args.add(q);
            }else{
                // 分字段、逐个相似问做字面匹配，不拼接相邻字段，也不把 % 与 _ 当通配符。
                if(Db.mysql(c))where.append("""
                    AND (instr(lower(k.source),?)>0 OR instr(lower(k.sheet),?)>0
                       OR instr(lower(JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.title'))),?)>0
                       OR instr(lower(JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.text'))),?)>0
                       OR (k.kind='table' AND instr(lower(JSON_UNQUOTE(JSON_EXTRACT(k.content,'$.searchText'))),?)>0)
                       OR EXISTS(SELECT 1 FROM JSON_TABLE(k.content,'$.alternatives[*]'
                           COLUMNS(term VARCHAR(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin PATH '$')) AS alt
                           WHERE instr(lower(alt.term),?)>0)
                       OR k.id IN (SELECT link.chunk_id FROM kb_chunk_tag_links link
                           JOIN kb_tag_dictionary dict ON dict.id=link.tag_id WHERE instr(lower(dict.tag_value),?)>0))
                    """);
                else where.append("""
                    AND (instr(lower(k.source),?)>0 OR instr(lower(k.sheet),?)>0
                       OR instr(lower(json_extract(k.content,'$.title')),?)>0
                       OR instr(lower(json_extract(k.content,'$.text')),?)>0
                       OR (k.kind='table' AND instr(lower(json_extract(k.content,'$.searchText')),?)>0)
                       OR EXISTS(SELECT 1 FROM json_each(k.content,'$.alternatives') a WHERE instr(lower(a.value),?)>0)
                       OR EXISTS(SELECT 1 FROM json_each(k.content,'$.tags') t WHERE instr(lower(t.value),?)>0))
                    """);
                args.addAll(Collections.nCopies(7,q));
            }
        }
        where.append(sort.equals("source")?" ORDER BY k.kind,k.source,k.sheet,k.line,k.id":" ORDER BY k.id");
        var ids=new ArrayList<String>();
        try(var statement=Db.statement(c,where.toString(),args.toArray())){
            try(var rs=statement.executeQuery()){
                while(rs.next())ids.add(rs.getString(1));
            }
        }
        return ids;
    }

    ObjectNode page(Connection c,String id,Map<String,String> query)throws SQLException{
        Checks.known(query,"page","pageSize","q","source","tags","kind","active","sort","snapshot");
        int size=Checks.limit(query.get("pageSize"),50,100);
        if(!Set.of(20,50,100).contains(size))throw ApiError.invalid("每页可选 20、50 或 100 条。");
        int page=Checks.limit(query.get("page"),1,Integer.MAX_VALUE);
        var out=Knowledge.library(c,id);
        long version=out.path("revision").asLong();
        var filters=new TreeMap<>(query);
        String key=filters.remove("snapshot");filters.remove("page");filters.remove("pageSize");
        View v;
        if(key==null){
            key=UUID.randomUUID().toString();
            v=new View(id,TeamAccess.scope(),filters,version,Db.now()+300_000L,matching(c,id,filters));
        }else{
            v=find(key,id,filters);
            if(version!=v.revision){
                var existing=new HashSet<>(matching(c,id,Map.of()));
                if(!existing.containsAll(v.ids))throw expired();
            }
        }
        int total=v.ids.size(), pages=(total+size-1)/size;
        if(page>Math.max(pages,1))throw new ApiError(400,"PAGE_RANGE","页码超出查询范围。").detail("pages",J.tree(pages));
        var members=v.ids.subList((page-1)*size,Math.min(page*size,total));
        var chunks=out.putArray("chunks");
        if(!members.isEmpty()){
            String placeholders=String.join(",",Collections.nCopies(members.size(),"?"));
            var args=new ArrayList<String>();args.add(id);args.addAll(members);
            var rows=Db.all(c,"""
                SELECT id,kind,source,sheet,line,revision,active,
                       substr(json_extract(content,'$.title'),1,150) AS title,
                       substr(json_extract(content,'$.text'),1,160) AS text,
                       json_extract(content,'$.tags') AS saved_tags
                FROM kb_chunks WHERE library_id=? AND id IN (""" + placeholders + ")",args.toArray());
            var byId=new HashMap<String,JsonNode>();
            for(var r:rows){
                ObjectNode entry=(ObjectNode)r;
                entry.put("active",entry.path("active").asBoolean());
                var tags=entry.remove("saved_tags");
                entry.set("tags",tags.isTextual()?J.parse(tags.asText()):J.arr());
                byId.put(entry.path("id").asText(),entry);
            }
            if(byId.size()!=members.size())throw expired();
            members.forEach(member->chunks.add(byId.get(member)));
        }
        if(!query.containsKey("snapshot"))remember(key,v);
        var refs=KnowledgeReferences.references(c,id);
        boolean restricted=!KnowledgeReferences.visible(refs);
        if(restricted)out.put("restrictedReferences",true);
        int references=restricted?1:refs.size();
        var active=Db.one(c,"SELECT COUNT(*) AS n FROM kb_chunks WHERE library_id=? AND active=1",id);
        return out.put("activeCount",active.path("n").asLong()).put("protectedReleases",references).put("page",pages==0?0:page).put("pageSize",size)
                .put("snapshot",key).put("pages",pages).put("total",total).put("changed",version!=v.revision);
    }
}
