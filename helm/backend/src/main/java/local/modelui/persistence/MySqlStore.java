package local.modelui.persistence;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.LongAdder;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.RuntimeWindow;

import static local.modelui.persistence.MySqlSchema.lock;
import static local.modelui.persistence.MySqlSchema.requireReady;
import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;
import static local.modelui.persistence.MySqlSchema.verify;

/** 短事务复用连接。写权由常驻连接、代次、单调递增栅栏和数据库时钟共同确认。 */
public final class MySqlStore implements AutoCloseable {
    public static final String CLOCK="CAST(UNIX_TIMESTAMP(CURRENT_TIMESTAMP(3))*1000 AS UNSIGNED)";
    private static final int LEASE_MS=30000;
    private final MySqlSettings settings;
    private final Connection anchor;
    private final String owner=UUID.randomUUID().toString();
    private final ArrayBlockingQueue<Connection> idle=new ArrayBlockingQueue<>(12);
    private final ScheduledExecutorService heartbeat=Executors.newSingleThreadScheduledExecutor(r->{
        Thread t=new Thread(r,"mysql-authority");t.setDaemon(true);return t;
    });
    private final Semaphore permits=new Semaphore(16,true);
    private final long epoch,connectionId;
    private volatile boolean lost,closed;
    private volatile long lastRenewed, lostAt;
    private volatile String recovery="idle";
    private final boolean restartOnLoss="restart".equals(System.getenv("MODEL_UI_FENCE_ACTION"));
    private final LongAdder lockTimeouts=new LongAdder(),poolTimeouts=new LongAdder();
    private final RuntimeWindow lockWait=new RuntimeWindow(),writeTime=new RuntimeWindow();
    private static final ThreadLocal<Boolean> writes=new ThreadLocal<>();
    final boolean readOnly;
    private final Db.WriteGuard guard;

    MySqlStore(Db.WriteGuard guard) throws Exception {
        this.guard = guard;
        settings=new MySqlSettings();
        readOnly=settings.verifier;
        anchor=settings.open();
        try{
            if(!readOnly)lock(anchor,settings);
            verify(anchor,settings);
            SourceHandoff.guard(anchor,"start");
            requireReady(anchor);
            MySqlVault.verify(anchor);
            connectionId=Long.parseLong(scalar(anchor,"SELECT CONNECTION_ID()"));
            if(!readOnly){
                anchor.setAutoCommit(false);
                int claimed=update(anchor,"UPDATE helm_write_authority SET owner_id=?,lease_until_ms="+CLOCK+"+?,fence_epoch=fence_epoch+1 WHERE singleton_id=1 AND target_generation=? AND write_mode='serving'",
                    owner,LEASE_MS,settings.generation);
                if(claimed!=1)throw new IllegalStateException("MYSQL_FROZEN 目标未交接写入权。");
                MySqlLeases.afterTakeover(anchor);
                anchor.commit();anchor.setAutoCommit(true);
            }
            epoch=Long.parseLong(scalar(anchor,"SELECT fence_epoch FROM helm_write_authority WHERE singleton_id=1"));
            if(!readOnly){
                lastRenewed=Db.now();
                heartbeat.scheduleWithFixedDelay(this::renew,5,5,TimeUnit.SECONDS);
            }
        }catch(Exception|Error e){anchor.close();throw e;}
    }
    private void renew(){
        if(lost||closed)return;
        try{
            anchor.setAutoCommit(false);
            try{
                // 取锁后再读取数据库时钟，避免等待期间过期的租约被旧语句恢复。
                fence(anchor,true);
                if(update(anchor,"UPDATE helm_write_authority SET lease_until_ms="+CLOCK+"+? WHERE singleton_id=1 AND owner_id=? AND fence_epoch=? AND write_mode='serving' AND lease_until_ms>"+CLOCK+" AND IS_USED_LOCK(?)=CONNECTION_ID()",
                    LEASE_MS,owner,epoch,settings.lock)!=1)throw new SQLException("租约已终止。");
                anchor.commit();
                lastRenewed=Db.now();
            }catch(SQLException|ApiError e){anchor.rollback();throw e;}
            finally{anchor.setAutoCommit(true);}
            MySqlLeases.renew(anchor);
            return;
        }catch(SQLException busy){
            // 等待业务事务时有可能先达到 8 秒行锁超时。只有原连接、代次和有效期都仍可确认才允许下轮续租。
            if(busy.getErrorCode()==1205&&!lost){
                lockTimeouts.increment();
                try{fence(anchor,false);return;}catch(SQLException|ApiError expired){/* 失去所有权。 */}
            }
        }catch(ApiError expired){/* 迟到的服务不能重新取得写权。 */}
        if(closed)return;
        lostAt=Db.now();lost=true;
        try{anchor.close();}catch(SQLException ignored){/* 断开持锁会话，换代后旧事务无法通过栅栏。 */}
        System.err.println("MYSQL_FENCE_LOST 已停止接收写入。");
        recovery=restartOnLoss?"checking":"manual";
        if(restartOnLoss&&!closed)heartbeat.scheduleWithFixedDelay(this::verifyRestart,3,5,TimeUnit.SECONDS);
        else heartbeat.shutdown();
    }
    // 不在旧 JVM 中重领或清锁。仅在原代次、原所有者、无其他写入者且未冻结时退出，由容器重新执行完整启动校验。
    private void verifyRestart(){
        if(closed||!lost||readOnly)return;
        try(var c=settings.open()){
            String state=scalar(c,"""
                SELECT CASE WHEN target_generation<>? THEN 'superseded'
                            WHEN write_mode<>'serving' THEN 'maintenance'
                            WHEN fence_epoch<>? OR NOT (owner_id<=>?) THEN 'superseded'
                            WHEN IS_FREE_LOCK(?)=1 THEN 'restart' ELSE 'occupied' END
                FROM helm_write_authority WHERE singleton_id=1
                """,settings.generation,epoch,owner,settings.lock);
            recovery=Objects.requireNonNullElse(state,"manual");
            if(!"restart".equals(state)){
                if("superseded".equals(state))heartbeat.shutdown();
                return;
            }
        }catch(SQLException unavailable){recovery="waiting_database";return;}
        if(closed)return;
        System.err.println("MYSQL_FENCE_RESTART 已确认原代次可重启，将重新执行写入权检查。");
        // 避免 JVM 关闭钩子等待当前心跳线程。
        heartbeat.shutdown();
        new Thread(()->{if(!closed)System.exit(75);},"mysql-restart").start();
    }
    boolean lost(){return lost;}
    ObjectNode status(){
        return J.obj("engine","mysql","writer",lost?"lost":readOnly?"verify":"serving","recovery",recovery,
            "onLoss",!readOnly&&restartOnLoss?"restart":"manual","epoch",epoch,"lastRenewMs",lastRenewed,
            "lostMs",lostAt,"leaseMs",LEASE_MS,"lockWaitMs",lockWait.summary(),"writeMs",writeTime.summary(),
            "lockTimeouts",lockTimeouts.sum(),"poolTimeouts",poolTimeouts.sum(),"inUse",16-permits.availablePermits());
    }
    private void fence(Connection c,boolean lock)throws SQLException{
        if(lost||!"1".equals(scalar(c,"SELECT 1 FROM helm_write_authority WHERE singleton_id=1 AND target_generation=? AND fence_epoch=? AND owner_id=? AND write_mode='serving' AND lease_until_ms>"+CLOCK+" AND IS_USED_LOCK(?)=?"+(lock?" FOR UPDATE":""),
            settings.generation,epoch,owner,settings.lock,connectionId)))throw new ApiError(503,"MYSQL_FENCE_LOST","数据库写入权已变更。");
    }
    private Connection borrow()throws SQLException{
        Connection c;
        while((c=idle.poll())!=null){
            try{if(c.isValid(2))return c;}catch(SQLException ignored){}
            try{c.close();}catch(SQLException ignored){}
        }
        return settings.open();
    }
    public static void changed(int rows){if(rows>0&&writes.get()!=null)writes.set(true);}
    static void prohibit(){throw new ApiError(503,"DATABASE_READ_ONLY","当前为只读核验，不能执行此操作。");}
    boolean ready(Connection c)throws SQLException{
        if(readOnly)return settings.generation.equals(scalar(c,"SELECT target_generation FROM helm_write_authority WHERE singleton_id=1"));
        fence(c,false);return true;
    }
    <T>T run(boolean write,Db.Work<T> fn)throws Exception{
        if(write&&lost)throw new ApiError(503,"MYSQL_FENCE_LOST","数据库写入权已变更。");
        if(!permits.tryAcquire(8,TimeUnit.SECONDS)){
            poolTimeouts.increment();
            throw new ApiError(503,"DATABASE_BUSY","数据库繁忙，请稍后重试。");
        }
        Connection c=null;
        boolean recycle=false;
        long acquired=0;
        Boolean outer=writes.get();
        try{
            c=borrow();
            c.setReadOnly(!write||readOnly);
            c.setAutoCommit(false);
            if(write&&!readOnly){
                long start=System.nanoTime();
                try{fence(c,true);}finally{lockWait.since(start);}
                acquired=System.nanoTime();
                writes.set(false);MySqlCatalog.begin();
                guard.check(c);
            }
            T value=fn.run(c);
            if(write&&!readOnly){
                if(Boolean.TRUE.equals(writes.get()))MySqlCatalog.flush(c);
                // JDBC 批写同样要在提交前验证租约，不能仅依赖 Db.exec 的计数。
                fence(c,false);
                if(Boolean.TRUE.equals(writes.get()))update(c,"UPDATE helm_write_authority SET first_business_write_ms="+CLOCK+" WHERE singleton_id=1 AND first_business_write_ms IS NULL");
            }
            c.commit();
            recycle=true;
            return value;
        }catch(Exception|Error e){
            if(e instanceof SQLException sql&&sql.getErrorCode()==1205)lockTimeouts.increment();
            if(c!=null)try{c.rollback();recycle=true;}catch(SQLException ignored){}
            throw e;
        }finally{
            if(acquired!=0)writeTime.since(acquired);
            if(write&&!readOnly)MySqlCatalog.end();
            if(outer==null)writes.remove();else writes.set(outer);
            if(c!=null&&(!recycle||lost||!idle.offer(c)))try{c.close();}catch(SQLException ignored){}
            permits.release();
        }
    }
    @Override public void close()throws SQLException{
        closed=true;
        lost=true;
        heartbeat.shutdownNow();
        try{heartbeat.awaitTermination(3,TimeUnit.SECONDS);}catch(InterruptedException e){Thread.currentThread().interrupt();}
        for(Connection c:idle)try{c.close();}catch(SQLException ignored){}
        anchor.close();
    }
}
