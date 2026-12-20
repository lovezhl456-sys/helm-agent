package local.modelui.knowledge;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.concurrent.LinkedBlockingDeque;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.LongAdder;
import local.modelui.core.ApiError;
import local.modelui.core.J;
import local.modelui.core.RuntimeWindow;
import local.modelui.persistence.Db;

/** 两个按需启动的本地编码进程。仅共享模型，不共享请求缓冲区或会话上下文。 */
final class KnowledgeEncoder implements AutoCloseable {
    static final int DIMENSIONS=512;
    static final int WINDOW=510,MAX_WINDOWS=32;
    private final Path python,script;
    private final boolean persistent,windowing;
    private final Object[] queryLocks=new Object[32];
    private final Worker[] workers={new Worker(),new Worker()};
    private final LinkedBlockingDeque<Worker> idle=new LinkedBlockingDeque<>(workers.length);
    private final ScheduledThreadPoolExecutor watchdog=new ScheduledThreadPoolExecutor(1,r->{
        var t=new Thread(r,"knowledge-encoder-watchdog");t.setDaemon(true);return t;
    });
    private final RuntimeWindow latency=new RuntimeWindow();
    private final LongAdder starts=new LongAdder(),busy=new LongAdder(),failures=new LongAdder(),hits=new LongAdder();
    private volatile boolean closed;
    private record Cached(long expires,String vector){}
    private final LinkedHashMap<String,Cached> queries=new LinkedHashMap<>(64,.75f,true);

    KnowledgeEncoder(Db db){
        String configured=System.getenv("MODEL_UI_KNOWLEDGE_RUNTIME");
        Path target=db.dir.resolve("knowledge-runtime");
        if(configured!=null&&!configured.isBlank())target=Path.of(configured);
        else if(Db.probes()&&!Files.isDirectory(target))target=Path.of("target/knowledge-runtime");
        python=target.toAbsolutePath().resolve("python/bin/python");
        script=target.toAbsolutePath().resolve("encode.py");
        boolean protocol=false,segments=false;
        try{
            var lines=Files.readAllLines(script);
            protocol=lines.contains("HELM_ENCODER_PROTOCOL = 1");
            segments=protocol&&lines.contains("HELM_DOCUMENT_WINDOWS = 1");
        }
        catch(IOException ignored){/* 在实际检索时报告依赖缺失。 */}
        persistent=protocol;
        windowing=segments;
        watchdog.setRemoveOnCancelPolicy(true);
        Arrays.setAll(queryLocks,i->new Object());
        idle.addAll(List.of(workers));
    }
    private boolean available(){return !closed&&Files.isExecutable(python)&&Files.isRegularFile(script)&&
        (!persistent||(Files.isRegularFile(script.resolveSibling("model/model.onnx"))&&Files.isRegularFile(script.resolveSibling("model/tokenizer.json"))));}
    private static ApiError unavailable(){return new ApiError(503,"SEMANTIC_UNAVAILABLE","本机语义模型不可用，请检查 knowledge-runtime 的安装及运行状态。");}
    private static ApiError timeout(){return new ApiError(504,"SEMANTIC_TIMEOUT","语义索引或查询超时，请缩小单次导入量后重试。");}
    ObjectNode status(){
        return J.obj("model",KnowledgeSearch.MODEL,"available",available(),"persistent",persistent,"windowing",windowing,"limit",workers.length,
            "workers",Arrays.stream(workers).filter(Worker::alive).count(),"inUse",workers.length-idle.size(),
            "starts",starts.sum(),"busy",busy.sum(),"failures",failures.sum(),"queryHits",hits.sum(),"encodeMs",latency.summary());
    }

    String query(String text){
        if(!persistent)return encode(List.of(text)).get(0);
        if(!available())throw unavailable();
        String key=J.hash(J.tree(text));
        synchronized(queryLocks[Math.floorMod(key.hashCode(),queryLocks.length)]){
            return cachedQuery(text,key);
        }
    }
    private String cachedQuery(String text,String key){
        synchronized(queries){
            var old=queries.get(key);
            if(old!=null&&old.expires>Db.now()){hits.increment();return old.vector;}
        }
        var vector=encode(List.of(text)).get(0);
        synchronized(queries){
            queries.put(key,new Cached(Db.now()+300_000,vector));
            if(queries.size()>512)queries.remove(queries.keySet().iterator().next());
        }
        return vector;
    }

    record Plan(int tokens,List<String> parts){}
    boolean windowing(){return windowing;}
    /** 老版运行时仍可保守分段。它不能精确计数，明确标记并在更换编码器后重建。 */
    private static Plan legacy(String text){
        var sentences=new LinkedHashSet<String>();
        for(String value:text.split("(?<=[。！？；\n])"))if(!value.isBlank())sentences.add(value.strip());
        if(sentences.size()<=MAX_WINDOWS&&sentences.stream().allMatch(v->v.length()<=WINDOW))
            return new Plan(-1,List.copyOf(sentences));
        var parts=new ArrayList<String>();
        for(int start=0;start<text.length();){
            int end=Math.min(text.length(),start+480);
            if(end<text.length()&&Character.isHighSurrogate(text.charAt(end-1)))end--;
            parts.add(text.substring(start,end));
            if(end==text.length())break;
            start=end-48;
            if(Character.isLowSurrogate(text.charAt(start)))start--;
        }
        return new Plan(-1,parts);
    }
    List<Plan> plan(List<String> texts){
        var result=new ArrayList<Plan>(texts.size());
        for(int offset=0;offset<texts.size();offset+=128){
            var batch=texts.subList(offset,Math.min(texts.size(),offset+128));
            var longTexts=batch.stream().filter(s->s.length()>WINDOW).toList();
            var plans=windowing&&!longTexts.isEmpty()?exchange(longTexts,true).iterator():Collections.<JsonNode>emptyIterator();
            for(String text:batch){
                if(text.length()<=WINDOW)result.add(new Plan(0,List.of(text)));
                else if(!windowing)result.add(legacy(text));
                else{
                    var entry=plans.next();
                    var parts=new ArrayList<String>();
                    entry.path("parts").forEach(v->parts.add(v.asText()));
                    result.add(new Plan(entry.path("tokens").asInt(),parts));
                }
            }
        }
        return result;
    }
    /** 每条长文的各段独立编码，保存时仍按父切片一一对应。短文不改变既有批次。 */
    List<String> documents(List<String> texts){
        var output=new ArrayList<String>(texts.size());
        for(int offset=0;offset<texts.size();offset+=1024){
            var plans=plan(texts.subList(offset,Math.min(texts.size(),offset+1024)));
            var flat=new ArrayList<String>();
            for(var entry:plans)flat.addAll(entry.parts);
            var values=new ArrayList<String>(flat.size());
            for(int i=0;i<flat.size();i+=1024){
                var batch=new ArrayList<String>();
                batch.add("索引");
                batch.addAll(flat.subList(i,Math.min(flat.size(),i+1024)));
                var vectors=encode(batch);
                values.addAll(vectors.subList(1,vectors.size()));
            }
            int pos=0;
            for(var entry:plans){
                int end=pos+entry.parts.size();
                output.add(entry.tokens==0?values.get(pos):
                    entry.tokens+":"+String.join(".",values.subList(pos,end)));
                pos=end;
            }
        }
        return output;
    }

    private List<String> encode(List<String> texts){
        var result=new ArrayList<String>(texts.size());
        exchange(texts,false).forEach(v->result.add(v.asText()));
        return result;
    }

    private JsonNode exchange(List<String> texts,boolean planning){
        long start=System.nanoTime();
        Worker worker=null;
        try{
            if(!available())throw unavailable();
            worker=idle.pollFirst(2,TimeUnit.SECONDS);
            if(worker==null){busy.increment();throw new ApiError(429,"SEMANTIC_BUSY","本机语义检索正忙，请稍后重试。");}
            return worker.exchange(texts,planning);
        }catch(InterruptedException e){
            Thread.currentThread().interrupt();failures.increment();throw unavailable();
        }catch(ApiError e){
            if(e.status!=429)failures.increment();
            throw e;
        }catch(IOException|RuntimeException e){failures.increment();throw unavailable();}
        finally{
            if(worker!=null)idle.offerFirst(worker);
            latency.since(start);
        }
    }
    private final class Worker {
        private volatile Process process;
        private InputStream stdout;
        boolean alive(){var p=process;return p!=null&&p.isAlive();}
        synchronized void stop(){
            if(alive())process.destroyForcibly();
            process=null;
        }
        private synchronized Process start()throws IOException{
            if(closed)throw unavailable();
            if(alive())return process;
            var pb=new ProcessBuilder(python.toString(),"-I",script.toString());
            if(persistent)pb.command().add("--serve");
            pb.environment().clear();
            pb.environment().put("TOKENIZERS_PARALLELISM","false");
            pb.environment().put("LC_ALL","en_US.UTF-8");
            pb.redirectError(ProcessBuilder.Redirect.DISCARD);
            process=pb.start();starts.increment();
            stdout=new BufferedInputStream(process.getInputStream());
            return process;
        }
        JsonNode exchange(List<String> texts,boolean planning)throws IOException,InterruptedException{
            var p=start();
            var caller=Thread.currentThread();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(120);
            var active=new AtomicBoolean(true);
            // 超时、取消或半截响应都淘汰整个进程，不能复用已失去帧边界的管道。
            var timer=watchdog.scheduleWithFixedDelay(()->{
                if((caller.isInterrupted()||System.nanoTime()>=deadline)&&active.compareAndSet(true,false))p.destroyForcibly();
            },100,100,TimeUnit.MILLISECONDS);
            boolean ok=false;
            try{
                var stdin=p.getOutputStream();
                Object payload=planning?J.obj("op","windows","texts",texts):texts;
                byte[] frame=J.json(payload).getBytes(StandardCharsets.UTF_8);
                stdin.write(frame);
                if(persistent){stdin.write('\n');stdin.flush();}else stdin.close();
                int max=planning?frame.length*3+4096:(DIMENSIONS*6+100)*texts.size()+2;
                var buf=new ByteArrayOutputStream(Math.min(max,65536));
                for(int ch;(ch=stdout.read())!='\n';){
                    if(ch<0){if(persistent)throw unavailable();break;}
                    if(buf.size()>=max)throw unavailable();
                    buf.write(ch);
                }
                if(!persistent&&p.waitFor()!=0)throw unavailable();
                var arr=J.readTree(buf.toByteArray());
                if(arr==null||!arr.isArray()||arr.size()!=texts.size())throw unavailable();
                for(var v:arr){
                    if(planning){
                        var parts=v.path("parts");
                        if(!parts.isArray()||parts.isEmpty()||parts.size()>MAX_WINDOWS||v.path("tokens").asInt(-1)<0)throw unavailable();
                        for(var part:parts)if(!part.isTextual()||part.asText().isEmpty())throw unavailable();
                    }else if(Base64.getDecoder().decode(v.asText("")).length!=DIMENSIONS*4)throw unavailable();
                }
                ok=true;
                return arr;
            }finally{
                boolean expired=!active.getAndSet(false);
                timer.cancel(false);
                if(!ok||expired||!persistent)stop();
                if(expired&&!caller.isInterrupted())throw timeout();
            }
        }
    }

    @Override public void close(){
        closed=true;
        for(var worker:workers)worker.stop();
        watchdog.shutdownNow();
        synchronized(queries){queries.clear();}
    }
}
