package local.modelui.persistence;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sun.jna.Library;
import com.sun.jna.Native;
import com.sun.jna.Platform;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Objects;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.Timestamps;

public final class Db implements AutoCloseable {
    public final Path dir;
    private final MySqlStore mysql;
    private final String url;
    // Web 端口先于 ApplicationReadyEvent 开放。恢复工作完成前不可读取待清理的旧记录或接收新任务。
    private volatile boolean recovered;
    public void markRecovered(){recovered=true;}
    public boolean recovering(){return !verifying()&&!recovered;}
    public boolean draining(){return mysql==null?Files.exists(dir.resolve(SourceHandoff.MARKER),LinkOption.NOFOLLOW_LINKS):mysql.lost();}
    public ObjectNode storeStatus(){
        return mysql==null?J.obj("engine","sqlite","writer",draining()?"maintenance":"serving","recovery","manual"):mysql.status();
    }
    public boolean verifying(){return mysql!=null&&mysql.readOnly;}
    public boolean ready(){return read(c->mysql==null?one(c,"SELECT 1")!=null:mysql.ready(c));}
    public String engine(){return mysql==null?"sqlite":"mysql";}
    public static boolean mysql(Connection c){return !(c instanceof org.sqlite.SQLiteConnection);}
    private final int fd;
    private final Connection anchor;
    private final Path timing;
    private long change;
    @FunctionalInterface
    public interface WriteGuard {
        void check(Connection connection) throws SQLException;
    }

    @FunctionalInterface
    public interface RunEventListener {
        // 使用当前写事务。失败须回滚事件和关联记录，不能等提交后再补写。
        void onEvent(Connection connection, String run, String kind) throws SQLException;
    }

    private record PendingEvents(Connection connection, RunEventListener listener, Map<String, Long> sequence) {}
    private static final ThreadLocal<PendingEvents> pending = new ThreadLocal<>();
    private final RunEventListener runEvents;
    private final WriteGuard guard;

    private static final String[] MIGRATIONS={"001_runtime","002_model_receipts","003_workflows","004_mcp",
            "005_quality_base","006_quality_inspection","007_quality_repair","008_quality_experiments"};
    interface LibC extends Library {
        LibC INSTANCE = Native.load(Platform.C_LIBRARY_NAME, LibC.class);
        int open(String path,int flags); int flock(int fd,int operation); int close(int fd);
    }
    @FunctionalInterface public interface Work<T> { T run(Connection c) throws Exception; }
    public Db(Path dataDir, RunEventListener runEvents, WriteGuard guard) throws Exception {
        this.guard = Objects.requireNonNull(guard);
        this.runEvents = Objects.requireNonNull(runEvents);
        dir=dataDir.toAbsolutePath();
        if (!Files.exists(dir)) Files.createDirectories(dir,PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rwx------")));
        if (Files.getPosixFilePermissions(dir).stream().anyMatch(p->!p.name().startsWith("OWNER_")))
            throw new IOException("运行目录应为本用户专用（0700）。");
        Path lock=privateFile("service.lock");
        fd=LibC.INSTANCE.open(lock.toString(),2);
        if (fd < 0 || LibC.INSTANCE.flock(fd,2|4)!=0) {
            if(fd>=0) LibC.INSTANCE.close(fd);
            throw new IOException("运行库已有服务实例或无法取得进程锁。");
        }
        Connection openDatabase=null;
        try {
            if(MySqlSettings.enabled()){
                url=null;timing=null;anchor=null;
                mysql=new MySqlStore(guard);
                return;
            }
            mysql=null;
            if(draining())throw new IllegalStateException("SOURCE_FROZEN 旧运行库已停写，禁止自动重新启动。");
            url="jdbc:sqlite:"+privateFile("workflows.sqlite3");
            timing=probes()&&"1".equals(System.getenv("MODEL_UI_TEST_TIMING"))?privateFile("commits.tsv"):null;
            // 服务空闲时保持 WAL 共享内存可用，让只读进程也能打开正在使用的数据库。
            openDatabase=connect();
            try (var s=openDatabase.createStatement()) { s.execute("PRAGMA journal_mode=WAL"); }
            tx(c->{migrate(c);return null;});
            one(openDatabase,"SELECT count(*) AS tables FROM sqlite_schema");
            Files.writeString(lock,SourceHandoff.PROTOCOL,StandardOpenOption.TRUNCATE_EXISTING);
            anchor=openDatabase;
        } catch(Exception|Error e) {
            try { if(openDatabase!=null)openDatabase.close(); }
            finally { LibC.INSTANCE.close(fd); }
            throw e;
        }
    }
    private Path privateFile(String name) throws IOException {
        Path file=dir.resolve(name);
        try { Files.createFile(file,PosixFilePermissions.asFileAttribute(PosixFilePermissions.fromString("rw-------"))); }
        catch(FileAlreadyExistsException ok) { if(!Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS))throw new IOException("运行文件必须为普通文件。");Files.setPosixFilePermissions(file,PosixFilePermissions.fromString("rw-------")); }
        return file;
    }
    public static boolean probes(){return "1".equals(System.getenv("MODEL_UI_ACCEPTANCE_PROBES"));}
    private Connection connect() throws SQLException {
        Connection c=DriverManager.getConnection(url);
        try(var s=c.createStatement()) {
            s.execute("PRAGMA busy_timeout=3000");s.execute("PRAGMA foreign_keys=ON");s.execute("PRAGMA synchronous=FULL");
        } catch(SQLException e){c.close();throw e;}
        return c;
    }
    private void migrate(Connection c) throws Exception {
        int version=one(c,"PRAGMA user_version").path("user_version").asInt();
        if(version<0||version>MIGRATIONS.length) throw new IllegalStateException("未知运行库版本 "+version);
        for(int i=version;i<MIGRATIONS.length;i++) {
            try(var in=Objects.requireNonNull(Db.class.getResourceAsStream("/migrations/"+MIGRATIONS[i]+".sql"));var s=c.createStatement()) {
                String sql=new String(in.readAllBytes(),StandardCharsets.UTF_8).replaceAll("(?m)^\\s*--[^\\n]*","");
                for(String part:sql.split(";")) if(!part.isBlank()) s.execute(part);
                if(i==6)QualityProbe.pause(dir,"quality-migration");
                s.execute("PRAGMA user_version="+(i+1));
            }
        }
    }
    public <T>T read(Work<T> fn){return transaction(false,fn);}
    public <T>T tx(Work<T> fn){return transaction(true,fn);}
    // 一个外部质量命令的领域写入、审计和幂等回执共同提交。
    private final ThreadLocal<Connection> commandConnection=new ThreadLocal<>();
    // SQLite 同一时间只能提交一个写事务。持久任务和在线请求按到达顺序等待，避免反复争锁和退避。
    private final java.util.concurrent.locks.ReentrantLock writer=new java.util.concurrent.locks.ReentrantLock(true);
    public <T>T command(Work<T> action){
        return tx(c->{
            commandConnection.set(c);
            try{return action.run(c);}
            finally{commandConnection.remove();}
        });
    }
    private <T> T withRunEvents(Connection c, Work<T> work, Map<String, Long> sequence) throws Exception {
        var outer = pending.get();
        pending.set(new PendingEvents(c, runEvents, sequence));
        try {
            return work.run(c);
        } finally {
            if (outer == null) pending.remove();
            else pending.set(outer);
        }
    }

    private <T>T transaction(boolean write,Work<T> fn) {
        Connection current=commandConnection.get();
        if(current!=null){
            try{return fn.run(current);}
            catch(RuntimeException e){throw e;}
            catch(Exception e){traceFailure(e);throw new ApiError(503,"STORE_UNAVAILABLE","质量命令执行失败。");}
        }
        // 数据库提交后才可唤醒事件流订阅者，任一存储引擎回滚时都丢弃本次序号。
        Map<String, Long> sequence = write ? new LinkedHashMap<>() : Map.of();
        Work<T> work = write ? c -> withRunEvents(c, fn, sequence) : fn;
        long startLock=timing!=null&&write?System.nanoTime():0;
        if(mysql!=null){
            try{
                T result = mysql.run(write, work);
                if (!sequence.isEmpty()) committed(sequence);
                return result;
            }catch(RuntimeException e){throw e;}
             catch(Exception e){traceFailure(e);throw new ApiError(503,"STORE_UNAVAILABLE","MySQL 暂时不可用。");}
        }
        if(write)writer.lock();
        try(Connection c=connect();Statement s=c.createStatement()){
            s.execute(write?"BEGIN IMMEDIATE":"BEGIN");
            if(startLock!=0){
                long waited=(System.nanoTime()-startLock)/1000;
                try{Files.writeString(dir.resolve("lock-us.tsv"),waited+"\n",StandardOpenOption.APPEND,StandardOpenOption.CREATE);}
                catch(IOException ignored){/* 仅统计验收库。 */}
            }
            try {
                if(write)guard.check(c);
                T out = work.run(c);
                s.execute("COMMIT");
                if (!sequence.isEmpty()) committed(sequence);
                return out;
            } catch(Exception|Error e) {
                try{s.execute("ROLLBACK");}catch(SQLException ignored){}
                throw e;
            }
        } catch(RuntimeException e){throw e;}
          catch(Exception e){traceFailure(e);throw new ApiError(503,"STORE_UNAVAILABLE","运行库暂时不可用。");}
          finally{if(write)writer.unlock();}
    }
    private static void traceFailure(Exception e){
        if(probes()&&"1".equals(System.getenv("MODEL_UI_QUALITY_TRACE")))e.printStackTrace();
    }
    private synchronized void committed(Map<String,Long> runs) {
        if(timing!=null) {
            long micros=now()*1000;
            try(var out=Files.newBufferedWriter(timing,StandardCharsets.UTF_8,StandardOpenOption.APPEND)) {
                for(var e:runs.entrySet()) out.write(e.getKey()+"\t"+e.getValue()+"\t"+micros+"\n");
            } catch(IOException e){System.err.println("隔离验收计时文件写入失败");}
        }
        change++;notifyAll();
    }
    public synchronized long changes(){return change;}
    public synchronized void awaitChange(long seen,long ms) throws InterruptedException {if(change==seen)wait(ms);}
    public static PreparedStatement statement(Connection c,String sql,Object...args)throws SQLException{
        return mysql(c)?MySqlDialect.prepare(c,sql,args):bind(c,sql,args);
    }
    static PreparedStatement bind(Connection c,String sql,Object[] args)throws SQLException{
        PreparedStatement s=c.prepareStatement(sql);
        for(int i=0;i<args.length;i++){Object x=args[i];s.setObject(i+1,x instanceof JsonNode j?J.json(j):x);}
        return s;
    }
    private static ObjectNode row(ResultSet r)throws SQLException {
        ObjectNode out=J.obj();var meta=r.getMetaData();
        for(int i=1;i<=meta.getColumnCount();i++)out.set(meta.getColumnLabel(i),J.tree(r.getObject(i)));
        if(mysql(r.getStatement().getConnection()))MySqlDialect.resolve(r,out);
        return out;
    }
    public static ObjectNode one(Connection c,String sql,Object...args)throws SQLException{
        try(var s=statement(c,sql,args);var rs=s.executeQuery()){return rs.next()?row(rs):null;}
    }
    public static ArrayNode all(Connection c,String sql,Object...args)throws SQLException{
        ArrayNode out=J.arr();try(var s=statement(c,sql,args);var rs=s.executeQuery()){while(rs.next())out.add(row(rs));}return out;
    }
    public static int exec(Connection c,String sql,Object...args)throws SQLException{
        if(!mysql(c))try(var s=statement(c,sql,args)){return s.executeUpdate();}
        String text=sql.strip();
        if(text.startsWith("CREATE ")&&text.contains("IF NOT EXISTS"))return 0;
        if(c.isReadOnly())MySqlStore.prohibit();
        Integer n=MySqlCatalog.change(c,text,args);
        if(n==null)try(var s=statement(c,sql,args)){
            n=s.executeUpdate();
            if(n>0)MySqlCatalog.after(c,text,args);
        }
        MySqlStore.changed(n);
        return n;
    }
    public static long event(Connection c,String run,String kind,String node,String edge,JsonNode data)throws SQLException{
        var events = pending.get();
        if (events == null || events.connection() != c) throw new SQLException("运行事件须在当前写事务内记录。");
        long at=now();
        if(exec(c,"UPDATE runs SET last_seq=last_seq+1,updated_ms=? WHERE id=?",at,run)!=1)throw new SQLException("运行记录不存在。");
        long seq=one(c,"SELECT last_seq FROM runs WHERE id=?",run).path("last_seq").asLong();
        exec(c,"INSERT INTO run_events(run_id,seq,kind,node_id,edge_id,payload_json,at_ms) VALUES(?,?,?,?,?,?,?)",run,seq,kind,node,edge,J.json(data),at);
        events.listener().onEvent(c, run, kind);
        events.sequence().put(run, seq);
        return seq;
    }
    public static long now(){return System.currentTimeMillis();}
    public static String stamp(long epoch){return Timestamps.stamp(epoch);}
    public void close() throws SQLException {
        try { if(mysql!=null)mysql.close();else anchor.close(); } finally { LibC.INSTANCE.close(fd); }
    }
}
