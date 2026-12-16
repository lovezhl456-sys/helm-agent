"""隔离 MySQL 8.4 中复测阶段查询数、联合索引、受信请求和严重风险停流。仅使用本进程新建的测试库。"""
import json
import math
import time
from mysql_support import dbsql, temporary_mysql
from quality_support import Lab, uid
from quality_us2 import policy
from quality_us7 import approve, effect, upstream
from runtime_support import await_value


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


def run():
    with temporary_mysql(), Lab() as lab:
        metrics=[dict(metricId='successRate',sampleUnit='session',absoluteLimit=95),
                 dict(metricId='refund',itemId='refund',sampleUnit='user',absoluteLimit=95),
                 dict(metricId='resolutionRate',actionType='refund',sampleUnit='operation',absoluteLimit=95)]
        # 上游的 unitId 确认可去重，真实受信测试请求也显式提交。
        from quality_us2 import publish
        from quality_us6 import qualified
        publish(lab)
        lab.wait(lab.turn(session=uid())['runId'])
        g=qualified(lab)
        exp=lab.call("POST",f"/agents/{lab.agent}/experiments",
                     dict(candidateId=g['candidateId'],gateId=g['gateId'],baselineReleaseId=lab.release,
                          routingMode='upstream',upstreamCapabilities={'unitId':True},
                          stages=[dict(targetBps=5000,metrics=metrics),dict(targetBps=10000)]))['experimentId']
        first=approve(lab,exp)
        effect(lab,exp,first,1)
        stage=first['stageId']
        seed(lab,exp,stage,g['releaseId'])
        path='/experiments/'+exp
        report=path+'/stages/'+stage+'/recommendation'
        sql=lambda query: dbsql(query,lab.rt.mydb).strip()
        plan=sql(f"EXPLAIN FORMAT=JSON SELECT doc FROM quality_assignments WHERE parent_id='{exp}' AND session_key='session-5555'")
        assignment=json.loads(plan)['query_block']['table']
        assert assignment['key']=='uq_quality_assignment' and assignment['used_key_parts']==['parent_id','session_key'],assignment
        # 在同一临时连接测量 100 次新会话未命中和 100 次已分组会话命中。与完整 API 延迟分别统计。
        lookups={}
        for kind,prefix in [('new','missing-'),('existing','session-')]:
            script=[]
            for i in range(1,101):
                script.append(f"""SET @start_us=NOW(6), @hit=NULL;
                    SELECT doc INTO @hit FROM quality_assignments WHERE parent_id='{exp}' AND session_key='{prefix}{i}';
                    SELECT TIMESTAMPDIFF(MICROSECOND,@start_us,NOW(6)), @hit IS NOT NULL;""")
            timings=[]
            for row in sql('\n'.join(script)).splitlines():
                elapsed,hit=map(int,row.split())
                assert hit==int(kind=='existing')
                timings.append(elapsed/1000)
            assert len(timings)==100
            lookups[kind]=percentiles(timings)
        # MySQL 对长查询摘要可能在 FROM 前截断，主查询同时按前部字段识别。
        def query_counts():
            rows=sql("""SELECT COUNT_STAR,DIGEST_TEXT FROM performance_schema.events_statements_summary_by_digest
                     WHERE SCHEMA_NAME=DATABASE() AND (DIGEST_TEXT LIKE 'SELECT%quality_exposures%' OR DIGEST_TEXT LIKE 'SELECT%session_key%subject%')
                     AND DIGEST_TEXT NOT LIKE '%performance_schema%'""")
            return sum(int(row.split('\t',1)[0]) for row in rows.splitlines())
        before=query_counts()
        elapsed=[]
        for _ in range(5):
            start=time.perf_counter()
            result=lab.call('GET',report)
            elapsed.append((time.perf_counter()-start)*1000)
            assert result['decision']=='recommend' and result['actualGroups']=={'A':5000,'B':5000},result['metrics']
            assert all(m['a']==m['b']==100 and m['aSamples']==m['bSamples']==5000 for m in result['metrics'])
        count=query_counts()-before
        if count!=15:
            debug=sql("SELECT COUNT_STAR,LEFT(DIGEST_TEXT,240) FROM performance_schema.events_statements_summary_by_digest WHERE SCHEMA_NAME=DATABASE() AND DIGEST_TEXT LIKE 'SELECT%' AND COUNT_STAR>=5")
            raise AssertionError((count,debug))
        # 先生成一笔待生效申请。测试请求进入后不可绕过新的证据变更。
        second=approve(lab,exp)
        policy(lab,repairMode='confirm',riskRules=[{
            'itemId':'refund','evidenceType':'metric','action':'rollback',
            'condition':{'field':'successRate','operator':'gte','value':100,'minCount':5010}
        }])
        times=[]
        for n in range(10):
            group=upstream(exp,'B')
            group['upstreamGroup']['unitId']=uid()
            started=time.perf_counter()
            turn=lab.turn('隔离风险样本',session=uid(),**group)
            times.append((time.perf_counter()-started)*1000)
            assert turn['assignment']['arm']=='B'
            lab.wait(turn['runId'])
            if n<9:
                await_value(lambda:sql(f"SELECT COUNT(*) FROM quality_inspection_turns WHERE id='{turn['runId']}'"),lambda x:x=='1')
        await_value(lambda:sql(f"SELECT state FROM quality_experiments WHERE id='{exp}'"),lambda x:x=='rolled_back',timeout=15)
        stop=round((time.perf_counter()-started)*1000,2)
        risk=sql(f"""SELECT r.accepted_ms,r.terminal_ms,k.created_ms
                       FROM quality_requests r JOIN quality_rollbacks k ON k.parent_id='{exp}'
                       WHERE r.id='{turn['runId']}'""")
        accepted,terminal,rolled=map(int,risk.split())
        assert accepted<=terminal<=rolled
        state=lab.call('GET',path)
        assert state['activeBps']==0 and state['postRollbackExposures']==0
        assert next(a for a in state['approvals'] if a['approvalId']==second['approvalId'])['status']=='invalidated'
        after=lab.turn('停流后',session=uid(),**upstream(exp,'B'))
        assert after['releaseId']==lab.release
        lab.wait(after['runId'])
        return dict(backend='mysql',assignments=10000,exposures=10000,index='uq_quality_assignment',
                    assignmentLookupMs=lookups,lookupSamplesEach=100,batchQueriesPerReport=count//5,
                    reportSamples=len(elapsed),reportMs=percentiles(elapsed),admissionMs=percentiles(times),
                    admissionSamples=len(times),lastSendToRollbackObservedMs=stop,terminalToRollbackMs=rolled-terminal,
                    acceptedToRollbackMs=rolled-accepted,postRollbackExposures=0)


if __name__=='__main__':
    print(json.dumps(run(),ensure_ascii=False))
