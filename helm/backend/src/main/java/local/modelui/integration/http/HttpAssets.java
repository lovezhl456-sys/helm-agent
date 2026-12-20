package local.modelui.integration.http;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.execution.trace.CallTrace;
import local.modelui.integration.http.definition.HttpVersions.Version;
import local.modelui.persistence.Db;
import local.modelui.resources.history.ResourceEvidence;
import local.modelui.workflow.GraphOps;
import local.modelui.workflow.NodeFields;
import org.springframework.stereotype.Service;

import static local.modelui.integration.http.definition.HttpVersions.missing;
import static local.modelui.integration.http.definition.HttpVersions.version;

/** API 定义按修订保存，画布只需保留定义编号和当次修订。凭据内容仅供服务端读取。 */
@Service
public final class HttpAssets {
    private final Db db;
    private final HttpAssetsCall calls = new HttpAssetsCall();
    public HttpAssets(Db db) {
        this.db=db;
        db.tx(c -> {
            Db.exec(c,"CREATE TABLE IF NOT EXISTS http_asset_heads(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,archived INTEGER NOT NULL DEFAULT 0)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS http_asset_credentials(id TEXT PRIMARY KEY,origin TEXT NOT NULL,secret TEXT NOT NULL)");
            Db.exec(c,"CREATE TABLE IF NOT EXISTS http_asset_versions(id TEXT NOT NULL REFERENCES http_asset_heads(id),revision INTEGER NOT NULL,definition TEXT NOT NULL,credential TEXT REFERENCES http_asset_credentials(id),PRIMARY KEY(id,revision))");
            return null;
        });
    }

    static ApiError conflict(){return new ApiError(409,"REVISION_CONFLICT","接口已在其他页面修改，请重新打开最新修订。");}
    private static long current(Connection c,String id) throws SQLException {
        var row=Db.one(c,"SELECT revision FROM http_asset_heads WHERE id=? AND archived=0",id);
        if(row==null)throw missing();
        return row.path("revision").asLong();
    }

    ObjectNode list(String query) {
        String q=Checks.keyword(query).toLowerCase(Locale.ROOT);
        return db.read(c -> {
            ArrayNode items=J.arr();
            for(JsonNode row:Db.all(c,"SELECT v.definition FROM http_asset_versions v JOIN http_asset_heads h ON v.id=h.id AND v.revision=h.revision WHERE h.archived=0 ORDER BY h.rowid DESC")){
                JsonNode d=J.parse(row.path("definition").asText());
                if(q.isEmpty()||(d.path("name").asText()+" "+d.path("url").asText()).toLowerCase(Locale.ROOT).contains(q))items.add(d);
            }
            return J.obj("items",items);
        });
    }
    public ObjectNode get(String id){return db.read(c -> version(c,id,current(c,id)).def());}
    ObjectNode revision(String id,long revision){return db.read(c -> version(c,id,revision).def());}
    ObjectNode save(String id,JsonNode body,boolean create) {
        if(!body.isObject())throw ApiError.invalid("请输入接口定义。");
        Checks.uuid(id);
        ObjectNode def=HttpAssetsDefinition.normalize(body.path("definition"));
        JsonNode supplied=body.path("secret");
        if(!supplied.isMissingNode() && (!supplied.isTextual() || !supplied.asText().matches("[\\x21-\\x7E]{1,4096}")))throw ApiError.invalid("凭据须为可见 ASCII 字符。");
        String newSecret=supplied.asText(null),origin=HttpAssetsDefinition.origin(def.path("url").asText());
        return db.tx(c -> {
            long revision=1;
            String credential=null;
            if(create) {
                // 创建调用方分配编号，相同内容重试直接取得首版。
                if(Db.one(c,"SELECT id FROM http_asset_heads WHERE id=?",id)!=null){
                    Version first=version(c,id,1);
                    var existing=first.def().deepCopy();
                    existing.remove(List.of("id","revision","credentialConfigured"));
                    existing.remove("outputScope");
                    boolean sameSecret=Objects.equals(newSecret,first.credential()==null?null:Db.one(c,"SELECT secret FROM http_asset_credentials WHERE id=?",first.credential()).path("secret").asText());
                    if(current(c,id)==1 && existing.equals(def) && sameSecret)return first.def();
                    throw conflict();
                }
                Db.exec(c,"INSERT INTO http_asset_heads(id,revision) VALUES(?,1)",id);
                def.put("outputScope","apiResult");
            } else {
                long last=current(c,id);
                if(last!=Checks.positive(body.path("revision")))throw conflict();
                var previous=version(c,id,last);
                credential=previous.credential();
                if(previous.def().has("outputScope"))def.set("outputScope",previous.def().get("outputScope"));
                revision=last+1;
                Db.exec(c,"UPDATE http_asset_heads SET revision=? WHERE id=?",revision,id);
            }
            String mode=def.path("auth").path("mode").asText();
            if(mode.equals("none")){
                if(newSecret!=null)throw ApiError.invalid("请先选择鉴权方式。");
                credential=null;
            } else if(newSecret!=null){
                credential=UUID.randomUUID().toString();
                Db.exec(c,"INSERT INTO http_asset_credentials(id,origin,secret) VALUES(?,?,?)",credential,origin,newSecret);
            } else if(credential==null || !origin.equals(Db.one(c,"SELECT origin FROM http_asset_credentials WHERE id=?",credential).path("origin").asText())){
                throw ApiError.invalid("请为当前接口服务填写凭据。");
            }
            def.put("id",id).put("revision",revision).put("credentialConfigured",credential!=null);
            Db.exec(c,"INSERT INTO http_asset_versions(id,revision,definition,credential) VALUES(?,?,?,?)",id,revision,def,credential);
            return def;
        });
    }
    ObjectNode archive(String id,JsonNode body) {
        return db.tx(c -> {
            if(current(c,id)!=Checks.positive(body.path("revision")))throw conflict();
            Db.exec(c,"UPDATE http_asset_heads SET archived=1 WHERE id=?",id);
            return J.obj("id",id,"archived",true);
        });
    }
    public static ObjectNode freeze(Connection c,ObjectNode graph) throws SQLException {
        for(JsonNode node:graph.path("nodes"))if(node.path("type").asText().equals("api")){
            ObjectNode cfg=(ObjectNode)node.get("config");
            try {
                String id=Checks.uuid(cfg.path("apiId").asText(""));
                long rev=current(c,id);
                ObjectNode def=version(c,id,rev).def();
                Set<String> names=new HashSet<>();
                for(JsonNode f:def.path("inputs")){
                    String n=f.path("name").asText(); names.add(n);
                    if(f.path("required").asBoolean()&&!cfg.path("bindings").has(n))
                        throw new ApiError(422,"API_INPUT_MISSING","请绑定接口必填参数 "+n+"。").at("bindings."+n);
                }
                cfg.path("bindings").fieldNames().forEachRemaining(n->{if(!names.contains(n))throw new ApiError(422,"API_INPUT_INVALID","接口已无输入字段 "+n+"。").at("bindings."+n);});
                cfg.put("apiRevision",Long.toString(rev));
            } catch(ApiError e){throw e.node(node.path("id").asText());}
        }
        return graph;
    }
    public ObjectNode debug(String id,JsonNode body) {
        long revision=Checks.positive(body.path("revision"));
        try{
            var result=dispatch(id,revision,body.path("values"),true,false,null);
            db.tx(c->{ResourceEvidence.record(c,"apis",id,Long.toString(revision),"接口调试",result.path("ok").asBoolean(),
                ResourceEvidence.apiSummary(result,result.path("error").path("code").asText()));return null;});
            return result;
        }catch(ApiError e){
            if(!"REVISION_CONFLICT".equals(e.code))db.tx(c->{ResourceEvidence.record(c,"apis",id,Long.toString(revision),"接口调试",false,e.code);return null;});
            throw e;
        }
    }
    // 只允许从受控回放入口读取仍然可用的指定版本，凭据也取自这一版。
    public ObjectNode replayRead(String id,long revision,JsonNode values,JsonNode definition) {
        return dispatch(id,revision,values,false,true,definition);
    }
    private ObjectNode dispatch(String id,long rev,JsonNode values,boolean requireCurrent,boolean readOnly,JsonNode override) {
        record Target(ObjectNode definition,String secret){}
        Target target=db.read(c -> {
            if(requireCurrent&&current(c,id)!=rev)throw conflict();
            if(readOnly)current(c,id);
            Version v=version(c,id,rev);
            if(readOnly&&!Set.of("GET","HEAD").contains(v.def().path("method").asText()))
                throw new ApiError(422,"UNSAFE_TARGET","只读回放仅可调用 GET 或 HEAD。");
            if("none".equals(v.def().path("auth").path("mode").asText("none")))return new Target(v.def(),null);
            var origin=v.credential()==null?null:Db.one(c,"SELECT origin FROM http_asset_credentials WHERE id=?",v.credential());
            if(origin==null||!HttpAssetsDefinition.origin(v.def().path("url").asText()).equals(origin.path("origin").asText()))
                throw new ApiError(409,"API_CREDENTIAL_GAP","该修订的凭据缺失或与原地址不符，未发送请求。");
            var key=Db.one(c,"SELECT secret FROM http_asset_credentials WHERE id=?",v.credential());
            if(key==null||key.path("secret").asText("").isEmpty())
                throw new ApiError(409,"API_CREDENTIAL_GAP","该修订的凭据无法恢复，未发送请求。");
            return new Target(v.def(),key.path("secret").asText());
        });
        if(override!=null && override.has("outputs"))target.definition().set("outputs",override.get("outputs"));
        var call=calls.run(target.definition(),target.secret(),values);
        if(target.definition().has("outputScope"))call.set("outputScope",target.definition().get("outputScope"));
        return call;
    }
    public GraphOps.Step execute(JsonNode node,JsonNode context) {
        JsonNode cfg=node.path("config");String id=cfg.path("apiId").asText();
        long rev=cfg.path("apiRevision").asLong(0);
        if(rev<=0)rev=db.read(c -> current(c,id));
        var params=NodeFields.bind(cfg.path("bindings"),context);
        ObjectNode call=null;
        try(var attempt=CallTrace.begin("api",id,params,1)){
            try{
                call=dispatch(id,rev,params,false,false,CallTrace.online()?cfg.get("qualityApiDefinition"):null);
                if(!call.path("ok").asBoolean()){
                    JsonNode failure=call.path("error");
                    throw new ApiError(422,failure.path("code").asText(),failure.path("message").asText()).detail("apiCall",call);
                }
                attempt.finish(call,null);
            }catch(ApiError e){attempt.finish(call,e);throw e;}
        }
        ObjectNode output=context.deepCopy();
        ObjectNode mapped=(ObjectNode)call.get("mapped");
        HttpAssetsDefinition.applyResult(output,mapped,call,call.path("outputScope").asText());
        return new GraphOps.Step(output,"next",call.path("method").asText()+" · HTTP "+call.path("status").asInt());
    }
}
