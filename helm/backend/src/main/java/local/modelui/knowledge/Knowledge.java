package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.SortedMap;
import java.util.TreeMap;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.quality.references.KnowledgeReferences;
import local.modelui.resources.catalog.CatalogBindings;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.workflow.GraphOps;
import org.springframework.stereotype.Service;

@Service
public final class Knowledge implements org.springframework.beans.factory.DisposableBean {
    public static final int MAX_CHUNKS=20_000;
    private final KnowledgePages pages = new KnowledgePages();
    private final Db db;
    private final KnowledgeSearch retrieval;
    Knowledge(Db db) {
        this.db=db;
        db.tx(c->{
            Db.exec(c,"CREATE TABLE IF NOT EXISTS kb_libraries(id TEXT PRIMARY KEY,name TEXT NOT NULL,revision INTEGER NOT NULL,updated INTEGER NOT NULL)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS kb_chunks(id TEXT PRIMARY KEY,library_id TEXT NOT NULL REFERENCES kb_libraries(id) ON DELETE CASCADE,kind TEXT NOT NULL,source TEXT NOT NULL,sheet TEXT NOT NULL,line INTEGER NOT NULL,content TEXT NOT NULL,revision INTEGER NOT NULL,active INTEGER NOT NULL,vector TEXT,vector_model TEXT)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS kb_library_tags(library_id TEXT PRIMARY KEY REFERENCES kb_libraries(id) ON DELETE CASCADE,tags TEXT NOT NULL)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS kb_submissions(id TEXT PRIMARY KEY,library_id TEXT NOT NULL REFERENCES kb_libraries(id) ON DELETE CASCADE,request_hash TEXT NOT NULL,receipt TEXT NOT NULL)");
            Db.exec(c,"CREATE INDEX IF NOT EXISTS kb_by_library_id ON kb_chunks(library_id,id)");
            Db.exec(c,"CREATE INDEX IF NOT EXISTS kb_by_library ON kb_chunks(library_id,kind,source,sheet,line)");
            return null;
        });
        retrieval=new KnowledgeSearch(db);
    }
    @Override public void destroy(){retrieval.close();}
    public ObjectNode runtimeStatus(){return retrieval.runtimeStatus();}
    public Map<String,String> precompute(SortedMap<String,String> texts){return retrieval.prepare(texts);}
    public ObjectNode preview(String id,String query,int k,JsonNode tags,ObjectNode snapshot){
        // 预览与发布按同一 ID 顺序编码，保持量化模型的批次一致。只改本次临时快照。
        var texts=new TreeMap<String,String>();
        for(var row:snapshot.path("rows"))if(row.path("previewChange").asBoolean())
            texts.put(row.path("id").asText(),J.parse(row.path("content").asText()).path("searchText").asText());
        var vectors=precompute(texts);
        for(var row:snapshot.path("rows"))if(row.path("previewChange").asBoolean()){
            var vector=vectors.get(row.path("id").asText());
            ((ObjectNode)row).put("vector",vector).put("vector_model",KnowledgeSearch.storageModel(vector));
        }
        return retrieval.search(id,query,k,RecallOptions.tags(tags),snapshot);
    }
    public static String text(JsonNode object,String field,int max) {
        JsonNode val=object.path(field);
        if (!val.isTextual() || val.asText().isBlank() || val.asText().length()>max) throw ApiError.invalid(field+" 必须为 1 至 "+max+" 字的文本。");
        return val.asText().strip();
    }
    public static ObjectNode library(Connection c,String id) throws SQLException {
        ObjectNode row=Db.one(c,"SELECT id,name,revision,updated,(SELECT tags FROM kb_library_tags WHERE library_id=kb_libraries.id) AS saved_tags,(SELECT COUNT(*) FROM kb_chunks WHERE library_id=kb_libraries.id) AS chunkCount FROM kb_libraries WHERE id=?",id);
        if(row==null) throw new ApiError(404,"LIBRARY_NOT_FOUND","知识库已移除或不存在。");
        return decodeTags(row);
    }
    private static ObjectNode decodeTags(ObjectNode row){
        var saved=row.remove("saved_tags");
        row.set("tags",saved==null||saved.isNull()?J.arr():J.parse(saved.asText()));
        return row;
    }
    private static void saveTags(Connection c,String id,JsonNode input)throws SQLException{
        if(input.has("tags")) Db.exec(c,"INSERT INTO kb_library_tags VALUES(?,?) ON CONFLICT(library_id) DO UPDATE SET tags=excluded.tags",id,RecallOptions.tags(input.path("tags")));
    }
    private static void requireRevision(ObjectNode row, JsonNode body) {
        if(Checks.positive(body.path("revision"))!=row.path("revision").asLong())
            throw new ApiError(409,"REVISION_CONFLICT","内容已被修改，请刷新并核对最新版本。");
    }
    private static void touch(Connection c,String id)throws SQLException {
        KnowledgeReferences.guard(c,id);
        Db.exec(c,"UPDATE kb_libraries SET revision=revision+1,updated=? WHERE id=?",Db.now(),id);
    }
    ObjectNode list(String q) {
        String term=Checks.keyword(q).toLowerCase(Locale.ROOT);
        return db.read(c->{var rows=Db.all(c,"SELECT id,name,revision,updated,(SELECT tags FROM kb_library_tags WHERE library_id=kb_libraries.id) AS saved_tags,(SELECT COUNT(*) FROM kb_chunks WHERE library_id=kb_libraries.id) AS chunkCount FROM kb_libraries WHERE instr(lower(name),?)>0 ORDER BY updated DESC,id",term);rows.forEach(r->decodeTags((ObjectNode)r));return J.obj("items",rows);});
    }
    ObjectNode create(JsonNode body,String key) {
        String name=text(body,"name",120);
        return submit(null,"create",body,key,c->{
            String id=UUID.randomUUID().toString();
            Db.exec(c,"INSERT INTO kb_libraries VALUES(?,?,1,?)",id,name,Db.now());
            saveTags(c,id,body);
            CatalogBindings.onCreate(c,"knowledge",id,body);
            return library(c,id);
        });
    }
    ObjectNode edit(String id,JsonNode body,boolean remove) {
        return db.tx(c->{ requireRevision(library(c,id),body);
            if(remove){
                KnowledgeReferences.guard(c,id);
                Db.exec(c,"DELETE FROM catalog_bindings WHERE kind='knowledge' AND resource_id=?",id);
                Db.exec(c,"DELETE FROM kb_libraries WHERE id=?",id);
                return J.obj("deleted",true);
            }
            Db.exec(c,"UPDATE kb_libraries SET name=? WHERE id=?",text(body,"name",120),id);
            saveTags(c,id,body);touch(c,id);return library(c,id);
        });
    }
    private static ObjectNode unpack(JsonNode r) {
        ObjectNode data=(ObjectNode)J.parse(r.path("content").asText());
        for(String key:List.of("id","kind","source","sheet","line","revision")) data.set(key,r.get(key));
        if(!data.has("tags"))data.set("tags",J.arr());
        data.put("active",r.path("active").asInt()!=0);
        return data;
    }
    ObjectNode page(String id,Map<String,String> query) {
        return db.read(c->pages.page(c,id,query));
    }
    ObjectNode detail(String id,String chunk){
        return db.read(c->{
            var row=Db.one(c,"SELECT id,kind,source,sheet,line,content,revision,active FROM kb_chunks WHERE library_id=? AND id=?",id,chunk);
            if(row==null)throw new ApiError(404,"CHUNK_NOT_FOUND","该来源已删除或不再可用。");
            return unpack(row);
        });
    }
    ObjectNode get(String id) {
        return db.read(c->{ ObjectNode out=library(c,id);var chunks=out.putArray("chunks");
            // 旧客户端兼容原有 1500 条以内的详情。大库要求使用分段接口，不能悄悄截断。
            if(out.path("chunkCount").asInt()>1500)
                return pages.page(c,id,Map.of());
            for(JsonNode row:Db.all(c,"SELECT id,kind,source,sheet,line,content,revision,active FROM kb_chunks WHERE library_id=? ORDER BY kind,source,sheet,line,id",id))
                chunks.add(unpack(row));
            return out;
        });
    }
    ObjectNode tagOptions(String id){
        return db.read(c->{
            ObjectNode lib=library(c,id);
            var tags=J.arr();
            var rows=Db.all(c,"SELECT DISTINCT j.value AS tag FROM kb_chunks k,json_each(k.content,'$.tags') j WHERE k.library_id=? AND k.active=1 ORDER BY j.value",id);
            for(var row:rows)tags.add(row.path("tag").asText());
            return J.obj("libraryTags",lib.get("tags"),"contentTags",tags);
        });
    }
    ObjectNode preview(JsonNode body) {
        String id=body.hasNonNull("libraryId")?Checks.uuid(body.path("libraryId").asText()):null;
        if(id!=null)TeamAccess.require("view","knowledge",id);
        var sheet=KnowledgeTables.read(body);
        ArrayNode rows=J.arr();
        for(var row:sheet.rows().stream().limit(5).toList())
            rows.add(J.obj("line",row.number(),"original",KnowledgeTables.original(sheet,row)));
        ObjectNode report=J.obj("sheet",sheet.name(),"columns",sheet.columns(),"rowCount",sheet.rows().size(),"preview",rows);
        var search=body.has("search")?selected(body,"search",sheet.columns(),true):sheet.columns();
        var texts=new ArrayList<String>();
        for(var row:sheet.rows()){
            String value=mapped(search,KnowledgeTables.original(sheet,row));
            if(value.length()>6000){
                report.set("indexing",J.obj("warning","第 "+row.number()+" 行检索内容超过 6000 字，请减少检索列。"));
                break;
            }
            texts.add(value);
        }
        if(!report.has("indexing"))report.set("indexing",inspect(texts));
        if(id!=null){
            var row=db.read(c->Db.one(c,"SELECT content FROM kb_chunks WHERE library_id=? AND kind='table' AND source=? AND sheet=? LIMIT 1",id,body.path("filename").asText(),sheet.name()));
            if(row!=null){
                var mapping=Checks.decoded(row,"content").path("mapping");
                if(mapping.hasNonNull("identityColumn"))report.set("identityColumn",mapping.get("identityColumn"));
                if(mapping.path("exact").isArray())report.set("exactColumns",mapping.get("exact"));
            }
        }
        return report;
    }
    ObjectNode inspect(List<String> texts){
        try{return retrieval.inspect(texts);}
        catch(ApiError e){
            if(e.status!=429&&e.status<500)throw e;
            return J.obj("warning","分词预览暂不可用，已保留原文。请在语义检索恢复后试检。","errorCode",e.code);
        }
    }
    private static List<String> selected(JsonNode map,String key,List<String> columns,boolean required) {
        JsonNode values=map.path(key);
        if(!values.isArray() || (required && values.isEmpty())) throw ApiError.invalid("请选择 "+key+" 的映射列。");
        var out=new LinkedHashSet<String>();
        for(JsonNode v:values) if(!v.isTextual() || !columns.contains(v.asText()) || !out.add(v.asText()))
            throw ApiError.invalid("列映射 "+key+" 含重复或不存在的列「"+v.asText()+"」。");
        return List.copyOf(out);
    }
    private static String mapped(List<String> columns,ObjectNode source) {
        return columns.stream().filter(k->!source.path(k).asText().isBlank()).map(k->k+"："+source.path(k).asText()).collect(java.util.stream.Collectors.joining("\n"));
    }
    private static JsonNode rowKey(JsonNode original,String column) {
        if(column.isEmpty())return original;
        JsonNode key=original.path(column);
        if(!key.isTextual()||key.asText().isBlank())
            throw ApiError.invalid("新旧工作表的识别列「"+column+"」都必须有值，请核对列名和空白行。");
        return key;
    }
    // 只有能在两张表中唯一对应的原始行，才可以继承已有切片编号、修订和标签。
    private static Map<JsonNode,JsonNode> matchRows(KnowledgeTables.Sheet sheet,ArrayNode previous,
                                                   String column,boolean resetTags) {
        Map<JsonNode,JsonNode> prior=new HashMap<>();
        Set<JsonNode> tagged=new HashSet<>(),ambiguous=new HashSet<>(),incoming=new HashSet<>();
        for(var row:previous){
            var data=J.parse(row.path("content").asText());
            var key=rowKey(data.path("original"),column);
            if(!data.path("tags").isEmpty())tagged.add(key);
            if(prior.putIfAbsent(key,row)!=null)ambiguous.add(key);
        }
        for(var row:sheet.rows()){
            var key=rowKey(KnowledgeTables.original(sheet,row),column);
            if(!incoming.add(key))ambiguous.add(key);
        }
        if(!column.isEmpty()&&!ambiguous.isEmpty())
            throw ApiError.invalid("识别列「"+column+"」存在重复值，请选择唯一标识每行的列。");
        for(var key:ambiguous){
            if(!resetTags&&incoming.contains(key)&&tagged.contains(key))
                throw new ApiError(409,"ROW_IDENTITY_AMBIGUOUS","重复的原始行已有标签，请核对重复数据，或填写导入标签统一替换。");
            prior.remove(key);
        }
        return prior;
    }
    private ObjectNode submit(String library,String kind,JsonNode body,String key,Db.Work<ObjectNode> save){
        if(key==null)return db.tx(save);
        // 新库在提交前没有 ID，以当前操作者区分重试，回执绑定实际创建的库。
        String id=Checks.uuid(key), digest=J.hash(J.arr(library==null?TeamAccess.actor():library,kind,body));
        return db.tx(c->{
            var old=Db.one(c,"SELECT request_hash,receipt FROM kb_submissions WHERE id=?",id);
            if(old!=null){
                if(!digest.equals(old.path("request_hash").asText()))
                    throw new ApiError(409,"IDEMPOTENCY_CONFLICT","同一提交编号不能用于其他内容。");
                return (ObjectNode)Checks.decoded(old,"receipt");
            }
            var result=save.run(c);
            String owner=library==null?result.path("id").asText():library;
            Db.exec(c,"INSERT INTO kb_submissions(id,library_id,request_hash,receipt) VALUES(?,?,?,?)",id,owner,digest,result);
            return result;
        });
    }
    static KnowledgeBatch plan(Connection c,String id,JsonNode body,boolean preview,String token)throws SQLException {
        var lib=library(c,id);
        requireRevision(lib,body);
        var sheet=KnowledgeTables.read(body);
        String source=text(body,"filename",240);
        JsonNode mapping=body.path("mapping");
        var search=selected(mapping,"search",sheet.columns(),true);
        var exact=mapping.has("exact")?selected(mapping,"exact",sheet.columns(),false):List.<String>of();
        if(!search.containsAll(exact))throw ApiError.invalid("精确标识列也须参与检索。");
        var display=selected(mapping,"display",sheet.columns(),true);
        var meta=selected(mapping,"metadata",sheet.columns(),false);
        String identityColumn=mapping.path("identityColumn").asText("");
        if(!identityColumn.isEmpty()&&!sheet.columns().contains(identityColumn))
            throw ApiError.invalid("所选识别列不存在。");
        var previous=Db.all(c,"SELECT id,line,revision,content,active FROM kb_chunks WHERE library_id=? AND kind='table' AND source=? AND sheet=? ORDER BY line,id",id,source,sheet.name());
        if(!preview&&!previous.isEmpty()&&!body.path("replace").asBoolean(false))
            throw new ApiError(409,"SOURCE_EXISTS","同名工作表已存在。选择替换后会重建其切片。");
        if(lib.path("chunkCount").asInt()-previous.size()+sheet.rows().size()>MAX_CHUNKS)throw ApiError.invalid("每个知识库最多 "+MAX_CHUNKS+" 条切片。");
        var old=matchRows(sheet,previous,identityColumn,body.has("tags"));
        var plan=new KnowledgeBatch(id,lib.path("revision").asLong(),source,sheet.name());
        var matched=new HashSet<String>();
        for(var row:sheet.rows()){
            var original=KnowledgeTables.original(sheet,row);
            for(String field:exact){
                if(!KnowledgeSearch.validCode(original.path(field).asText()))
                    throw ApiError.invalid("第 "+row.number()+" 行「"+field+"」须填写完整的字母数字型号，可含点、短横线或下划线。");
            }
            var metadata=J.obj();for(String k:meta)metadata.set(k,original.get(k));
            String index=mapped(search,original), content=mapped(display,original);
            if(index.isBlank()||content.isBlank()||index.length()>6000||content.length()>6000)
                throw ApiError.invalid("第 "+row.number()+" 行映射后的检索或展示内容为空或超过 6000 字。");
            JsonNode former=old.get(rowKey(original,identityColumn));
            // 提交编号确定新增行 ID，预览候选、重试和最终发布始终使用同一身份。
            String cid=former!=null?former.path("id").asText():token==null?UUID.randomUUID().toString():
                    UUID.nameUUIDFromBytes((id+"/"+token+"/"+row.number()).getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString();
            var data=J.obj("title",source+" · 第 "+row.number()+" 行","searchText",index,"text",content,"original",original,"metadata",metadata,"mapping",mapping);
            data.set("tags",body.has("tags")?RecallOptions.tags(body.path("tags")):former==null?J.arr():RecallOptions.tags(Checks.decoded(former,"content").path("tags")));
            plan.add(cid,former,data,row.number());
            if(former!=null)matched.add(cid);
        }
        for(var row:previous)if(!matched.contains(row.path("id").asText()))plan.add(row.path("id").asText(),row,null,0);
        return plan;
    }

    ObjectNode importFile(String id,JsonNode body,boolean preview,String key) {
        TeamAccess.require("view","knowledge",id);
        if(preview)return db.read(c->{
            var refs=KnowledgeReferences.references(c,id);
            boolean restricted=!KnowledgeReferences.visible(refs);
            return plan(c,id,body,true,null).preview(restricted?1:refs.size()).put("restrictedReferences",restricted);
        });
        return submit(id,"import",body,key,c->{
            var batch=plan(c,id,body,false,key);batch.confirm(body);
            if(!batch.changes.isEmpty()){touch(c,id);batch.apply(c);}
            return J.obj("imported",batch.imported(),"library",library(c,id));
        });
    }
    ObjectNode importReview(String id,JsonNode body,String key){
        TeamAccess.require("view","knowledge",id);
        String token=Checks.uuid(key);
        var receipt=submit(id,"import-review",body,token,c->{
            var batch=plan(c,id,body,false,token);batch.confirm(body);
            var refs=KnowledgeReferences.references(c,id);
            if(!KnowledgeReferences.visible(refs))throw TeamAccess.denied();
            return batch.stage(token,body,refs);
        });
        if(!KnowledgeReferences.visible(receipt.path("result").path("references")))throw TeamAccess.denied();
        return (ObjectNode)receipt.path("result");
    }
    public static ObjectNode faq(JsonNode body) {
        String question=text(body,"question",500), answer=text(body,"answer",4000);
        JsonNode alternatives=body.path("alternatives");
        var titles=new LinkedHashSet<String>();titles.add(question);
        if(!alternatives.isMissingNode()){
            if(!alternatives.isArray() || alternatives.size()>20) throw ApiError.invalid("最多可维护 20 个相似问。");
            for(JsonNode q:alternatives){if(!q.isTextual()||q.asText().isBlank()||q.asText().length()>500) throw ApiError.invalid("相似问须为 1 至 500 字。");titles.add(q.asText().strip());}
        }
        return J.obj("title",question,"question",question,"answer",answer,"alternatives",titles.stream().skip(1).toList(),"searchText",String.join("\n",titles),"text",answer,"metadata",J.obj());
    }
    ObjectNode addFaq(String id,JsonNode body,String key){
        var data=faq(body);data.set("tags",RecallOptions.tags(body.path("tags")));String cid=UUID.randomUUID().toString();
        return submit(id,"faq",body,key,c->{
            var lib=library(c,id); requireRevision(lib,body);
            if(lib.path("chunkCount").asInt()>=MAX_CHUNKS)throw ApiError.invalid("每个知识库最多 "+MAX_CHUNKS+" 条切片。");
            Db.exec(c,"INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active) VALUES(?,?,'faq','FAQ','',0,?,1,1)",cid,id,data);
            touch(c,id);return J.obj("id",cid,"library",library(c,id));
        });
    }
    ObjectNode editChunk(String id,String cid,JsonNode body) {
        return db.tx(c->{ library(c,id);
            var old=Db.one(c,"SELECT * FROM kb_chunks WHERE library_id=? AND id=?",id,cid);
            if(old==null)throw new ApiError(404,"CHUNK_NOT_FOUND","切片不存在。");
            requireRevision(old,body);
            if(!body.path("active").isBoolean())throw ApiError.invalid("请选择启用状态。");
            ObjectNode data;
            if("faq".equals(old.path("kind").asText())) data=faq(body);
            else {data=(ObjectNode)J.parse(old.path("content").asText());
                data.put("searchText",text(body,"searchText",6000));data.put("text",text(body,"text",6000));}
            data.set("tags",RecallOptions.tags(body.has("tags")?body.path("tags"):J.parse(old.path("content").asText()).path("tags")));
            Db.exec(c,"UPDATE kb_chunks SET content=?,revision=revision+1,active=?,vector=NULL,vector_model=NULL WHERE id=?",data,body.path("active").asBoolean()?1:0,cid);
            touch(c,id);return J.obj("id",cid,"library",library(c,id));
        });
    }
    /** 仅记录管理端试检的汇总信息。运行中的检索和候选回放各自保留原始证据。 */
    ObjectNode trial(String id,String query,int k,JsonNode tags) {
        String revision=db.read(c->library(c,id).path("revision").asText());
        try{
            var result=KnowledgeOutput.trial(search(id,query,k,tags),k);
            db.tx(c->{
                int excluded=result.path("budget").path("excluded").size(), count=result.path("hits").size();
                ResourceEvidence.record(c,"knowledge",id,result.path("revision").asText(),"检索试验",count>0||excluded==0,
                    "命中 "+count+" 条"+(excluded==0?"":"，超限排除 "+excluded+" 条"));
                return null;
            });
            return result;
        }catch(ApiError e){
            if(e.status>=500)db.tx(c->{
                if(revision.equals(library(c,id).path("revision").asText()))
                    ResourceEvidence.record(c,"knowledge",id,revision,"检索试验",false,e.code);
                return null;
            });
            throw e;
        }
    }
    ObjectNode search(String id,String query,int k) {
        return search(id,query,k,J.arr());
    }
    public ObjectNode search(String id,String query,int k,JsonNode tags){
        return retrieval.search(id,query,k,RecallOptions.tags(tags));
    }
    public static ObjectNode snapshot(Connection c,String id)throws SQLException {
        var snap=library(c,id);
        snap.set("rows",activeRows(c,id,J.arr()));
        return snap;
    }
    static ArrayNode activeRows(Connection c,String id,JsonNode tags)throws SQLException{
        var sql=new StringBuilder("SELECT k.id,k.kind,k.source,k.sheet,k.line,k.revision,k.active,k.content,k.vector,k.vector_model FROM kb_chunks k WHERE k.library_id=? AND k.active=1");
        var args=new ArrayList<Object>();args.add(id);
        KnowledgeTags.filter(c,sql,args,tags);
        return Db.all(c,sql.append(" ORDER BY k.id").toString(),args.toArray());
    }
    public GraphOps.Step execute(JsonNode node,JsonNode context) {
        JsonNode cfg=node.path("config");
        String query=GraphOps.expand(GraphOps.field(node,"query"),context);
        var found=search(text(cfg,"libraryId",64),query,cfg.has("topK")?RecallOptions.top(cfg.path("topK")):3,cfg.path("contentTags"));
        var out=KnowledgeOutput.assemble(context.deepCopy(),List.of(found),found.path("topK").asInt(),J.arr(),false);
        return new GraphOps.Step(out,"next","混合检索"+KnowledgeOutput.note(out,false));
    }

    public GraphOps.Step recall(JsonNode node,JsonNode context){
        var config=node.path("config");
        int k=RecallOptions.top(config.path("topK"));
        String query=GraphOps.expand(config.path("query").asText(),context);
        var searches=new ArrayList<JsonNode>();
        for(var id:config.path("libraries"))
            searches.add(search(id.asText(),query,k,config.path("contentTags")));
        var out=KnowledgeOutput.assemble(context.deepCopy(),searches,k,RecallOptions.tags(config.path("contentTags")),true);
        return new GraphOps.Step(out,"next","混合召回"+KnowledgeOutput.note(out,true));
    }
}
