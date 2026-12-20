package local.modelui.integration.function;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.trace.CallTrace;
import local.modelui.integration.model.Providers;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.integration.model.ProvidersHttp;
import local.modelui.integration.model.ProvidersModel;
import local.modelui.persistence.Db;
import local.modelui.resources.catalog.CatalogBindings;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;
import org.springframework.stereotype.Service;

@Service
public final class Functions {
    private final Db db;
    private final Providers providers;

    Functions(Db db, Providers providers) {
        this.db=db;
        this.providers=providers;
        db.tx(c->{
            Db.exec(c,"CREATE TABLE IF NOT EXISTS functions(id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL, draft TEXT NOT NULL, latest INTEGER NOT NULL DEFAULT 0)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS function_versions(function_id TEXT NOT NULL REFERENCES functions(id), version INTEGER NOT NULL, content TEXT NOT NULL, environment TEXT NOT NULL, published_ms INTEGER NOT NULL, PRIMARY KEY(function_id,version))");
            return null;
        });
    }

    ObjectNode list() {
        return db.read(c->{
            ArrayNode items=J.arr();
            for(JsonNode r:Db.all(c,"SELECT id,name,revision,latest FROM functions ORDER BY name,id")) {
                items.add(summary(c,r));
            }
            return J.obj("items",items);
        });
    }
    private ObjectNode summary(Connection c,JsonNode row)throws SQLException {
        String id=row.path("id").asText();
        ArrayNode versions=J.arr();
        for(JsonNode v:Db.all(c,"SELECT version,json_extract(content,'$.inputSchema') AS ins,json_extract(content,'$.outputSchema') AS outs,published_ms FROM function_versions WHERE function_id=? ORDER BY version DESC",id)) {
            versions.add(J.obj("version",v.path("version"),"inputSchema",Checks.decoded(v,"ins"),"outputSchema",Checks.decoded(v,"outs"),"publishedAt",Checks.stamp(v,"published_ms")));
        }
        return J.obj("id",id,"name",row.path("name"),"revision",row.path("revision"),"latestVersion",row.path("latest"),"versions",versions);
    }
    private static ObjectNode row(Connection c,String id)throws SQLException {
        ObjectNode row=Db.one(c,"SELECT * FROM functions WHERE id=?",Checks.uuid(id));
        if(row==null)throw new ApiError(404,"FUNCTION_NOT_FOUND","函数不存在。");
        return row;
    }
    private ObjectNode get(Connection c,String id)throws SQLException {
        var row=row(c,id);
        ObjectNode result=summary(c,row);
        result.set("draft",Checks.decoded(row,"draft"));
        return result;
    }
    ObjectNode get(String id){return db.read(c->get(c,id));}
    public ObjectNode version(String id,int version){
        return db.read(c->{
            JsonNode row=Db.one(c,"SELECT content,environment,published_ms FROM function_versions WHERE function_id=? AND version=?",Checks.uuid(id),version);
            if(row==null)throw new ApiError(404,"FUNCTION_VERSION_MISSING","所选函数版本不存在。");
            return J.obj("id",id,"version",version,"definition",Checks.decoded(row,"content"),
                "environment",Checks.decoded(row,"environment"),"publishedAt",Checks.stamp(row,"published_ms"));
        });
    }

    private static void revision(JsonNode row,long revision){
        if(row.path("revision").asLong()!=revision)throw new ApiError(409,"FUNCTION_CONFLICT","函数已变更，请重新载入后再保存。");
    }
    private static String field(JsonNode n,String key,int max){
        String text=n.path(key).asText("");
        if(!n.path(key).isTextual() || text.isBlank() || text.length()>max)throw ApiError.invalid(key+" 为空或超过长度限制。");
        return text;
    }
    public static ObjectNode definition(JsonNode draft){
        String name=field(draft,"name",120).strip(),code=field(draft,"code",32000);
        for(String key:new String[]{"inputSchema","outputSchema"}){
            JsonNode schema=draft.path(key);
            NodeFields.checkSchema(schema);
            if(!schema.path("type").asText().equals("object"))throw ApiError.invalid(key+" 根类型应为 object。");
        }
        return J.obj("name",name,"code",code,"inputSchema",draft.path("inputSchema"),"outputSchema",draft.path("outputSchema"));
    }
    ObjectNode create(JsonNode raw){
        String id=Checks.uuid(raw.path("id").asText());
        ObjectNode draft=definition(raw.path("draft"));
        return db.tx(c->{
            JsonNode existing=Db.one(c,"SELECT draft FROM functions WHERE id=?",id);
            if(existing!=null){
                if(!draft.equals(Checks.decoded(existing,"draft")))throw new ApiError(409,"FUNCTION_CONFLICT","该函数编号已用于其他草稿。");
            }else{
                Db.exec(c,"INSERT INTO functions(id,name,revision,draft) VALUES(?,?,1,?)",id,draft.path("name").asText(),draft);
                CatalogBindings.onCreate(c,"functions",id,raw);
            }
            return get(c,id);
        });
    }
    ObjectNode save(String id,JsonNode raw){
        long rev=Checks.positive(raw.path("revision"));
        ObjectNode draft=definition(raw.path("draft"));
        return db.tx(c->{
            var r=row(c,id);
            if(!draft.equals(Checks.decoded(r,"draft"))){
                revision(r,rev);
                Db.exec(c,"UPDATE functions SET name=?,draft=?,revision=revision+1 WHERE id=?",draft.path("name").asText(),draft,id);
            }
            return get(c,id);
        });
    }
    ObjectNode publish(String id,JsonNode raw) {
        long rev=Checks.positive(raw.path("revision"));
        ObjectNode before=db.read(c->row(c,id));
        if(before.path("revision").asLong()!=rev)
            return db.read(c->publishedRetry(c,id,rev));
        JsonNode draft=Checks.decoded(before,"draft");
        FunctionsRuntime.run(draft.path("code").textValue(),J.obj(),true);
        return db.tx(c->{
            var r=row(c,id);
            if(r.path("revision").asLong()!=rev)return publishedRetry(c,id,rev);
            long latest=r.path("latest").asLong();
            if(latest>0){
                var previous=Db.one(c,"SELECT content FROM function_versions WHERE function_id=? AND version=?",id,latest);
                if(draft.equals(Checks.decoded(previous,"content")))return get(c,id);
            }
            Db.exec(c,"INSERT INTO function_versions VALUES(?,?,?,?,?)",id,latest+1,draft,FunctionsRuntime.environment(),Db.now());
            Db.exec(c,"UPDATE functions SET latest=?,revision=revision+1 WHERE id=?",latest+1,id);
            return get(c,id);
        });
    }

    // 同一草稿的发布回包丢失时，重试返回第一次生成的版本。
    private ObjectNode publishedRetry(Connection c,String id,long requestedRevision)throws SQLException {
        JsonNode current=row(c,id);
        if(current.path("revision").asLong()==requestedRevision+1 && current.path("latest").asInt()>0){
            JsonNode version=Db.one(c,"SELECT content FROM function_versions WHERE function_id=? AND version=?",id,current.path("latest").intValue());
            if(Checks.decoded(version,"content").equals(Checks.decoded(current,"draft")))return get(c,id);
        }
        throw new ApiError(409,"FUNCTION_CONFLICT","函数已变更，请重新载入后再发布。");
    }

    public JsonNode evaluate(JsonNode draft,JsonNode inputs){
        JsonNode schema=draft.path("inputSchema");
        NodeFields.validate(schema,inputs,"input");
        for (var entry:inputs.properties()) {
            if(!schema.path("properties").has(entry.getKey()))
                throw new ApiError(422,"FUNCTION_BINDING_INVALID","函数没有声明输入字段 "+entry.getKey()+"。").at("input."+entry.getKey());
        }
        JsonNode result=FunctionsRuntime.run(draft.path("code").textValue(),inputs,false);
        NodeFields.validate(draft.path("outputSchema"),result,"result");
        GraphOps.recordLimit(result);
        return result;
    }
    ObjectNode test(JsonNode raw){
        ObjectNode draft=definition(raw.path("draft"));
        String key=raw.hasNonNull("functionId")?Checks.uuid(raw.path("functionId").asText()):null;
        if(key!=null)TeamAccess.require("debug","functions",key);
        try{
            var output=evaluate(draft,raw.path("input"));
            if(key!=null)db.tx(c->{ResourceEvidence.record(c,"functions",key,ResourceEvidence.revision(draft),"草稿试算",true,"输入及输出结构均符合定义");return null;});
            return J.obj("result",output,"environment",FunctionsRuntime.environment());
        }catch(ApiError e){
            if(key!=null)db.tx(c->{ResourceEvidence.record(c,"functions",key,ResourceEvidence.revision(draft),"草稿试算",false,e.code);return null;});
            throw e;
        }
    }
    ObjectNode generate(JsonNode raw){
        String prompt=field(raw,"prompt",8000);
        ProvidersConfig.Model model=ProvidersConfig.load(db.dir).generator(raw.path("modelId").textValue());
        String instruction="""
            你为数据工作流编写无外部副作用的 Python 3.12 函数。仅返回一个 JSON 对象，包含 name、code、inputSchema、outputSchema。
            code 是完整 Python 源码，定义 def main(inputs)，接收 dict，返回只含 JSON 类型的 dict，可用标准库、pandas 2.2、numpy 2.2。不得联网、安装依赖或读取宿主数据。
            inputSchema 与 outputSchema 均为 object 根的 JSON Schema，包含 properties、required。用 string, number, integer, boolean, object, array；array 必须有 items，object 必须有 properties。保持字段清晰，只声明必要字段。
            """;
        var reply=providers.model().call(model,ProvidersModel.body(model,instruction,prompt,4096,true),"plain",ProvidersHttp.ALWAYS);
        if(reply.error()!=null)throw reply.error();
        String text=reply.text().strip();
        if(text.startsWith("```") && text.endsWith("```") && text.contains("\n"))text=text.substring(text.indexOf('\n')+1,text.length()-3).strip();
        try{return J.obj("draft",definition(J.parse(text)),"modelId",model.provider()+"/"+model.name());}
        catch(ApiError e){throw new ApiError(422,"FUNCTION_GENERATION_INVALID","生成的函数或参数定义无效。"+e.getMessage());}
    }

    public GraphOps.Step execute(JsonNode node,JsonNode context) {
        JsonNode config=node.path("config");
        int n=config.path("functionVersion").asInt(0);
        ObjectNode version=version(config.path("functionId").asText(),n);
        JsonNode def=CallTrace.online()&&config.hasNonNull("qualityFunctionDefinition")?config.get("qualityFunctionDefinition"):version.path("definition");
        ObjectNode input=NodeFields.bind(config.path("bindings"),context);
        JsonNode value;
        try(var attempt=CallTrace.begin("function",config.path("functionId").asText(),input,1)){
            try{value=evaluate(def,input);attempt.finish(value,null);}
            catch(ApiError e){attempt.finish(null,e);throw e;}
        }
        ObjectNode out=context.deepCopy();
        out.set("result",value);
        out.put("text",J.json(value));
        out.set("functionCall",J.obj("id",config.path("functionId"),"name",def.path("name"),"version",n,"input",input,"environment",FunctionsRuntime.environment()));
        return new GraphOps.Step(out,"next","已执行 "+def.path("name").asText()+" v"+n);
    }
}
