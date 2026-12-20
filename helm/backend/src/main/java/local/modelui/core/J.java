package local.modelui.core;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.ObjectWriter;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.NullNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.TreeSet;
import org.erdtman.jcs.JsonCanonicalizer;

public final class J {
    private static final ObjectMapper M = new ObjectMapper().enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private J() {}
    private static final ObjectReader READER = M.readerFor(JsonNode.class);

    public static ObjectReader reader() {
        return READER;
    }

    public static ObjectWriter writer() {
        return M.writer();
    }

    public static JsonNode readTree(byte[] bytes) throws java.io.IOException {
        return M.readTree(bytes);
    }

    public static JsonNode readTree(String text) throws java.io.IOException {
        return M.readTree(text);
    }

    public static JsonNode readTree(java.io.InputStream input) throws java.io.IOException {
        return M.readTree(input);
    }

    public static JsonNode copyTree(Object source) {
        return M.valueToTree(source);
    }

    public static ObjectNode obj(Object... pairs) {
        ObjectNode result = M.createObjectNode();
        for (int i = 0; i < pairs.length; i += 2) result.set((String)pairs[i], tree(pairs[i+1]));
        return result;
    }
    public static ArrayNode arr(Object... values) {
        ArrayNode a = M.createArrayNode();
        for (Object v : values) a.add(tree(v));
        return a;
    }
    public static JsonNode tree(Object value) {
        return value instanceof JsonNode n ? n : M.valueToTree(value);
    }
    public static JsonNode parse(String value) {
        if (value == null) return NullNode.instance;
        try { return M.readTree(value); }
        catch (Exception e) { throw ApiError.invalid("JSON 格式无效。"); }
    }
    public static String json(Object value) {
        try { return M.writeValueAsString(value); }
        catch (Exception e) { throw new IllegalStateException("无法写入 JSON",e); }
    }
    // 普通报文保持原 JCS 字节。超过 JS 安全范围的整数使用单独的指纹域，
    // 不能把旧 JCS 取整后的摘要当成新报文的依据。
    public static byte[] canonical(JsonNode value)throws Exception{
        if(!hasWideInteger(value))return jcs(value);
        StringBuilder out=new StringBuilder("integer-v2\n");
        exact(value,out);
        return out.toString().getBytes(StandardCharsets.UTF_8);
    }
    private static boolean hasWideInteger(JsonNode value){
        if(value==null)return false;
        if(value.isNumber())return Math.abs(value.doubleValue())>=0x1.0p53;
        for(var child:value)if(hasWideInteger(child))return true;
        return false;
    }
    private static void exact(JsonNode value,StringBuilder out)throws Exception{
        if(value.isObject()){
            var keys=new TreeSet<String>();value.fieldNames().forEachRemaining(keys::add);
            out.append('{');
            boolean first=true;
            for(String key:keys){
                if(!first)out.append(',');
                first=false;
                out.append(new String(jcs(tree(key)),StandardCharsets.UTF_8)).append(':');
                exact(value.get(key),out);
            }
            out.append('}');
        }else if(value.isArray()){
            out.append('[');
            for(int i=0;i<value.size();i++){
                if(i>0)out.append(',');
                exact(value.get(i),out);
            }
            out.append(']');
        }else if(value.isIntegralNumber()){
            out.append(value.asText());
        }else{
            if(hasWideInteger(value))throw ApiError.invalid("大数请使用完整整数字面量或字符串。");
            out.append(new String(jcs(value),StandardCharsets.UTF_8));
        }
    }
    private static byte[] jcs(JsonNode value)throws Exception{
        if(value!=null&&value.isContainerNode())return new JsonCanonicalizer(json(value)).getEncodedUTF8();
        byte[] encoded=new JsonCanonicalizer(json(arr(value))).getEncodedUTF8();
        return java.util.Arrays.copyOfRange(encoded,1,encoded.length-1);
    }
    public static String hashText(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    public static String hash(JsonNode value) {
        try {
            var bytes = canonical(value);
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (Exception e) { throw ApiError.invalid("无法规范化输入。"); }
    }
}
