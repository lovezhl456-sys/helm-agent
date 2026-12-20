package local.modelui.persistence;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import java.util.Set;

import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;

/** 证据索引逐次发放令牌。其他五类后台任务由同一个已取得写权的服务续租。 */
public final class MySqlLeases {
    private static final Set<String> WORKERS=Set.of("standards","inspections","repairs","batches","outcomes");
    private static final Map<String,String> OWNERS=new java.util.concurrent.ConcurrentHashMap<>();
    private MySqlLeases(){}
    public static void project(Connection c,String kind,JsonNode doc)throws SQLException{
        String id=doc.path("id").asText();
        if(kind.equals("jobs")){
            boolean claimed=doc.path("status").asText().equals("leased");
            int n=update(c,"UPDATE quality_jobs SET lease_owner=?,lease_until_ms=?,lease_epoch=? WHERE id=?",
                claimed?doc.path("owner").asText(null):null,claimed?doc.path("leaseUntil").asLong():null,doc.path("attempt").asLong(),id);
            if(n!=1)throw new SQLException("证据索引租约不一致。");
            return;
        }
        if(!WORKERS.contains(kind))return;
        String owner=doc.path(kind.equals("outcomes")?"queryWorker":"worker").asText(null);
        if(owner!=null)OWNERS.put(kind,owner);
        String until=owner==null?"NULL":MySqlStore.CLOCK+"+30000";
        int n=update(c,"UPDATE quality_"+kind+" SET lease_epoch=lease_epoch+IF(? IS NOT NULL AND NOT (lease_owner<=>?),1,0),lease_owner=?,lease_until_ms="+until+" WHERE id=?",owner,owner,owner,id);
        if(n!=1)throw new SQLException("后台任务租约不一致。");
    }
    static void renew(Connection c)throws SQLException{
        for(var lease:OWNERS.entrySet()){
            update(c,"UPDATE quality_"+lease.getKey()+" SET lease_until_ms="+MySqlStore.CLOCK+"+30000 WHERE lease_owner=? AND lease_until_ms>"+MySqlStore.CLOCK,lease.getValue());
        }
    }
    static void afterTakeover(Connection c)throws SQLException{
        // 调用前已获取数据库级排他锁和新的写入代次。证据索引另有独立截止时间，保留到期接管语义。
        int changed=0;
        for(String table:WORKERS)
            changed+=update(c,"UPDATE quality_"+table+" SET lease_owner=NULL,lease_until_ms=NULL WHERE lease_owner IS NOT NULL");
        if(changed>0)update(c,"UPDATE helm_write_authority SET first_business_write_ms="+MySqlStore.CLOCK+" WHERE singleton_id=1 AND first_business_write_ms IS NULL");
    }
    public static long now(Connection c)throws SQLException{
        return Long.parseLong(scalar(c,"SELECT "+MySqlStore.CLOCK));
    }
    public static boolean ownsJob(Connection c,JsonNode task)throws SQLException{
        return "1".equals(scalar(c,"SELECT 1 FROM quality_jobs WHERE id=? AND state='leased' AND lease_owner=? AND lease_epoch=? AND lease_until_ms>"+MySqlStore.CLOCK+" FOR UPDATE",
            task.path("id").asText(),task.path("owner").asText(),task.path("attempt").asLong()));
    }
}
