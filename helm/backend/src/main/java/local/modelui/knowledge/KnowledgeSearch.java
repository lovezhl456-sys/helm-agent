package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.PriorityQueue;
import java.util.Set;
import java.util.SortedMap;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.LongAdder;
import java.util.regex.Pattern;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.RuntimeWindow;
import local.modelui.execution.trace.CallTrace;
import local.modelui.knowledge.definition.RecallOptions;
import local.modelui.persistence.Db;
import local.modelui.persistence.MySqlStore;

public final class KnowledgeSearch {
    static final String MODEL="BGE-small-zh-v1.5 · ONNX INT8 · 75c43b069aac";
    private static final String WINDOWS=MODEL+" · 分词分段 1",LEGACY=MODEL+" · 兼容分段 1";
    public static String storageModel(String value){
        return !value.contains(":")?MODEL:value.startsWith("-1:")?LEGACY:WINDOWS;
    }
    private static final String QUERY_PREFIX="为这个句子生成表示以用于检索相关文章：";
    private static final Pattern TERMS=Pattern.compile("[\\p{IsHan}]+|[\\p{L}\\p{Nd}]+");
    private static final Pattern IDENTIFIER=Pattern.compile("[a-z0-9_]+(?:[.-][a-z0-9_]+)*");
    private static final Pattern PRODUCT=Pattern.compile("型号|机型|货号|商品编码|sku");
    private static final double FLOOR=.32, SEMANTIC_THRESHOLD=.48;
    private static final long MAX_BYTES=80L*1024*1024;
    private final Db db;
    private final KnowledgeEncoder encoder;
    private final RuntimeWindow latency=new RuntimeWindow();
    private final LongAdder hits=new LongAdder(),loads=new LongAdder();
    private final LinkedHashMap<Key,Index> indexes=new LinkedHashMap<>(16,.75f,true);
    private final Object[] locks=new Object[32];
    private final Semaphore building=new Semaphore(2,true);
    private long bytes;
    private record Key(String library,long revision,List<String> tags){}
    private record Index(String name,long revision,List<Document> rows,long weight,long expires){}
    private record Document(String id,ObjectNode data,String normalized,Set<String> words,Set<String> codes,float[][] vectors){}
    private record Missing(ObjectNode row,String text){}
    private record Hit(double score,String id,ObjectNode data){}

    KnowledgeSearch(Db db){
        this.db=db;
        this.encoder=new KnowledgeEncoder(db);
        Arrays.setAll(locks,i->new Object());
    }
    synchronized ObjectNode runtimeStatus(){
        var out=encoder.status();
        out.put("indexes",indexes.size()).put("indexBytes",bytes).put("indexLimitBytes",MAX_BYTES)
           .put("indexHits",hits.sum()).put("indexLoads",loads.sum()).set("searchMs",latency.summary());
        return out;
    }
    private record Preview(long until,Map<String,String> vectors,int size){}
    private final LinkedHashMap<String,Preview> prepared=new LinkedHashMap<>(8,.75f,true);
    private int preparedSize;
    // 多个引用方对照同一批变更时复用完全相同的编码输入。只存摘要和向量，不在发布前写在线库。
    Map<String,String> prepare(SortedMap<String,String> texts){
        if(texts.isEmpty())return Map.of();
        var key=J.hash(J.tree(texts));
        synchronized(prepared){
            var cached=prepared.get(key);
            if(cached!=null&&cached.until>Db.now())return cached.vectors;
        }
        var values=encoder.documents(new ArrayList<>(texts.values()));
        var result=new HashMap<String,String>();
        int i=0;
        for(var id:texts.keySet())result.put(id,values.get(i++));
        var ready=Map.copyOf(result);
        int count=values.stream().mapToInt(v->1+(int)v.chars().filter(ch->ch=='.').count()).sum();
        synchronized(prepared){
            var prior=prepared.put(key,new Preview(Db.now()+300_000,ready,count));
            preparedSize+=count-(prior==null?0:prior.size);
            var it=prepared.values().iterator();
            while(preparedSize>2048||prepared.size()>48){
                preparedSize-=it.next().size;it.remove();
            }
        }
        return ready;
    }
    void close(){encoder.close();}
    ObjectNode inspect(List<String> texts){
        var summary=J.obj("limitTokens",KnowledgeEncoder.WINDOW,"rows",texts.size(),"tokenizer",encoder.windowing());
        var plans=encoder.plan(texts);
        int max=0,segments=0,affected=0;
        for(var plan:plans){
            max=Math.max(max,plan.tokens());
            segments+=plan.parts().size();
            if(plan.parts().size()>1)affected++;
        }
        if(max>0)summary.put("maxTokens",max);
        if(!encoder.windowing()&&texts.stream().anyMatch(t->t.length()>KnowledgeEncoder.WINDOW))
            summary.put("warning","旧编码器按字符分段。升级后会按实际分词自动重建长文向量。");
        return summary.put("segments",segments).put("splitRows",affected);
    }
    private synchronized Index cached(Key key){
        var value=indexes.get(key);
        if(value!=null&&value.expires>Db.now()){hits.increment();return value;}
        if(value!=null){bytes-=value.weight;indexes.remove(key);}
        return null;
    }
    private synchronized void remember(Key key,Index index){
        if(index.weight>MAX_BYTES)return;
        var it=indexes.entrySet().iterator();
        while(it.hasNext()){
            var entry=it.next();
            if(entry.getValue().expires<Db.now()||(entry.getKey().library.equals(key.library)&&
                (entry.getKey().revision<key.revision||entry.getKey().equals(key)))){
                bytes-=entry.getValue().weight;it.remove();
            }
        }
        indexes.put(key,index);bytes+=index.weight;
        it=indexes.entrySet().iterator();
        while(indexes.size()>64||bytes>MAX_BYTES){bytes-=it.next().getValue().weight;it.remove();}
    }
    private static ObjectNode header(java.sql.Connection c,String library)throws java.sql.SQLException{
        var row=Db.one(c,"SELECT name,revision FROM kb_libraries WHERE id=?",library);
        if(row==null)throw new ApiError(404,"LIBRARY_NOT_FOUND","知识库已移除或不存在。");
        return row;
    }
    private Index index(String library,JsonNode tags){
        var selected=new ArrayList<String>();tags.forEach(t->selected.add(t.asText()));selected.sort(null);
        long revision=db.read(c->header(c,library).path("revision").asLong());
        var key=new Key(library,revision,selected);
        var old=cached(key);
        if(old!=null)return old;
        // 相同库的冷启动只构建一次。排队后重新读取修订和行，编码期间不持有数据库连接。
        synchronized(locks[Math.floorMod(library.hashCode(),locks.length)]){
            try{building.acquire();}
            catch(InterruptedException e){Thread.currentThread().interrupt();throw new ApiError(503,"SEMANTIC_UNAVAILABLE","语义索引已中止。");}
            try{
                var snap=db.read(c->{
                    var meta=header(c,library);
                    var current=new Key(library,meta.path("revision").asLong(),selected);
                    Index ready=cached(current);
                    if(ready!=null)return new Load(current,ready,null);
                    meta.set("rows",Knowledge.activeRows(c,library,tags));
                    return new Load(current,null,meta);
                });
                if(snap.index!=null)return snap.index;
                var result=build(library,snap.rows,tags,true);
                remember(snap.key,result);
                loads.increment();
                return result;
            }finally{building.release();}
        }
    }
    private record Load(Key key,Index index,ObjectNode rows){}
    private Index build(String library,ObjectNode snap,JsonNode tags,boolean live){
        var rows=new ArrayList<ObjectNode>();
        var missing=new ArrayList<Missing>();
        for(var item:snap.path("rows")){
            var row=(ObjectNode)item;
            var content=J.parse(row.path("content").asText());
            if(!KnowledgeTags.includesAny(content.path("tags"),tags))continue;
            rows.add(row);
            String text=content.path("searchText").asText();
            String expected=text.length()<=KnowledgeEncoder.WINDOW?MODEL:encoder.windowing()?WINDOWS:LEGACY;
            if(!expected.equals(row.path("vector_model").asText())||!row.hasNonNull("vector"))
                missing.add(new Missing(row,text));
        }
        if(!missing.isEmpty()){
            var vectors=encoder.documents(missing.stream().map(Missing::text).toList());
            for(int i=0;i<missing.size();i++)missing.get(i).row.put("vector",vectors.get(i));
            if(live&&!db.verifying())persist(library,missing);
        }
        long weight=512;
        var documents=new ArrayList<Document>(rows.size());
        for(var row:rows){
            var content=J.parse(row.path("content").asText());
            String id=row.path("id").asText(),text=normalized(content.path("searchText").asText());
            var data=J.obj("id",id,"kind",row.get("kind"),"title",content.get("title"),"text",content.get("text"),
                "source",row.get("source"),"sheet",row.get("sheet"),"line",row.get("line"),"revision",row.get("revision"),
                "metadata",content.get("metadata"),"tags",RecallOptions.tags(content.path("tags")));
            // 超长原文不在索引中保留整套词表，必要时单行重算。
            var words=text.length()>256?null:terms(text);
            weight+=3712L+row.path("content").asText().length()*3L+(words==null?0:words.size()*128L);
            var codes=identifiers(content,text);
            weight+=codes.size()*96L;
            String vector=row.path("vector").asText();
            int split=vector.indexOf(':');
            float[][] encoded;
            if(split<0)encoded=new float[][]{floats(vector)};
            else{
                String[] parts=vector.substring(split+1).split("\\.");
                encoded=new float[parts.length][];
                for(int i=0;i<parts.length;i++)encoded[i]=floats(parts[i]);
                data.put("semanticSegments",parts.length);
                if(split>0&&!vector.startsWith("-1:"))data.put("semanticTokens",Integer.parseInt(vector.substring(0,split)));
                else data.put("segmentWarning","旧编码器兼容分段，请升级检索运行时。");
                weight+=(long)(parts.length-1)*(KnowledgeEncoder.DIMENSIONS*4+32);
            }
            documents.add(new Document(id,data,text,words,codes,encoded));
            row.remove(List.of("content","vector"));
        }
        return new Index(snap.path("name").asText(),snap.path("revision").asLong(),documents,weight,Db.now()+300_000);
    }
    private void persist(String library,List<Missing> missing){
        for(int pos=0;pos<missing.size();pos+=128){
            var batch=missing.subList(pos,Math.min(pos+128,missing.size()));
            db.tx(c->{
                try(var write=c.prepareStatement("UPDATE kb_chunks SET vector=?,vector_model=? WHERE id=? AND revision=? AND library_id=? AND active=1")){
                    for(var d:batch){
                        String vector=d.row.path("vector").asText();
                        write.setString(1,vector);write.setString(2,storageModel(vector));
                        write.setString(3,d.row.path("id").asText());write.setLong(4,d.row.path("revision").asLong());
                        write.setString(5,library);write.addBatch();
                    }
                    write.executeBatch();
                    if(Db.mysql(c))MySqlStore.changed(batch.size());
                }
                return null;
            });
        }
    }
    private static String normalized(String s){return Normalizer.normalize(s,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT).strip();}
    private static boolean code(String token){
        return token.chars().anyMatch(Character::isDigit)&&token.chars().anyMatch(Character::isLetter);
    }
    static boolean validCode(String raw){
        String token=normalized(raw);
        return IDENTIFIER.matcher(token).matches()&&code(token);
    }
    private static Set<String> codes(String text){
        var terms=new LinkedHashSet<String>();
        var matcher=IDENTIFIER.matcher(text);
        while(matcher.find())if(code(matcher.group()))terms.add(matcher.group());
        return terms;
    }
    // 表格已指定标识列时，仅以这些列里的完整标识为准，避免“兼容其他型号”的描述串入。
    private static Set<String> identifiers(JsonNode content,String text){
        var fields=content.path("mapping").path("exact");
        if(!fields.isArray()||fields.isEmpty())return codes(text);
        var values=new HashSet<String>();
        for(var field:fields){
            String value=normalized(content.path("original").path(field.asText()).asText());
            if(!value.isEmpty())values.add(value);
        }
        return values;
    }
    private static Set<String> terms(String s){
        var out=new LinkedHashSet<String>();
        var match=TERMS.matcher(normalized(s));
        while(match.find()){
            String t=match.group();
            if(Character.UnicodeScript.of(t.codePointAt(0))!=Character.UnicodeScript.HAN||t.codePointCount(0,t.length())==1)out.add(t);
            else{
                int[] chars=t.codePoints().toArray();
                for(int i=1;i<chars.length;i++)out.add(new String(chars,i-1,2));
            }
        }
        return out;
    }
    private static float[] floats(String vec){
        float[] out=new float[KnowledgeEncoder.DIMENSIONS];
        ByteBuffer.wrap(Base64.getDecoder().decode(vec)).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(out);
        return out;
    }
    private static double similarity(float[] query,float[] doc){
        double sum=0;
        for(int i=0;i<query.length;i++)sum+=query[i]*doc[i];
        return Math.max(-1,Math.min(1,sum));
    }
    private static double rounded(double v){return Math.round(v*100000.0)/100000.0;}

    ObjectNode search(String library,String raw,int topK,JsonNode tags) {
        var input=J.obj("libraryId",library,"query",raw,"topK",topK,"contentTags",tags);
        try(var attempt=CallTrace.begin("knowledge",library,input,1)){
            try{var result=search(library,raw,topK,tags,null);attempt.finish(result,null);return result;}
            catch(ApiError e){attempt.finish(null,e);throw e;}
        }
    }
    ObjectNode search(String library,String raw,int topK,JsonNode tags,ObjectNode preview) {
        String query=raw.strip();
        if(query.isEmpty()||query.length()>2000||topK<1||topK>10)throw ApiError.invalid("检索问题须为 1 至 2000 字，返回条数须在 1 至 10 之间。");
        long start=System.nanoTime();
        try{
            var index=preview==null?index(library,tags):build(library,preview,tags,false);
            return rank(library,index,query,topK);
        }finally{latency.since(start);}
    }
    private ObjectNode rank(String library,Index index,String query,int topK){
        var result=J.obj("libraryId",library,"libraryName",index.name,"revision",index.revision,"query",query,"topK",topK,"model",MODEL,
                "keywordWeight",.45,"semanticWeight",.55,"semanticFloor",FLOOR,"semanticThreshold",SEMANTIC_THRESHOLD,"hits",J.arr());
        var documents=index.rows;
        String needle=normalized(query);
        var requested=codes(needle);
        // “查 A1024 的退款”等自然语言仍可在没有任何型号信息的通用库查询。
        boolean explicit=requested.contains(needle)||PRODUCT.matcher(needle).find();
        if(!requested.isEmpty()&&(explicit||documents.stream().anyMatch(d->!d.codes.isEmpty()))){
            documents=documents.stream().filter(d->d.codes.containsAll(requested)).toList();
            boolean ambiguous=documents.size()>1&&(requested.contains(needle)
                    ||documents.stream().map(Document::normalized).distinct().limit(2).count()==1);
            if(documents.isEmpty()||ambiguous){
                return result.put("identifierStatus",ambiguous?"ambiguous":"missing")
                    .put("clarification",ambiguous?"该型号对应多条资料，请补充产品类别或具体问题。":"未查到完全匹配的型号，请核对完整型号。");
            }
            result.put("identifierStatus",requested.contains(needle)?"codeOnly":"exact");
        }
        if(documents.isEmpty())return result;
        var qterms=terms(query);
        var frequency=new HashMap<String,Integer>();
        var matches=new ArrayList<Set<String>>(documents.size());
        for(var d:documents){
            var words=d.words;
            if(words==null){words=terms(d.normalized);words.retainAll(qterms);}
            matches.add(words);
            for(String w:qterms)if(words.contains(w))frequency.merge(w,1,Integer::sum);
        }
        var qvec=floats(encoder.query(QUERY_PREFIX+query));
        var ranking=Comparator.comparingDouble(Hit::score).reversed().thenComparing(Hit::id);
        var hits=new PriorityQueue<Hit>(topK,ranking.reversed());
        var weights=new HashMap<String,Double>();
        for(String w:qterms)weights.put(w,Math.log1p((documents.size()+.5)/(frequency.getOrDefault(w,0)+.5)));
        double total=weights.values().stream().mapToDouble(Double::doubleValue).sum();
        int position=0;
        for(var d:documents){
            String id=d.id;
            var words=matches.get(position++);
            int best=0;
            double cos=similarity(qvec,d.vectors[0]);
            for(int i=1;i<d.vectors.length;i++){
                double next=similarity(qvec,d.vectors[i]);
                if(next>cos){cos=next;best=i;}
            }
            double keyword=total==0?0:qterms.stream().filter(words::contains).mapToDouble(weights::get).sum()/total;
            if(!qterms.isEmpty()&&d.normalized.contains(needle))keyword=1;
            double semantic=cos>=SEMANTIC_THRESHOLD?Math.max(0,(cos-FLOOR)/(1-FLOOR)):0;
            if(keyword<.14)keyword=0;
            if(result.has("identifierStatus"))keyword=Math.max(keyword,1d/Math.max(1,qterms.size()));
            double score=.45*keyword+.55*semantic;
            if(score<=0)continue;
            if(hits.size()==topK && ranking.compare(new Hit(score,id,null),hits.element())>=0)continue;
            var hit=d.data.deepCopy().put("keywordScore",rounded(keyword)).put("semanticScore",rounded(semantic))
                .put("cosine",rounded(cos)).put("score",rounded(score));
            if(d.vectors.length>1)hit.put("semanticSegment",best+1);
            if(hits.size()==topK)hits.remove();
            hits.add(new Hit(score,id,hit));
        }
        var output=(ArrayNode)result.get("hits");
        for(var hit:hits.stream().sorted(ranking).toList())output.add(hit.data.put("rank",output.size()+1));
        return result;
    }
}
