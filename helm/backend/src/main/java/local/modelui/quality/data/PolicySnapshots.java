package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.J;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.QualityData.doc;
import static local.modelui.quality.data.QualityData.text;

/** 历史巡检以发生时间选择标准，回归可以明确指定目标版本。读策略不触发生成或审批。 */
public final class PolicySnapshots {
    private PolicySnapshots() {}

    public static ObjectNode get(Connection c,String a)throws SQLException{
        var policy=QualityStore.get(c,"policies",a);
        if(policy!=null)return policy;
        return defaults(a);
    }
    private static ObjectNode defaults(String a){
        return J.obj("id",a,"agentId",a,"revision",0,"status","active","repairMode","confirm",
                "inspection",J.obj("idleSec",900,"sampleBps",0,"riskKeywords",J.arr("投诉","转人工","重复扣款")),
                "riskRules",J.arr(),"gates",J.arr(),"outcomeMappings",J.arr(),"stageDefaults",J.arr(),"replayTargets",J.arr());
    }
    public static ObjectNode atTime(Connection c,String a,long at)throws SQLException {
        var snapshot=doc(Db.one(c,"SELECT doc FROM quality_policy_history WHERE agent_id=? AND created_ms<=? ORDER BY created_ms DESC,rowid DESC LIMIT 1",a,at));
        if(snapshot==null)return defaults(a);
        return (ObjectNode)snapshot.path("policy");
    }
    public static ObjectNode standard(Connection c,String a,String version)throws SQLException{
        if(version==null||version.isBlank())return active(c,a,Db.now());
        return doc(Db.one(c,"SELECT doc FROM quality_standards WHERE agent_id=? AND state='published' AND json_extract(doc,'$.standardVersion')=?",a,version));
    }
    public static ObjectNode active(Connection c,String a,long at)throws SQLException{
        return doc(Db.one(c,"SELECT doc FROM quality_standards WHERE agent_id=? AND state='published' AND json_extract(doc,'$.effectiveMs')<=? ORDER BY json_extract(doc,'$.effectiveMs') DESC LIMIT 1",a,at));
    }

    public static boolean hasItem(JsonNode standard,String itemId){
        for(JsonNode item:standard.path("items"))if(text(item,"itemId").equals(itemId))return true;
        return false;
    }
}
