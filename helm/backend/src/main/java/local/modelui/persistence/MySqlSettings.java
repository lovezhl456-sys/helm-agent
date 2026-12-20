package local.modelui.persistence;

import com.fasterxml.jackson.databind.JsonNode;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Properties;
import java.util.regex.Pattern;
import local.modelui.core.J;

/** 连接参数只取自显式挂载的文件，禁止在 URL 里拼接连接选项或密码。 */
final class MySqlSettings {
    private final String url;
    private final Properties props=new Properties();
    final String database,generation,lock;
    final boolean verifier;
    static boolean enabled(){return System.getenv("MODEL_UI_MYSQL_CONFIG")!=null;}
    private static String required(JsonNode cfg,String name,String regex){
        String s=cfg.path(name).asText("");
        if(!Pattern.matches(regex,s))throw new IllegalArgumentException("MySQL 配置无效："+name);
        return s;
    }
    MySqlSettings() throws Exception {
        if(!enabled())throw new IllegalArgumentException("缺少 MODEL_UI_MYSQL_CONFIG，未执行数据库作业。");
        Path file=Path.of(System.getenv("MODEL_UI_MYSQL_CONFIG"));
        if(!Files.isRegularFile(file)||Files.size(file)>32768)throw new IllegalArgumentException("无法读取 MySQL 配置。");
        JsonNode cfg=J.parse(Files.readString(file));
        String host=required(cfg,"host","[A-Za-z0-9_.-]{1,253}|\\[[0-9A-Fa-f:]+\\]");
        database=required(cfg,"database","[A-Za-z_][A-Za-z0-9_]{0,63}");
        generation=required(cfg,"generation","[A-Za-z0-9_-]{8,64}");
        int port=cfg.path("port").asInt(3306);
        if(port<1||port>65535)throw new IllegalArgumentException("MySQL 端口无效。");
        url="jdbc:mysql://"+host+":"+port+"/"+database;
        lock="helm:"+J.hashText(database).substring(0,48);
        String role=System.getenv().getOrDefault("MODEL_UI_DB_ROLE","serving");
        if(!role.equals("serving")&&!role.equals("verify"))throw new IllegalArgumentException("不支持的数据库角色。");
        verifier=role.equals("verify");
        props.setProperty("user",required(cfg,"user","[a-zA-Z0-9_.-]{1,64}"));
        props.setProperty("password",required(cfg,"password","(?s).{1,4096}"));
        String tls=cfg.path("sslMode").asText("VERIFY_IDENTITY");
        boolean external="1".equals(System.getenv("MODEL_UI_EXTERNAL_MYSQL"));
        if(external&&!tls.equals("VERIFY_IDENTITY"))throw new IllegalArgumentException("MYSQL_EXTERNAL_TLS_REQUIRED 外置实例必须校验证书与主机名。");
        if(tls.equals("DISABLED")&&(host.equals("127.0.0.1")||host.equals("localhost")||host.equals("mysql")||host.equals("[::1]"))){
            props.setProperty("allowPublicKeyRetrieval","true");
        }else if(!tls.equals("VERIFY_IDENTITY"))throw new IllegalArgumentException("外置 MySQL 需要 VERIFY_IDENTITY。");
        props.setProperty("sslMode",tls);
        if(cfg.has("trustStore")){
            props.setProperty("trustCertificateKeyStoreUrl",Path.of(cfg.path("trustStore").asText()).toUri().toString());
            props.setProperty("trustCertificateKeyStoreType","PKCS12");
            props.setProperty("trustCertificateKeyStorePassword",required(cfg,"trustStorePassword","(?s).{1,1024}"));
        }
        props.setProperty("characterEncoding","UTF-8");
        props.setProperty("connectionCollation","utf8mb4_0900_bin");
        props.setProperty("tinyInt1isBit","false");
        props.setProperty("connectTimeout","5000");
        props.setProperty("socketTimeout","45000");
        props.setProperty("rewriteBatchedStatements","true");
        props.setProperty("allowLoadLocalInfile","false");
        props.setProperty("useLocalSessionState","true");
    }
    Connection open()throws SQLException{
        Connection c=DriverManager.getConnection(url,props);
        try(Statement st=c.createStatement()){
            st.execute("SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,NO_AUTO_VALUE_ON_ZERO,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION,ONLY_FULL_GROUP_BY,PIPES_AS_CONCAT', time_zone='+00:00',innodb_lock_wait_timeout=8");
            return c;
        }catch(SQLException ex){c.close();throw ex;}
    }
}
