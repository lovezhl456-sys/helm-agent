package local.modelui.persistence;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import local.modelui.core.J;

/** 所有 DDL 仅由一次性作业执行。MySQL 的 DDL 会隐式提交，逐步登记，半成品永不接流量。 */
final class MySqlSchema {
    private static final List<String> FILES=List.of("core","quality","platform","013-guard","014-operations","015-handoff");
    private static final Pattern TABLE=Pattern.compile("(?i)^CREATE TABLE \u0060?(\\w+)");
    private static final String SHAPE="structure-"+FILES.get(FILES.size()-1);
    private MySqlSchema(){}
    static byte[] resource(String name)throws Exception{
        try(var in=Objects.requireNonNull(MySqlSchema.class.getResourceAsStream("/mysql/"+name))){
            return in.readAllBytes();
        }
    }
    static byte[] hash(byte[] data)throws Exception{return MessageDigest.getInstance("SHA-256").digest(data);}
    static String scalar(Connection c,String sql,Object... args)throws SQLException{
        try(var st=c.prepareStatement(sql)){
            for(int i=0;i<args.length;i++)st.setObject(i+1,args[i]);
            try(var r=st.executeQuery()){return r.next()?r.getString(1):null;}
        }
    }
    static int update(Connection c,String sql,Object... args)throws SQLException{
        try(var st=c.prepareStatement(sql)){
            for(int i=0;i<args.length;i++)st.setObject(i+1,args[i]);
            return st.executeUpdate();
        }
    }
    static void lock(Connection c,MySqlSettings cfg)throws SQLException{
        if(!"1".equals(scalar(c,"SELECT GET_LOCK(?,0)",cfg.lock)))throw new IllegalStateException("MYSQL_WRITER_BUSY 当前代次已有写入者或迁移作业。");
    }
    private static Map<String,String> statements(String name)throws Exception{
        String source=new String(resource(name+".sql"),StandardCharsets.UTF_8).replaceAll("(?m)^\\s*--[^\\n]*","");
        var stmts=new LinkedHashMap<String,String>();
        for(String sql:source.split(";")){
            if(sql.isBlank())continue;
            Matcher m=TABLE.matcher(sql.strip());
            if(!m.find()||stmts.put(m.group(1),sql.strip())!=null)throw new IllegalStateException("打包 DDL 与清单不一致。");
        }
        return stmts;
    }
    static void server(Connection c)throws SQLException{
        if(!"1".equals(scalar(c,"SELECT VERSION() LIKE '8.4.%' AND @@innodb_page_size=16384 AND @@lower_case_table_names=0")))
            throw new IllegalStateException("需要 MySQL 8.4、16 KiB InnoDB 页、区分表名大小写。");
    }
    private static Set<String> tables(Connection c)throws SQLException{
        var out=new TreeSet<String>();
        try(var st=c.createStatement();var r=st.executeQuery("SELECT table_name,engine FROM information_schema.tables WHERE table_schema=DATABASE()")){
            while(r.next()){
                if(!"InnoDB".equals(r.getString(2)))throw new IllegalStateException("发现未知存储引擎。");
                out.add(r.getString(1));
            }
        }
        return out;
    }
    // SHOW CREATE 包含可变的自增水位，核对时只忽略该值，保留列、键、排序规则、表达式和外键。
    private static byte[] shape(Connection c,Set<String> names)throws Exception{
        MessageDigest digest=MessageDigest.getInstance("SHA-256");
        try(var st=c.createStatement()){
            for(String name:new TreeSet<>(names)){
                if(!name.matches("[a-z0-9_]+"))throw new IllegalStateException("MYSQL_UNKNOWN_TABLE");
                try(var r=st.executeQuery("SHOW CREATE TABLE "+name)){
                    if(!r.next())throw new IllegalStateException("MYSQL_MISSING_TABLE");
                    digest.update(r.getString(2).replaceAll(" AUTO_INCREMENT=\\d+","").getBytes(StandardCharsets.UTF_8));
                    digest.update((byte)0);
                }
            }
        }
        return digest.digest();
    }
    private static void checksum(Connection c,String name,byte[] checksum)throws SQLException{
        if(!"1".equals(scalar(c,"SELECT COUNT(*) FROM helm_schema_history WHERE migration_id=? AND checksum_sha256=? AND migration_state='applied'",name,checksum)))
            throw new IllegalStateException(GENERATION.equals(name)?"MYSQL_GENERATION_MISMATCH 目标代次不一致。":"MYSQL_SCHEMA_MISMATCH 版本校验失败 "+name);
    }
    static void verify(Connection c,MySqlSettings cfg)throws Exception{
        server(c);
        var actual=tables(c);
        if(actual.isEmpty())throw new IllegalStateException("MYSQL_EMPTY 数据库未安装。");
        var expected=new TreeSet<String>();
        for(String file:FILES)expected.addAll(statements(file).keySet());
        if(!actual.equals(expected))throw new IllegalStateException("MYSQL_SCHEMA_MISMATCH 表清单有缺失或未识别的增量。");
        if(!"0".equals(scalar(c,"SELECT COUNT(*) FROM helm_schema_history WHERE migration_state!='applied'"))||
           !String.valueOf(FILES.size()).equals(scalar(c,"SELECT COUNT(*) FROM helm_schema_history WHERE migration_id NOT LIKE 'structure-%' AND migration_id<>'deployment-generation'")))
            throw new IllegalStateException("MYSQL_SCHEMA_MISMATCH 迁移中断或版本过新。");
        checksum(c,GENERATION,token(cfg));
        try(var st=c.createStatement();var r=st.executeQuery("SELECT migration_id FROM helm_schema_history WHERE migration_id LIKE 'structure-%'")){
            while(r.next())if(!FILES.contains(r.getString(1).substring("structure-".length())))
                throw new IllegalStateException("MYSQL_SCHEMA_MISMATCH 未识别的结构版本。");
        }
        for(String file:FILES)checksum(c,file,hash(resource(file+".sql")));
        checksum(c,SHAPE,shape(c,actual));
        if(!cfg.generation.equals(scalar(c,"SELECT target_generation FROM helm_write_authority WHERE singleton_id=1")))
            throw new IllegalStateException("MYSQL_GENERATION_MISMATCH 目标代次不一致。");
    }
    private static final String GENERATION="deployment-generation";
    private static byte[] token(MySqlSettings cfg)throws Exception{
        return hash(cfg.generation.getBytes(StandardCharsets.UTF_8));
    }
    private static void verifyShape(Connection c,String table)throws Exception{
        String got=HexFormat.of().formatHex(shape(c,Set.of(table)));
        if(!got.equals(Shapes.FILES.path(table).asText()))throw new IllegalStateException("MYSQL_DDL_CONFLICT "+table);
    }
    private static class Shapes {
        static final com.fasterxml.jackson.databind.JsonNode FILES;
        static{
            try{FILES=J.parse(new String(resource("mysql-shapes.json"),StandardCharsets.UTF_8)).path("normalizedCreateSha256");}
            catch(Exception e){throw new IllegalStateException("MYSQL_MISSING_SHAPES");}
        }
    }
    private static void pause(String point){
        if(Db.probes()&&point.equals(System.getenv("MODEL_UI_DDL_PAUSE")))throw new IllegalStateException("MYSQL_DDL_INTERRUPTED "+point);
    }
    static void install(Connection c,MySqlSettings cfg,String action)throws Exception{
        server(c);
        boolean upgrade=action.endsWith("upgrade"),resume=action.startsWith("resume-");
        var existing=tables(c);
        if(!resume&&!upgrade&&!existing.isEmpty())throw new IllegalStateException("MYSQL_NOT_EMPTY 只允许向指定空库初始化。");
        if(resume||upgrade){
            if(!existing.contains("helm_schema_history"))throw new IllegalStateException("MYSQL_MISSING_HISTORY");
            // 只有当前发布清单明确认识、逐表核对结构通过的目标，才允许继续上次 DDL。
            for(String table:existing)verifyShape(c,table);
            if(scalar(c,"SELECT 1 FROM helm_schema_history WHERE migration_id=?",GENERATION)!=null)checksum(c,GENERATION,token(cfg));
            else if(!upgrade&&(!existing.equals(Set.of("helm_schema_history"))||scalar(c,"SELECT 1 FROM helm_schema_history LIMIT 1")!=null))
                throw new IllegalStateException("MYSQL_MISSING_GENERATION");
            if(upgrade){
                if(!existing.contains("helm_write_authority")||!"frozen".equals(scalar(c,"SELECT write_mode FROM helm_write_authority WHERE target_generation=?",cfg.generation)))
                    throw new IllegalStateException("MYSQL_UPGRADE_REQUIRES_FREEZE");
                if(!resume){
                    if(!"0".equals(scalar(c,"SELECT COUNT(*) FROM helm_schema_history WHERE migration_state!='applied'")))
                        throw new IllegalStateException("MYSQL_INTERRUPTED_MIGRATION 先核对中断步骤。");
                    String previous=scalar(c,"SELECT migration_id FROM helm_schema_history WHERE migration_id LIKE 'structure-%' ORDER BY started_ms DESC LIMIT 1");
                    if(previous==null)throw new IllegalStateException("MYSQL_MISSING_STRUCTURE");
                    checksum(c,previous,shape(c,existing));
                }
            }else{
                for(String table:existing)if(!table.equals("helm_schema_history")&&scalar(c,"SELECT 1 FROM "+table+" LIMIT 1")!=null)
                    throw new IllegalStateException("MYSQL_RESUME_NOT_EMPTY");
            }
        }else{
            try(Statement st=c.createStatement()){st.execute(statements("platform").get("helm_schema_history"));}
            verifyShape(c,"helm_schema_history");
            pause("history");
        }
        if(scalar(c,"SELECT 1 FROM helm_schema_history WHERE migration_id=?",GENERATION)==null)
            update(c,"INSERT INTO helm_schema_history(migration_id,checksum_sha256,migration_state,started_ms,finished_ms) VALUES(?,?,'applied',?,?)",GENERATION,token(cfg),Db.now(),Db.now());
        for(String file:FILES){
            byte[] digest=hash(resource(file+".sql"));
            String state=scalar(c,"SELECT migration_state FROM helm_schema_history WHERE migration_id=?",file);
            if("applied".equals(state)){checksum(c,file,digest);continue;}
            int step=0,finished=0;
            if(state==null)update(c,"INSERT INTO helm_schema_history(migration_id,checksum_sha256,migration_state,started_ms) VALUES(?,?,'running',?)",file,digest,Db.now());
            else{
                String current=scalar(c,"SELECT last_verified_step FROM helm_schema_history WHERE migration_id=? AND checksum_sha256=?",file,digest);
                if(!resume||current==null)throw new IllegalStateException("MYSQL_DDL_CONFLICT "+file);
                finished=Integer.parseInt(current);
                update(c,"UPDATE helm_schema_history SET migration_state='running' WHERE migration_id=?",file);
            }
            try(Statement st=c.createStatement()){
                for(var entry:statements(file).entrySet()){
                    String name=entry.getKey();
                    if(name.equals("helm_schema_history"))continue;
                    step++;
                    if(existing.contains(name)){
                        if(!resume||step>finished+1)throw new IllegalStateException("MYSQL_UNEXPECTED_TABLE "+name);
                    }else{
                        if(step<=finished)throw new IllegalStateException("MYSQL_MISSING_TABLE "+name);
                        st.execute(entry.getValue());
                        pause(file+"-"+step);
                    }
                    verifyShape(c,name);
                    update(c,"UPDATE helm_schema_history SET last_verified_step=? WHERE migration_id=?",step,file);
                }
                update(c,"UPDATE helm_schema_history SET migration_state='applied',finished_ms=? WHERE migration_id=?",Db.now(),file);
            }catch(Exception e){
                update(c,"UPDATE helm_schema_history SET migration_state='failed' WHERE migration_id=?",file);
                throw e;
            }
        }
        c.setAutoCommit(false);
        try{
            if(!upgrade){
                update(c,"INSERT INTO helm_write_authority(singleton_id,target_generation,fence_epoch,write_mode) VALUES(1,?,0,'frozen')",cfg.generation);
                for(String kind:List.of("agent","workflow","function","knowledge"))update(c,"INSERT INTO catalog_tree_versions(resource_kind) VALUES(?)",kind);
            }
            if(scalar(c,"SELECT target_token FROM helm_handoffs WHERE singleton_id=1")==null)
                update(c,"INSERT INTO helm_handoffs(singleton_id,target_token,updated_ms) VALUES(1,?,?)",UUID.randomUUID().toString(),Db.now());
            if(scalar(c,"SELECT migration_id FROM helm_schema_history WHERE migration_id=?",SHAPE)==null){
                long now=Db.now();
                update(c,"INSERT INTO helm_schema_history(migration_id,checksum_sha256,migration_state,started_ms,finished_ms) VALUES(?,?,'applied',?,?)",SHAPE,shape(c,tables(c)),now,now);
            }
            verify(c,cfg);
            c.commit();
        }catch(Exception e){c.rollback();throw e;}
        finally{c.setAutoCommit(true);}
    }
    static void requireReady(Connection c)throws SQLException{
        if(!"1".equals(scalar(c,"SELECT 1 FROM helm_handoffs WHERE singleton_id=1 AND import_guard IN ('clear','verified')"))||
           !"0".equals(scalar(c,"SELECT COUNT(*) FROM helm_import_runs WHERE import_state!='verified'")))
            throw new IllegalStateException("MYSQL_IMPORT_INCOMPLETE 尚未完成对账。");
    }
}
