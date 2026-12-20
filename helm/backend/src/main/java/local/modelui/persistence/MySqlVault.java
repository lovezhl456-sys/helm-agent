package local.modelui.persistence;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.SecureRandom;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Arrays;
import java.util.HexFormat;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import local.modelui.core.ApiError;
import local.modelui.core.ServerSettings;

/** 密钥版本与数据库分开持久化。文件先完整落盘，再由业务事务提交不含明文的随机引用。 */
final class MySqlVault {
    private static final SecureRandom RANDOM=new SecureRandom();
    private static final String PREFIX="vault-v1-";
    private MySqlVault(){}
    private static Path directory(){
        String root=System.getenv("MODEL_UI_VAULT_DIR");
        return root==null?ServerSettings.DATA_DIR.resolve("credential-versions"):Path.of(root);
    }
    private static Cipher cipher(int mode,String ref,byte[] nonce)throws Exception{
        String file=System.getenv("MODEL_UI_VAULT_KEY_FILE");
        if(file==null)throw missing();
        byte[] key=HexFormat.of().parseHex(Files.readString(Path.of(file)).strip());
        if(key.length!=32)throw missing();
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(mode,new SecretKeySpec(key,"AES"),new GCMParameterSpec(128,nonce));
        cipher.updateAAD(ref.getBytes(StandardCharsets.US_ASCII));
        return cipher;
    }
    private static ApiError missing(){return new ApiError(503,"CREDENTIAL_UNAVAILABLE","凭据版本无法解析，请核对私有卷和密钥。");}
    static String save(String value){return save(value,UUID.randomUUID().toString());}
    static String save(String value,String version){
        if(value==null||value.isEmpty())return null;
        String ref=PREFIX+version;
        try{
            Path dir=directory();
            Files.createDirectories(dir,PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")));
            if(!Files.isDirectory(dir,LinkOption.NOFOLLOW_LINKS))throw missing();
            if(Files.exists(dir.resolve(ref),LinkOption.NOFOLLOW_LINKS)){
                if(!load(ref).equals(value))throw missing();
                return ref;
            }
            Path staging=dir.resolve(".part-"+UUID.randomUUID());
            byte[] nonce=new byte[12];RANDOM.nextBytes(nonce);
            byte[] secret=cipher(Cipher.ENCRYPT_MODE,ref,nonce).doFinal(value.getBytes(StandardCharsets.UTF_8));
            ByteBuffer buffer=ByteBuffer.allocate(12+secret.length).put(nonce).put(secret).flip();
            try(var file=java.nio.channels.FileChannel.open(staging,Set.of(StandardOpenOption.CREATE_NEW,StandardOpenOption.WRITE),
                PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")))){
                while(buffer.hasRemaining())file.write(buffer);
                file.force(true);
            }
            Files.move(staging,dir.resolve(ref),StandardCopyOption.ATOMIC_MOVE);
            try(var parent=java.nio.channels.FileChannel.open(dir,StandardOpenOption.READ)){parent.force(true);}
            return ref;
        }catch(Exception e){throw missing();}
    }
    static String load(String ref){
        if(ref==null)return "";
        if(!ref.matches(PREFIX+"(?:[a-f0-9-]{36}|[a-f0-9]{64})"))throw missing();
        try{
            Path file=directory().resolve(ref);
            if(!Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS)||Files.size(file)>131072)throw missing();
            byte[] bytes=Files.readAllBytes(file);
            byte[] clear=cipher(Cipher.DECRYPT_MODE,ref,Arrays.copyOf(bytes,12)).doFinal(bytes,12,bytes.length-12);
            return new String(clear,StandardCharsets.UTF_8);
        }catch(Exception e){throw missing();}
    }
    static void resolve(ObjectNode row){
        for(String field:List.of("secret","bearer")){
            var ref=row.remove(field+"_ref");
            if(ref!=null)row.put(field,load(ref.asText(null)));
        }
    }
    static void verify(Connection c)throws SQLException{
        try(var s=c.createStatement();var r=s.executeQuery("""
            SELECT secret_ref FROM http_asset_credentials UNION
            SELECT bearer_ref FROM mcp_servers UNION SELECT bearer_ref FROM mcp_server_versions
            """)){
            while(r.next())load(r.getString(1));
        }
    }
}
