package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Set;
import local.modelui.core.J;
import local.modelui.persistence.Db;

import static local.modelui.quality.data.QualityData.text;

/** 业务、验收、影子和未标注各自计数。模拟判定只能在独立测试服务显式开启。 */
public final class QualityPopulation {
    public static final boolean SIMULATION=Db.probes()&&"1".equals(System.getenv("MODEL_UI_TEST_DECISIONS"));
    public static final String PURPOSE=SIMULATION?"acceptance":"business";

    public static String purpose(JsonNode config){
        String value=text(config,"trafficPurpose");
        if("shadow".equals(value)||"unspecified".equals(value))return value;
        if(Db.probes())return "acceptance";
        return Set.of("business","acceptance").contains(value)?value:"unspecified";
    }
    public static boolean eligible(JsonNode request){
        return "online".equals(text(request,"trafficSource"))&&PURPOSE.equals(text(request,"trafficPurpose"));
    }
    /** 允许非业务历史用于排错，不让它替代业务证据进入新审批。共享知识的显式补充题另记。 */
    public static boolean reportable(JsonNode batch,ObjectNode gate){
        var counts=J.obj("business",0,"acceptance",0,"shadow",0,"unspecified",0,"supplemental",0);
        boolean reportable=batch.path("acceptedCount").asInt()>0
                &&batch.path("cases").size()==batch.path("acceptedCount").asInt();
        for(var entry:batch.path("cases")){
            String purpose=text(entry,"trafficPurpose"),ref=text(entry,"sampleRef"),run=text(entry,"originalRunId");
            if(run.isEmpty()&&!ref.isEmpty()&&batch.hasNonNull("impactId")
                    &&batch.path("knowledgePreview").path("knowledgeQuestions").hasNonNull(ref))purpose="supplemental";
            else{
                if(run.isEmpty()||!ref.isEmpty()||!Set.of("business","shadow","acceptance").contains(purpose))purpose="unspecified";
                if(!PURPOSE.equals(purpose))reportable=false;
            }
            counts.put(purpose,counts.path(purpose).asInt()+1);
        }
        gate.put("decisionPurpose",PURPOSE).set("sourceCounts",counts);
        return reportable;
    }
    /** 旧报告缺少来源声明时，核对冻结样本、两侧执行记录与原请求。不得根据当前渠道配置补写历史。 */
    public static boolean verifiedLegacy(Connection c,JsonNode batch)throws SQLException{
        var expected=new HashMap<String,String>();
        String agent=text(batch,"agentId");
        for(var record:batch.path("cases")){
            String key=text(record,"caseId"),run=text(record,"originalRunId"),ref=text(record,"sampleRef");
            if(key.isEmpty()||run.isEmpty()==ref.isEmpty())return false;
            if(!run.isEmpty()&&record.hasNonNull("trafficPurpose")&&!PURPOSE.equals(text(record,"trafficPurpose")))return false;
            if(!ref.isEmpty()&&(!batch.hasNonNull("impactId")
                    ||!batch.path("knowledgePreview").path("knowledgeQuestions").hasNonNull(ref)))return false;
            if(expected.put(key,run.isEmpty()?"sample/"+ref:"run/"+run)!=null)return false;
        }
        if(expected.isEmpty()||expected.size()!=batch.path("acceptedCount").asInt())return false;
        var left=new HashSet<String>();var right=new HashSet<String>();
        var sql="""
            SELECT json_extract(s.doc,'$.caseId') AS case_key,json_extract(s.doc,'$.side') AS side_name,
                   json_extract(s.doc,'$.originalRunId') AS original_id,json_extract(s.doc,'$.sampleRef') AS sample_ref,
                   r.id AS eligible_id
              FROM quality_cases s LEFT JOIN quality_requests r ON r.agent_id=s.agent_id
               AND r.id=json_extract(s.doc,'$.originalRunId') AND %s
             WHERE s.parent_id=? AND s.agent_id=? AND s.state='completed'
            """.formatted(requests("r"));
        for(var row:Db.all(c,sql,text(batch,"id"),agent)){
            String key=text(row,"case_key"),run=text(row,"original_id"),ref=text(row,"sample_ref");
            if(run.isEmpty()==ref.isEmpty()||!run.isEmpty()&&!run.equals(text(row,"eligible_id")))return false;
            if(!(run.isEmpty()?"sample/"+ref:"run/"+run).equals(expected.get(key)))return false;
            switch(text(row,"side_name")){
                case "baseline" -> {if(!left.add(key))return false;}
                case "candidate" -> {if(!right.add(key))return false;}
                default -> {return false;}
            }
        }
        return expected.keySet().equals(left)&&expected.keySet().equals(right);
    }
    // alias 只来自调用处的固定表别名，筛选与当前配置已无关，只看原请求受理时冻结的来源。
    public static String requests(String alias){
        return "json_extract("+alias+".doc,'$.trafficSource')='online' AND json_extract("+alias+".doc,'$.trafficPurpose')='"+PURPOSE+"'";
    }
    public static String exposures(String alias){
        return "EXISTS(SELECT 1 FROM quality_requests qr WHERE qr.id="+alias+".id AND qr.agent_id="+alias+".agent_id AND "+requests("qr")+")";
    }
    public static String sessions(String alias){
        // 旧版会话没有用途字段，逐轮都能核对时才计入，避免一轮业务流量带入整场混合会话。
        return "EXISTS(SELECT 1 FROM quality_requests qr WHERE qr.parent_id="+alias+".parent_id AND qr.agent_id="+alias+".agent_id"
                +" GROUP BY qr.parent_id HAVING MIN(CASE WHEN "+requests("qr")+" THEN 1 ELSE 0 END)=1)";
    }
}
