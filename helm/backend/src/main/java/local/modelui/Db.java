package local.modelui;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.*;
import com.sun.jna.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.PosixFilePermissions;
import java.sql.*;
import java.time.Instant;
import java.time.format.DateTimeFormatterBuilder;
import java.util.*;

public final class Db implements AutoCloseable {
    public final Path dir;
    private final MySqlStore mysql;
    private final String url;
    // Web 端口先于 ApplicationReadyEvent 开放。恢复工作完成前不可读取待清理的旧记录或接收新任务。
    private volatile boolean recovered;
    void markRecovered(){recovered=true;}
    boolean recovering(){return !verifying()&&!recovered;}
    boolean draining(){return mysql==null?Files.exists(dir.resolve(SourceHandoff.MARKER),LinkOption.NOFOLLOW_LINKS):mysql.lost();}
    ObjectNode storeStatus(){
        return mysql==null?J.obj("engine","sqlite","writer",draining()?"maintenance":"serving","recovery","manual"):mysql.status();
    }
    boolean verifying(){return mysql!=null&&mysql.readOnly;}
    boolean ready(){return read(c->mysql==null?one(c,"SELECT 1")!=null:mysql.ready(c));}
    String engine(){return mysql==null?"sqlite":"mysql";}
    static boolean mysql(Connection c){return !(c instanceof org.sqlite.SQLiteConnection);}
    private final int fd;
    private final Connection anchor;
    private final Path timing;
    private long change;
    private static final ThreadLocal<Map<String,Long>> pending = new ThreadLocal<>();
    private static final String[] MIGRATIONS={"001_runtime","002_model_receipts","003_workflows","004_mcp",
            "005_quality_base","006_quality_inspection","007_quality_repair","008_quality_experiments"};
    private static final java.time.format.DateTimeFormatter TIME = new DateTimeFormatterBuilder().appendInstant(3).toFormatter();
    interface LibC extends Library {
        LibC INSTANCE = Native.load(Platform.C_LIBRARY_NAME, LibC.class);
        int open(String path,int flags); int flock(int fd,int operation); int close(int fd);
    }
    @FunctionalInterface public interface Work<T> { T run(Connection c) throws Exception; }
    public Db(Path dataDir) throws Exception {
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
                mysql=new MySqlStore();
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
    <T>T command(Work<T> action){
        return tx(c->{
            commandConnection.set(c);
            try{return action.run(c);}
            finally{commandConnection.remove();}
        });
    }
    private <T>T transaction(boolean write,Work<T> fn) {
        Connection current=commandConnection.get();
        if(current!=null){
            try{return fn.run(current);}
            catch(RuntimeException e){throw e;}
            catch(Exception e){traceFailure(e);throw new ApiError(503,"STORE_UNAVAILABLE","质量命令执行失败。");}
        }
        long startLock=timing!=null&&write?System.nanoTime():0;
        if(mysql!=null){
            try{
                if(write)pending.set(new LinkedHashMap<>());
                T result=mysql.run(write,fn);
                if(write&&!pending.get().isEmpty())committed(pending.get());
                return result;
            }catch(RuntimeException e){throw e;}
             catch(Exception e){traceFailure(e);throw new ApiError(503,"STORE_UNAVAILABLE","MySQL 暂时不可用。");}
             finally{if(write)pending.remove();}
        }
        if(write)writer.lock();
        try(Connection c=connect();Statement s=c.createStatement()){
            s.execute(write?"BEGIN IMMEDIATE":"BEGIN");
            if(startLock!=0){
                long waited=(System.nanoTime()-startLock)/1000;
                try{Files.writeString(dir.resolve("lock-us.tsv"),waited+"\n",StandardOpenOption.APPEND,StandardOpenOption.CREATE);}
                catch(IOException ignored){/* 仅统计验收库。 */}
            }
            if(write) pending.set(new LinkedHashMap<>());
            try {
                if(write)TeamAccess.checkRevision(c,TeamAccess.current());
                T out=fn.run(c);s.execute("COMMIT");
                if(write&&!pending.get().isEmpty()) committed(pending.get());
                return out;
            } catch(Exception|Error e) {
                try{s.execute("ROLLBACK");}catch(SQLException ignored){}
                throw e;
            } finally {if(write)pending.remove();}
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
    synchronized long changes(){return change;}
    synchronized void awaitChange(long seen,long ms) throws InterruptedException {if(change==seen)wait(ms);}
    static PreparedStatement statement(Connection c,String sql,Object...args)throws SQLException{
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
        long at=now();
        if(exec(c,"UPDATE runs SET last_seq=last_seq+1,updated_ms=? WHERE id=?",at,run)!=1)throw new SQLException("运行记录不存在。");
        long seq=one(c,"SELECT last_seq FROM runs WHERE id=?",run).path("last_seq").asLong();
        exec(c,"INSERT INTO run_events(run_id,seq,kind,node_id,edge_id,payload_json,at_ms) VALUES(?,?,?,?,?,?,?)",run,seq,kind,node,edge,J.json(data),at);
        QualityTrace.event(c,run,kind);
        if(pending.get()!=null)pending.get().put(run,seq);
        return seq;
    }
    public static long now(){return System.currentTimeMillis();}
    public static String stamp(long epoch){return TIME.format(Instant.ofEpochMilli(epoch));}
    public void close() throws SQLException {
        try { if(mysql!=null)mysql.close();else anchor.close(); } finally { LibC.INSTANCE.close(fd); }
    }
}
