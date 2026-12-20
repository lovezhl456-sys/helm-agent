"""为独立 MySQL 实例准备请求搜索测试数据。"""
import time
from tests.support.mysql_support import dbsql
from tests.support.identity import uid


def seed(lab, size=100_000):
    assert lab.rt.mydb.startswith("qa_") and lab.rt.port not in (8080, 18080)
    prefix = uid()[:24]
    base = int(time.time() * 1000) - size
    workflow = lab.rt.api("GET", "/agents/" + lab.agent)[1]["workflowId"]
    dbsql(f"""
        SET SESSION cte_max_recursion_depth={size + 1};
        CREATE TEMPORARY TABLE synth AS
        WITH RECURSIVE nums(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM nums WHERE n<{size})
        SELECT n,CONCAT('{prefix}',LPAD(n,12,'0')) rid,{base}+n stamp,
               IF(n=1,'末尾退款凭证 password=DO_NOT_DISCLOSE',CONCAT('进度查询-',n)) message FROM nums;
        START TRANSACTION;
        INSERT INTO runs (id,idempotency_key,request_hash,graph_hash,name,graph_json,input_text,
            engine_version,model_profile_json,status,created_ms,queued_ms,updated_ms,terminal_ms,workflow_id,workflow_revision)
        SELECT rid,rid,'fixture','fixture','请求检索样例','{{"nodes":[]}}',message,'test','{{}}','succeeded',
               stamp,stamp,stamp,stamp,'{workflow}',1 FROM synth;
        INSERT INTO quality_requests(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',rid,'succeeded',1,stamp,stamp,
               JSON_OBJECT('id',rid,'runId',rid,'agentId','{lab.agent}','sessionKey',rid,'sessionId',rid,
                           'trafficSource','online','releaseId','{lab.release}','status','succeeded',
                           'workflowId','{workflow}','workflowRevision',1,'input',message,'turnId',rid,
                           'occurredAt','2026-12-13T00:00:00.000Z','acceptedMs',stamp,'terminalMs',stamp) FROM synth;
        INSERT INTO run_nodes(run_id,node_id,ordinal,node_type,status,input_json,output_json,node_name)
        SELECT rid,'answer',1,'end','succeeded','{{}}',JSON_OBJECT('text',IF(n=1,'末尾节点核对','完成')),'回复' FROM synth;
        INSERT INTO quality_steps(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',rid,'succeeded',1,stamp,stamp,
               JSON_OBJECT('nodeId','answer','instancePath','answer','name','回复','output',
                           JSON_OBJECT('text',IF(n=1,'末尾节点核对','完成'))) FROM synth;
        INSERT INTO quality_calls(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc)
        SELECT rid,'{lab.agent}',rid,'succeeded',1,stamp,stamp,
               JSON_OBJECT('nodeId','answer','callId',rid,'operationId','R-00001','result',
                      JSON_OBJECT('text','末尾调用凭证','password','PRIVATE_VALUE','arguments','MEMBER_LIMITED')) FROM synth WHERE n=1;
        COMMIT;
        ANALYZE TABLE quality_requests,runs,quality_steps,run_nodes,quality_calls;
    """, lab.rt.mydb)
    return prefix, base, workflow
