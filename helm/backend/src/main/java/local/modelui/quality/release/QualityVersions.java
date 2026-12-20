package local.modelui.quality.release;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;
import local.modelui.quality.data.PolicySnapshots;
import local.modelui.quality.data.QualityPromotion;
import local.modelui.quality.data.RecoveryData;
import local.modelui.quality.runtime.QualityRuntime;

import static local.modelui.quality.data.QualityData.agent;
import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.required;
import static local.modelui.quality.data.QualityData.text;

/** 同一只读事务内核对目录、运行中的实验与审批时冻结的证据。响应只按白名单投影。 */
public final class QualityVersions {
    private static final int HISTORY=12;
    private static final Set<String> SOURCES=Set.of("initial","draft","repair","restore");
    private static final String KIND="""
        CASE WHEN json_extract(r.doc,'$.sourceKind') IN ('draft','repair','restore','initial')
                THEN json_extract(r.doc,'$.sourceKind')
             WHEN json_extract(r.doc,'$.restoreFromReleaseId') IS NOT NULL THEN 'restore'
             WHEN r.parent_id IS NULL AND r.state='verified' THEN 'initial' ELSE 'repair' END
        """;
    private final Connection c;
    private final String agent,selected,stable,previous;
    private final boolean detail,limited;
    private final ObjectNode out,binding;
    private final Map<String,ObjectNode> versions=new LinkedHashMap<>(),releases=new HashMap<>();
    private final Map<String,ObjectNode> experiments=new LinkedHashMap<>(),candidates=new HashMap<>();
    private final List<Batch> batches=new ArrayList<>();
    private record Batch(ObjectNode row,ObjectNode gate){}
    private ObjectNode occupying;

    public static ObjectNode read(Connection c,QualityRuntime q,ObjectNode body)throws SQLException{
        TeamAccess.checkRevision(c,TeamAccess.current());
        return new QualityVersions(c,body).page(q,body);
    }
    private QualityVersions(Connection c,ObjectNode b)throws SQLException{
        this.c=c;
        agent=agent(c,b);
        TeamAccess.require("view","agents",agent);
        limited=TeamAccess.current()!=null&&TeamAccess.KINDS.stream().anyMatch(k->TeamAccess.visibleIds(k)!=null);
        detail=b.has("releaseId");
        selected=detail?Checks.uuid(required(b,"releaseId")):"";
        binding=doc(Db.one(c,"SELECT doc FROM quality_bindings WHERE agent_id=? AND id=?",agent,agent));
        stable=binding==null?"":text(binding,"stableReleaseId");
        var promoted=binding==null?null:QualityPromotion.stable(c,binding);
        previous=promoted==null?"":text(promoted,"baselineReleaseId");
        out=J.obj("agentId",agent,"stableReleaseId",stable.isBlank()?null:stable,
                "previousStableReleaseId",previous.isBlank()?null:previous);
    }
    private ObjectNode page(QualityRuntime q,ObjectNode b)throws SQLException{
        selectPage(b);
        candidates();
        history();
        var review=evidence();
        for(var batch:batches)showBatch(batch,review);
        showExperiments();
        if(detail){
            var release=releases.get(selected);
            if(release==null)throw missing();
            out.set("version",versions.get(selected));
            manifest(release);
            QualityVersionActions.decorate(c,q,b,out,release);
        }else out.set("items",J.tree(versions.values()));
        return out;
    }
    private static ApiError missing(){return new ApiError(404,"RELEASE_NOT_FOUND","找不到该 Agent 的发布版本。");}
    private static ObjectNode fields(JsonNode src,String...keys){
        var result=J.obj();
        for(String k:keys)if(src.hasNonNull(k)&&src.get(k).isValueNode())result.set(k,src.get(k));
        return result;
    }
    private static String marks(int count){return String.join(",",Collections.nCopies(count,"?"));}
    private static ApiError cursorError(){return ApiError.invalid("版本游标无效或筛选条件已改变，请从第一页重新查询。");}
    private void selectPage(ObjectNode b)throws SQLException{
        int limit=12;
        if(b.has("limit")){
            String value=text(b,"limit");
            if(!value.matches("[1-9][0-9]?")||Integer.parseInt(value)>50)throw ApiError.invalid("每页数量应为 1 至 50。");
            limit=Integer.parseInt(value);
        }
        String term=text(b,"q").toLowerCase(Locale.ROOT),kind=text(b,"sourceKind"),cursor=text(b,"cursor");
        if(!term.matches("[0-9a-f-]{0,36}"))throw ApiError.invalid("请输入完整的版本编号或编号前缀。");
        if(!kind.isEmpty()&&!SOURCES.contains(kind))throw ApiError.invalid("未知的版本来源。");
        if(detail&&(!cursor.isBlank()||!kind.isEmpty()||!term.isEmpty()))throw ApiError.invalid("详情查询不能同时指定列表筛选。");
        var where=new SqlQuery(" FROM quality_releases r WHERE r.agent_id=?");
        where.bind(agent);
        if(detail)where.add(" AND r.id=?",selected);
        if(!term.isEmpty())where.add(term.length()==36?" AND r.id=?":" AND r.id LIKE ?",term.length()==36?term:term+"%");
        if(!kind.isEmpty())where.add(" AND ("+KIND+")=?",kind);
        String criteria=J.hash(J.arr(TeamAccess.scope(),agent,kind,term));
        if(!cursor.isEmpty()){
            if(cursor.length()>256)throw cursorError();
            try{
                String[] p=new String(Base64.getUrlDecoder().decode(cursor),StandardCharsets.UTF_8).split(":",2);
                if(p.length!=2||!criteria.equals(p[0]))throw cursorError();
                var args=new ArrayList<>(where.arguments());args.add(p[1]);
                var anchor=Db.one(c,"SELECT r.created_ms,r.rowid AS seq"+where.sql()+" AND r.id=?",args.toArray());
                if(anchor==null)throw cursorError();
                long at=anchor.path("created_ms").asLong();
                where.add(" AND (r.created_ms<? OR (r.created_ms=? AND r.rowid<?))",at,at,anchor.path("seq").asLong());
            }catch(IllegalArgumentException invalid){throw cursorError();}
        }
        where.add(" ORDER BY r.created_ms DESC,r.rowid DESC LIMIT ?",limit+1);
        var rows=Db.all(c,"""
            SELECT r.id AS releaseId,r.created_ms,(%s) AS sourceKind,
                   json_extract(r.doc,'$.workflowId') AS workflowId,
                   json_extract(r.doc,'$.manifestDigest') AS manifestDigest,
                   json_extract(r.doc,'$.templateRevision') AS templateRevision,
                   json_extract(r.doc,'$.workflowRevision') AS workflowRevision,
                   json_extract(r.doc,'$.agentRevision') AS agentRevision,
                   coalesce(json_extract(r.doc,'$.baseReleaseId'),r.parent_id) AS baseReleaseId,
                   json_extract(r.doc,'$.restoreFromReleaseId') AS restoreFromReleaseId
            """.formatted(KIND)+where.sql(),where.parameters());
        String last="";
        if(!detail)out.putNull("nextCursor");
        for(var r:rows){
            if(versions.size()==limit){
                out.put("nextCursor",Base64.getUrlEncoder().withoutPadding().encodeToString((criteria+":"+last).getBytes(StandardCharsets.UTF_8)));
                break;
            }
            String id=text(r,"releaseId");
            var v=fields(r,"releaseId","sourceKind","workflowId","manifestDigest","baseReleaseId","restoreFromReleaseId");
            for(String key:List.of("agentRevision","workflowRevision","templateRevision"))if(r.hasNonNull(key))v.put(key,r.get(key).asLong());
            v.put("createdAt",Db.stamp(r.path("created_ms").asLong())).put("stable",stable.equals(id)).put("previousStable",previous.equals(id));
            versions.put(id,v);last=id;
        }
        if(detail&&versions.isEmpty())throw missing();
    }

    // 旧发布物未必回填过 candidateId。反向查同一 Agent 的候选记录，拒绝跨基线或不唯一的关联。
    private void candidates()throws SQLException{
        if(versions.isEmpty())return;
        String release=Db.mysql(c)?"release_id":"json_extract(doc,'$.releaseId')";
        var args=new ArrayList<Object>();args.add(agent);args.addAll(versions.keySet());
        var duplicate=new HashSet<String>();
        for(var row:Db.all(c,"SELECT id AS candidateId,"+release+" AS releaseId,"
                +"json_extract(doc,'$.baseReleaseId') AS baseReleaseId,json_extract(doc,'$.repairId') AS repairId,"
                +"json_extract(doc,'$.restoreFromReleaseId') AS restoreFromReleaseId FROM quality_changes "
                +"WHERE agent_id=? AND "+release+" IN ("+marks(versions.size())+")",args.toArray())){
            String id=text(row,"releaseId");
            if(!text(versions.get(id),"baseReleaseId").equals(text(row,"baseReleaseId")))continue;
            if(candidates.put(id,(ObjectNode)row)!=null)duplicate.add(id);
        }
        duplicate.forEach(candidates::remove);
        candidates.forEach((id,r)->versions.get(id).setAll(fields(r,"candidateId","repairId","restoreFromReleaseId")));
    }

    // 先按当前页发布物求最近记录的主键，随后才取命中的批次与实验。长批次中的样本不会作为响应返回。
    private void history()throws SQLException{
        if(detail){
            out.putArray("batches");out.putArray("experiments");
            out.put("batchCount",0).put("experimentCount",0);
        }
        occupying=doc(Db.one(c,"SELECT doc FROM quality_experiments WHERE agent_id=? AND state IN ('created','active')",agent));
        if(versions.isEmpty())return;
        var args=new ArrayList<Object>();args.add(agent);args.addAll(versions.keySet());args.add(detail?HISTORY:1);
        for(boolean batch:List.of(true,false)){
            String table=batch?"quality_batches":"quality_experiments";
            String key=batch?"json_extract(t.doc,'$.releaseId')":Db.mysql(c)?"t.candidate_release_id":"json_extract(t.doc,'$.candidateReleaseId')";
            String sql="""
                WITH ranked AS (
                    SELECT t.id,COUNT(*) OVER(PARTITION BY %1$s) AS total,
                           ROW_NUMBER() OVER(PARTITION BY %1$s ORDER BY t.created_ms DESC,t.rowid DESC) AS pos
                    FROM %2$s t WHERE t.agent_id=? AND %1$s IN (%3$s)
                )
                SELECT t.doc,ranked.total%4$s FROM ranked JOIN %2$s t ON t.id=ranked.id %5$s
                WHERE ranked.pos<=? ORDER BY ranked.pos
                """.formatted(key,table,marks(versions.size()),batch?",g.doc AS gate":"",
                    batch?"LEFT JOIN quality_gates g ON g.parent_id=t.id AND g.agent_id=t.agent_id":"");
            for(var raw:Db.all(c,sql,args.toArray())){
                var row=doc((ObjectNode)raw);
                if(!agent.equals(text(row,"agentId")))throw missing();
                String id=text(row,batch?"releaseId":"candidateReleaseId");
                if(!versions.containsKey(id))throw missing();
                if(batch)batches.add(new Batch(row,raw.hasNonNull("gate")?(ObjectNode)J.parse(raw.get("gate").asText()):null));
                else experiments.put(text(row,"id"),row);
                if(detail){
                    long total=raw.path("total").asLong();
                    out.put(batch?"batchCount":"experimentCount",total);
                    if(total>HISTORY)out.set(batch?"batchFilter":"experimentFilter",J.obj(batch?"releaseId":"candidateReleaseId",selected));
                }
            }
        }
    }

    private QualityGates.Review evidence()throws SQLException{
        var ids=new LinkedHashSet<String>();
        if(detail)ids.add(selected);
        var checking=new LinkedHashSet<String>();
        for(var batch:batches)if(batch.gate!=null&&stable.equals(text(batch.row,"baselineReleaseId"))){
            ids.add(stable);ids.add(text(batch.row,"releaseId"));
            checking.add(text(batch.row,"id"));
        }
        var retain=new HashSet<>(ids);
        if(limited){
            ids.add(stable);ids.add(previous);
            for(var v:versions.values()){
                ids.add(text(v,"releaseId"));
                ids.add(text(v,"baseReleaseId"));
                ids.add(text(v,"restoreFromReleaseId"));
            }
            if(occupying!=null){
                ids.add(text(occupying,"candidateReleaseId"));
                ids.add(text(occupying,"baselineReleaseId"));
            }
        }
        ids.remove("");
        if(!ids.isEmpty()){
            var args=new ArrayList<Object>();args.add(agent);args.addAll(ids);
            try(var statement=Db.statement(c,"SELECT id,doc FROM quality_releases WHERE agent_id=? AND id IN ("+
                    marks(ids.size())+")",args.toArray());var rs=statement.executeQuery()){
                while(rs.next()){
                    String id=rs.getString(1);
                    var r=(ObjectNode)J.parse(rs.getString(2));
                    if(!agent.equals(text(r,"agentId"))||!id.equals(text(r,"releaseId")))throw missing();
                    TeamAccess.require("view","workflows",text(r,"workflowId"));
                    TeamAccess.graph(r.path("graph"));
                    TeamAccess.requireModels("view",r.path("profile"));
                    // 仅用于权限核对的关联图到此即可释放，不随整页长期保留。
                    if(retain.contains(id))releases.put(id,r);
                    ids.remove(id);
                }
            }
            if(limited&&!ids.isEmpty())throw missing();
        }
        if(checking.isEmpty())return null;
        var expired=new HashSet<String>();
        for(var row:Db.all(c,"SELECT DISTINCT parent_id FROM quality_cases WHERE parent_id IN ("+marks(checking.size())+
                ") AND json_extract(doc,'$.contentExpired') IS NOT NULL",checking.toArray()))expired.add(text(row,"parent_id"));
        return new QualityGates.Review(releases,expired,PolicySnapshots.standard(c,agent,null),PolicySnapshots.get(c,agent));
    }

    private void showBatch(Batch entry,QualityGates.Review review)throws SQLException{
        var row=entry.row;
        var v=versions.get(text(row,"releaseId"));
        var summary=fields(row,"batchId","status","acceptedCount","targetStandardVersion","createdAt","impactId");
        var gate=entry.gate;
        if(gate!=null&&agent.equals(text(gate,"agentId"))&&row.path("id").equals(gate.path("batchId"))){
            var g=fields(gate,"gateId","decision","reportDigest");
            String stale="";
            if(!stable.equals(text(row,"baselineReleaseId")))stale="稳定基线已变化，请用当前版本重新回归。";
            else if(!row.path("releaseId").equals(gate.path("releaseId"))||!row.path("gateId").equals(gate.path("gateId")))
                stale="报告与该批次的发布物不匹配。";
            else if(!row.hasNonNull("impactId")&&(!v.path("candidateId").equals(gate.path("candidateId"))
                    ||!v.path("baseReleaseId").equals(gate.path("baselineReleaseId"))))stale="候选绑定已失效。";
            else if(review==null)stale="缺少核验依据，请重新回归。";
            else stale=QualityGates.staleReason(c,gate,row,review);
            String reason=stale;
            if(reason.isEmpty()&&gate.hasNonNull("impactId"))reason="共享知识须统一发布，不能直接用于实验。";
            if(reason.isEmpty()&&!"pass".equals(text(gate,"decision")))reason="该批次未通过准入，请查看回归报告。";
            if(reason.isEmpty()&&text(gate,"reportDigest").isEmpty())reason="旧报告缺少摘要，请重新回归。";
            if(reason.isEmpty()&&occupying!=null)reason="该 Agent 已有待处理或生效中的实验。";
            g.put("stale",!stale.isEmpty()).put("eligible",reason.isEmpty());
            if(!stale.isEmpty())g.put("staleReason",stale);
            if(!reason.isEmpty())g.put("reason",reason);
            int covered=0;
            var changes=J.arr();
            for(var e:gate.path("changeCoverage")){
                if(e.path("covered").asBoolean())covered++;
                if(detail&&changes.size()<50)changes.add(fields(e,"objectKind","fieldPath","nodeId","edgeId","covered","configurationOnly"));
            }
            g.put("changeCount",gate.path("changeCoverage").size()).put("coverageCount",covered);
            if(detail)g.set("changeCoverage",changes);
            summary.set("gate",g);
        }
        if(!v.has("latestBatch"))v.set("latestBatch",summary);
        if(detail)out.withArray("batches").add(summary);
    }

    private void showExperiments()throws SQLException{
        var records=new LinkedHashMap<>(experiments);
        if(occupying!=null)records.put(text(occupying,"id"),occupying);
        if(records.isEmpty())return;
        var approvals=new HashMap<String,ArrayNode>();
        var args=new ArrayList<Object>();args.add(agent);args.addAll(records.keySet());
        String sql="""
            SELECT a.parent_id,a.doc,h.doc AS frozen,json_extract(s.doc,'$.targetBps') AS target
              FROM quality_approvals a
              LEFT JOIN quality_stages s ON s.agent_id=a.agent_id AND s.parent_id=a.parent_id
                AND s.id=json_extract(a.doc,'$.stageId')
              LEFT JOIN quality_reports h ON h.agent_id=a.agent_id AND h.parent_id=a.parent_id
                AND h.id=json_extract(a.doc,'$.reportId') AND h.state='frozen'
             WHERE a.agent_id=? AND a.parent_id IN (%s) %s ORDER BY a.created_ms DESC,a.rowid DESC
            """.formatted(marks(records.size()),detail?"":"AND a.state IN ('pending','approved')");
        try(var statement=Db.statement(c,sql,args.toArray());var rs=statement.executeQuery()){
            while(rs.next()){
                String id=rs.getString(1);
                var a=J.parse(rs.getString(2));
                if(!agent.equals(text(a,"agentId"))||!id.equals(text(a,"experimentId")))continue;
                var approved=approval(records.get(id),a,J.parse(rs.getString(3)),rs.getInt(4));
                approvals.computeIfAbsent(id,k->J.arr()).add(approved);
            }
        }
        for(var item:records.entrySet()){
            String id=item.getKey();
            var e=item.getValue();
            var view=fields(e,"experimentId","status","candidateId","candidateReleaseId","baselineReleaseId",
                    "gateId","currentStageId","createdAt","routingMode");
            boolean live=occupying!=null&&id.equals(text(occupying,"id"));
            if(!live||"created".equals(text(e,"status")))view.put("activeBps",0);
            else if(binding!=null&&id.equals(text(binding,"experimentId"))&&e.hasNonNull("currentStageId")
                    &&stable.equals(text(e,"baselineReleaseId")))view.set("activeBps",e.get("activeBps"));
            else view.putNull("activeBps");
            if(!live&&e.path("activeBps").asInt()>0)view.set("lastAppliedBps",e.get("activeBps"));
            var rows=approvals.getOrDefault(id,J.arr());
            for(var a:rows){
                if(a.path("approvalId").equals(e.path("pendingApprovalId"))
                        &&Set.of("pending","approved").contains(text(a,"status")))view.set("pendingApproval",a);
                if(!live&&!view.has("lastAppliedBps")&&"applied".equals(text(a,"status")))
                    view.set("lastAppliedBps",a.get("targetBps"));
            }
            if(live)out.set("occupying",view.deepCopy());
            if(!experiments.containsKey(id))continue;
            var v=versions.get(text(e,"candidateReleaseId"));
            if(!v.has("latestExperiment"))v.set("latestExperiment",view.deepCopy());
            if(detail){
                view.set("approvals",rows);
                out.withArray("experiments").add(view);
            }
        }
    }

    // 首档冻结离线准入，以后每档冻结当前阶段报告。只用审批绑定的 reportId，禁止以最新报告代替。
    private ObjectNode approval(JsonNode e,JsonNode a,JsonNode frozen,int target){
        var item=fields(a,"approvalId","stageId","fromBps","targetBps","status","createdAt","reportId","reportDigest");
        item.put("reportVerified",false);
        var report=frozen.path("report");
        String digest=text(a,"reportDigest");
        if(target<1||target>10000||a.path("targetBps").asInt()!=target||digest.isBlank()||!report.isObject()
                ||!agent.equals(text(frozen,"agentId"))||!agent.equals(text(report,"agentId"))
                ||!a.path("reportId").equals(frozen.path("reportId"))||!a.path("stageId").equals(frozen.path("targetStageId"))
                ||!a.path("experimentId").equals(frozen.path("parentId"))||!a.path("candidateId").equals(e.path("candidateId"))
                ||!a.path("baselineReleaseId").equals(e.path("baselineReleaseId"))
                ||!digest.equals(text(frozen,"reportDigest"))||!digest.equals(text(report,"reportDigest")))return item;
        boolean first=a.path("fromBps").asInt(-1)==0;
        var data=(ObjectNode)report.deepCopy();
        if(first){
            if(!e.path("gateId").equals(report.path("gateId"))||!digest.equals(text(e,"gateDigest"))
                    ||!e.path("candidateReleaseId").equals(report.path("releaseId"))
                    ||!e.path("candidateId").equals(report.path("candidateId"))||!e.path("baselineReleaseId").equals(report.path("baselineReleaseId")))return item;
            data.remove(List.of("createdAt","updatedAt","revision","reportDigest"));
            if(!digest.equals(RecoveryData.digest(data)))return item;
        }else{
            if(!e.path("id").equals(report.path("experimentId"))||!frozen.path("stageId").equals(report.path("stageId"))
                    ||!a.path("stageId").equals(report.path("nextStageId"))||!a.path("fromBps").equals(report.path("targetBps")))return item;
            data.remove(List.of("asOf","reportDigest","elapsedSec","monitoringCount","checks","items","pending","unknown","coverage","sampleUnit"));
            if(!digest.equals(J.hash(data)))return item;
        }
        var summary=fields(report,"decision","gateId","experimentId","stageId","targetStandardVersion");
        summary.put("kind",first?"gate":"stage").put("checkCount",report.path("checks").size());
        summary.set("targetStageId",frozen.get("targetStageId"));summary.set("createdAt",frozen.get("createdAt"));
        item.put("reportVerified",true).set("reportSummary",summary);
        return item;
    }

    private void manifest(JsonNode release){
        var raw=release.path("manifest");
        var manifest=fields(raw,"workflowId","workflowRevision","agentRevision","templateRevision","graphDigest","profileDigest","configDigest");
        var sources=manifest.putObject("sources");
        raw.path("sources").properties().forEach(e->sources.set(e.getKey(),fields(e.getValue(),"workflowId","revision","nodeId")));
        var dependencies=J.arr();
        for(var item:release.hasNonNull("dependencies")?release.path("dependencies"):raw.path("dependencies"))
            dependencies.add(fields(item,"objectKind","resourceId","revision"));
        manifest.set("dependencies",dependencies);
        out.set("manifest",manifest);
        out.set("dependencies",dependencies);
    }
}
