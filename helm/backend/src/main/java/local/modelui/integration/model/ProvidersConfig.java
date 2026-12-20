package local.modelui.integration.model;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
import java.nio.file.LinkOption;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.attribute.BasicFileAttributes;
import java.nio.file.attribute.PosixFilePermission;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import local.modelui.access.TeamAccess;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.MountedConfig;

public final class ProvidersConfig {
    static final List<String> PROVIDERS = List.of("deepseek", "qwen", "openai");
    static final List<String> DEEPSEEK_EFFORTS = List.of("none", "low", "high", "max");
    static final List<String> OPENAI_EFFORTS = List.of("low", "medium", "high", "xhigh", "max");
    private final Map<String, Model> models = new TreeMap<>();
    private String defaultId = "";

    // 避免 record 的默认 toString 将模型密钥或代理认证信息写入日志。
    public static final class Model {
        public String provider() { return provider; }
        public String name() { return name; }

        final String provider;
        final String name;
        final URI endpoint;
        final URI proxy;
        final String key;
        final boolean jsonMode;
        final boolean streamTools;
        final boolean verifyTextTools;

        Model(String provider, String name, URI endpoint, URI proxy, String key, boolean jsonMode,
              boolean streamTools, boolean verifyTextTools) {
            this.provider = provider;
            this.name = name;
            this.endpoint = endpoint;
            this.proxy = proxy;
            // 只注入了环境密钥而未替换公开模板中的模型名称时，仍按未配置处理。
            this.key = placeholder(provider,name) ? "" : key.strip();
            this.jsonMode = jsonMode;
            this.streamTools = streamTools;
            this.verifyTextTools = verifyTextTools;
        }

        boolean supportsNativeSchema() {
            return jsonMode && provider.equals("openai") && (name.equals("gpt-6.2-sol") || name.equals("gpt-6.2-astra"));
        }

        boolean fast() {
            return provider.equals("openai") && List.of("gpt-6.2-sol", "gpt-6.2-astra").contains(name);
        }

        List<String> efforts() {
            if (fast()) return OPENAI_EFFORTS;
            if (provider.equals("deepseek") && List.of("deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash").contains(name))
                return DEEPSEEK_EFFORTS;
            return List.of();
        }

        public String fingerprint() {
            String identity = provider + "\n" + name + "\n" + endpoint.toASCIIString() + "\n" + jsonMode;
            if (proxy != null) identity += "\n" + proxy.getScheme() + "://" + proxy.getHost() + ":" + port(proxy);
            // 旧运行的指纹保持不变，启用工具流后旧快照不能静默改走新协议。
            if (streamTools) identity += "\nstream_tools";
            if (verifyTextTools) identity += "\nverify_text_tools";
            try {
                return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(identity.getBytes(StandardCharsets.UTF_8)));
            } catch (NoSuchAlgorithmException impossible) {
                throw new IllegalStateException(impossible);
            }
        }
    }

    static int port(URI url) {
        if (url.getPort() != -1) return url.getPort();
        return switch (url.getScheme()) { case "https" -> 443; case "http" -> 80; default -> -1; };
    }

    public static boolean loopback(String host) {
        if (host == null) return false;
        String h = host.toLowerCase(Locale.ROOT).replace("[", "").replace("]", "");
        if (h.equals("::1") || h.equals("0:0:0:0:0:0:0:1")) return true;
        String[] octets = h.split("\\.", -1);
        if (octets.length != 4 || !octets[0].equals("127")) return false;
        for (String octet : octets) {
            if (!octet.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(octet) > 255) return false;
        }
        return true;
    }

    static URI uri(String input, String message) {
        try {
            URI u = new URI(input);
            if (u.getHost() == null || u.getPort() > 65535) throw new URISyntaxException("", "host");
            return u;
        } catch (IllegalArgumentException | URISyntaxException ex) {
            throw ApiError.invalid(message);
        }
    }

    static String canonical(URI u, String rawPath) {
        String scheme = u.getScheme().toLowerCase(Locale.ROOT);
        String host = u.getHost().toLowerCase(Locale.ROOT);
        int defaultPort = scheme.equals("https") ? 443 : scheme.equals("http") ? 80 : -1;
        String authority = (u.getRawUserInfo() == null ? "" : u.getRawUserInfo() + "@") + host;
        if (u.getPort() != -1 && u.getPort() != defaultPort) authority += ":" + u.getPort();
        return scheme + "://" + authority + (rawPath.isEmpty() ? "/" : rawPath)
            + (u.getRawQuery() == null ? "" : "?" + u.getRawQuery());
    }

    static URI endpoint(String base) {
        String msg = "模型基址须为无认证信息和查询参数的 HTTPS 地址。";
        URI u = uri(base, msg);
        boolean fixture = "1".equals(System.getenv("MODEL_UI_ACCEPTANCE_PROBES")) && "http".equalsIgnoreCase(u.getScheme()) && loopback(u.getHost());
        if ((!fixture && !"https".equalsIgnoreCase(u.getScheme())) || u.getRawUserInfo() != null || u.getRawQuery() != null || u.getRawFragment() != null)
            throw ApiError.invalid(msg);
        String path = u.normalize().getRawPath().replaceFirst("/+$", "");
        return URI.create(canonical(u, path.endsWith("/chat/completions") ? path : path + "/chat/completions"));
    }

    private static URI proxy(JsonNode config) {
        JsonNode field = config.get("proxy_url");
        if (field != null && !field.isNull() && !field.isTextual()) throw ApiError.invalid("model.json 的 JSON 格式有误。");
        String raw = field == null ? "" : field.asText("").strip();
        if (raw.isEmpty()) return null;
        String message = "proxy_url 须填写有效的 HTTP、HTTPS 或 SOCKS5 代理地址，直连请填 null。";
        URI u = uri(raw, message);
        if (!List.of("http","https","socks5","socks5h").contains(u.getScheme()) || port(u) < 0
            || !(u.getRawPath().isEmpty() || u.getRawPath().equals("/")) || u.getRawQuery() != null || u.getRawFragment() != null)
            throw ApiError.invalid(message);
        return u;
    }

    static boolean mounted() {
        return !System.getenv().getOrDefault("MODEL_UI_MODEL_FILE","").isBlank();
    }
    static boolean mountedReadOnly() {
        return mounted() && !"1".equals(System.getenv("MODEL_UI_EDITABLE_MODELS"));
    }
    private static JsonNode mountedConfig() {
        try{return MountedConfig.mountedJson(System.getenv("MODEL_UI_MODEL_FILE"));}
        catch(IOException|InvalidPathException e){throw ApiError.invalid("挂载的模型配置不可用，请检查文件、权限和 JSON。");}
    }

    static JsonNode configFile(Path directory) {
        if (mountedReadOnly()) return mountedConfig();
        Path file = directory.resolve("model.json");
        try {
            BasicFileAttributes attrs = Files.readAttributes(file, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
            if (attrs.size()>1024*1024) throw ApiError.invalid("模型配置总大小不能超过 1 MiB。");
            if (!attrs.isRegularFile() || Files.getPosixFilePermissions(file, LinkOption.NOFOLLOW_LINKS).stream()
                    .map(PosixFilePermission::name).anyMatch(n -> n.startsWith("GROUP_") || n.startsWith("OTHERS_")))
                throw ApiError.invalid("model.json 须为当前用户私有文件（0600）。");
            // 读取时再次禁止跟随链接，避免检查与打开之间的符号链接替换。
            try (InputStream in = Files.newInputStream(file, LinkOption.NOFOLLOW_LINKS)) {
                return J.reader()
                        .with(com.fasterxml.jackson.databind.DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
                        .with(com.fasterxml.jackson.databind.DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)
                        .readValue(in);
            }
        } catch (NoSuchFileException absent) {
            // 明确启用私有副本时，只在副本不存在时读取挂载。损坏、权限错误均不回退。
            if (mounted()) return mountedConfig();
            try (InputStream in = ProvidersConfig.class.getResourceAsStream("/model.example.json")) {
                if (in == null) throw ApiError.invalid("内置模型模板不可用。");
                return J.readTree(in);
            } catch (IOException badTemplate) { throw ApiError.invalid("内置模型模板不可用。"); }
        } catch (com.fasterxml.jackson.core.JsonProcessingException invalidJson) {
            throw ApiError.invalid("model.json 的 JSON 格式有误。");
        } catch (IOException denied) { throw ApiError.invalid("无法读取 model.json。"); }
    }

    private static String str(JsonNode j, String field, String fallback) {
        JsonNode n = j.get(field);
        if (n == null) return fallback;
        if (!n.isTextual()) throw ApiError.invalid("model.json 的 JSON 格式有误。");
        return n.textValue();
    }
    private static boolean flag(JsonNode j, String field) {
        if (!j.has(field)) return false;
        if (!j.path(field).isBoolean()) throw ApiError.invalid("model.json 的 JSON 格式有误。");
        return j.path(field).asBoolean();
    }
    private static String env(String name, String fallback) {
        String value = System.getenv(name);
        return value == null ? fallback : value;
    }
    static void validName(String name) {
        if (!name.matches("[a-zA-Z0-9_.:\\-]{1,128}")) throw ApiError.invalid("模型名称为空、重复或无效。");
    }

    public static ProvidersConfig load(Path directory) {
        return parse(configFile(directory));
    }

    static boolean placeholder(String provider,String name) {
        return name.equals("your-" + provider + "-model");
    }
    static String environmentKey(String provider) {
        return System.getenv("MODEL_UI_" + provider.toUpperCase(Locale.ROOT) + "_API_KEY");
    }

    static ProvidersConfig parse(JsonNode j) {
        if (j == null || !j.isObject() || (j.has("providers") && !j.path("providers").isObject()))
            throw ApiError.invalid("model.json 的 JSON 格式有误。");
        ProvidersConfig result = new ProvidersConfig();
        result.defaultId = str(j, "default_model", "");
        j.path("providers").fields().forEachRemaining(entry -> {
            String provider = entry.getKey();
            if (!PROVIDERS.contains(provider)) throw ApiError.invalid("providers 中的供应商名称无效。");
            JsonNode p = entry.getValue();
            URI endpoint = endpoint(str(p, "base_url", ""));
            URI proxy = proxy(p);
            String key = str(p, "api_key", "");
            String override = environmentKey(provider);
            if (override != null) key = override;
            boolean json = flag(p, "json_mode");
            boolean streamTools = flag(p, "stream_tools");
            boolean verifyTextTools = flag(p, "verify_text_tools");
            if (!p.path("models").isArray()) throw ApiError.invalid("model.json 的 JSON 格式有误。");
            for (JsonNode model : p.path("models")) {
                String name = model.asText("");
                if (!model.isTextual()) throw ApiError.invalid("模型名称为空、重复或无效。");
                validName(name);
                if (result.models.putIfAbsent(provider+"/"+name,
                        new Model(provider,name,endpoint,proxy,key,json,streamTools,verifyTextTools)) != null)
                    throw ApiError.invalid("模型名称为空、重复或无效。");
            }
        });
        String base = env("MODEL_UI_BASE_URL", str(j,"base_url",""));
        String name = env("MODEL_UI_MODEL", str(j,"model",""));
        String key = env("MODEL_UI_API_KEY", str(j,"api_key",""));
        if (!base.isEmpty() && !name.isEmpty()) {
            URI endpoint = endpoint(base);
            String provider = switch (endpoint.getHost()) {case "api.openai.com" -> "openai"; case "api.deepseek.com" -> "deepseek"; case "dashscope.aliyuncs.com" -> "qwen"; default -> "legacy";};
            validName(name);
            boolean json = switch (env("MODEL_UI_JSON_MODE", Boolean.toString(flag(j,"json_mode")))) {
                case "true","1" -> true; case "false","0","" -> false; default -> throw ApiError.invalid("MODEL_UI_JSON_MODE 可设 true 或 false。");
            };
            result.defaultId=provider+"/"+name;
            result.models.put(result.defaultId,new Model(provider,name,endpoint,proxy(j),key,json,
                    flag(j,"stream_tools"),flag(j,"verify_text_tools")));
        }
        if (!result.defaultId.isEmpty() && !result.models.containsKey(result.defaultId)) throw ApiError.invalid("default_model 应对应 providers 中列出的模型。");
        if (result.defaultId.isEmpty()) result.defaultId = result.models.entrySet().stream().filter(e -> !e.getValue().key.isBlank())
            .map(Map.Entry::getKey).findFirst().orElseGet(() -> result.models.keySet().stream().findFirst().orElse(""));
        return result;
    }

    private boolean listed(String id) {
        Model m = models.get(id);
        return m != null && !placeholder(m.provider,m.name);
    }
    public List<String> modelIds(){return models.keySet().stream().filter(this::listed).toList();}
    String listedDefault(){return listed(defaultId) ? defaultId : "";}

    public ObjectNode outputModes() {
        ObjectNode options=J.obj();
        models.forEach((id,m)->{if(listed(id)&&TeamAccess.allowed("view","models",id))options.put(id,m.supportsNativeSchema());});
        return J.obj("defaultModel",options.has(defaultId)?defaultId:"","nativeSchema",options);
    }
    ObjectNode publicInfo() {
        ArrayNode items=J.arr();
        models.forEach((id,m) -> {if(listed(id)&&TeamAccess.allowed("view","models",id))items.add(J.obj("id",id,"provider",m.provider,"model",m.name,"configured",!m.key.isEmpty(),"reasoningEfforts",m.efforts(),"fastSupported",m.fast()));});
        String selected=TeamAccess.allowed("view","models",defaultId)?listedDefault():"";
        return J.obj("models",items,"defaultModel",selected,"modelLabel",models.containsKey(selected)?models.get(selected).name:null,
            "modelConfigured",models.entrySet().stream().anyMatch(m->TeamAccess.allowed("view","models",m.getKey())&&!m.getValue().key.isEmpty()),"modelConfigError",null);
    }

    private ObjectNode binding(String id) {
        Model model = models.get(id);
        return J.obj("id", id, "fingerprint", model != null && !model.key.isEmpty() ? model.fingerprint() : null);
    }

    public ObjectNode profile(JsonNode graph) {
        ObjectNode nodes=J.obj();
        for (JsonNode n : graph.path("nodes")) if (n.path("type").asText().equals("llm")) {
            JsonNode cfg = n.path("config");
            ObjectNode primary = binding(cfg.path("modelId").asText(defaultId));
            // 所有入口在创建新快照时按节点配置固定策略，执行时不从当前画布回填旧快照。
            if ("strict".equals(cfg.path("toolCallMode").asText())) {
                primary.put("toolCallMode", "strict");
                if (cfg.has("backupModelId")) primary.set("backup", binding(cfg.path("backupModelId").asText()));
                if (cfg.has("backupTriggers")) primary.set("backupTriggers",cfg.get("backupTriggers").deepCopy());
                if (cfg.has("allowFencedExamples")) primary.put("allowFencedExamples",true);
            }
            if (cfg.has("toolPolicy")) primary.set("toolPolicy", cfg.get("toolPolicy").deepCopy());
            nodes.set(n.path("id").asText(), primary);
        }
        return J.obj("nodes",nodes);
    }

    public Model resolve(JsonNode node, JsonNode profile) {
        return resolveBinding(profile.path("nodes").path(node.path("id").asText()));
    }

    // 提交时只校验同一份快照，实际切换时还须重新核对当前服务商配置。
    public static JsonNode backupBinding(JsonNode node, JsonNode primary) {
        JsonNode backup = primary.path("backup");
        String id = backup.path("id").asText();
        if (id.isBlank() || !id.equals(node.path("config").path("backupModelId").textValue()))
            throw new ApiError(422, "MODEL_CONFIG_CHANGED", "备用模型绑定已失效，请重新提交工作流。");
        if (id.equals(primary.path("id").asText()))
            throw ApiError.invalid("备用模型与本次使用的主模型相同。");
        if (!backup.hasNonNull("fingerprint"))
            throw new ApiError(422, "MODEL_NOT_CONFIGURED", "备用模型未配置，请重新选择。");
        return backup;
    }

    public Model resolveBackup(JsonNode node, JsonNode profile) {
        return resolveBinding(backupBinding(node, profile.path("nodes").path(node.path("id").asText())));
    }

    private Model resolveBinding(JsonNode binding) {
        String fp=binding.path("fingerprint").textValue();
        if (fp==null) throw new ApiError(422,"MODEL_NOT_CONFIGURED","本次运行选择的模型尚未配置。请在服务端配置后新建运行。");
        Model m=models.get(binding.path("id").asText());
        if (m==null || m.key.isEmpty() || !m.fingerprint().equals(fp))
            throw new ApiError(422,"MODEL_CONFIG_CHANGED","本次运行绑定的模型配置已更改。");
        return m;
    }

    public Model generator(String requested) {
        String selection=requested==null || requested.isEmpty()?defaultId:requested;
        TeamAccess.require("debug","models",selection);
        Model model=models.get(selection);
        if(model==null || model.key.isEmpty()) throw ApiError.invalid("生成模型尚未配置。");
        return model;
    }
}
