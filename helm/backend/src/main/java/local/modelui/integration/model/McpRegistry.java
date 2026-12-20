package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.resources.history.ResourceEvidence;

public final class McpRegistry {
    final Db db;
    McpRegistry(Db db) {
        this.db=db;
        db.tx(c->{
            Db.exec(c,"CREATE TABLE IF NOT EXISTS mcp_server_versions(server_id TEXT NOT NULL,revision INTEGER NOT NULL,endpoint TEXT NOT NULL,bearer TEXT NOT NULL,PRIMARY KEY(server_id,revision))");
            return null;
        });
    }

    private static JsonNode pinned(Connection c,String id,long revision)throws SQLException{
        return Db.one(c,"SELECT endpoint,bearer FROM mcp_server_versions WHERE server_id=? AND revision=?",id,revision);
    }

    // 不从当前密钥反推未留存的历史版本。旧库首次编辑时只补存当时仍可核实的这一版。
    private static void remember(Connection c,Server item)throws SQLException{
        JsonNode old=pinned(c,item.id,item.revision);
        if(old==null){
            Db.exec(c,"INSERT INTO mcp_server_versions(server_id,revision,endpoint,bearer) VALUES(?,?,?,?)",
                    item.id,item.revision,item.endpoint.toASCIIString(),item.bearer);
            return;
        }
        if(!item.endpoint.toASCIIString().equals(old.path("endpoint").asText())||!item.bearer.equals(old.path("bearer").asText(null)))
            throw unknownRevision();
    }
    private static ApiError unknownRevision(){
        return new ApiError(409,"MCP_CREDENTIAL_GAP","无法核实该工具修订的原始地址或凭据，未发送请求。");
    }

    private Server atRevision(Server current,JsonNode pin){
        long revision=pin.path("revision").asLong();
        String endpoint=pin.path("endpoint").asText();
        String bearer=current.bearer;
        if(current.revision==revision){
            if(!current.endpoint.toASCIIString().equals(endpoint))throw unknownRevision();
        }else{
            var row=db.read(c->pinned(c,current.id,revision));
            if(row==null||!endpoint.equals(row.path("endpoint").asText())||!row.path("bearer").isTextual())
                throw unknownRevision();
            bearer=row.path("bearer").asText();
        }
        if(pin.path("authenticated").asBoolean()!=!bearer.isEmpty()||!pin.path("tools").isArray())
            throw unknownRevision();
        return new Server(current.id,pin.path("name").asText(current.name),URI.create(endpoint),bearer,
                          (ArrayNode)pin.get("tools"),revision);
    }

    public static final class Server {
        final String id, name, bearer;
        final URI endpoint;
        final ArrayNode tools;
        final long revision;
        Server(String id,String name,URI endpoint,String bearer,ArrayNode tools,long revision) {
            this.id=id;this.name=name;this.endpoint=endpoint;this.bearer=bearer;this.tools=tools;this.revision=revision;
        }
        public String id() { return id; }
        public long revision() { return revision; }
        public URI endpoint() { return endpoint; }
        public boolean authenticated() { return !bearer.isEmpty(); }
        public ArrayNode tools() { return tools.deepCopy(); }

        public ObjectNode publicInfo() {
            return J.obj("id",id,"name",name,"endpoint",endpoint.toASCIIString(),"authenticated",!bearer.isEmpty(),"tools",tools,"revision",revision);
        }
    }

    public record Call(String id, Tool tool, JsonNode args) {}
    public record Tool(Server server, JsonNode definition, String alias) {
        public String ref() { return server.id+"/"+definition.path("name").asText(); }
        ObjectNode function(String provider) {
            String description=definition.path("description").asText();
            if (provider.equals("openai") && description.codePointCount(0,description.length())>1024)
                description=description.substring(0,description.offsetByCodePoints(0,1024));
            return J.obj("type","function","function",J.obj("name",alias,"description",description,"parameters",definition.path("inputSchema")));
        }
    }

    private static int bytes(String s){return s.getBytes(StandardCharsets.UTF_8).length;}
    public static ArrayNode definitions(JsonNode raw) {
        if (!raw.isArray() || raw.size()>128 || bytes(J.json(raw))>256*1024)throw ApiError.invalid("工具定义应为数组，最多 128 项或 256 KiB。");
        HashSet<String> seen=new HashSet<>();
        ArrayNode normalized=J.arr();
        for (JsonNode tool:raw) {
            String name=tool.path("name").textValue();
            JsonNode schema=tool.path("inputSchema"),description=tool.get("description"),required=schema.get("required");
            boolean validRequired=required==null || required.isArray();
            if(required!=null)for(JsonNode item:required)validRequired &= item.isTextual();
            if (name==null || !name.matches("[A-Za-z0-9_.-]{1,128}") || !seen.add(name) || !"object".equals(schema.path("type").textValue())
                    || (schema.has("properties") && !schema.get("properties").isObject()) || !validRequired
                    || (description!=null && (!description.isTextual() || bytes(description.textValue())>8192)))
                throw ApiError.invalid("工具需要唯一名称、简短说明和 object 类型的 inputSchema。");
            var entry=J.obj("name",name,"description",description==null?"":description.textValue(),"inputSchema",schema);
            // 仅保留明确、无冲突的只读提示；仍须另行在节点上授权查证。
            var hints=tool.path("annotations");
            if (hints.path("readOnlyHint").isBoolean() && hints.path("readOnlyHint").booleanValue()
                    && (!hints.has("destructiveHint") || hints.path("destructiveHint").isBoolean()
                    && !hints.path("destructiveHint").booleanValue()))
                entry.set("annotations",J.obj("readOnlyHint",true));
            normalized.add(entry);
        }
        return normalized;
    }

    static Server edited(JsonNode raw,Server old) {
        String name=raw.path("name").isTextual()?raw.get("name").textValue().strip():"";
        if (name.isEmpty() || name.codePointCount(0,name.length())>100)throw ApiError.invalid("服务名称须为 1–100 个字符。");
        URI u=ProvidersConfig.uri(raw.path("endpoint").asText(""),"请输入完整的 MCP HTTP 地址。");
        boolean local="localhost".equalsIgnoreCase(u.getHost()) || ProvidersConfig.loopback(u.getHost());
        if (!("https".equalsIgnoreCase(u.getScheme()) || ("http".equalsIgnoreCase(u.getScheme()) && local)) || u.getRawUserInfo()!=null || u.getRawFragment()!=null)
            throw ApiError.invalid("远程服务请使用 HTTPS，本机可用 HTTP；凭据请填在认证字段。");
        URI endpoint=URI.create(ProvidersConfig.canonical(u,u.normalize().getRawPath()));
        String token=old!=null && old.endpoint.equals(endpoint)?old.bearer:"";
        if (raw.has("token")) {
            if(!raw.get("token").isTextual())throw ApiError.invalid("Token 格式错误。");
            token=raw.get("token").textValue();
        }
        if(token.length()>8192 || token.chars().anyMatch(c->c<33 || c>126))throw ApiError.invalid("Token 不是有效的 HTTP 凭据。");
        return new Server(old==null?UUID.randomUUID().toString():old.id,name,endpoint,token,definitions(raw.path("tools")),old==null?1:old.revision+1);
    }

    private static Server row(JsonNode s) {
        if(s==null)throw new ApiError(404,"MCP_NOT_FOUND","MCP 服务不存在。");
        JsonNode defs=J.parse(s.path("tools").asText());
        if(!defs.isArray())throw ApiError.invalid("工具记录无效。");
        return new Server(s.path("id").asText(),s.path("name").asText(),URI.create(s.path("endpoint").asText()),s.path("bearer").asText(),(ArrayNode)defs,s.path("revision").asLong());
    }

    private static Server find(Connection c,String id)throws SQLException {
        return row(Db.one(c,"SELECT * FROM mcp_servers WHERE id=?",id));
    }
    public Server get(String id){return db.read(c->find(c,id));}
    List<Server> all() {
        return db.read(c->{
            List<Server> result=new ArrayList<>();
            for(JsonNode r:Db.all(c,"SELECT * FROM mcp_servers ORDER BY name,id"))result.add(row(r));
            return result;
        });
    }
    ObjectNode publicList() {
        ArrayNode list=J.arr();for(Server s:all())list.add(s.publicInfo());
        return J.obj("items",list);
    }
    ObjectNode save(String id,JsonNode raw) {
        return db.tx(c->{
            TeamAccess.checkRevision(c,TeamAccess.current());
            Server old=id==null?null:find(c,id);
            Server s=edited(raw,old);
            if(old==null&&raw.has("submissionId")){
                // 按提交编号区分网络重试与有意新建。删除后保留的历史版本不能被重试复活。
                String token=Checks.uuid(raw.path("submissionId").asText());
                String key=UUID.nameUUIDFromBytes(("mcp-create/"+TeamAccess.actor()+"/"+token)
                        .getBytes(StandardCharsets.UTF_8)).toString();
                s=new Server(key,s.name,s.endpoint,s.bearer,s.tools,1);
                var prior=Db.one(c,"SELECT * FROM mcp_servers WHERE id=?",key);
                if(prior!=null){
                    var created=row(prior);
                    if(created.publicInfo().equals(s.publicInfo())&&created.bearer.equals(s.bearer))
                        return created.publicInfo();
                }
                if(prior!=null||pinned(c,key,1)!=null)
                    throw new ApiError(409,"MCP_SUBMISSION_CONFLICT","此草稿已提交，内容或状态已变化。请重新读取服务，或另建一份。");
            }
            if(old==null)
                Db.exec(c,"INSERT INTO mcp_servers (id,name,endpoint,bearer,tools,revision) VALUES (?,?,?,?,?,?)",s.id,s.name,s.endpoint.toASCIIString(),s.bearer,J.json(s.tools),s.revision);
            else if(!raw.path("revision").isIntegralNumber() || raw.path("revision").asLong()!=old.revision ||
                    Db.exec(c,"UPDATE mcp_servers SET name=?,endpoint=?,bearer=?,tools=?,revision=? WHERE id=? AND revision=?",s.name,s.endpoint.toASCIIString(),s.bearer,J.json(s.tools),s.revision,s.id,old.revision)!=1)
                throw new ApiError(409,"MCP_CHANGED","服务已更新，请重新载入。");
            if(old!=null)remember(c,old);
            remember(c,s);
            return s.publicInfo();
        });
    }
    ObjectNode remove(String id,JsonNode value) {
        if(!value.path("revision").isIntegralNumber())throw ApiError.invalid("需要服务修订号。");
        return db.tx(c->{
            remember(c,find(c,id));
            if(Db.exec(c,"DELETE FROM mcp_servers WHERE id=? AND revision=?",id,value.path("revision").asLong())!=1)
                throw new ApiError(409,"MCP_CHANGED","服务已删除或被更新。");
            return J.obj("deleted",true);
        });
    }
    List<Tool> selected(JsonNode node,JsonNode profile) {
        JsonNode refs=node.path("config").path("mcpTools");
        if(refs.isMissingNode() || refs.isEmpty())return List.of();
        boolean checkSchema=profile.path("nodes").path(node.path("id").asText()).has("toolPolicy");
        Map<String,Server> servers=new HashMap<>();for(Server s:all())servers.put(s.id,s);
        List<Tool> result=new ArrayList<>();
        for(JsonNode ref:refs) {
            String[] parts=ref.asText("").split("/",2);
            if(parts.length!=2)throw ApiError.invalid("工具引用无效。");
            Server s=servers.get(parts[0]);
            JsonNode pin=profile.path("mcpPinned").path(parts[0]);
            if(s!=null&&pin.isObject())s=atRevision(s,pin);
            if(s==null || profile.path("mcpRevisions").path(parts[0]).asLong(-1)!=s.revision)
                throw new ApiError(422,"MCP_CHANGED","所选 MCP 服务已删除或在提交后发生变更。");
            JsonNode def=null;for(JsonNode d:s.tools)if(parts[1].equals(d.path("name").asText())){def=d;break;}
            if(def==null)throw new ApiError(422,"MCP_TOOL_MISSING","所选工具已从服务移除。");
            // 预检和真实模型请求共用已授权的同一份工具定义。
            if(checkSchema)McpToolPolicy.checkSchema(def.path("inputSchema"));
            String alias=parts[1].replace('.','_');alias="m"+(result.size()+1)+"_"+alias.substring(0,Math.min(alias.length(),54));
            result.add(new Tool(s,def,alias));
        }
        return result;
    }
    void log(String run,String node,String kind,JsonNode data) {log(run,node,kind,data,null);}
    void log(String run,String node,String kind,JsonNode data,Tool tool) {
        db.tx(c->{
            ObjectNode row=Db.one(c,"SELECT status FROM runs WHERE id=?",run);
            if(row==null || !"running".equals(row.path("status").asText()))throw new ApiError(409,"STATE_CONFLICT","运行状态已经变化。");
            if(tool!=null){
                boolean success="mcp.succeeded".equals(kind);
                ResourceEvidence.recordMcp(c,tool.server().id,tool.server().revision,tool.definition().path("name").asText(),
                    "工作流工具调用",success,success?"服务返回有效响应":"调用未成功");
            }
            Db.event(c,run,kind,node,null,data);return null;
        });
    }
}
