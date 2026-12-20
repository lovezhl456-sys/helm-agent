package local.modelui.access;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Base64;
import java.util.Map;
import java.util.TreeSet;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.persistence.Db;
import org.springframework.stereotype.Service;

import static local.modelui.persistence.Db.all;
import static local.modelui.persistence.Db.exec;
import static local.modelui.persistence.Db.now;
import static local.modelui.persistence.Db.one;

/** 团队是一份独立工作区的授权设置。库中只有单向摘要，浏览器只持有短期会话。 */
@Service
public final class TeamService {
    static final String COOKIE="helm_session_";
    static final String SESSION_OWNER=TeamService.class.getName()+".sessionOwner";
    final Db db;
    private final SecureRandom random=new SecureRandom();
    private final Map<String,Session> sessions=new ConcurrentHashMap<>();
    private final String workspace;
    private record Session(String member,long issued,long expires){}
    private static final long TTL=8*60*60*1000L;
    private static final String MEMBER_COLUMNS="id,name,actions,resources,revision,active";
    private String token(){
        byte[] b=new byte[32];random.nextBytes(b);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }
    static String readBootKey(Path p)throws IOException{
        if(!Files.isRegularFile(p,LinkOption.NOFOLLOW_LINKS)||Files.size(p)>512)
            throw new IOException("团队初始化文件不合法。");
        String secret=Files.readString(p).strip();
        if(secret.length()<32)throw new IOException("团队初始化密钥至少需要 32 个随机字符。");
        return secret;
    }
    TeamService(Db db){
        this.db=db;
        String file=System.getenv("MODEL_UI_TEAM_BOOTSTRAP_FILE");
        workspace=db.tx(c->{
            boolean installed=one(c,"SELECT 1 FROM sqlite_schema WHERE type='table' AND name='team_settings'")!=null;
            if(!installed&&(file==null||file.isBlank()))return "";
            if(!installed)install(c);
            var current=one(c,"SELECT workspace FROM team_settings WHERE singleton=1");
            if(current!=null)return current.path("workspace").asText();
            if(file==null||file.isBlank()||db.verifying())return "";
            String id=UUID.randomUUID().toString(),owner=UUID.randomUUID().toString();
            String key=readBootKey(Path.of(file));
            exec(c,"INSERT INTO team_settings(singleton,workspace,separate,revision) VALUES(1,?,1,1)",id);
            exec(c,"INSERT INTO team_members(id,name,secret_hash,actions,resources,active,revision) VALUES(?,?,?,?,?,1,1)",
                owner,"工作区管理员",J.hashText(key),J.arr("manage"),J.obj());
            log(c,owner,"enable",id,"首次启用团队",200);
            return id;
        });
    }
    static void install(Connection c)throws SQLException{
        exec(c,"CREATE TABLE IF NOT EXISTS team_settings(singleton INTEGER PRIMARY KEY,workspace TEXT NOT NULL,separate INTEGER NOT NULL,revision INTEGER NOT NULL)");
        exec(c,"CREATE TABLE IF NOT EXISTS team_members(id TEXT PRIMARY KEY,name TEXT NOT NULL,secret_hash TEXT UNIQUE NOT NULL,actions TEXT NOT NULL,resources TEXT NOT NULL,active INTEGER NOT NULL,revision INTEGER NOT NULL)");
        exec(c,"CREATE TABLE IF NOT EXISTS team_tasks(id TEXT PRIMARY KEY,agent_id TEXT NOT NULL,owner_id TEXT NOT NULL,kind TEXT NOT NULL,note TEXT NOT NULL,evidence_id TEXT NOT NULL,object_revision INTEGER NOT NULL,revision INTEGER NOT NULL,updated_ms INTEGER NOT NULL)");
        exec(c,"CREATE TABLE IF NOT EXISTS team_audit(id TEXT PRIMARY KEY,member_id TEXT NOT NULL,action TEXT NOT NULL,object_id TEXT NOT NULL,reason TEXT NOT NULL,result INTEGER NOT NULL,created_ms INTEGER NOT NULL)");
        exec(c,"CREATE INDEX IF NOT EXISTS team_audit_member ON team_audit(member_id,created_ms,id)");
        exec(c,"CREATE INDEX IF NOT EXISTS team_audit_object ON team_audit(object_id,created_ms,id)");
    }
    public boolean active(){return !workspace.isBlank();}
    public static boolean separate(Connection c)throws SQLException{
        if(TeamAccess.current()==null)return false;
        return one(c,"SELECT separate FROM team_settings WHERE singleton=1").path("separate").asBoolean();
    }
    public static ObjectNode reviewers(Connection c,JsonNode approval)throws SQLException{
        String agent=approval.path("agentId").asText(),key=approval.path("id").asText();
        boolean separation=approval.path("separateApproval").asBoolean()||separate(c);
        boolean waiting="pending".equals(approval.path("status").asText()),eligible=false;
        String actor=TeamAccess.actor();
        var candidates=J.arr();
        for(var member:all(c,"SELECT id,name,actions,resources FROM team_members WHERE active=1 ORDER BY name,id")){
            var actions=Checks.decoded(member,"actions");
            var agents=Checks.decoded(member,"resources").path("agents");
            String id=member.get("id").asText();
            if(separation&&approval.path("requestedBy").asText().equals(id))continue;
            if(!contains(actions,"view")||!contains(actions,"approve"))continue;
            if(!contains(agents,"*")&&!contains(agents,agent))continue;
            candidates.add(J.obj("id",id,"name",member.get("name")));
            if(actor.equals(id))eligible=true;
        }
        var task=one(c,"SELECT owner_id,revision FROM team_tasks WHERE id=?",key);
        boolean transfer=TeamAccess.allowed("manage",null,null)||(task==null?
            TeamAccess.allowed("review","agents",agent)||TeamAccess.allowed("apply","agents",agent)
            :actor.equals(task.path("owner_id").asText()));
        return J.obj("items",candidates,"separate",separation,"blocked",candidates.isEmpty(),
            "approvalId",key,"revision",approval.get("revision"),"taskRevision",task==null?0:task.path("revision").asLong(),
            "canDecide",waiting&&eligible,"canTransfer",waiting&&transfer,"pending",waiting,
            "reason",!waiting?"这份申请已经处理。":candidates.isEmpty()?"暂无合格审核人，请联系成员管理员授权后交接。":
                separation&&actor.equals(approval.path("requestedBy").asText())?"申请人不能审批自己的申请。":
                eligible?"":"当前成员没有这份申请的审批权限。");
    }
    private static boolean contains(JsonNode items,String term){
        for(JsonNode item:items)if(term.equals(item.asText()))return true;
        return false;
    }
    public static void log(Connection c,String actor,String action,String resource,String note,int result)throws SQLException{
        String safe=QualityEvidencePolicy.clean(note==null?"":note);
        exec(c,"INSERT INTO team_audit(id,member_id,action,object_id,reason,result,created_ms) VALUES(?,?,?,?,?,?,?)",
            UUID.randomUUID().toString(),actor,action,resource,safe.substring(0,Math.min(safe.length(),500)),result,now());
    }
    // 回滚任务可能由后台巡检触发，操作与审计必须在同一笔事务提交。
    public static void logRollback(Connection c,String experiment,long ruleRevision)throws SQLException{
        if(!Db.mysql(c)&&one(c,"SELECT 1 FROM sqlite_schema WHERE type='table' AND name='team_settings'")==null)return;
        if(one(c,"SELECT workspace FROM team_settings WHERE singleton=1")!=null)
            log(c,"system","rollback",experiment,"风险规则修订 "+ruleRevision+" 触发自动回滚，候选流量已归零",200);
    }
    public static ApiError reauthenticate(){
        return new ApiError(401,"TEAM_LOGIN","请使用本工作区的成员凭证登录。");
    }
    public static ApiError conflict(JsonNode row){
        return new ApiError(409,"TEAM_CONFLICT","此记录已有新修订，当前输入仍保留，请核对后再提交。").detail("current",row);
    }
    String cookie(){
        return COOKIE+ServerSettings.BIND.getPort();
    }
    private String sessionKey(HttpServletRequest r){
        if(r.getCookies()!=null)for(var cookie:r.getCookies())if(cookie.getName().equals(cookie()))return J.hashText(cookie.getValue());
        return "";
    }
    TeamAccess.Principal authenticate(HttpServletRequest r){
        if(!active())return null;
        String key=sessionKey(r);
        Session s=sessions.get(key);
        if(s==null)return null;
        if(now()>=s.expires()){sessions.remove(key);return null;}
        r.setAttribute(SESSION_OWNER,s.member());
        return db.read(c->{
            var row=one(c,"SELECT "+MEMBER_COLUMNS+" FROM team_members WHERE id=? AND active=1",s.member());
            if(row==null||row.path("revision").asLong()!=s.issued()){sessions.remove(key);return null;}
            return TeamAccess.principal(c,row,workspace);
        });
    }
    public ObjectNode signIn(JsonNode body,HttpServletRequest req,HttpServletResponse resp){
        if(!active())throw reauthenticate();
        String secret=body.path("accessKey").asText("");
        var user=db.tx(c->{
            var row=one(c,"SELECT "+MEMBER_COLUMNS+" FROM team_members WHERE secret_hash=? AND active=1",J.hashText(secret));
            if(!db.verifying())log(c,row==null?"unknown":row.path("id").asText(),"login",workspace,"成员登录",row==null?401:200);
            return row==null?null:TeamAccess.principal(c,row,workspace);
        });
        if(user==null)throw reauthenticate();
        sessions.entrySet().removeIf(x->x.getValue().expires()<=now());
        if(sessions.size()>=4096)throw new ApiError(429,"SESSION_LIMIT","工作区活跃会话过多，请稍后再试。");
        sessions.remove(sessionKey(req));
        String token=token();
        sessions.put(J.hashText(token),new Session(user.id(),user.revision(),now()+TTL));
        setCookie(resp,token,TTL/1000);
        return J.obj("member",user.publicView(),"team",true);
    }
    private void setCookie(HttpServletResponse resp,String value,long age){
        resp.addHeader("Set-Cookie",cookie()+"="+value+"; Path="+ServerSettings.PREFIX+"/; HttpOnly; SameSite=Strict; Max-Age="+age+
            (Boolean.parseBoolean(System.getenv("MODEL_UI_SECURE_COOKIE"))?"; Secure":""));
    }
    public void signOut(HttpServletRequest r,HttpServletResponse response){
        sessions.remove(sessionKey(r));setCookie(response,"",0);
    }
    public ObjectNode session(){
        var user=TeamAccess.current();
        if(!active()||user==null)return J.obj("team",active(),"authenticated",false);
        return db.read(c->J.obj("team",true,"authenticated",true,"member",user.publicView(),
            "settings",one(c,"SELECT workspace,separate,revision FROM team_settings WHERE singleton=1")));
    }
    public void admin(){
        if(!active()||TeamAccess.current()==null)throw reauthenticate();
        TeamAccess.require("manage",null,null);
    }
    public ObjectNode members(){
        admin();
        return db.read(c->{
            var out=J.arr();
            for(var row:all(c,"SELECT "+MEMBER_COLUMNS+" FROM team_members ORDER BY name,id")){
                var entry=(ObjectNode)row;
                entry.set("actions",Checks.decoded(row,"actions"));entry.set("resources",Checks.decoded(row,"resources"));
                entry.put("active",row.path("active").asBoolean());out.add(entry);
            }
            return J.obj("items",out,"actions",new TreeSet<>(TeamAccess.ACTIONS),"kinds",new TreeSet<>(TeamAccess.KINDS));
        });
    }
    public ObjectNode changeMember(String id,JsonNode body){
        admin();
        boolean add=id==null;
        var actions=new TreeSet<String>();
        var grants=J.obj();
        if(!body.path("actions").isArray()||!body.path("resources").isObject()||!body.path("active").isBoolean())
            throw ApiError.invalid("需要明确成员权限、资源范围和状态。");
        for(var a:body.path("actions")){
            if(!TeamAccess.ACTIONS.contains(a.asText()))throw ApiError.invalid("权限标识无效。");
            actions.add(a.asText());
        }
        for(var pair:body.path("resources").properties()){
            if(!TeamAccess.KINDS.contains(pair.getKey())||!pair.getValue().isArray())throw ApiError.invalid("资源范围无效。");
            var ids=new TreeSet<String>();
            for(var key:pair.getValue()){
                if(key.asText().equals("*"))ids.add("*");
                else if("models".equals(pair.getKey())&&key.asText().matches("[a-zA-Z0-9._:/-]{1,180}"))ids.add(key.asText());
                else ids.add(Checks.uuid(key.asText()));
            }
            grants.set(pair.getKey(),J.tree(ids));
        }
        String name=Checks.name(body.path("name"));
        String key=add?UUID.randomUUID().toString():Checks.uuid(id);
        boolean enabled=body.path("active").asBoolean(),rotate=add||body.path("rotate").asBoolean();
        if(key.equals(TeamAccess.actor())&&(!enabled||!actions.contains("manage")))
            throw ApiError.invalid("不能撤销自己当前的管理身份。请由另一位管理员操作。");
        String secret=rotate?token():null;
        return db.tx(c->{
            var old=one(c,"SELECT "+MEMBER_COLUMNS+" FROM team_members WHERE id=?",key);
            if(!add&&(old==null||old.path("revision").asLong()!=Checks.positive(body.path("revision"))))
                throw conflict(old);
            if(add)exec(c,"INSERT INTO team_members(id,name,secret_hash,actions,resources,active,revision) VALUES(?,?,?,?,?,?,1)",
                key,name,J.hashText(secret),J.json(actions),grants,enabled?1:0);
            else exec(c,"UPDATE team_members SET name=?,actions=?,resources=?,active=?,revision=revision+1,secret_hash=coalesce(?,secret_hash) WHERE id=?",
                name,J.json(actions),grants,enabled?1:0,rotate?J.hashText(secret):null,key);
            log(c,TeamAccess.actor(),!enabled?"revoke":add?"invite":rotate?"rotate":"grant",key,body.path("reason").asText("设置成员权限"),200);
            var result=J.obj("id",key,"revision",add?1:old.path("revision").asLong()+1);
            if(rotate)result.put("accessKey",secret);
            return result;
        });
    }
    public ObjectNode policy(JsonNode data){
        admin();
        if(!data.path("separate").isBoolean())throw ApiError.invalid("请明确是否分离申请与审批。");
        return db.tx(c->{
            var old=one(c,"SELECT revision,separate FROM team_settings WHERE singleton=1");
            if(old.path("revision").asLong()!=Checks.positive(data.path("revision")))throw conflict(old);
            exec(c,"UPDATE team_settings SET separate=?,revision=revision+1 WHERE singleton=1",data.path("separate").asBoolean()?1:0);
            log(c,TeamAccess.actor(),"separation",workspace,data.path("reason").asText("调整新申请的审核要求"),200);
            return one(c,"SELECT revision,separate FROM team_settings WHERE singleton=1");
        });
    }
}
