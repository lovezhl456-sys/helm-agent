package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import java.sql.Connection;
import java.util.*;

final class KnowledgeTags {
    private KnowledgeTags() {}
    static ArrayNode parse(JsonNode raw) {
        if(raw==null||raw.isMissingNode())return J.arr();
        if(!raw.isArray() || raw.size()>32)throw ApiError.invalid("标签应为最多 32 项的数组。");
        var unique=new LinkedHashSet<String>();var result=J.arr();
        for(JsonNode value:raw) {
            String tag=value.asText("").strip();
            if(!value.isTextual()||tag.isEmpty()||tag.length()>48)throw ApiError.invalid("标签须为 1 到 48 个字符。");
            if(unique.add(tag))result.add(tag);
        }
        return result;
    }
    /** 管理场景和库标签不参与召回。内容标签是或关系，精确匹配，空数组表示全库。 */
    static void filter(Connection c,StringBuilder where,List<Object> args,JsonNode wanted){
        if(wanted.isEmpty())return;
        if(Db.mysql(c)){
            where.append(" AND k.id IN (SELECT chunk_id FROM kb_chunk_tag_links WHERE tag_id IN (")
                .append(String.join(",",Collections.nCopies(wanted.size(),"SHA2(?,256)"))).append("))");
            for(var tag:wanted)args.add(tag.asText());
        }else{
            where.append(" AND EXISTS(SELECT 1 FROM json_each(k.content,'$.tags') t WHERE t.value IN (SELECT value FROM json_each(?)))");
            args.add(wanted);
        }
    }
    static boolean includesAny(JsonNode tags,JsonNode wanted) {
        if(wanted.isEmpty())return true;
        for(JsonNode t:tags)for(JsonNode w:wanted)if(t.equals(w))return true;
        return false;
    }
}
