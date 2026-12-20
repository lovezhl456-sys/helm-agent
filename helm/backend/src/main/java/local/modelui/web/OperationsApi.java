package local.modelui.web;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.List;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.ServerSettings;
import local.modelui.execution.Engine;
import local.modelui.integration.function.FunctionsRuntime;
import local.modelui.integration.model.Providers;
import local.modelui.knowledge.Knowledge;
import local.modelui.persistence.Db;
import local.modelui.quality.QualityAccess;
import local.modelui.quality.data.QualityPopulation;
import local.modelui.web.protocol.ApiSupport;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 运维读面不触发模型、工具、向量补算和业务写入。团队模式只有管理员能查看工作区汇总。 */
@RestController
@RequestMapping(ServerSettings.PREFIX+"/operations")
final class OperationsApi {
    private final Db db;
    private final Engine engine;
    private final Providers providers;
    private final Knowledge knowledge;

    OperationsApi(Db db,Engine engine,Providers providers,Knowledge knowledge){
        this.db=db;this.engine=engine;this.providers=providers;this.knowledge=knowledge;
    }
    @ExceptionHandler(ApiError.class) ResponseEntity<byte[]> error(ApiError e){return ApiSupport.json(e.status,J.obj("error",e.data()));}

    private ObjectNode metrics(Connection c)throws SQLException{
        TeamAccess.checkRevision(c,TeamAccess.current());
        var capacity=engine.capacitySnapshot(c);
        if(TeamAccess.current()!=null){
            // 管理成员权限不自动授予查看具体 Agent 或请求的权限。
            for(String key:List.of("online","debug")){
                var lane=(ObjectNode)capacity.path(key);
                lane.remove(List.of("agents","overdueRuns"));
                if(lane.get("lastRejected") instanceof ObjectNode last)last.remove("agentId");
            }
        }
        var deps=Db.one(c,"""
            SELECT (SELECT count(*) FROM mcp_servers) AS mcpServers,
                   (SELECT count(*) FROM http_asset_heads WHERE archived=0) AS activeApis,
                   (SELECT count(*) FROM quality_experiments WHERE state='active') AS activeExperiments
            """);
        if(TeamAccess.current()==null&&deps.path("activeExperiments").asInt()==1){
            // 仅单人模式返回明确的跳转目标，避免把工作区汇总权限扩大到某个 Agent。
            deps.set("experiment",Db.one(c,"SELECT agent_id AS agentId,id AS experimentId FROM quality_experiments WHERE state='active' LIMIT 1"));
        }
        long from=Db.now()-86_400_000L;
        var lastDay=Db.one(c,"""
            SELECT COUNT(*) AS accepted,COUNT(CASE WHEN status='failed' THEN 1 END) AS failed,
                   COUNT(CASE WHEN status='cancelled' THEN 1 END) AS cancelled
            FROM runs WHERE created_ms>=?
            """,from);
        lastDay.set("unknownModels",Db.one(c,"""
            SELECT count(*) AS n FROM runs r JOIN model_calls m ON m.run_id=r.id
            WHERE r.created_ms>=? AND m.status='unknown'
            """,from).get("n"));
        var receipts=Db.one(c,"""
            SELECT (SELECT count(*) FROM quality_calls WHERE state='unknown' AND created_ms>=?) AS unknownCalls,
                   (SELECT count(*) FROM quality_outcomes WHERE state IN ('unknown','conflict') AND updated_ms>=?) AS unconfirmedOutcomes,
                   (SELECT count(*) FROM quality_exposures x WHERE created_ms>=? AND parent_id IS NOT NULL
                      AND json_extract(doc,'$.arm') IN ('A','B')
                      AND coalesce(json_extract(doc,'$.monitoringOnly'),0)=0
                      AND coalesce(json_extract(doc,'$.reason'),'')<>'promoted' AND %s) AS exposures
            """.formatted(QualityPopulation.exposures("x")),from,from,from);
        lastDay.setAll(receipts);
        lastDay.setAll(Db.one(c,"""
            SELECT COUNT(*) AS onlineAccepted,
                   COUNT(CASE WHEN json_extract(doc,'$.trafficPurpose')='acceptance' THEN 1 END) AS acceptance,
                   COUNT(CASE WHEN json_extract(doc,'$.trafficPurpose')='shadow' THEN 1 END) AS shadow,
                   COUNT(CASE WHEN json_extract(doc,'$.trafficPurpose')='business' THEN 1 END) AS business
              FROM quality_requests WHERE coalesce(json_extract(doc,'$.acceptedMs'),created_ms)>=? AND json_extract(doc,'$.trafficSource')='online'
            """,from));
        lastDay.put("decisionPurpose",QualityPopulation.PURPOSE)
            .put("unspecified",lastDay.path("onlineAccepted").asLong()-lastDay.path("business").asLong()
                -lastDay.path("acceptance").asLong()-lastDay.path("shadow").asLong());
        lastDay.put("fromMs",from);
        return J.obj("asOfMs",Db.now(),"capacity",capacity,"database",db.storeStatus(),"lastDay",lastDay,"dependencies",deps);
    }

    @GetMapping ResponseEntity<byte[]> snapshot(){
        TeamAccess.require("manage",null,null);
        var result=db.read(this::metrics);
        var deps=(ObjectNode)result.get("dependencies");
        var model=providers.health();
        int configured=0;
        for(var m:model.path("models"))if(m.path("configured").asBoolean())configured++;
        deps.put("configuredModels",configured).put("modelConfigError",model.hasNonNull("modelConfigError"));
        deps.put("functionReady",FunctionsRuntime.environment().path("available").asBoolean());
        deps.set("inputSources",J.tree(QualityAccess.inputSourceCount()));
        result.set("retrieval",knowledge.runtimeStatus());
        return ApiSupport.ok(result);
    }
}
