"""阶段查询样本与独立耗时百分位。"""
import math
import time
from tests.support.mysql_support import dbsql


def seed(lab, exp, stage, candidate):
    assert lab.rt.mydb.startswith('qa_') and lab.rt.port not in (8080, 18080)
    now = int(1000*time.time())
    # 一次提交，避免把夹具的中间态交给后台巡检。
    dbsql(f"""
        SET SESSION cte_max_recursion_depth=10001;
        CREATE TEMPORARY TABLE synth AS
        WITH RECURSIVE nums(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM nums WHERE n<10000)
        SELECT n, CONCAT('run-',n) rid, CONCAT('session-',n) sid, IF(n%2=0,'A','B') arm,
               IF(n%2=0,'{lab.release}','{candidate}') rel FROM nums;
        START TRANSACTION;
        INSERT INTO quality_assignments (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT sid,'{lab.agent}','{exp}','assigned',1,{now},{now},
               JSON_OBJECT('arm',arm,'experimentId','{exp}','sessionKey',sid,'assignedReleaseId',rel,'stageId','{stage}') FROM synth;
        INSERT INTO quality_requests (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',sid,'succeeded',1,{now},{now},
               JSON_OBJECT('runId',rid,'trafficSource','online','trafficPurpose','acceptance','status','succeeded','releaseId',rel,
                           'turnId',rid,'acceptedMs',{now}-12,'terminalMs',{now}) FROM synth;
        INSERT INTO quality_exposures (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}','{exp}','executed',1,{now},{now},
               JSON_OBJECT('id',rid,'runId',rid,'experimentId','{exp}','stageId','{stage}','arm',arm,
                           'sessionKey',sid,'releaseId',rel,'subjectHash',sid,'acceptedMs',{now}-12) FROM synth;
        INSERT INTO quality_inspection_turns (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',sid,'checked',1,{now},{now},JSON_OBJECT('passedItems',JSON_OBJECT('refund',JSON_ARRAY(JSON_OBJECT('runId',rid,'turnId',rid,'message','input')))) FROM synth;
        INSERT INTO quality_findings (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',sid,'fail',1,{now},{now},
               JSON_OBJECT('runId',rid,'itemId','unrelated','status','fail') FROM synth;
        INSERT INTO quality_outcomes (id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',rid,'succeeded',1,{now},{now},
               JSON_OBJECT('id',rid,'runId',rid,'actionType','refund','operationId',rid,'status','succeeded') FROM synth;
        COMMIT;
        ANALYZE TABLE quality_assignments,quality_exposures,quality_requests,quality_findings,quality_outcomes;
    """, lab.rt.mydb)


def percentiles(rows):
    return {str(p): round(sorted(rows)[math.ceil(p/100*len(rows))-1], 2) for p in (50, 95, 99)}
