package local.modelui.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.ArrayList;
import java.util.List;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.workflow.GraphOps;

/** 模块的原始文本保存在配置中，只有启用且有正文的段落进入答复模型。 */
public final class AgentPersona {
    private record Section(String key,String title) {}
    private static final List<Section> SECTIONS=List.of(
        new Section("name","名称"), new Section("role","职责与服务场景"), new Section("background","背景知识"),
        new Section("skills","技能与工作流"), new Section("style","语言风格"), new Section("constraints","约束与限制"));
    private static final int LIMIT=20_000;
    private AgentPersona() {}

    public static void apply(ObjectNode config,JsonNode raw,JsonNode previous) {
        JsonNode modules=raw.get("personaModules");
        if(modules==null){
            String plain=raw.has("persona")?plainText(raw.get("persona")):previous.path("persona").asText("");
            if(previous.has("personaModules") && plain.equals(previous.path("persona").asText())){
                config.set("personaModules",previous.get("personaModules"));
            }else checkLength(length(plain));
            config.put("persona",plain);
            return;
        }
        if(!modules.isObject()||modules.size()!=SECTIONS.size())throw ApiError.invalid("人设需要完整的六个模块。");
        var normalized=J.obj();
        var active=new ArrayList<String>();
        int count=0;
        for(Section section:SECTIONS){
            JsonNode entry=modules.path(section.key());
            if(!entry.path("enabled").isBoolean()||!entry.path("text").isTextual())
                throw ApiError.invalid("请检查人设模块「"+section.title()+"」的开关与正文。");
            boolean enabled=entry.get("enabled").asBoolean();
            String text=entry.get("text").asText();
            count+=length(text);
            normalized.set(section.key(),J.obj("enabled",enabled,"text",text));
            String trimmed=GraphOps.trim(text);
            if(enabled&&!trimmed.isEmpty())active.add("## "+section.title()+"\n"+trimmed);
        }
        checkLength(count);
        String prompt=String.join("\n\n",active);
        if(raw.has("persona")&&(!raw.get("persona").isTextual()||!raw.get("persona").asText().equals(prompt))){
            // 旧编辑器会回传原模块并修改单个人设文本框。
            if(!normalized.equals(previous.path("personaModules")))throw ApiError.invalid("人设文本与模块内容不一致。");
            String plain=plainText(raw.get("persona"));
            checkLength(length(plain));config.put("persona",plain);
            return;
        }
        config.put("persona",prompt);config.set("personaModules",normalized);
    }
    private static String plainText(JsonNode value){
        if(!value.isTextual())throw ApiError.invalid("人设需要文本。");
        return value.asText().strip();
    }
    private static int length(String value){return value.codePointCount(0,value.length());}
    private static void checkLength(int count){
        if(count>LIMIT)throw ApiError.invalid("人设正文合计最多 20,000 字（含已停用模块）。");
    }
}
