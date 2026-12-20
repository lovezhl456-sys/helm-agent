package local.modelui.persistence;

import java.sql.Connection;
import java.sql.SQLException;
import java.util.Set;
import local.modelui.core.ApiError;
import local.modelui.core.J;

import static local.modelui.persistence.MySqlSchema.install;
import static local.modelui.persistence.MySqlSchema.lock;
import static local.modelui.persistence.MySqlSchema.requireReady;
import static local.modelui.persistence.MySqlSchema.scalar;
import static local.modelui.persistence.MySqlSchema.update;
import static local.modelui.persistence.MySqlSchema.verify;

/** 独立进程不创建 Spring 上下文，不运行模型、队列、自动补图或巡检。 */
public final class MySqlJob {
    private MySqlJob(){}
    public static void run(String action)throws Exception{
        MySqlSettings cfg=new MySqlSettings();
        if(cfg.verifier&&!action.equals("check"))throw new IllegalStateException("MYSQL_VERIFIER_ONLY");
        try(Connection c=cfg.open()){
            if(!action.equals("check"))lock(c,cfg);
            switch(action){
                case "init","upgrade","resume-init","resume-upgrade" -> install(c,cfg,action);
                case "check","activate","freeze","import","reconcile","rollback-check","drain-source","freeze-source","restore-source" -> verify(c,cfg);
                default -> throw new IllegalArgumentException("未知数据库作业。");
            }
            SourceHandoff.guard(c,action);
            String mode=scalar(c,"SELECT write_mode FROM helm_write_authority WHERE singleton_id=1");
            if(action.equals("freeze")){
                update(c,"UPDATE helm_write_authority SET write_mode='frozen',owner_id=NULL,lease_until_ms=NULL,fence_epoch=fence_epoch+1 WHERE singleton_id=1 AND write_mode='serving'");
            }else if(Set.of("import","reconcile","rollback-check","drain-source","freeze-source","restore-source").contains(action)){
                if(!"frozen".equals(mode))throw new IllegalStateException("MYSQL_NOT_FROZEN 需先冻结写入。");
                if(scalar(c,"SELECT first_business_write_ms FROM helm_write_authority WHERE singleton_id=1")!=null)
                    throw new IllegalStateException("MYSQL_ALREADY_WRITTEN 已有新写，只能在当前库前向恢复。");
                if(action.endsWith("-source"))SourceHandoff.change(c,cfg,action);
                else if(action.equals("rollback-check"))SourceHandoff.requireResolved(c);
                else{
                    update(c,"UPDATE helm_handoffs SET import_guard='pending',updated_ms=? WHERE singleton_id=1",Db.now());
                    try{
                        MySqlImport.run(c,cfg,action.equals("reconcile"));
                        update(c,"UPDATE helm_handoffs SET import_guard='verified',updated_ms=? WHERE singleton_id=1",Db.now());
                    }catch(Exception|Error failure){
                        update(c,"UPDATE helm_handoffs SET import_guard='rejected',updated_ms=? WHERE singleton_id=1",Db.now());
                        throw failure;
                    }
                }
            }else if(action.equals("activate")||action.equals("check")){
                requireReady(c);
                MySqlVault.verify(c);
                if(action.equals("check")&&"serving".equals(System.getenv("MODEL_UI_EXPECTED_ROLE"))&&!"serving".equals(mode))
                    throw new IllegalStateException("MYSQL_FROZEN 当前为只读阶段，尚未交接写入。");
                if(action.equals("activate")){
                    if(!"frozen".equals(mode))throw new IllegalStateException("MYSQL_ALREADY_ACTIVE");
                    SourceHandoff.activate(c);
                }
            }
            System.out.println(J.json(J.obj("job",action,"ok",true,"database","mysql","generation",cfg.generation,
                "version",scalar(c,"SELECT VERSION()"),"tables",Integer.parseInt(scalar(c,"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()")),
                "mode",scalar(c,"SELECT write_mode FROM helm_write_authority WHERE singleton_id=1"),
                "businessWrite",scalar(c,"SELECT first_business_write_ms FROM helm_write_authority WHERE singleton_id=1")!=null)));
        }catch(ApiError e){throw new IllegalStateException(e.code);}
        catch(SQLException e){
            // 连接异常和唯一键冲突可能夹带用户、端点、数据内容，默认仅输出诊断码。
            if(Db.probes())throw e;
            throw new IllegalStateException("MYSQL_JOB_FAILED "+e.getSQLState()+"/"+e.getErrorCode());
        }
    }
}
