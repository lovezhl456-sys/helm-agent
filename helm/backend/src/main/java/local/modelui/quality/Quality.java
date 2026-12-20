package local.modelui.quality;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import local.modelui.agent.Agents;
import local.modelui.core.ApiError;
import local.modelui.execution.Engine;
import local.modelui.execution.Runs;
import local.modelui.integration.function.Functions;
import local.modelui.integration.http.HttpAssets;
import local.modelui.integration.model.Providers;
import local.modelui.knowledge.Knowledge;
import local.modelui.persistence.Db;
import local.modelui.persistence.QualityProbe;
import local.modelui.quality.inspection.QualityPolicy;
import local.modelui.quality.runtime.QualityRuntime;
import org.springframework.beans.factory.DisposableBean;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Service;

/** 执行、巡检和回归各有独立消费线程，后台任务不占在线工作流的执行槽。 */
@Service
public final class Quality implements DisposableBean {
    final Db db;
    final Engine engine;
    final QualityRuntime runtime;
    final QualityOperations operations;
    final QualityRecovery recovery;
    final QualityTraffic traffic;

    private final ScheduledExecutorService scheduler;
    private final AtomicBoolean started=new AtomicBoolean();
    Quality(Db db,Providers providers,Runs runs,Engine engine,Functions functions,Knowledge knowledge,HttpAssets apis,Agents agents) {
        this.db = db;
        this.engine = engine;
        var limits = engine.capacity().limits();
        // 每个深检或回归消费者一次只领取一个任务并同步执行，数据库保留积压。
        scheduler=Executors.newScheduledThreadPool(5+limits.reviewWorkers()+limits.replayWorkers(),r->{
            var t=new Thread(r,"model-ui-quality");t.setDaemon(true);return t;
        });
        this.runtime = new QualityRuntime(db, providers, functions, knowledge, apis, scheduler::isShutdown);
        this.traffic=new QualityTraffic(this);
        this.operations=new QualityOperations(runtime);
        this.recovery=new QualityRecovery(runtime);
    }
    @EventListener(ApplicationReadyEvent.class)
    void start(){
        if(db.verifying()||!started.compareAndSet(false,true))return;
        QualityProbe.pause(db.dir,"before-startup-recovery");
        engine.start();
        schedule("巡检",operations::tick,350);
        schedule("起草",()->QualityPolicy.generate(runtime),400);
        schedule("补查",operations::query,400);
        schedule("修复",recovery::repair,450);
        schedule("恢复",traffic::recover,1000);
        var limits=engine.capacity().limits();
        for(int i=0;i<limits.reviewWorkers();i++)schedule("深检",operations::deep,400);
        for(int i=0;i<limits.replayWorkers();i++)schedule("回归",recovery::replay,450);
        db.markRecovered();
    }
    @FunctionalInterface interface Work{void run()throws Exception;}
    private void schedule(String label,Work work,int delay){
        scheduler.scheduleWithFixedDelay(()->{
            try{if(!db.draining())work.run();}
            catch(Exception error){
                if(scheduler.isShutdown())return;
                String code=error instanceof ApiError e?e.code:error.getClass().getSimpleName();
                System.getLogger("quality").log(System.Logger.Level.WARNING,label+"任务待重试 "+code);
                if(Db.probes()&&"1".equals(System.getenv("MODEL_UI_QUALITY_TRACE")))error.printStackTrace();
            }
        },150,delay,TimeUnit.MILLISECONDS);
    }
    @Override public void destroy()throws Exception{
        scheduler.shutdownNow();
        scheduler.awaitTermination(5,TimeUnit.SECONDS);
    }
}
