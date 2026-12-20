package local.modelui.access;

import jakarta.servlet.Filter;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletRequest;
import jakarta.servlet.ServletResponse;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.core.WorkflowDefaults;

/** 所有 HTTP 入口共用同一身份。外部签名只在 QualityAccess 完成验签后生效。 */
public final class TeamBoundary implements Filter {
    private final TeamService team;
    public TeamBoundary(TeamService team){this.team=team;}
    @Override public void doFilter(ServletRequest req,ServletResponse res,FilterChain chain)throws IOException,ServletException{

        var r=(HttpServletRequest)req;
        var w=(HttpServletResponse)res;
        String path=r.getRequestURI().substring(ServerSettings.PREFIX.length());
        boolean write=!Set.of("GET","HEAD").contains(r.getMethod());
        boolean login=path.equals("/team/session");
        if(team.db.recovering()){
            w.setStatus(503);w.setHeader("Retry-After","1");w.setContentType("application/json;charset=UTF-8");
            w.getWriter().write(J.json(J.obj("status","starting","readReady",false,"writeReady",false,
                    "error",J.obj("code","SERVICE_STARTING","message","正在恢复运行状态，请稍后重试。"))));
            return;
        }
        if(team.db.draining()&&!path.equals("/health")&&!path.equals("/operations")){
            w.setStatus(503);w.setHeader("Retry-After","30");w.setContentType("application/json;charset=UTF-8");
            var error=team.db.engine().equals("mysql")
                ?J.obj("code","MYSQL_FENCE_LOST","message","写入权已失效。已暂停受理和派发，请核对原请求状态。")
                :J.obj("code","SOURCE_MAINTENANCE","message","正在迁移，未受理请求。请在恢复后按原业务编号重试。");
            w.getWriter().write(J.json(J.obj("error",error)));return;
        }
        if(team.db.verifying()&&write&&!login){
            String reason=path.equals("/agents/template")?"当前为只读核验，不能初始化公共模板。可从工作流管理查看已有模板。":
                    path.startsWith("/knowledge-bases/")&&path.endsWith("/search")?"当前为只读核验，暂停试检索和补齐知识向量。":
                    "当前实例仅供只读核验。";
            w.setStatus(503);w.setContentType("application/json;charset=UTF-8");
            w.getWriter().write(J.json(J.obj("error",J.obj("code","DATABASE_READ_ONLY","message",reason))));return;
        }
        if(!team.active()){chain.doFilter(req,res);return;}
        boolean trusted=write&&path.startsWith("/quality/")&&r.getHeader("X-Quality-Source")!=null;
        TeamAccess.Principal u=null;
        String code="";
        try{
            if(path.contains(";")||path.contains("//")||path.contains("..")||path.contains("\\")||path.contains("%"))throw TeamAccess.denied();
            u=team.authenticate(r);
            if(path.equals("/health")&&u==null){
                w.setContentType("application/json;charset=UTF-8");
                boolean ready;
                try{ready=team.db.ready();}catch(ApiError e){ready=false;}
                w.setStatus(ready?200:503);
                w.getWriter().write(J.json(J.obj("status",ready?"protected":"unavailable","readReady",ready,"writeReady",ready&&!team.db.verifying()&&!team.db.draining(),"capabilities",J.obj("team",true))));
                return;
            }
            if(u==null&&!login&&!trusted)throw TeamService.reauthenticate();
            if(u!=null){
                TeamAccess.bind(u);
                if(!login&&!path.startsWith("/quality/"))check(path,write);
            }
            chain.doFilter(req,res);
        }catch(ApiError denied){
            code=denied.code;
            w.setStatus(denied.status);w.setContentType("application/json;charset=UTF-8");
            w.getWriter().write(J.json(J.obj("error",denied.data())));
        }finally{
            TeamAccess.clear();
            // 已在业务事务内记录的成功操作不再追加重复的 HTTP 项。失败仍需单独记账。
            boolean audited=path.startsWith("/quality/")||path.startsWith("/team/")
                    ||path.startsWith("/overview/waiting/")&&path.endsWith("/owner");
            if(!team.db.verifying()&&!team.db.draining()&&!login&&(w.getStatus()>=400||write&&!audited)){
                String actor=u!=null?u.id():r.getAttribute(TeamService.SESSION_OWNER) instanceof String id?id:"unknown";
                String target=path.matches("/[a-zA-Z0-9_./-]{1,290}")?path:"unresolved";
                String why=code.isBlank()?(w.getStatus()>=400?"请求未完成":"请求已完成"):code;
                team.db.tx(c->{TeamService.log(c,actor,r.getMethod(),target,why,w.getStatus());return null;});
            }
        }
    }
    private void check(String path,boolean write){
        String[] part=path.substring(1).split("/");
        String key=part.length>1?part[1]:"";
        String action=write?"edit":"view";
        switch(part[0]){
            case "team","health","model-capabilities" -> {return;}
            case "operations" -> TeamAccess.require("manage",null,null);
            case "model-settings" -> TeamAccess.require("manage","models",null);
            case "overview","node-logs" -> TeamAccess.require("view",null,null);
            case "resource-impact" -> {
                if(part.length<3||!TeamAccess.KINDS.contains(key))throw TeamAccess.denied();
                if(key.equals("models")&&part.length!=4)throw TeamAccess.denied();
                TeamAccess.require(write?"debug":"view",key,key.equals("models")?part[2]+"/"+part[3]:part[2]);
            }
            case "catalog" -> {
                if(!TeamAccess.KINDS.contains(key))throw TeamAccess.denied();
                if(!write||path.endsWith("/assign")||path.contains("/items/"))
                    TeamAccess.require(action,null,null);
                else TeamAccess.require("edit",key,null);
            }
            case "template-check" -> TeamAccess.require(write&&part.length>1?"debug":"view",null,null);
            case "canvas" -> TeamAccess.require("debug",null,null);
            case "runs","request-logs" -> {
                if(key.isEmpty())TeamAccess.require(write?"debug":"view",null,null);
                else{
                    String run=key;
                    TeamAccess.require(write?"debug":"view",null,null);
                    team.db.read(c->{TeamEvidence.checkRun(c,run,write?"debug":"view");return null;});
                }
            }
            case "agents","workflows","knowledge-bases","functions","http-apis","mcp" -> {
                String kind=switch(part[0]){
                    case "knowledge-bases"->"knowledge";
                    case "http-apis"->"apis";
                    default->part[0];
                };
                if(part[0].equals("mcp"))key=part.length>2?part[2]:"";
                if(key.equals("runtime")&&part[0].equals("functions")){TeamAccess.require("view",null,null);return;}
                if(key.equals("template")&&part[0].equals("agents")){
                    TeamAccess.require("view","workflows",WorkflowDefaults.AGENT_TEMPLATE);return;
                }
                if(write&&(path.matches(".*/(debug|test|search|discover|generate)")||path.contains("/sessions")))action="debug";
                if(kind.equals("functions")&&key.equals("test")){TeamAccess.require("debug",null,null);return;}
                if(key.isEmpty()||Set.of("test","generate","preview").contains(key)){
                    if(write)TeamAccess.require(action,kind,null);
                    else TeamAccess.require(action,null,null);
                }else{
                    TeamAccess.require(action,kind,key);
                    String object=key;
                    if(kind.equals("agents")&&part.length>2&&part[2].equals("sessions"))
                        team.db.read(c->{
                            TeamEvidence.checkAgent(c,object,false);
                            if(part.length>3)TeamEvidence.checkSession(c,part[3]);
                            return null;
                        });
                }
            }
            default -> throw TeamAccess.denied();
        }
    }
}
