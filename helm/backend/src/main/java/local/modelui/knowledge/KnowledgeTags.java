package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.Connection;
import java.util.Collections;
import java.util.List;
import local.modelui.persistence.Db;

public final class KnowledgeTags {
    private KnowledgeTags() {}
    /** 管理场景和库标签不参与召回。内容标签是或关系，精确匹配，空数组表示全库。 */
    public static void filter(Connection c,StringBuilder where,List<Object> args,JsonNode wanted){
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
    public static boolean includesAny(JsonNode tags,JsonNode wanted) {
        if(wanted.isEmpty())return true;
        for(JsonNode t:tags)for(JsonNode w:wanted)if(t.equals(w))return true;
        return false;
    }
}
