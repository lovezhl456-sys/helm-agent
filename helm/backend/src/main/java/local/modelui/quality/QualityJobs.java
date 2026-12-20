package local.modelui.quality;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Connection;
import java.sql.SQLException;
import local.modelui.core.J;
import local.modelui.persistence.Db;
import local.modelui.persistence.MySqlLeases;
import local.modelui.persistence.MySqlStore;
import local.modelui.persistence.QualityProbe;
import local.modelui.quality.runtime.RequestEvidence;

import static local.modelui.quality.data.QualityStore.id;
import static local.modelui.quality.data.QualityStore.require;
import static local.modelui.quality.data.QualityStore.save;

/** 终态事务登记归档索引，计算在事务外进行。过期持有者不能提交。 */
final class QualityJobs {
    private static final String READY="SELECT id FROM quality_jobs WHERE state='ready' OR (state='leased' AND json_extract(doc,'$.leaseUntil')<=?) ORDER BY created_ms,id LIMIT 1";
    private static ObjectNode ready(Connection c,long now)throws SQLException{
        if(!Db.mysql(c))return Db.one(c,READY,now);
        return Db.one(c,"SELECT id FROM quality_jobs WHERE state='ready' OR (state='leased' AND lease_until_ms<="+MySqlStore.CLOCK+") ORDER BY created_ms,id LIMIT 1");
    }
    static void enqueue(Connection c,ObjectNode req)throws SQLException{
        String run=req.path("runId").asText();
        save(c,"jobs",J.obj("id",run,"agentId",req.get("agentId"),"parentId",run,"kind","evidence_index","status","ready"));
    }
    static ObjectNode claim(Connection c,long now)throws SQLException{
        var found=ready(c,now);
        if(found==null)return null;
        if(Db.mysql(c))now=MySqlLeases.now(c);
        var job=require(c,"jobs",found.path("id").asText());
        job.put("status","leased").put("leaseUntil",now+30000).put("owner",id()).put("attempt",job.path("attempt").asInt()+1);
        return save(c,"jobs",job);
    }
    static boolean complete(Connection c,ObjectNode job,ObjectNode projection)throws SQLException{
        String id=job.path("id").asText();
        var live=require(c,"jobs",id);
        if(!live.path("status").asText().equals("leased")||!live.path("owner").equals(job.get("owner"))
                ||!live.path("attempt").equals(job.path("attempt"))
                ||(Db.mysql(c)?!MySqlLeases.ownsJob(c,job):live.path("leaseUntil").asLong()<=Db.now()))return false;
        var request=require(c,"requests",id);
        request.set("evidenceIndex",projection);
        save(c,"requests",request);
        live.put("status","done").remove(java.util.List.of("owner","leaseUntil"));
        save(c,"jobs",live);
        return true;
    }
    static void drain(Quality q){
        for(int i=0;i<20;i++){
            if(q.db.read(c->ready(c,Db.now()))==null)return;
            var task=q.db.tx(c->claim(c,Db.now()));
            if(task==null)return;
            QualityProbe.pause(q.db.dir,"quality-lease");
            var evidence=q.db.read(c->RequestEvidence.detail(c,task.path("id").asText()));
            var paths=J.arr();var operations=J.arr();var unknown=J.arr();
            for(var step:evidence.path("steps"))paths.add(step.get("instancePath"));
            for(var call:evidence.path("calls")){
                if(call.hasNonNull("operationId"))operations.add(call.get("operationId"));
                if("unknown".equals(call.path("status").asText()))unknown.add(call.get("attemptId"));
            }
            var result=J.obj("instancePaths",paths,"operationIds",operations,"unknownAttempts",unknown,
                "stepCount",paths.size(),"callCount",evidence.path("calls").size(),
                "digest",J.hash(J.arr(evidence.path("steps"),evidence.path("calls"))));
            boolean accepted=false;
            try{
                accepted=q.db.tx(c->complete(c,task,result));
            }finally{
                if(Db.probes()&&"quality-lease".equals(System.getenv("MODEL_UI_TEST_BARRIER")))
                    System.err.println("QUALITY_LEASE_ACCEPTED "+accepted);
            }
        }
    }
}
