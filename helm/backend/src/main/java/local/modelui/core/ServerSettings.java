package local.modelui.core;

import java.net.URI;
import java.nio.file.Path;

/** 启动和离线数据库任务使用同一份服务端路径。 */
public final class ServerSettings {
    public static final String PREFIX = "/api/model-ui/v1";
    public static final URI BIND = URI.create("http://" + System.getenv()
            .getOrDefault("MODEL_UI_BIND", "127.0.0.1:8794"));
    public static final Path DATA_DIR = Path.of(System.getenv().getOrDefault("MODEL_UI_DATA_DIR",
            Path.of(System.getProperty("user.home"), "Library", "Application Support", "ModelUI").toString()));

    private ServerSettings() {}
}
