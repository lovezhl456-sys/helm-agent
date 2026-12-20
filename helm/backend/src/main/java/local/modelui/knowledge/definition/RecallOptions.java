package local.modelui.knowledge.definition;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import java.util.LinkedHashSet;
import local.modelui.core.ApiError;
import local.modelui.core.J;

/** 画布、资源管理和回放都在这里校验召回选项，不需要初始化检索引擎。 */
public final class RecallOptions {
    private RecallOptions() {}

    public static int top(JsonNode v) {
        String raw=v.asText("");
        if (!raw.matches("[1-9]|10")) throw ApiError.invalid("返回条数须在 1 至 10 之间。");
        return Integer.parseInt(raw);
    }

    public static ArrayNode tags(JsonNode raw) {
        if(raw==null||raw.isMissingNode())return J.arr();
        if(!raw.isArray() || raw.size()>32)throw ApiError.invalid("标签应为最多 32 项的数组。");
        var unique=new LinkedHashSet<String>();var result=J.arr();
        for(JsonNode value:raw) {
            String tag=value.asText("").strip();
            if(!value.isTextual()||tag.isEmpty()||tag.length()>48)throw ApiError.invalid("标签须为 1 到 48 个字符。");
            if(unique.add(tag))result.add(tag);
        }
        return result;
    }
}
