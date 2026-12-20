package local.modelui.web;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamService;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.integration.model.ProvidersConfig;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;
import local.modelui.quality.data.QualityStore;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

@RestController
@RequestMapping(ServerSettings.PREFIX+"/team")
final class TeamApi {
    private final TeamService team;
    private final Db db;
    private static final Map<String,String> OBJECTS=Map.of("approval","approvals","repair","repairs","inspection","inspections","batch","batches","gate","gates");
    TeamApi(TeamService team, Db db) {
        this.team = team;
        this.db = db;
    }

    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}
    @GetMapping("/session") ResponseEntity<byte[]> status(){return ApiSupport.ok(team.session());}
    @PostMapping("/session") ResponseEntity<byte[]> signIn(HttpServletRequest r,HttpServletResponse w)throws IOException{
        return ApiSupport.ok(team.signIn(ApiSupport.body(r),r,w));
    }
    @DeleteMapping("/session") ResponseEntity<byte[]> signOut(HttpServletRequest r,HttpServletResponse w){
        team.signOut(r,w);return ApiSupport.ok(J.obj("signedOut",true));
    }
    /** 分配权限只需知道可授权对象的名称和编号，不把正文、调试数据、模型地址或密钥下发给成员管理员。 */
    @GetMapping("/objects") ResponseEntity<byte[]> objects(@RequestParam Map<String,String> q){
        team.admin();
        Checks.known(q,"kind","q","page");
        String kind=q.getOrDefault("kind","");
        String term=Checks.keyword(q.get("q")).toLowerCase(Locale.ROOT);
        int page=Checks.limit(q.get("page"),1,1000000),size=20,offset=(page-1)*size;
        var options=J.arr();
        if(kind.equals("models")){
            for(String id:ProvidersConfig.load(db.dir).modelIds())
                if(id.toLowerCase(Locale.ROOT).contains(term))options.add(J.obj("name",id,"id",id));
            var visible=J.arr();
            for(int i=offset;i<Math.min(offset+size,options.size());i++)visible.add(options.get(i));
            return ApiSupport.ok(J.obj("items",visible,"page",page,"more",options.size()>offset+size));
        }
        String source=switch(kind){
            case "knowledge" -> "SELECT id,name FROM kb_libraries";
            case "functions" -> "SELECT id,name FROM functions";
            case "mcp" -> "SELECT id,name FROM mcp_servers";
            case "agents" -> "SELECT id,json_extract(config,'$.name') AS name FROM agents";
            case "workflows" -> "SELECT id,name FROM workflows WHERE deleted_ms IS NULL";
            case "apis" -> "SELECT h.id,json_extract(v.definition,'$.name') AS name FROM http_asset_heads h JOIN http_asset_versions v ON h.id=v.id AND h.revision=v.revision WHERE h.archived=0";
            default -> throw ApiError.invalid("请选择有效的对象类型。");
        };
        return ApiSupport.ok(db.read(c->{
            var rows=all(c,"SELECT id,name FROM ("+source+") AS objs WHERE instr(lower(name),?)>0 OR instr(lower(id),?)>0 ORDER BY lower(name),id LIMIT ? OFFSET ?",term,term,size+1,offset);
            boolean more=rows.size()>size;
            if(more)rows.remove(size);
            return J.obj("items",rows,"page",page,"more",more);
        }));
    }
    @GetMapping("/members") ResponseEntity<byte[]> members(){return ApiSupport.ok(team.members());}
    @PostMapping("/members") ResponseEntity<byte[]> add(HttpServletRequest r)throws IOException{
        return ApiSupport.json(201,team.changeMember(null,ApiSupport.body(r)));
    }
    @PutMapping("/members/{id}") ResponseEntity<byte[]> update(HttpServletRequest r,@PathVariable String id)throws IOException{
        return ApiSupport.ok(team.changeMember(id,ApiSupport.body(r)));
    }
    @PutMapping("/policy") ResponseEntity<byte[]> policy(HttpServletRequest r)throws IOException{return ApiSupport.ok(team.policy(ApiSupport.body(r)));}
    @GetMapping("/audit") ResponseEntity<byte[]> history(@RequestParam Map<String,String> q){
        team.admin();
        Checks.known(q,"memberId","objectId","from","to","limit","cursor");
        var s=new SqlQuery("SELECT * FROM team_audit WHERE 1=1");
        s.filter("member_id",q.get("memberId"));s.dateRange(q,"created_ms");
        String object=q.getOrDefault("objectId","").strip();
        if(!object.isBlank())s.add(" AND (object_id=? OR instr(object_id,?)>0)",object,"/"+object);
        var pos=Checks.position(q.get("cursor"),2);
        if(pos!=null)s.add(" AND (created_ms,id)<(?,?)",pos.get(0).asLong(),pos.get(1).asText());
        int limit=Checks.limit(q.get("limit"),50,100);
        s.add(" ORDER BY created_ms DESC,id DESC LIMIT ?",limit+1);
        return ApiSupport.ok(db.read(c->{
            var rows=s.fetch(c);String next=null;
            if(rows.size()>limit){
                rows.remove(limit);var last=rows.get(limit-1);
                next=Checks.cursor(last.get("created_ms"),last.get("id"));
            }
            return J.obj("items",rows,"nextCursor",next);
        }));
    }
    private static void identity(){
        if(TeamAccess.current()==null)throw TeamService.reauthenticate();
    }
    private static boolean isManager(){return TeamAccess.allowed("manage",null,null);}
    private static String note(JsonNode b){
        var text=b.path("note").asText("").strip();
        if(text.isEmpty()||text.length()>500)throw ApiError.invalid("请说明交接事项，最多 500 字。");
        return QualityEvidencePolicy.clean(text);
    }
    @GetMapping("/tasks") ResponseEntity<byte[]> tasks(){
        identity();
        return ApiSupport.ok(db.read(c->{
            var out=J.arr();
            for(var row:all(c,"""
                    SELECT t.*,m.name AS owner,a.parent_id AS experimentId
                    FROM team_tasks t JOIN team_members m ON t.owner_id=m.id
                    LEFT JOIN quality_approvals a ON t.kind='approval' AND t.id=a.id
                    WHERE t.kind<>'run_wait'
                    ORDER BY t.updated_ms DESC,t.id
                    """)){
                if(TeamAccess.allowed("view","agents",row.path("agent_id").asText()))out.add(row);
                else if(isManager()){
                    var safe=(ObjectNode)row;safe.remove(List.of("note","evidence_id","experimentId"));out.add(safe);
                }
            }
            return J.obj("items",out);
        }));
    }
    private static JsonNode approval(Connection c,String id)throws SQLException{
        var a=QualityStore.require(c,"approvals",id);
        if(!isManager())TeamAccess.require("view","agents",a.path("agentId").asText());
        return a;
    }
    @GetMapping("/approvals/{id}/reviewers") ResponseEntity<byte[]> reviewers(@PathVariable String id){
        identity();
        return ApiSupport.ok(db.read(c->TeamService.reviewers(c,approval(c,id))));
    }
    @PutMapping("/tasks/{id}") ResponseEntity<byte[]> transfer(@PathVariable String id,HttpServletRequest r)throws IOException{
        identity();
        String key=Checks.uuid(id);JsonNode body=ApiSupport.body(r);
        String kind=body.path("kind").asText(),owner=Checks.uuid(body.path("ownerId").asText());
        if(!OBJECTS.containsKey(kind)||!body.path("revision").isIntegralNumber())throw ApiError.invalid("任务对象或修订无效。");
        return ApiSupport.ok(db.tx(c->{
            var record=QualityStore.require(c,OBJECTS.get(kind),key);
            String agent=record.path("agentId").asText();
            var old=one(c,"SELECT * FROM team_tasks WHERE id=?",key);
            if(!isManager()){
                TeamAccess.require("view","agents",agent);
                if(old!=null&&!old.path("owner_id").asText().equals(TeamAccess.actor()))throw TeamAccess.denied();
                if(old==null&&!TeamAccess.allowed("review","agents",agent)&&!TeamAccess.allowed("apply","agents",agent))throw TeamAccess.denied();
            }
            if(old!=null&&!old.path("kind").asText().equals(kind))throw TeamAccess.denied();
            if(body.path("revision").asLong()!=(old==null?0:old.get("revision").asLong()))
                throw TeamService.conflict(old==null?null:J.obj("revision",old.get("revision"),"ownerId",old.get("owner_id")));
            if(!record.path("revision").isIntegralNumber()||body.path("objectRevision").asLong(-1)!=record.path("revision").asLong())
                throw TeamService.conflict(J.obj("revision",record.get("revision")));
            var m=one(c,"SELECT id,name,actions,resources,revision FROM team_members WHERE active=1 AND id=?",owner);
            if(m==null||!TeamAccess.principal(c,m,"").can("view","agents",agent))throw TeamAccess.denied();
            String evidence=record.path("reportId").asText(record.path("gateId").asText(key));
            String note=note(body);
            if(old==null)exec(c,"INSERT INTO team_tasks(id,agent_id,owner_id,kind,note,evidence_id,object_revision,revision,updated_ms) VALUES(?,?,?,?,?,?,?,1,?)",
                key,agent,owner,kind,note,evidence,record.get("revision").asLong(),now());
            else exec(c,"UPDATE team_tasks SET owner_id=?,note=?,revision=revision+1,updated_ms=? WHERE id=?",owner,note,now(),key);
            TeamService.log(c,TeamAccess.actor(),"handover",key,owner+" · "+note,200);
            return J.obj("id",key,"ownerId",owner,"revision",body.path("revision").asLong()+1);
        }));
    }
}
