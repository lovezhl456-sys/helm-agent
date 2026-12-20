package local.modelui.quality.references;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.Checks;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.quality.data.QualityPromotion;

import static local.modelui.quality.data.RecoveryData.digest;
import static local.modelui.quality.data.RecoveryData.required;

/** 共享知识的线上引用与版本证据。查询只使用调用方的连接，不创建变更或发布任务。 */
public final class KnowledgeReferences {
    private KnowledgeReferences() {}

    public static boolean uses(JsonNode config, String library) {
        if (library.isBlank()) return false;
        if (library.equals(config.path("libraryId").asText())) return true;
        for (var id : config.path("libraries")) {
            if (library.equals(id.asText())) return true;
        }
        return false;
    }

    /** 在原有顺序后补入可回滚版本。路径和发布物顺序参与影响摘要。 */
    public static ArrayNode references(Connection c, String library) throws SQLException {
        ArrayNode serving = servingReleases(c);
        appendRollbackReleases(c, serving);
        ArrayNode refs = J.arr();
        for (var row : serving) {
            JsonNode release = Checks.decoded(row, "doc");
            ArrayNode paths = paths(release, library);
            if (paths.isEmpty()) continue;
            var ref = J.obj("agentId", release.get("agentId"), "name", release.path("config").get("name"),
                    "releaseId", release.get("releaseId"), "paths", paths);
            if (row.hasNonNull("live_experiment")) {
                ref.set("experimentId", row.get("live_experiment"));
                ref.set("experimentStatus", row.get("experiment_state"));
            }
            refs.add(ref);
        }
        return refs;
    }

    // 部分放量时 A、B 都在服务。全量晋升后还需要保护能够立即回滚的基线。
    private static ArrayNode servingReleases(Connection c) throws SQLException {
        return Db.all(c, """
            WITH serving(agent_id,release_id) AS (
              SELECT agent_id,json_extract(doc,'$.stableReleaseId') FROM quality_bindings
              UNION
              SELECT b.agent_id, CASE e.state
                WHEN 'active' THEN json_extract(e.doc,'$.candidateReleaseId')
                WHEN 'completed' THEN json_extract(e.doc,'$.baselineReleaseId') END
              FROM quality_bindings b JOIN quality_experiments e
                ON e.id=json_extract(b.doc,'$.experimentId') AND e.agent_id=b.agent_id
              WHERE e.state IN ('active','completed')
            )
            SELECT r.doc,r.id AS release_id,e.id AS live_experiment,e.state AS experiment_state FROM serving s JOIN quality_releases r
              ON r.agent_id=s.agent_id AND r.id=s.release_id
              JOIN quality_bindings b ON b.agent_id=s.agent_id
              LEFT JOIN quality_experiments e ON e.id=json_extract(b.doc,'$.experimentId')
                AND e.agent_id=s.agent_id AND e.state IN ('active','completed')
              ORDER BY r.agent_id,r.id
            """);
    }

    // 共享知识不随 Agent 退流而撤销。仅沿实际生效的晋升链补齐回退版本，排除普通历史草稿。
    private static void appendRollbackReleases(Connection c, ArrayNode serving) throws SQLException {
        Set<String> included = new HashSet<>();
        for (var row : serving) included.add(row.path("release_id").asText());
        for (var binding : Db.all(c, """
                SELECT b.doc FROM quality_bindings b
                 WHERE EXISTS(SELECT 1 FROM quality_experiments e WHERE e.agent_id=b.agent_id
                       AND e.state='completed' AND json_extract(e.doc,'$.candidateReleaseId')=json_extract(b.doc,'$.stableReleaseId'))
                 ORDER BY b.agent_id
                """)) {
            var promotion = QualityPromotion.stable(c, Checks.decoded(binding, "doc"));
            Set<String> visited = new HashSet<>();
            while (promotion != null && visited.add(required(promotion, "id"))) {
                String fallback = required(promotion, "baselineReleaseId");
                if (included.add(fallback)) {
                    var entry = Db.one(c, "SELECT doc FROM quality_releases WHERE id=? AND agent_id=?",
                            fallback, required(promotion, "agentId"));
                    entry.set("live_experiment", promotion.get("id"));
                    entry.set("experiment_state", promotion.get("status"));
                    serving.add(entry);
                }
                promotion = QualityPromotion.baseline(c, promotion);
            }
        }
    }

    // 子流程可能在主图中展开多次。按节点实例保留每条引用路径，不能按工作流 ID 合并。
    private static ArrayNode paths(JsonNode release, String library) {
        var paths = J.arr();
        for (var node : release.path("graph").path("nodes")) {
            var config = node.path("config");
            if (!uses(config, library)) continue;
            boolean direct = !config.has("origin");
            String flow = config.path("origin").path("workflowId").asText(release.path("workflowId").asText());
            paths.add(J.obj("nodeId", node.get("id"), "nodePath", J.arr(node.get("id")),
                    "workflowId", flow, "origin", config.get("origin"), "direct", direct,
                    "referenceType", direct ? "direct" : "indirect", "query", config.get("query"),
                    "topK", config.get("topK"), "contentTags", config.get("contentTags")));
        }
        return paths;
    }

    /** 展示明细须同时具备所有相关 Agent 和工作流的查看权限。 */
    public static boolean visible(JsonNode refs) {
        for (var ref : refs) {
            if (!TeamAccess.allowed("view", "agents", ref.path("agentId").asText())) return false;
            for (var path : ref.path("paths")) {
                if (!TeamAccess.allowed("view", "workflows", path.path("workflowId").asText())) return false;
            }
        }
        return true;
    }

    /** 已有线上引用时，阻止在知识库内直接改写内容。受限成员不能从错误详情获取引用关系。 */
    public static void guard(Connection c, String library) throws SQLException {
        var refs = references(c, library);
        if (refs.isEmpty()) return;
        if (!visible(refs)) {
            throw new ApiError(409, "KNOWLEDGE_REVIEW_REQUIRED", "该库存在受限引用，请由可查看全部引用的成员核对并提交共享变更。");
        }
        throw new ApiError(409, "KNOWLEDGE_REVIEW_REQUIRED", "知识库已被线上 Agent 引用，请在质量工作台完成影响回归后统一发布。")
                .detail("agentId", refs.path(0).path("agentId")).detail("libraryId", J.tree(library)).detail("references", refs);
    }

    public static ArrayNode switches(Connection c, String experimentId) throws SQLException {
        String member = Db.mysql(c) ? "JSON_CONTAINS(doc,JSON_QUOTE(?),'$.affectedExperimentIds')"
                : "EXISTS (SELECT 1 FROM json_each(doc,'$.affectedExperimentIds') WHERE value=?)";
        var out = J.arr();
        for (var row : Db.all(c, "SELECT doc FROM quality_knowledge_changes WHERE state='published' AND " + member
                + " ORDER BY json_extract(doc,'$.publishedMs'),rowid", experimentId)) {
            var change = Checks.decoded(row, "doc");
            var entry = out.addObject();
            for (String key : List.of("knowledgeChangeId", "libraryId", "fromRevision", "toRevision", "publishedAt", "publishedMs")) {
                entry.set(key, change.get(key));
            }
        }
        return out;
    }

    public static String librariesDigest(Connection c, JsonNode... graphs) throws SQLException {
        Set<String> libraries = new TreeSet<>();
        for (var graph : graphs) {
            for (var node : graph.path("nodes")) {
                var config = node.path("config");
                if (config.hasNonNull("libraryId")) libraries.add(config.path("libraryId").asText());
                for (var id : config.path("libraries")) libraries.add(id.asText());
            }
        }
        var entries = J.arr();
        for (String id : libraries) {
            entries.add(Db.one(c, "SELECT id,revision FROM kb_libraries WHERE id=?", id));
        }
        return digest(entries);
    }
}
