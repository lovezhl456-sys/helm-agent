package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.RecoveryData.conflict;
import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.missing;
import static local.modelui.quality.data.RecoveryData.required;
import static local.modelui.quality.data.RecoveryData.stale;

/** 一份解析结果用于普通导入、逐行预览、隔离检索和批准提交。客户端不能直接指定要写入的行。 */
public final class KnowledgeBatch {
    final String library,source,sheet;
    final long revision;
    final List<Change> changes=new ArrayList<>();
    public long revision() { return revision; }
    public String source() { return source; }
    public String sheet() { return sheet; }
    public List<Change> changes() { return Collections.unmodifiableList(changes); }

    private int inserted,updated,deleted,retained;
    private final ArrayNode restored=J.arr();

    KnowledgeBatch(String library,long revision,String source,String sheet){
        this.library=library;
        this.revision=revision;
        this.source=source;
        this.sheet=sheet;
    }
    public record Change(String id,JsonNode former,JsonNode before,JsonNode after,int line){
        String action(){return former==null?"add":after==null?"delete":"update";}
        public int oldRevision(){return former==null?0:former.path("revision").asInt();}
        boolean reactivated(){return former!=null&&after!=null&&former.path("active").asInt()==0;}
        private static String excerpt(String value){
            return value.length()<=240?value:value.substring(0,value.offsetByCodePoints(0,Math.min(240,value.codePointCount(0,value.length()))))+"…";
        }
        private static JsonNode summary(JsonNode data){
            if(data==null)return null;
            return J.obj("searchText",excerpt(data.path("searchText").asText()),"text",excerpt(data.path("text").asText()),
                    "tags",data.path("tags").isArray()?data.get("tags"):J.arr());
        }
        ObjectNode details(){
            return J.obj("id",id,"action",action(),"previousLine",former==null?null:former.get("line"),
                "line",after==null?null:line,"reactivate",reactivated(),"wasActive",former!=null&&former.path("active").asInt()!=0,
                "tags",after==null?J.arr():after.get("tags"),"before",summary(before),"after",summary(after));
        }
    }
    void add(String id,JsonNode former,JsonNode after,int line){
        JsonNode before=former==null?null:Checks.decoded(former,"content");
        if(former!=null&&after!=null&&before.equals(after)&&former.path("line").asInt()==line&&former.path("active").asInt()==1){
            retained++;
            return;
        }
        var change=new Change(id,former,before,after,line);
        changes.add(change);
        if(change.reactivated())restored.add(line);
        if(former==null)inserted++;
        else if(after==null)deleted++;
        else updated++;
    }
    private ObjectNode counts(){
        return J.obj("source",source,"sheet",sheet,"added",inserted,"updated",updated,"removed",deleted,
                "unchanged",retained,"reactivated",restored.size(),"restoreLines",restored);
    }
    public ArrayNode details(){
        var out=J.arr();for(var ch:changes)out.add(ch.details());return out;
    }
    ObjectNode preview(int references){
        var result=counts().put("protectedReleases",references);
        result.set("changes",details());
        return result;
    }
    int imported(){return inserted+updated+retained;}

    void confirm(JsonNode input){
        if(!restored.isEmpty()&&!input.path("confirmReactivation").equals(J.tree(true)))
            throw new ApiError(409,"REACTIVATION_REQUIRED","导入会恢复已停用切片，请单独确认重新启用。").detail("restoreLines",restored);
    }

    /** 保存原文件和映射的私有提交凭据。质量命令只携带不透明编号和摘要，避免把文件扩散到模型及评测记录。 */
    ObjectNode stage(String token,JsonNode file,ArrayNode refs){
        if(refs.isEmpty())throw conflict("本库没有受保护的引用，刷新后可直接导入。");
        if(changes.isEmpty())throw ApiError.invalid("没有内容变更，无需提交共享回归。");
        var pointer=J.obj("tableImportId",token,"importDigest",digest(file));
        var patch=J.obj("objectKind","knowledge","resourceId",library,"fieldPath","content","sourceRevision",revision,"after",pointer);
        var result=J.obj("change",patch,"libraryId",library,"agentId",refs.path(0).get("agentId"),"references",refs,"summary",counts());
        return J.obj("kind","tableImport","body",file,"result",result);
    }

    public static KnowledgeBatch resolve(Connection c,String library,JsonNode pointer)throws SQLException{
        String token=Checks.uuid(required(pointer,"tableImportId"));
        var row=Db.one(c,"SELECT receipt FROM kb_submissions WHERE id=? AND library_id=?",token,library);
        if(row==null)throw missing();
        var receipt=Checks.decoded(row,"receipt");
        JsonNode file=receipt.path("body");
        if(!"tableImport".equals(receipt.path("kind").asText())||!file.isObject()||
            !digest(file).equals(required(pointer,"importDigest")))throw stale();
        var batch=Knowledge.plan(c,library,file,false,token);
        batch.confirm(file);
        return batch;
    }

    public ObjectNode description(JsonNode pointer){
        var value=counts();
        value.set("tableImportId",pointer.get("tableImportId"));value.set("importDigest",pointer.get("importDigest"));
        value.put("text",source+" · 新增 "+inserted+"，更新 "+updated+"，删除 "+deleted+"，恢复 "+restored.size());
        return value;
    }
    public ObjectNode prior(){
        return J.obj("text",source+" · 原表 "+(updated+retained+deleted)+" 条","libraryRevision",revision);
    }

    /** 变更前后问法不同的行分别建例，不能让整批只覆盖其中一个改动。 */
    public ObjectNode questions(String change){
        ObjectNode out=J.obj();
        for(var entry:changes){
            String prefix="knowledge:"+change+":"+entry.id()+":";
            String before=query(entry.before()),after=query(entry.after());
            if(!before.isEmpty()&&!before.equals(after))out.put(prefix+"before",before);
            if(!after.isEmpty())out.put(prefix+"after",after);
        }
        return out;
    }
    private static String query(JsonNode item){
        if(item==null)return "";
        String text=item.path("searchText").asText().strip();
        if(text.length()<=2000)return text;
        return text.substring(0,Character.isHighSurrogate(text.charAt(1999))?1999:2000);
    }
    static boolean applies(Change ch,JsonNode tags){
        if(!tags.isArray()||tags.isEmpty())return true;
        return ch.before()!=null&&ch.former().path("active").asInt()==1&&KnowledgeTags.includesAny(ch.before().path("tags"),tags)
            ||ch.after()!=null&&KnowledgeTags.includesAny(ch.after().path("tags"),tags);
    }
    boolean applies(JsonNode tags){
        for(var ch:changes)if(applies(ch,tags))return true;
        return false;
    }
    public ObjectNode snapshot(Connection c)throws SQLException{
        var snap=Knowledge.snapshot(c,library);
        var rows=snap.withArray("rows");
        Set<String> affected=new HashSet<>();
        for(var entry:changes)affected.add(entry.id());
        for(int i=rows.size()-1;i>=0;i--)if(affected.contains(rows.get(i).path("id").asText()))rows.remove(i);
        for(var ch:changes)if(ch.after()!=null){
            rows.add(J.obj("id",ch.id(),"source",source,"sheet",sheet,"line",ch.line(),"kind","table",
                "revision",ch.oldRevision()+1,"content",J.json(ch.after()),"active",1,"previewChange",true));
        }
        // 与批准后按 ID 读取的顺序保持一致，向量批次不受表格重排影响。
        List<JsonNode> ordered=new ArrayList<>();
        rows.forEach(ordered::add);
        ordered.sort(Comparator.comparing(row->row.path("id").asText()));
        rows.removeAll();rows.addAll(ordered);
        snap.put("revision",revision+1).put("chunkCount",snap.path("chunkCount").asInt()+inserted-deleted);
        return snap;
    }

    ArrayNode apply(Connection c)throws SQLException{return apply(c,null);}
    public ArrayNode apply(Connection c,Map<String,String> vectors)throws SQLException{
        var ids=J.arr();
        for(var ch:changes){
            int affected;
            String vector=vectors==null?null:vectors.get(ch.id());
            if(vectors!=null&&ch.after()!=null&&vector==null)throw stale();
            String model=vector==null?null:KnowledgeSearch.storageModel(vector);
            if(ch.former()==null){
                affected=Db.exec(c,"INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active,vector,vector_model) VALUES(?,?,'table',?,?,?,?,1,1,?,?)",
                    ch.id(),library,source,sheet,ch.line(),ch.after(),vector,model);
            }else if(ch.after()==null){
                affected=Db.exec(c,"DELETE FROM kb_chunks WHERE id=? AND library_id=? AND revision=?",ch.id(),library,ch.oldRevision());
            }else{
                affected=Db.exec(c,"UPDATE kb_chunks SET line=?,content=?,revision=revision+1,active=1,vector=?,vector_model=? WHERE id=? AND library_id=? AND revision=?",
                    ch.line(),ch.after(),vector,model,ch.id(),library,ch.oldRevision());
            }
            if(affected!=1)throw stale();
            ids.add(ch.id());
        }
        return ids;
    }
}
