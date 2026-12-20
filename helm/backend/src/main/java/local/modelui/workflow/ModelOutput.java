package local.modelui.workflow;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import local.modelui.core.ApiError;
import local.modelui.core.J;

public final class ModelOutput {
    private ModelOutput() {}

    private static ApiError invalidFormat(){return new ApiError(422,"MODEL_FORMAT_INVALID","提供方文本不符合节点要求的答复格式。");}

    /** 模型返回的文本与画布上指定的替代文本遵循相同的格式。 */
    public static String formattedText(String content, String format) {
        if(format.equals("json")) {
            JsonNode doc;
            try{doc=J.readTree(content);}catch(IOException malformed){throw invalidFormat();}
            if(doc==null||!doc.path("answer").isTextual()||GraphOps.trim(doc.path("answer").textValue()).isEmpty())throw invalidFormat();
            content=J.json(doc);
        }else if(format.equals("list")) {
            for(String line:content.lines().toList()){
                String s=GraphOps.trim(line);if(s.isEmpty())continue;
                java.util.regex.Matcher match=java.util.regex.Pattern.compile("^(?:[-*•] |[0-9]+\\. )(.*)$",java.util.regex.Pattern.DOTALL).matcher(s);
                if(!match.matches() || GraphOps.trim(match.group(1)).isEmpty())throw invalidFormat();
            }
        }
        return content;
    }
}
