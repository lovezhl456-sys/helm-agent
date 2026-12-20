package local.modelui.core;

import java.util.Locale;
import java.util.regex.Pattern;

/** HTTP 参数校验和证据展示共用的凭据字段判定。各自的额外限制由调用方保留。 */
public final class SensitiveFields {
    private static final Pattern SEPARATORS = Pattern.compile("[^a-z0-9]");

    private SensitiveFields() {}

    public static boolean matches(String name) {
        String key = SEPARATORS.matcher(name.toLowerCase(Locale.ROOT)).replaceAll("");
        return key.contains("password") || key.contains("accesstoken") || key.contains("refreshtoken")
                || key.endsWith("token") || key.endsWith("secret") || key.contains("apikey")
                || key.contains("authorization") || key.contains("cookie");
    }
}
