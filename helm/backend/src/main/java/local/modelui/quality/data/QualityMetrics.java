package local.modelui.quality.data;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import local.modelui.core.J;

import static local.modelui.quality.data.QualityData.text;

/** 统计单位决定对哪些样本去重，不能改变指标的数据来源。预检、编辑器、报告和风险规则共用此表。 */
public final class QualityMetrics {
    public enum Source { REQUEST, OUTCOME, INSPECTION }
    private record Definition(String label,Source source,String direction,String measure,String aggregation){}
    private static final List<String> REQUEST_UNITS=List.of("request","session","user");
    private static final List<String> OUTCOME_UNITS=List.of("request","session","user","operation");
    private static final Map<String,Definition> DEFINITIONS=new LinkedHashMap<>();
    static {
        add("successRate","请求成功率",Source.REQUEST,"higher");
        add("resolutionRate","已核实业务解决率",Source.OUTCOME,"higher");
        add("complaintRate","投诉率",Source.OUTCOME,"lower");
        add("errorRate","请求错误率",Source.REQUEST,"lower");
        add("failureRate","请求失败率",Source.REQUEST,"lower");
        DEFINITIONS.put("latencyMs",new Definition("耗时",Source.REQUEST,"lower","ms","各单位最慢一次的平均值"));
        add("transferRate","转人工率",Source.OUTCOME,"lower");
        add("businessSuccessRate","业务成功率",Source.OUTCOME,"higher");
        add("resolvedRate","解决率",Source.OUTCOME,"higher");
        add("passRate","评测通过率",Source.INSPECTION,"higher");
    }
    private static void add(String name,String label,Source source,String direction){
        DEFINITIONS.put(name,new Definition(label,source,direction,"%","lower".equals(direction)?"单位内任一命中":"单位内全部通过"));
    }
    private static List<String> units(Source source){return source==Source.OUTCOME?OUTCOME_UNITS:REQUEST_UNITS;}
    public static boolean builtin(String key){return DEFINITIONS.containsKey(key);}
    public static String direction(String key){return builtin(key)?DEFINITIONS.get(key).direction():"higher";}
    public static Source source(JsonNode metric){
        Definition builtin=DEFINITIONS.get(text(metric,"metricId"));
        if(builtin!=null)return builtin.source();
        return text(metric,"actionType").isBlank()?Source.INSPECTION:Source.OUTCOME;
    }
    public static ObjectNode definitions(){
        var definitions=J.obj();
        DEFINITIONS.forEach((id,d)->definitions.set(id,J.obj("label",d.label(),"source",d.source().name(),
                "direction",d.direction(),"units",units(d.source()),"measure",d.measure(),"aggregation",d.aggregation(),
                "denominator","有确定结果的去重样本","missing","待确认和缺证不计入有效样本，另计覆盖率")));
        return definitions;
    }
    public static String issue(JsonNode metric){
        String key=text(metric,"metricId"),direction=text(metric,"direction");
        if(key.isBlank()||!metric.path("metricId").isTextual())return "请填写指标标识。";
        String label=builtin(key)?DEFINITIONS.get(key).label():key;
        for(String field:List.of("actionType","itemId"))if(metric.hasNonNull(field)&&!metric.get(field).isTextual())
            return label+" 的动作和评测项须为文本。";
        boolean action=!text(metric,"actionType").isEmpty(),item=!text(metric,"itemId").isEmpty();
        Source source=source(metric);
        if(!units(source).contains(text(metric,"sampleUnit")))
            return label+" 不支持该统计单位。"+(source==Source.OUTCOME?"":"请选择请求、会话或独立用户。");
        if(action&&source!=Source.OUTCOME)return label+" 不能绑定业务动作。";
        if(item&&source!=Source.INSPECTION)return label+" 不能绑定评测项。";
        if(!builtin(key)&&!action&&!item)return "自定义指标 "+key+" 缺少评测项或业务动作。";
        if(!Set.of("higher","lower").contains(direction)||builtin(key)&&!direction(key).equals(direction)
                ||source==Source.INSPECTION&&!"higher".equals(direction))return label+" 的改善方向不匹配。";
        if(key.equals("latencyMs")&&metric.hasNonNull("maxRegressionBps"))return "延迟退化上限须按毫秒填写。";
        return "";
    }
    public static String frozenIssue(JsonNode stage){
        var seen=new HashSet<String>();
        for(var metric:stage.path("metrics")){
            String issue=issue(metric);
            if(!issue.isEmpty())return "阶段指标无法计算。"+issue+" 请人工复核并按新计划重新提审。";
            if(!seen.add(text(metric,"metricId")))return "阶段指标重复，请人工复核并重新提审。";
        }
        return "";
    }
}
