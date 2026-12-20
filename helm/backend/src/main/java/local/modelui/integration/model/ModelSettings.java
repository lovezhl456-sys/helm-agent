package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.net.URI;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermission;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.GeneralSecurityException;
import java.util.HexFormat;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import javax.crypto.KeyGenerator;
import javax.crypto.Mac;
import javax.crypto.SecretKey;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.persistence.Db;

/** 模型目录按供应商增量保存。端点、代理和任意扩展字段只能由服务部署者维护。 */
public final class ModelSettings {
    private ModelSettings() {}
    private static final Map<String,String> OFFICIAL = Map.of(
            "deepseek", "https://api.deepseek.com",
            "qwen", "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "openai", "https://api.openai.com/v1");
    private static final Set<String> FIELDS = Set.of(
            "revision", "provider", "models", "streamTools", "verifyTextTools", "defaultModel", "apiKey", "clearKey");

    // 修订号覆盖密钥与代理的修改，服务重启也使旧表单过期。不给浏览器可离线比对的私有文件摘要。
    private static final SecretKey SIGNING_KEY = signingKey();
    private static SecretKey signingKey() {
        try { return KeyGenerator.getInstance("HmacSHA256").generateKey(); }
        catch (GeneralSecurityException e) { throw new IllegalStateException(e); }
    }
    private static String revision(JsonNode config) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(SIGNING_KEY);
            return HexFormat.of().formatHex(mac.doFinal(J.writer().writeValueAsBytes(config)));
        } catch (GeneralSecurityException | IOException e) {
            throw new ApiError(500,"MODEL_SETTINGS_REVISION","无法核对模型配置版本。");
        }
    }

    private static URI endpoint(String provider, JsonNode settings) {
        return ProvidersConfig.endpoint(settings.path("base_url").asText(OFFICIAL.get(provider)));
    }
    private static boolean official(String provider, URI endpoint) {
        if (endpoint.equals(ProvidersConfig.endpoint(OFFICIAL.get(provider)))) return true;
        if (provider.equals("deepseek"))
            return endpoint.equals(ProvidersConfig.endpoint("https://api.deepseek.com/v1"));
        // 百炼北京业务空间只能由服务端预置。浏览器不能改变已有密钥所发往的主机。
        return provider.equals("qwen") && endpoint.getScheme().equals("https") && endpoint.getPort()==-1
                && endpoint.getHost().matches("[a-z0-9][a-z0-9-]{0,62}\\.cn-beijing\\.maas\\.aliyuncs\\.com")
                && endpoint.getRawPath().equals("/compatible-mode/v1/chat/completions");
    }

    private static String readOnly(Db db, JsonNode config) {
        if (db.verifying() || db.draining()) return "当前服务正在只读核验或维护。";
        if (ProvidersConfig.mountedReadOnly()) return "服务使用只读挂载的模型配置，请由部署者维护。";
        if (config.has("base_url") || config.has("model") || config.has("api_key")
                || System.getenv("MODEL_UI_BASE_URL")!=null || System.getenv("MODEL_UI_MODEL")!=null
                || System.getenv("MODEL_UI_API_KEY")!=null)
            return "服务使用旧版单模型配置，请由部署者先迁移至供应商列表。";
        try {
            Path file = db.dir.resolve("model.json");
            if (ProvidersConfig.mounted() && file.normalize().equals(
                    Path.of(System.getenv("MODEL_UI_MODEL_FILE")).toAbsolutePath().normalize()))
                return "挂载文件和私有副本必须位于不同路径。";
            if (Files.exists(file,LinkOption.NOFOLLOW_LINKS) && !Files.getPosixFilePermissions(
                    file,LinkOption.NOFOLLOW_LINKS).contains(PosixFilePermission.OWNER_WRITE))
                return "服务端模型文件为只读，请由部署者维护。";
        } catch (IOException | InvalidPathException e) {
            return "无法核对模型配置文件权限。";
        }
        return null;
    }

    public static ObjectNode read(Db db) {
        TeamAccess.require("manage","models",null);
        JsonNode config = ProvidersConfig.configFile(db.dir);
        ProvidersConfig parsed = ProvidersConfig.parse(config);
        var providers = J.arr();
        for (String provider : ProvidersConfig.PROVIDERS) {
            var entry = config.path("providers").path(provider);
            var names = J.arr();
            for (var name : entry.path("models"))
                if (!ProvidersConfig.placeholder(provider,name.asText())) names.add(name.asText());
            URI endpoint = endpoint(provider,entry);
            String env = ProvidersConfig.environmentKey(provider);
            String fileKey = entry.path("api_key").asText("");
            String keySource = env != null ? "environment" : fileKey.isBlank() ? "none" : "file";
            providers.add(J.obj("provider",provider, "models",names, "streamTools",entry.path("stream_tools").asBoolean(),
                    "verifyTextTools",entry.path("verify_text_tools").asBoolean(),
                    "keySource",keySource, "configured",!(env!=null ? env : fileKey).isBlank(),
                    "endpointHost",endpoint.getHost(), "readOnlyReason",official(provider,endpoint) ? null :
                    "自定义服务地址的配置仅由服务部署者维护。"));
        }
        return J.obj("revision",revision(config), "defaultModel",parsed.listedDefault(),
                "readOnlyReason",readOnly(db,config), "providers",providers);
    }

    private static void edit(ObjectNode config, String provider, JsonNode patch, String previous) {
        ObjectNode providers = config.withObjectProperty("providers");
        JsonNode original = providers.path(provider);
        if (!official(provider,endpoint(provider,original)))
            throw new ApiError(403,"MODEL_SETTINGS_READ_ONLY","自定义服务地址的配置仅由服务部署者维护。");
        ObjectNode settings = providers.withObjectProperty(provider);
        if (original.isMissingNode())
            settings.put("base_url",OFFICIAL.get(provider)).putNull("proxy_url").put("api_key","").put("json_mode",true);
        if (!patch.path("streamTools").isBoolean() || !patch.path("models").isArray() || patch.path("models").size()>256
                || (patch.has("verifyTextTools")&&!patch.path("verifyTextTools").isBoolean())
                || (patch.has("clearKey")&&!patch.path("clearKey").isBoolean())
                || (patch.has("apiKey")&&!patch.path("apiKey").isTextual())
                || (patch.has("defaultModel")&&!patch.path("defaultModel").isTextual()))
            throw ApiError.invalid("请核对模型列表、工具调用开关与密钥字段。每家最多 256 个模型。");
        String key = patch.path("apiKey").asText("").strip();
        boolean clear = patch.path("clearKey").asBoolean();
        if (clear || !key.isEmpty()) {
            if (ProvidersConfig.environmentKey(provider)!=null)
                throw ApiError.invalid("密钥由环境变量提供，不能通过页面更改。");
            if (clear && !key.isEmpty()) throw ApiError.invalid("不能同时设置和清除密钥。");
            if (!clear && !key.matches("[!-~]{1,4096}")) throw ApiError.invalid("密钥须为不含空格的可见 ASCII 字符，最多 4096 位。");
            settings.put("api_key",key);
        }
        var names = new LinkedHashSet<String>();
        for (JsonNode field : patch.path("models")) {
            String name = field.isTextual() ? field.textValue().strip() : "";
            ProvidersConfig.validName(name);
            if (name.equals(".") || name.equals("..") || ProvidersConfig.placeholder(provider,name)
                    || name.matches("(?i)sk-.{13,}") || name.equals(key) || !names.add(name))
                throw ApiError.invalid("模型名无效、重复或疑似密钥，请核对后再保存。");
        }
        settings.set("models",J.tree(names));
        settings.put("stream_tools",patch.path("streamTools").booleanValue());
        // 原生确认可能多用一次模型请求。旧页面没有此字段，保存时保留现状。
        if (patch.has("verifyTextTools")) settings.put("verify_text_tools",patch.path("verifyTextTools").booleanValue());
        // 去掉模板默认值后用同一解析规则校验完整目录。不得无提示切走已选中的模型。
        config.remove("default_model");
        var ids = ProvidersConfig.parse(config).modelIds();
        String requested = patch.path("defaultModel").asText("");
        if (requested.isEmpty() && !ids.isEmpty()) {
            requested = previous;
            if (requested.isEmpty())
                requested = names.isEmpty() ? ids.get(0) : provider+"/"+names.iterator().next();
        }
        if (!requested.isEmpty() && !ids.contains(requested)) throw ApiError.invalid("请选择目录内有效的默认模型后再保存。");
        config.put("default_model",requested);
        ProvidersConfig.parse(config);
    }

    private static void match(JsonNode config, String expected) {
        if (!revision(config).equals(expected))
            throw new ApiError(409,"MODEL_SETTINGS_CONFLICT","模型配置已更改，请重新读取后再保存。");
    }

    // 同一私有目录由 Db 持有进程锁，串行比对版本及写入，避免两个浏览器同时覆盖。
    public static synchronized ObjectNode update(Db db, JsonNode patch) {
        TeamAccess.require("manage","models",null);
        String provider = patch.path("provider").asText("");
        String expected = patch.path("revision").asText("");
        if (!patch.isObject() || !ProvidersConfig.PROVIDERS.contains(provider) || !expected.matches("[a-f0-9]{64}")
                || patch.properties().stream().anyMatch(e -> !FIELDS.contains(e.getKey())))
            throw ApiError.invalid("请核对供应商、修订号及输入字段。");
        JsonNode raw = ProvidersConfig.configFile(db.dir);
        ProvidersConfig previous = ProvidersConfig.parse(raw);
        String reason = readOnly(db,raw);
        if (reason!=null) throw new ApiError(403,"MODEL_SETTINGS_READ_ONLY",reason);
        match(raw,expected);
        ObjectNode config = raw.deepCopy();
        edit(config,provider,patch,previous.listedDefault());
        write(db,config,expected);
        return read(db);
    }

    private static void write(Db db,ObjectNode config,String expected) {
        Path temp = null;
        try {
            byte[] bytes = J.writer().withDefaultPrettyPrinter().writeValueAsBytes(config);
            if (bytes.length>1024*1024) throw ApiError.invalid("模型配置总大小不能超过 1 MiB。");
            temp = Files.createTempFile(db.dir,".model-",".tmp",PosixFilePermissions.asFileAttribute(
                    PosixFilePermissions.fromString("rw-------")));
            Files.write(temp,bytes,StandardOpenOption.WRITE,LinkOption.NOFOLLOW_LINKS);
            try (FileChannel channel = FileChannel.open(temp,StandardOpenOption.WRITE,LinkOption.NOFOLLOW_LINKS)) {
                channel.force(true);
            }
            JsonNode current = ProvidersConfig.configFile(db.dir);
            match(current,expected);
            String reason = readOnly(db,current);
            if (reason!=null) throw new ApiError(403,"MODEL_SETTINGS_READ_ONLY",reason);
            // 文件写入不经过数据库写事务。请求体读取及排队期间，管理员的授权可能已被撤回。
            var actor = TeamAccess.current();
            if (actor!=null) db.read(c -> { TeamAccess.checkRevision(c,actor); return null; });
            Files.move(temp,db.dir.resolve("model.json"),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
            temp = null;
        } catch (IOException e) {
            throw new ApiError(503,"MODEL_SETTINGS_WRITE","无法原子保存模型配置，请检查服务端私有目录权限和磁盘空间。");
        } finally {
            if (temp!=null) try { Files.deleteIfExists(temp); } catch (IOException ignored) {}
        }
    }
}
