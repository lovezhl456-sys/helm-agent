package local.modelui.logs;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import local.modelui.access.QualityEvidencePolicy;
import local.modelui.access.TeamAccess;
import local.modelui.access.TeamEvidence;
import local.modelui.persistence.Db;
import local.modelui.persistence.SqlQuery;

/**
 * 进程内的字符索引。只保留可见字段的字符、相邻字符哈希位图，不留原文或查询词。
 * 位图只负责排除不可能命中的已结算请求。碰撞、未结算、版本变化一律回到原证据精确匹配。
 */
public final class RequestTerms {
    public enum Source { LIVE, ARCHIVE, REPLAY, QUALITY, SAMPLE }
    public record Ref(String id,long modified,long sequence,long revision,boolean settled) {}
    private record Key(String database,String scope,boolean masked,String id) {}
    private record Stamp(Source source,long modified,long sequence,long revision) {
        boolean covers(Source kind,Ref ref){
            return (source==kind||source==Source.QUALITY&&kind==Source.SAMPLE)
                &&modified==ref.modified&&sequence==ref.sequence&&revision==ref.revision;
        }
    }
    private record Indexed(Stamp log,Stamp quality,long[] bits,int workflow) {
        Stamp stamp(Source source){return source==Source.SAMPLE||source==Source.QUALITY?quality:log;}
    }

    // 每项位图 136 字节，含 UUID、版本与表头的保守预算约 56 MiB。服务重启后按需重建。
    private static final int CAPACITY=120_000;
    private static final Map<Key,Indexed> INDEX=Collections.synchronizedMap(new LinkedHashMap<>(512,.75f,true){
        @Override protected boolean removeEldestEntry(Map.Entry<Key,Indexed> e){return size()>CAPACITY;}
    });
    private final String database,scope=TeamAccess.scope();
    private final boolean masked=TeamAccess.masked();
    private final String term;
    private final long[] needed=new long[17];
    private final boolean enabled;
    private final Set<Integer> names=new HashSet<>();
    private int checked,skipped,read;
    public RequestTerms(Connection c,String term)throws SQLException{
        this.term=term.toLowerCase(Locale.ROOT);
        enabled=Db.mysql(c)&&!term.isEmpty();
        database=enabled?c.getMetaData().getURL():"";
        add(needed,this.term);
    }
    // 当前名称可在运行结束后修改。只对工作流目录做一次名称匹配，不再为每份归档解析文档并联表。
    // 编号哈希碰撞只会多读候选，返回前仍逐字核对当前名称。
    void currentNames(Connection c,String workflow)throws SQLException{
        if(!enabled)return;
        var namesQuery=new SqlQuery("SELECT id,name FROM workflows WHERE 1=1");
        namesQuery.filter("id",workflow);
        TeamAccess.filter(namesQuery,"workflows","id");
        try(var ps=Db.statement(c,namesQuery.sql(),namesQuery.parameters())){
            ps.setFetchSize(Integer.MIN_VALUE);
            try(var rows=ps.executeQuery()){
                while(rows.next()){
                    if(QualityEvidencePolicy.clean(rows.getString(2)).toLowerCase(Locale.ROOT).contains(term))
                        names.add(rows.getString(1).hashCode());
                }
            }
        }
    }
    private static int hash(int pair){
        int h=pair*0x9E3779B9;
        return h^(h>>>16);
    }
    private static void add(long[] bits,String value){
        for(int i=0;i<value.length();i++){
            int ch=value.charAt(i);
            bits[0]|=1L<<hash(ch);
            if(i==0)continue;
            int h=hash((value.charAt(i-1)<<16)|ch);
            bits[1+(h>>>6&15)]|=1L<<h;
            bits[1+(h>>>22&15)]|=1L<<(h>>>16);
        }
    }
    private boolean reusable(Source source,Ref ref){
        // 双侧回归的基线与候选可独立完成，不能只看候选的修订号。
        return enabled&&source!=Source.REPLAY&&ref.settled()&&ref.id().length()==36;
    }
    public boolean candidate(Source source,Ref ref){
        checked++;
        if(!reusable(source,ref))return true;
        var entry=INDEX.get(new Key(database,scope,masked,ref.id()));
        if(entry==null||entry.stamp(source)==null||!entry.stamp(source).covers(source,ref)
                ||names.contains(entry.workflow))return true;
        for(int i=0;i<needed.length;i++){
            if((entry.bits[i]&needed[i])!=needed[i]){skipped++;return false;}
        }
        return true;
    }
    public final class Match {
        private final Ref ref;
        private final Source source;
        private final long[] bits;
        private String first;
        private int workflow;
        public Match(Source source,Ref ref){
            this.source=source;this.ref=ref;
            bits=reusable(source,ref)?new long[17]:null;
            read++;
        }
        private void value(String label,String clean){
            if(clean==null)return;
            String normalized=clean.toLowerCase(Locale.ROOT);
            if(bits!=null)add(bits,normalized);
            if(first==null&&normalized.contains(term))first=label;
        }
        void workflow(JsonNode row){
            workflow=row.path("workflow_id").asText("").hashCode();
            text("工作流",row,"name","current_name");
        }
        void plain(String label,String text){value(label,QualityEvidencePolicy.clean(text));}
        public void text(String label,JsonNode row,String... fields){
            for(String field:fields)if(row.hasNonNull(field))plain(label,row.path(field).asText());
        }
        private void visible(String label,JsonNode node){
            if(node==null||node.isNull())return;
            if(node.isContainerNode()){for(var part:node)visible(label,part);}
            else value(label,node.asText());
        }
        public void doc(String label,JsonNode node){visible(label,TeamEvidence.display(node));}
        public String finish(){
            // 同一请求在统一日志与质量台账复用一份位图，各自独立校验版本。合并只会增加复核候选。
            if(bits!=null)INDEX.compute(new Key(database,scope,masked,ref.id()),(key,old)->{
                if(old!=null){
                    if(old.stamp(source)!=null&&old.stamp(source).covers(source,ref))return old;
                    for(int i=0;i<bits.length;i++)bits[i]|=old.bits[i];
                }
                var stamp=new Stamp(source,ref.modified,ref.sequence,ref.revision);
                if(source==Source.QUALITY||source==Source.SAMPLE)
                    return new Indexed(old==null?null:old.log,stamp,bits,old==null?0:old.workflow);
                return new Indexed(stamp,old==null?null:old.quality,bits,workflow);
            });
            return first;
        }
    }
    // 仅隔离验收进程打印聚合扫描量，不向生产或成员返回命中以外的信息。
    public void loaded(int count){read+=count;}
    public void report(String kind){
        if(Db.probes()&&"1".equals(System.getenv("MODEL_UI_TEST_SEARCH_METRICS"))&&TeamAccess.current()==null)
            System.err.printf("REQUEST_SEARCH %s checked=%d skipped=%d read=%d%n",kind,checked,skipped,read);
    }
}
