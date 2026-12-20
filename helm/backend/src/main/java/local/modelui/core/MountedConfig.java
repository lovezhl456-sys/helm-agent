package local.modelui.core;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.attribute.PosixFilePermission;

/** 只读挂载的服务端 JSON 配置。 */
public final class MountedConfig {
    private MountedConfig() {}

    public static JsonNode mountedJson(String path) throws IOException{
        var file=Path.of(path).toAbsolutePath().normalize();
        if(!Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS)||Files.size(file)>1024*1024)
            throw new IOException("配置文件不可用");
        var mode=Files.getPosixFilePermissions(file,LinkOption.NOFOLLOW_LINKS);
        if(mode.stream().map(PosixFilePermission::name).anyMatch(n->n.startsWith("GROUP_")||n.startsWith("OTHERS_"))
            && !(file.startsWith("/run/secrets")&&Files.getFileStore(file).isReadOnly()))
            throw new IOException("配置文件应私有或作为只读秘密挂载");
        try(var input=Files.newInputStream(file,LinkOption.NOFOLLOW_LINKS)){
            JsonNode value=J.readTree(input);
            if(value==null||!value.isObject())throw new IOException("配置文件格式无效");
            return value;
        }
    }
}
