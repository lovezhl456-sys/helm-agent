package local.modelui.persistence;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.concurrent.TimeUnit;

/** 只允许隔离启动器在指定边界停住进程，用于检验事务和租约的崩溃恢复。 */
public final class QualityProbe {
    public static void pause(Path dir,String stage){
        if(!Db.probes()||!stage.equals(System.getenv("MODEL_UI_TEST_BARRIER")))return;
        try{
            Files.writeString(dir.resolve("barrier-reached"),stage);
            long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(20);
            while(System.nanoTime()<until&&!Files.isRegularFile(dir.resolve("barrier-resume")))Thread.sleep(20);
        }catch(InterruptedException e){Thread.currentThread().interrupt();}
        catch(java.io.IOException e){throw new IllegalStateException("无法建立验收标记。",e);}
    }
}
