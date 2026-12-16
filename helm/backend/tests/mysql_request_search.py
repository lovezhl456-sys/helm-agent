"""仅在本进程新建的 MySQL 8.4 和隔离 JVM 内核验 100,000 条已结算请求。"""
import http.client
import json
import re
import time
from urllib.parse import urlencode
from mysql_support import dbsql, temporary_mysql
from quality_support import Lab, uid
from team_acceptance import Member, enable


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


def team_access(lab, first):
    rt=lab.rt
    owner=Member(rt,enable(rt))
    grant=dict(name="请求检索",active=True,actions=["view","evidence"],resources={"agents":[lab.agent]})
    issued=owner.call("POST","/team/members",grant,201)
    member=Member(rt,issued["accessKey"])
    logs="/request-logs?runId="+first
    quality="/quality/requests?agentId="+lab.agent+"&runId="+first
    for path in (logs,quality):
        for _ in range(2):
            assert member.call("GET",path+"&q=MEMBER_LIMITED")["items"][0]["runId"]==first
        assert not member.call("GET",path+"&q=PRIVATE_VALUE")["items"]
    changed=owner.call("PUT","/team/members/"+issued["id"],dict(grant,revision=issued["revision"],actions=["view"]))
    member.call("GET",logs,status=401)
    member=Member(rt,issued["accessKey"])
    for path in (logs,quality):
        assert member.call("GET",path)["items"][0]["runId"]==first
        assert not member.call("GET",path+"&q=MEMBER_LIMITED")["items"]
    owner.call("PUT","/team/members/"+issued["id"],dict(grant,revision=changed["revision"],resources={}))
    member.call("GET",quality,status=401)
    member=Member(rt,issued["accessKey"])
    assert not member.call("GET",logs)["items"]
    member.call("GET",quality,status=403)
    print("已验证同用户撤销原文权限和 Agent 权限，原会话失效，旧索引不可见。",flush=True)


def combinations():
    # 有筛选、同毫秒、活动任务及回归双侧的正反例，直接在同一轮查询中校验游标和内容变化。
    with temporary_mysql(),Lab() as lab:
        rt=lab.rt
        prefix, base, workflow=seed(lab,8)
        key=lambda n:prefix+str(n).zfill(12)
        batch, case=uid(),uid()
        def query(**args):
            code,body=rt.api("GET","/request-logs?"+urlencode(args))
            assert code==200 and not body.get("unavailableSources"),(code,body)
            return body
        def quality(**args):
            return lab.call("GET","/requests?"+urlencode(dict(agentId=lab.agent,**args)))
        def sql(body):
            dbsql(body,rt.mydb)
        sql(f"""UPDATE quality_requests SET created_ms={base+9} WHERE id IN ('{key(7)}','{key(8)}');
            INSERT INTO quality_batches(id,agent_id,state,revision,created_ms,updated_ms,doc)
            VALUES ('{batch}','{lab.agent}','completed',1,{base+9},{base+10},JSON_OBJECT('status','completed'));
            INSERT INTO quality_cases(id,agent_id,parent_id,state,revision,created_ms,updated_ms,doc) VALUES
            ('{uid()}','{lab.agent}','{batch}','completed',1,{base+9},{base+10},JSON_OBJECT('caseId','{case}',
              'side','candidate','originalRunId','{key(2)}','releaseId','{lab.release}','outputs',JSON_ARRAY('候选答案'))),
            ('{uid()}','{lab.agent}','{batch}','completed',1,{base+9},{base+10},JSON_OBJECT('caseId','{case}',
              'side','baseline','originalRunId','{key(2)}','releaseId','{lab.release}','outputs',JSON_ARRAY('基线答案')));""")
        code,nodes=rt.api("GET","/node-logs?"+urlencode(dict(q="末尾节点核对",nodeType="end")))
        assert code==200 and [node["runId"] for node in nodes["items"]]==[key(1)]
        code,trace=rt.api("GET","/request-logs/"+key(1)+"?"+urlencode(dict(q="末尾节点核对")))
        assert code==200 and [node["nodeId"] for node in trace["nodes"] if node["matches"]]==["answer"]
        assert [r["runId"] for r in query(q="基线答案")["items"]]==[case]
        assert [r["runId"] for r in query(q="候选答案")["items"]]==[case]
        # 回归样本的修订和时间是检索索引版本，不是运行快照的事件序号与更新时间。
        for replay in (query(source="replay",q=key(2)),query(runId=case),query(source="replay")):
            row=replay["items"][0]
            assert row["runId"]==case
            assert row.get("lastSeq") is None and row.get("updatedAt") is None,(row.get("lastSeq"),row.get("updatedAt"))
        live=query(runId=key(2))["items"][0]
        assert isinstance(live.get("lastSeq"),int) and live.get("updatedAt") is not None
        assert query(source="replay",q=case[:10])["items"][0]["originalRunId"]==key(2)
        assert not query(runId=case,q="错误答案")["items"]
        assert not query(runId=key(2),source="debug")["items"]
        assert not query(runId=key(2),status="failed")["items"]
        assert query(runId=key(2),q="进度查询",workflowId=workflow,workflowRevision=1)["items"][0]["runId"]==key(2)
        assert not query(runId=key(2),workflowRevision=2)["items"]
        assert [r["runId"] for r in query(q=key(2))["items"]]==[key(2)]
        assert query(q=key(2).upper())["items"][0]["runId"]==key(2)
        assert not query(q="工作流改名")["items"]
        sql(f"UPDATE workflows SET revision=revision+1,name='工作流改名' WHERE id='{workflow}'")
        assert len(query(q="工作流改名",source="online")["items"])==8
        for criteria in ({},{"q":"进度查询"},{"selection":1},{"selection":1,"q":"进度查询"}):
            result=quality(limit=1,**criteria)
            if criteria.get("selection"):
                assert result["total"]==(7 if criteria.get("q") else 8)
                assert result["items"][0]["visitedNodes"]==["answer"]
            assert result["items"][0]["runId"]==key(8)
            cursor=result["nextCursor"]
            assert quality(limit=1,cursor=cursor,**criteria)["items"][0]["runId"]==key(7)
            lab.call("GET","/requests?"+urlencode(dict(agentId=lab.agent,q="更换条件",cursor=cursor)),code=400)
        assert quality(sessionKey=key(1),sessionId=key(1),operationId="R-00001",callId=key(1),instancePath="answer",
                       releaseId=lab.release,status="succeeded",trafficSource="online")["items"][0]["runId"]==key(1)
        assert not quality(operationId="R-00001",callId=key(2))["items"]
        assert not quality(runId=key(1),**{"from":"2026-12-14T00:00:00.000Z"})["items"]
        assert not quality(runId=key(1),to="2026-12-13T00:00:00.000Z")["items"]
        sql(f"""DELETE FROM runs WHERE id='{key(1)}';
            UPDATE quality_requests SET revision=revision+1,doc=JSON_SET(doc,'$.input','修改后的归档') WHERE id='{key(1)}'""")
        assert query(q="修改后的归档")["items"][0]["archived"]
        assert len(quality(q="修改后的归档")["items"])==1
        assert not quality(q="末尾退款凭证")["items"]
        assert not quality(q="PRIVATE_VALUE")["items"]
        assert quality(q=key(8).upper(),selection=1)["total"]==1
        assert not query(agentId=uid(),runId=key(1))["items"]
        print("已验证请求精确定位、节点检索、所有来源、双侧回归、同刻排序、游标校验、业务过滤和修订刷新。",flush=True)
        # 候选图可见、基线图引用受限知识。不得从任一侧命中样本或得知其详情。
        release,library=uid(),uid()
        sql(f"""INSERT INTO quality_releases(id,agent_id,state,revision,created_ms,updated_ms,doc)
            VALUES ('{release}','{lab.agent}','active',1,{base},{base},JSON_OBJECT('workflowId','{workflow}',
                'graph',JSON_OBJECT('nodes',JSON_ARRAY(JSON_OBJECT('config',JSON_OBJECT('libraryId','{library}'))))));
            UPDATE quality_cases SET revision=revision+1,doc=JSON_SET(doc,'$.releaseId','{release}')
                WHERE parent_id='{batch}' AND case_side='baseline';""")
        owner=Member(rt,enable(rt))
        def granted(name,knowledge):
            created=owner.call("POST","/team/members",dict(name=name,active=True,actions=["view"],
                resources={"agents":[lab.agent],"knowledge":knowledge}),201)
            return Member(rt,created["accessKey"])
        with_library,without_library=granted("两侧可见",[library]),granted("仅候选",[])
        for q in ("基线答案","候选答案",case):
            path="/request-logs?"+urlencode(dict(q=q,source="replay"))
            assert len(with_library.call("GET",path)["items"])==1
            assert not without_library.call("GET",path)["items"]
        print("回归任一侧图权限不足时，完整编号、候选答案与基线答案都不可检索。",flush=True)


def run(size=100_000):
    lab = Lab()
    lab.rt.extra_env.update(MODEL_UI_TEST_SEARCH_METRICS="1",MODEL_UI_QUALITY_TRACE="1")
    with temporary_mysql(), lab:
        rt = lab.rt
        prefix, base, workflow = seed(lab,size)
        first = prefix+"000000000001"
        print("seed",size,flush=True)
        def fetch(label, quality=False, **params):
            path="/quality/requests" if quality else "/request-logs"
            if quality:params.setdefault("agentId",lab.agent)
            start=time.perf_counter()
            conn=http.client.HTTPConnection("127.0.0.1",rt.port,timeout=180)
            try:
                conn.request("GET","/api/model-ui/v1"+path+"?"+urlencode(params),headers={"Origin":rt.origin})
                response=conn.getresponse()
                payload=json.loads(response.read())
            finally:conn.close()
            took=round((time.perf_counter()-start)*1000,2)
            assert response.status==200 and not payload.get("unavailableSources"),(label,response.status,payload.get("error"),rt.log.read_text()[-1800:])
            metrics=re.findall(r"REQUEST_SEARCH (?:logs|quality) checked=(\d+) skipped=(\d+) read=(\d+)",rt.log.read_text())
            checked,skipped,read=map(int,metrics[-1])
            print(label,"ms",took,"checked",checked,"skipped",skipped,"read",read,"hits",len(payload['items']),flush=True)
            if label in ("id","byAgent","quality id"):
                assert read==1 and checked<=1,(label,checked,read)
            if label in ("none","tail","quality warm","quality none","select none","return to logs","archived none","archived tail"):
                # 位图只做排除，不要求零哈希碰撞。本组固定稀有查询最多重新核验千分之一。
                assert checked==size and read<=max(1,size//1000) and skipped+read==size,(label,checked,skipped,read)
            return payload
        assert fetch("id",q=first)["items"][0]["runId"]==first
        assert fetch("normal",limit=3)["items"][0]["runId"]==prefix+str(size).zfill(12)
        assert fetch("cold",q="末尾节点核对")["items"][0]["runId"]==first
        assert not fetch("none",q="根本不存在的业务编号")["items"]
        assert fetch("tail",q="末尾退款凭证")["items"][0]["runId"]==first
        assert fetch("call",q="末尾调用凭证")["items"][0]["runId"]==first
        assert not fetch("secret",q="PRIVATE_VALUE")["items"]
        assert not fetch("hidden",q="DO_NOT_DISCLOSE")["items"]
        assert fetch("dates",q="末尾",**{"from":base+1,"to":base+2})["items"][0]["runId"]==first
        dbsql(f"DELETE FROM runs WHERE id='{first}'",rt.mydb)
        assert fetch("archive",q="末尾节点核对")["items"][0]["archived"]
        assert fetch("byAgent",True,runId=first)["items"][0]["runId"]==first
        assert fetch("quality id",True,q=first)["items"][0]["runId"]==first
        qpage=fetch("quality normal",True,limit=2)
        qnext=fetch("quality next",True,limit=2,cursor=qpage["nextCursor"])
        assert qnext["items"][0]["runId"]==prefix+str(size-2).zfill(12)
        assert fetch("quality call",True,operationId="R-00001")["items"][0]["runId"]==first
        assert fetch("quality cold",True,q="末尾节点核对")["items"][0]["runId"]==first
        assert fetch("quality warm",True,q="末尾退款凭证")["items"][0]["runId"]==first
        assert not fetch("quality none",True,q="不可能存在的订单确认码")["items"]
        assert fetch("select count",True,selection=1,limit=3)["total"]==size
        assert fetch("select reuse",True,q="末尾退款凭证",selection=1)["total"]==1
        assert not fetch("select none",True,q="从未出现过的退款号",selection=1)["total"]
        assert fetch("return to logs",q="末尾退款凭证")["items"][0]["runId"]==first
        # 仅清理本测试合成运行，保留同号质量台账，复验长期归档极端情况。
        dbsql(f"DELETE FROM runs WHERE id LIKE '{prefix}%'; ANALYZE TABLE runs,quality_requests",rt.mydb)
        assert fetch("archived list",limit=3)["items"][0]["archived"]
        assert fetch("archived cold",q="末尾节点核对")["items"][0]["runId"]==first
        assert not fetch("archived none",q="根本不存在的业务编号")["items"]
        assert fetch("archived tail",q="末尾退款凭证")["items"][0]["runId"]==first
        team_access(lab,first)

if __name__=="__main__":
    combinations()
    run()
