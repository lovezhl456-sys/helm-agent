package local.modelui.persistence;

import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.UUID;
import local.modelui.core.J;
import local.modelui.core.MountedConfig;

import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;

/** 本地 SQLite 写入交接。仅由带显式旧目录的作业使用，服务进程只读取停写标记。 */
final class SourceHandoff {
    static final String PROTOCOL="helm-handoff-v1";
    static final String MARKER=".helm-maintenance";
    private SourceHandoff(){}
    private static String field(Connection c,String value)throws SQLException{
        return scalar(c,"SELECT "+value+" FROM helm_handoffs WHERE singleton_id=1");
    }
    private static String binding(Connection c)throws SQLException{
        return binding(c,field(c,"source_token"));
    }
    private static String binding(Connection c,String token)throws SQLException{
        return J.hashText(J.json(J.arr(scalar(c,"SELECT @@server_uuid"),scalar(c,"SELECT DATABASE()"),field(c,"target_token"),token)));
    }
    static void guard(Connection c,String action)throws SQLException{
        String phase=field(c,"phase");
        if(phase==null)throw new IllegalStateException("MYSQL_HANDOFF_MISSING");
        if(phase.equals("retired")&&!action.equals("restore-source"))throw new IllegalStateException("MYSQL_TARGET_RETIRED 此代次已退出交接。");
        if(!phase.equals("independent")&&!Objects.equals(binding(c),field(c,"LOWER(HEX(server_binding))")))
            throw new IllegalStateException("MYSQL_HANDOFF_IDENTITY_MISMATCH");
        if(!Set.of("activate","start").contains(action))return;
        if(phase.equals("draining"))throw new IllegalStateException("SOURCE_NOT_FROZEN");
        if(phase.equals("sealed")&&!"1".equals(scalar(c,"SELECT COUNT(*) FROM helm_import_runs WHERE import_state='verified' AND source_fingerprint=(SELECT snapshot_fingerprint FROM helm_handoffs WHERE singleton_id=1)")))
            throw new IllegalStateException("SOURCE_SNAPSHOT_UNVERIFIED");
    }
    static void activate(Connection c)throws SQLException{
        c.setAutoCommit(false);
        try{
            update(c,"UPDATE helm_handoffs SET phase='owned',updated_ms=? WHERE phase='sealed'",Db.now());
            if(update(c,"UPDATE helm_write_authority SET write_mode='serving',owner_id='unclaimed',lease_until_ms=0,fence_epoch=fence_epoch+1 WHERE singleton_id=1 AND write_mode='frozen'")!=1)
                throw new IllegalStateException("MYSQL_ALREADY_ACTIVE");
            c.commit();
        }catch(SQLException|RuntimeException e){c.rollback();throw e;}
        finally{c.setAutoCommit(true);}
    }
    static boolean accepts(Connection c,byte[] fingerprint)throws SQLException{
        return "1".equals(scalar(c,"SELECT 1 FROM helm_handoffs WHERE singleton_id=1 AND (phase='independent' OR (phase='sealed' AND snapshot_fingerprint=?))",fingerprint));
    }
    private static String marker(Connection c,MySqlSettings cfg)throws SQLException{
        return J.json(J.obj("generation",cfg.generation,"target",field(c,"target_token"),"source",field(c,"source_token"),"binding",binding(c)));
    }
    /** 对结果未知的外呼不尝试再次派发。恢复前由操作者逐项核对，授权文件只记脱敏指纹及外部核对凭据号。 */
    static void requireResolved(Connection c)throws Exception{
        Set<String> unknown=new TreeSet<>();
        var queries=Map.of(
            "model_calls","SELECT attempt_id FROM model_calls WHERE status IN ('unknown','dispatching')",
            "quality_calls","SELECT id FROM quality_calls WHERE state IN ('unknown','dispatching','started','running') OR json_extract(doc,'$.delivery')='unknown' OR json_extract(doc,'$.result.delivery')='unknown'",
            "run_nodes","SELECT run_id,"+(Db.mysql(c)?"COALESCE(node_id_raw,node_id)":"node_id")+" "+"""
                FROM run_nodes WHERE node_type IN ('api','tool') AND (status='running' OR
                json_extract(output_json,'$.delivery')='unknown' OR json_extract(error_json,'$.code')='API_OUTCOME_UNKNOWN' OR
                json_extract(output_json,'$.apiCall.delivery')='unknown' OR json_extract(error_json,'$.apiCall.delivery')='unknown')
                """);
        for(var entry:queries.entrySet()){
            try(var ps=Db.statement(c,entry.getValue());var rows=ps.executeQuery()){
                while(rows.next()){
                    String value=rows.getString(1)+(rows.getMetaData().getColumnCount()>1?"/"+rows.getString(2):"");
                    unknown.add(J.hashText(entry.getKey()+"/"+value));
                }
            }
        }
        if(unknown.isEmpty())return;
        String file=System.getenv("MODEL_UI_RECOVERY_CLEARANCE");
        if(file!=null&&Files.isRegularFile(Path.of(file),LinkOption.NOFOLLOW_LINKS)){
            var document=MountedConfig.mountedJson(file);
            for(var item:document.path("resolved")){
                if(!item.path("reviewer").asText("").isBlank()&&!item.path("receipt").asText("").isBlank()
                    &&Set.of("confirmed","not-sent").contains(item.path("decision").asText()))
                    unknown.remove(item.path("fingerprint").asText());
            }
        }
        if(!unknown.isEmpty()){
            System.out.println(J.json(J.obj("unconfirmed",unknown)));
            throw new IllegalStateException("SOURCE_OUTSTANDING_CALLS 需先核清未决外部调用。");
        }
    }
    private static void mark(Path marker,String generation)throws Exception{
        if(Files.exists(marker,LinkOption.NOFOLLOW_LINKS)){
            if(!Files.isRegularFile(marker,LinkOption.NOFOLLOW_LINKS)||!Files.readString(marker).equals(generation))
                throw new IllegalStateException("SOURCE_GENERATION_MISMATCH");
            return;
        }
        Path temp=Files.createTempFile(marker.getParent(),".handoff-",".pending",
            PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")));
        try(var channel=java.nio.channels.FileChannel.open(temp,StandardOpenOption.WRITE)){
            var bytes=java.nio.charset.StandardCharsets.US_ASCII.encode(generation);
            while(bytes.hasRemaining())channel.write(bytes);
            channel.force(true);
        }
        try{Files.createLink(marker,temp);}finally{Files.deleteIfExists(temp);}
        durable(marker.getParent());
    }
    private static void durable(Path directory)throws Exception{
        try(var handle=java.nio.channels.FileChannel.open(directory,StandardOpenOption.READ)){handle.force(true);}
    }
    static void change(Connection c,MySqlSettings cfg,String action)throws Exception{
        String path=System.getenv("MODEL_UI_LEGACY_DIR");
        if(path==null)throw new IllegalArgumentException("MISSING_LEGACY_DIR");
        Path source=Path.of(path).toRealPath(),db=source.resolve("workflows.sqlite3"),lock=source.resolve("service.lock"),marker=source.resolve(MARKER);
        if(!Files.isRegularFile(db,LinkOption.NOFOLLOW_LINKS)||!Files.isRegularFile(lock,LinkOption.NOFOLLOW_LINKS))
            throw new IllegalStateException("MISSING_SQLITE_SOURCE");
        if(!Files.readString(lock).equals(PROTOCOL))throw new IllegalStateException("SOURCE_UPGRADE_REQUIRED 请先部署支持停写标记的源端服务。");
        String phase=field(c,"phase");
        Path sourceId=source.resolve(".helm-source-id");
        if(action.equals("drain-source")){
            if(!Set.of("independent","draining").contains(phase)||scalar(c,"SELECT id FROM helm_import_runs LIMIT 1")!=null)
                throw new IllegalStateException("MYSQL_FRESH_GENERATION_REQUIRED");
            if(phase.equals("independent")){
                if(Files.exists(marker,LinkOption.NOFOLLOW_LINKS))throw new IllegalStateException("SOURCE_GENERATION_MISMATCH");
                if(!Files.exists(sourceId,LinkOption.NOFOLLOW_LINKS))mark(sourceId,UUID.randomUUID().toString());
                if(!Files.isRegularFile(sourceId,LinkOption.NOFOLLOW_LINKS))throw new IllegalStateException("SOURCE_ID_INVALID");
                String token=UUID.fromString(Files.readString(sourceId)).toString();
                update(c,"UPDATE helm_handoffs SET phase='draining',source_token=?,server_binding=UNHEX(?),updated_ms=? WHERE singleton_id=1",token,binding(c,token),Db.now());
            }
            if(!Files.readString(sourceId).equals(field(c,"source_token")))throw new IllegalStateException("SOURCE_ID_MISMATCH");
            mark(marker,marker(c,cfg));return;
        }
        if(phase.equals("independent")||!Files.isRegularFile(sourceId,LinkOption.NOFOLLOW_LINKS)||!Files.readString(sourceId).equals(field(c,"source_token"))
                ||!Files.isRegularFile(marker,LinkOption.NOFOLLOW_LINKS)||!Files.readString(marker).equals(marker(c,cfg)))
            throw new IllegalStateException("SOURCE_GENERATION_MISMATCH");
        int fd=Db.LibC.INSTANCE.open(lock.toString(),2);
        if(fd<0)throw new IllegalStateException("SOURCE_LOCK_UNAVAILABLE");
        try{
            if(Db.LibC.INSTANCE.flock(fd,2|4)!=0)throw new IllegalStateException("SOURCE_BUSY 先等旧进程停止并释放运行锁。");
            if(action.equals("restore-source")){
                // 先持久停用新写权，再允许源端重启。若中途进程丢失，可重提相同作业。
                requireResolved(c);
                try(var sqlite=DriverManager.getConnection("jdbc:sqlite:"+db.toUri().toASCIIString()+"?mode=ro")){requireResolved(sqlite);}
                if(update(c,"UPDATE helm_handoffs SET phase='retired',updated_ms=? WHERE singleton_id=1 AND phase<>'independent' AND EXISTS(SELECT 1 FROM helm_write_authority WHERE singleton_id=1 AND write_mode='frozen' AND first_business_write_ms IS NULL)",Db.now())!=1)
                    throw new IllegalStateException("MYSQL_ROLLBACK_DENIED");
                if(update(c,"UPDATE helm_write_authority SET owner_id='returned-to-source' ,fence_epoch=fence_epoch+1 WHERE singleton_id=1 AND write_mode='frozen' AND first_business_write_ms IS NULL")!=1)
                    throw new IllegalStateException("MYSQL_ROLLBACK_DENIED");
                Files.move(marker,source.resolve(".helm-returned-"+cfg.generation),StandardCopyOption.ATOMIC_MOVE);
                durable(source);
            }else{
                if(!"draining".equals(phase))throw new IllegalStateException("SOURCE_NOT_DRAINING");
                String target=System.getenv("MODEL_UI_SQLITE_SNAPSHOT");
                if(target==null)throw new IllegalArgumentException("MISSING_SNAPSHOT");
                Path destination=Path.of(target).toAbsolutePath();
                if(Files.exists(destination,LinkOption.NOFOLLOW_LINKS))throw new IllegalStateException("SOURCE_DESTINATION_EXISTS");
                Path staging=Files.createTempFile(destination.getParent(),".sqlite-",".pending",PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------")));
                try(var sqlite=(org.sqlite.SQLiteConnection)DriverManager.getConnection("jdbc:sqlite:"+db.toUri().toASCIIString()+"?mode=ro")){
                    if(!"8".equals(scalar(sqlite,"PRAGMA user_version")))throw new IllegalStateException("SOURCE_INVALID");
                    int rc=sqlite.getDatabase().backup("main",staging.toString(),null);
                    if(rc!=0)throw new IllegalStateException("SOURCE_BACKUP_FAILED "+rc);
                    String queues=scalar(sqlite,"SELECT count(*) FROM runs WHERE terminal_ms IS NULL");
                    String approvals=scalar(sqlite,"SELECT count(*) FROM approvals WHERE status='pending'");
                    String calls=scalar(sqlite,"SELECT count(*) FROM quality_calls WHERE state IN ('dispatching','unknown','started','running')");
                    System.out.println(J.json(J.obj("unfinishedRuns",queues,"pendingApprovals",approvals,"unconfirmedCalls",calls)));
                }
                Files.createLink(destination,staging);
                Files.delete(staging);
                durable(destination.getParent());
                String fingerprint=HexFormat.of().withUpperCase().formatHex(MySqlSource.digest(destination));
                update(c,"UPDATE helm_handoffs SET snapshot_fingerprint=UNHEX(?),phase='sealed',updated_ms=? WHERE singleton_id=1",fingerprint,Db.now());
            }
        }finally{Db.LibC.INSTANCE.close(fd);}
    }
}
