"""012 AC-009/012。只在合成的 v8 文件和本进程新建的 MySQL 实例之间迁移。"""
import argparse
import copy
import hashlib
import json
from contextlib import closing
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from tests.support.authoring_fixture import AuthoringFixture
from tests.support.quality.business import boot_business
from tests.support.quality.experiments import create as create_experiment, approve as approve_fixture
from tests.support.workflow import check_api, node, edge
from tests.support.mysql.history import long_request
from tests.support.mysql_support import attach, config, dbsql, job, service_snapshot
from tests.support.identity import uid
from tests.support.quality.quality_support import Lab
from tests.support.quality.standards import publish, end
from tests.support.quality.repairs import CHANGES, create, until
from tests.support.quality.standards import policy as configure
from tests.support.runtime_support import ROOT, await_value
from tests.support.execution.degradation import GOOD_EMOTION, BAD_EMOTION, SAFE, origin_node

TABLES = ROOT / "specs/012-helm-platform-migration/tables"
OLD = json.loads((TABLES / "source-inventory.json").read_text())["tables"]
EXTRA = json.loads((TABLES / "source-extensions.json").read_text())
IDX = "degraded_events_by_run"
DAY = 86_400_000



def exact_input(call):
    # 此处只对本样本的字符串与整数对象独立复算，不模拟通用 JCS 浮点规则。
    values = call["input"]
    assert all(type(v) in (int,str) for v in values.values())
    wide = any(isinstance(v,int) and abs(v)>=2**53 for v in values.values())
    prefix = b"integer-v2\n" if wide else b""
    for variant in (values,dict(reversed(list(values.items())))):
        data = json.dumps(variant,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
        assert hashlib.md5(prefix+data).hexdigest()==call["inputMd5"]
    if wide:
        assert values["sequence"]==9007199254740993
        assert hashlib.md5(data).hexdigest()!=call["inputMd5"]
        assert hashlib.md5(prefix+data.replace(b"9007199254740993",b"9007199254740992")).hexdigest()!=call["inputMd5"]
    return call["inputMd5"]


def tool_setup(lab):
    def simulate(request):
        command=json.loads(request["messages"][-1]["content"])
        if command["kind"]=="api":
            return {"status":200,"response":{"status":"credited","count":1}}
        return {"content":[{"type":"text","text":"模拟签收"}],"isError":False}
    lab.model.answers["模拟工具"]=simulate
    lab.model.answers["回归评测"]={"scores":[{"itemId":"refund","status":"pass","reason":"测试验收","requiresOutcome":True}]}
    lab.model.tool=True
    lab.model.intent="refund"


def tool_replay(lab, state, mode):
    choices = [state["issue"],"answer"] if mode=="write" else [state["lookup"]]
    batch=lab.call("POST",f'/agents/{state["agent"]}/replays',dict(
        candidateId=state["candidate"],baselineReleaseId=state["stable"],
        targetStandardVersion=state["target"],cases=[{"runId":state["run"]}],
        selectedNodes=[{"nodePath":[node]} for node in choices]))
    path="/replays/"+batch["batchId"]
    view=until(lab,path,{"completed"})
    assert view["targetStandardVersion"]==state["target"]
    case=path+"/cases/"+view["cases"][0]["caseId"]
    detail=lab.call("GET",case)
    for side in ("baseline","candidate"):
        row=detail[side]
        assert not row.get("error"),row.get("error",{}).get("code")
        calls=row["decisions"]
        read=next(c for c in calls if c["targetId"]==state["read"])
        assert read["inputMd5"]==state["readMd5"]==exact_input(read)
        write=next(c for c in calls if c["targetId"]==state["write"])
        if mode=="write":
            assert write["selected"] and write["resultSource"]=="simulated" and write["simulationReceipt"]
            assert [c["resultSource"] for c in calls if c["type"]=="mcp"]==["simulated"]
            answers=[c for c in calls if c["type"]=="llm" and c["nodeId"]=="answer"]
            assert [c["round"] for c in answers]==[1,2]
            assert all(c["selected"] and c["resultSource"]=="executed" for c in answers)
            assert read["resultSource"]=="history" and read["result"]["response"]["count"]==0
            assert read["historicalInputMd5"]==read["inputMd5"]
            assert row["scores"][0]["status"]=="unknown"
        else:
            assert read["selected"] and read["resultSource"]=="sandbox"
            assert write["resultSource"]=="history"
    return case, detail


def tool_history(lab,tool):
    write, read, sandbox, _, _=boot_business(lab,tool)
    old=publish(lab,"refund1")["standardVersion"]
    configure(lab,inspection={"idleSec":900,"sampleBps":10000})
    tool_setup(lab)
    turn=lab.turn("退款核对")
    run=turn["runId"]
    trace=lab.wait(run)
    assert trace["request"]["status"]=="succeeded" and len(tool.calls)==len(lab.model.writes)==1
    await_value(lambda:lab.sql("SELECT json_extract(doc,'$.standardVersion') FROM quality_inspection_turns WHERE id=?",(run,)),
                lambda rows:rows==[(old,)])
    latest=publish(lab)["standardVersion"]
    assert old!=latest
    configure(lab,repairMode="auto",gates=[{"itemId":"refund","mode":"observe"}],
              replayTargets=[{"resourceId":read,"revision":1,"access":"read","sandboxId":sandbox,"sandboxRevision":1}])
    nodes={c["targetId"]:c["nodeId"] for c in trace["calls"]}
    read_md5=exact_input(next(c for c in trace["calls"] if c["targetId"]==read))
    lab.model.answers["会话深检"]={"findings":[{"runId":run,"itemId":"refund1","status":"fail",
        "nodeId":"answer","reason":"答复未区分申请状态","evidence":[{"message":"output","index":0}]}]}
    lab.model.answers["工作流归因"]={"rootCause":{"nodeId":"answer","fieldPath":"instruction",
        "summary":"答复说明不完整"},"changes":[CHANGES[1]]}
    lab.call("POST",end(lab,turn),{"eventId":uid(),"lastTurnId":turn["turnId"]},source=True)
    repair=await_value(lambda:lab.call("GET","/repairs?agentId="+lab.agent)["items"],bool,timeout=15)[0]
    task=until(lab,"/repairs/"+repair["repairId"],{"completed"})
    assert task["rootCause"]["runId"]==run and task["rootCause"]["nodeId"]=="answer" and task["findingIds"]
    state=dict(agent=lab.agent, run=run, stable=lab.release, candidate=task["candidateId"], old=old, target=latest,
               write=write,read=read,issue=nodes[write],lookup=nodes[read],readMd5=read_md5,repair=repair["repairId"])
    state["rootCause"]=task["rootCause"]
    state["findingIds"]=task["findingIds"]
    state["cases"]=dict(tool_replay(lab,state,mode) for mode in ("write","read"))
    assert len(tool.calls)==len(lab.model.writes)==1
    lab.model.tool=False
    return state


def experiment_summary(lab,exp):
    page=lab.call("GET","/experiments/"+exp)
    # 这两个字段按当前查看时间计算，未参与报告摘要。原报告摘要、指标分母和流量仍逐项比较。
    for field in ("asOf","elapsedSec"):
        page["recommendation"].pop(field)
    metric=page["recommendation"]["metrics"][0]
    assert (page["activeBps"],metric["aSamples"],metric["bSamples"])==(5000,1,1)
    return {k:page[k] for k in ("experimentId","routingMode","activeBps","stages","approvals","effects","recommendation")}


def grouped_history(lab):
    # 独立合成的既有流量样本。测试中无 1% 阶段，正式服务及其审批不在此运行库内。
    lab.agent=lab.new_agent()
    lab.release=lab.register(lab.agent)
    stages=[{"targetBps":p,"metrics":[{"metricId":"successRate","sampleUnit":"user","absoluteLimit":95}]}
            for p in (5000,10000)]
    exp,_=create_experiment(lab,"user_hash",stages)
    approve_fixture(lab,exp)
    salt=lab.sql("SELECT json_extract(doc,'$.salt') FROM quality_experiments WHERE id=?",(exp,))[0][0]
    def arm(user):
        value=json.dumps([exp,salt,user],separators=(",",":")).encode()
        return "B" if int(hashlib.sha256(value).hexdigest()[:8],16)%10000<5000 else "A"
    runs={}
    for group in ("A","B"):
        user=next(k for k in ("synthetic-"+str(i) for i in range(1000)) if arm(k)==group)
        for _ in range(2):
            row=lab.turn("同一用户的独立会话",session=uid(),userId=user)
            assert row["assignment"]["arm"]==group
            trace=lab.wait(row["runId"])
            runs[row["runId"]]=trace["request"]["assignment"]
    return dict(exp=exp,runs=runs,summary=experiment_summary(lab,exp))


def restored_quality(lab,info):
    state=info["tools"]
    for path,case in state["cases"].items():
        assert_equal(lab.call("GET",path),case)
    task=lab.call("GET","/repairs/"+state["repair"])
    assert task["candidateId"]==state["candidate"] and task["findingIds"]==state["findingIds"]
    assert_equal(task["rootCause"],state["rootCause"])
    assert dbsql("SELECT JSON_UNQUOTE(JSON_EXTRACT(doc,'$.standardVersion')) FROM quality_inspection_turns WHERE id='"+
                 state["run"]+"'",lab.rt.mydb).strip()==state["old"]
    grouped=info["grouped"]
    assert_equal(experiment_summary(lab,grouped["exp"]),grouped["summary"])
    for run,assignment in grouped["runs"].items():
        assert_equal(lab.call("GET","/requests/"+run)["request"]["assignment"],assignment)
    assert len(lab.model.writes)==len(info["tool"].calls)==1


def replay_tools(lab,info):
    reads=len(lab.model.reads)
    tool_setup(lab)
    for mode in ["write","read"]:
        tool_replay(lab,info["tools"],mode)
    lab.model.tool=False
    assert len(lab.model.reads)==reads+2
    assert all(url.startswith("/isolated") for url in lab.model.reads[reads:])
    restored_quality(lab,info)
    print("工具重放、模拟写、沙盒查询、历史标准和 50% 合成分组通过。",flush=True)


def setup(lab):
    def api(*args):
        return check_api(lab, *args)
    sources = {v["outputKey"]: api("GET", "/workflows/" + v["id"])
               for v in api("GET", "/workflows?kind=general")["items"]}
    fid = uid()
    shape = lambda key: {"type": "object", "properties": {key: {"type": "string"}}, "required": [key]}
    draft = dict(name="订单校验", inputSchema=shape("text"), outputSchema=shape("state"),
                 code="""def main(inputs):
    if '中断' in inputs['text']:
        raise ValueError('fixture')
    return {'state':'valid'}
""")
    draft["inputSchema"]["properties"]["sequence"]={"type":"integer"}
    draft["inputSchema"]["required"].append("sequence")
    fn = api("POST", "/functions", dict(id=fid, draft=draft), 201)
    api("POST", "/functions/" + fid + "/publish", dict(revision=fn["revision"]))
    nodes = [
        node("start", "start"),
        node("prev", "variable", dict(scope="message", key="prev", value="{{session.memo}}")),
        node("prior", "variable", dict(scope="message", key="prior", value="{{message.memo}}")),
        node("stage", "variable", dict(scope="session", key="memo", value="{{question}}")),
        node("memo", "variable", dict(scope="message", key="memo", value="{{question}}")),
        node("validate", "function", dict(functionId=fid, functionVersion="1",
             bindings={"text": {"source": "variable", "path": "question"},
                       "sequence":{"source":"literal","value":9007199254740993}}, onError=dict(mode="reply", text=SAFE))),
        node("finish", "end", {"template": "|".join([
            "{{message.prev}}", "{{message.prior}}", "{{session.memo}}", "{{message.memo}}",
            "{{system.rewrite}}", "{{system.emotion.label}}", "{{result.state}}"])})]
    graph = dict(version=1, name="旧会话订单校验", nodes=nodes,
                 edges=[edge(a["id"], b["id"]) for a, b in zip(nodes, nodes[1:])])
    flow = api("POST", "/workflows", {"graph": graph}, 201, uid())
    lab.agent = lab.new_agent(dict(name="兼容性订单助手", persona="根据订单状态答复用户。",
        preprocessors=[sources[k]["id"] for k in ("rewrite", "emotion")],
        flows=[dict(workflowId=flow["id"], intent="query", description="核对订单", priority=10)]))
    lab.release = lab.register(lab.agent)
    instructions = {}
    for name, src in sources.items():
        changed = copy.deepcopy(src["graph"])
        llm = next(n["config"] for n in changed["nodes"] if n["type"] == "llm")
        instructions[name] = llm["instruction"].splitlines()[0]
        llm["instruction"] += "\n测试新修订。"
        updated = api("PUT", "/workflows/" + src["id"], dict(revision=src["revision"], graph=changed))
        assert updated["revision"] == src["revision"] + 1
    path = "/agents/" + lab.agent
    agent = api("GET", path)
    request = dict(revision=agent["revision"], config=agent["config"],
                   adoptSources={v["id"]: v["revision"] + 1 for v in sources.values()})
    preview = api("POST", path + "/preview", request)
    api("PUT", path, dict(request, previewKey=preview["previewKey"]))
    return dict(agent=lab.agent, release=lab.release, workflow=flow["id"], instructions=instructions,
                general={k: (v["id"], v["revision"]) for k, v in sources.items()},
                sessions=path+"/sessions", debug=uid(), online=uid(), turns=[], failed=[])


def model(lab, info, fail=False):
    lab.model.intent = "query"
    lab.model.answers[info["instructions"]["rewrite"]] = {"question": " "} if fail else {"question": "完整提问"}
    lab.model.answers[info["instructions"]["emotion"]] = BAD_EMOTION if fail else GOOD_EMOTION
    lab.model.answers["回归评测"] = {"scores":[{"itemId":"refund", "status":"pass", "reason":"核对通过"}]}


def ask(lab, info, channel, sid, question, prior, step=1):
    model(lab, info, step == 2)
    msg = dict(id=uid(), message=question)
    if channel == "debug":
        turn = check_api(lab, "POST", info["sessions"] + "/" + sid + "/turns", msg, 202)
    else:
        turn = lab.turn(question, session=sid)
        info["scope"] = "online:" + turn["sessionKey"]
        lab.wait(turn["runId"])
    run = turn["runId"]
    snap = lab.rt.wait(run)
    assert snap["run"]["status"] == "succeeded", snap.get("error")
    graph = snap["graph"]["nodes"]
    for role, (wid, rev) in info["general"].items():
        pre = next(n for n in graph if n["type"] == "llm" and n["config"].get("origin", {}).get("workflowId") == wid)
        expected = rev + (1 if channel == "debug" else 0)
        assert pre["config"]["origin"]["revision"] == expected, (role, channel, pre["config"]["origin"], expected)
    end = origin_node(snap, info["workflow"], "flowOutput")
    child = lab.rt.node(run, end)
    degraded = [row["nodeId"] for row in snap["nodes"] if row["degraded"]]
    assert len(degraded) == {1: 0, 2: 2, 3: 1}[step], (run, degraded, snap.get("outputs"))
    if step == 3:
        assert child["node"]["state"] == "skipped" and [r["text"] for r in snap["outputs"]] == [SAFE]
        fn = lab.rt.node(run, origin_node(snap, info["workflow"], "function"))
        assert fn["output"]["degradation"]["code"] == "FUNCTION_ERROR", fn["output"].get("degradation")
    else:
        expected = [prior, "", question, question, question if step==2 else "完整提问",
                    "unknown" if step==2 else "anxious", "valid"]
        assert child["output"]["text"].split("|") == expected, (child["output"]["text"], expected)
    return dict(run=run, channel=channel, step=step, message=msg, degraded=degraded)


def scopes(lab):
    return dict(lab.sql("SELECT scope_key,vars_json FROM agent_scoped_sessions"))


def make_history(lab,tool):
    info = setup(lab)
    for channel in ["debug", "online"]:
        sid = info[channel]
        if channel == "debug":
            check_api(lab, "POST", info["sessions"], {"id": sid}, 201)
        prior = ""
        for step, query in enumerate(["首单", "后续订单", "中断订单"], 1):
            question = channel + query
            t = ask(lab, info, channel, sid, question, prior, step)
            info["turns"].append(t)
            if step < 3:
                prior = question
            scope = "debug:" + sid if channel == "debug" else info["scope"]
            assert json.loads(scopes(lab)[scope])["memo"] == prior
    print("双通道六轮已完成。",flush=True)
    for name in ("lost", "partial", "empty", "aged", "other"):
        sid = info[name] = uid()
        check_api(lab, "POST", info["sessions"], {"id": sid}, 201)
        if name in ("lost", "partial", "other"):
            original = ask(lab, info, "debug", sid, "订单"+name, "")
            if name == "partial":
                info["remaining"] = ask(lab, info, "debug", sid, "保留订单", "订单partial")
            if name != "other":
                info["failed"].append(original)
    info["tools"]=tool_history(lab,tool)
    info["grouped"]=grouped_history(lab)
    info["tool"]=tool
    lab.agent,lab.release=info["agent"],info["release"]
    info["long"] = lab.rt.create(long_request())
    assert lab.rt.wait(info["long"])["run"]["status"] == "succeeded"
    for index in range(4):
        add_api(lab, index)
    info["traces"] = traces(lab, info)
    info["vars"] = scopes(lab)
    lab.rt.end()
    lab.edit("UPDATE runs SET terminal_ms=terminal_ms-? WHERE id IN (?,?)",
             (8*DAY, *[t["run"] for t in info["failed"]]))
    lab.rt.start()
    await_value(lambda: lab.sql("SELECT count(*) FROM agent_expired_turns"), lambda v:v == [(2,)])
    assert scopes(lab) == info["vars"]
    lab.rt.end()
    return info


def add_api(lab, index):
    definition = dict(name="隔离接口" + str(index), method="GET", url=lab.model.url+"/lookup",
                      timeoutMs=1000, auth={"mode":"none"}, inputs=[],
                      outputs=[dict(name="state", type="string", path="status", required=True)])
    key = uid()
    check_api(lab, "POST", "/http-apis", dict(id=key, definition=definition), 201)
    return key


def traces(lab, info):
    values = {}
    for t in info["turns"]:
        run = t["run"]
        snap = lab.rt.snap(run)
        nodes = {n["nodeId"]:lab.rt.node(run, n["nodeId"]) for n in snap["nodes"] if n["degraded"]}
        values[run] = dict(snapshot=snap, failedNodes=nodes)
        if t["channel"] == "online":
            trace = lab.call("GET", "/requests/" + run)
            calls = [c for c in trace["calls"] if c["type"]=="function"]
            assert len(calls)==1
            exact_input(calls[0])
            values[run]["quality"] = {k:trace[k] for k in ["steps", "takenEdges", "calls"]}
    values[info["long"]] = lab.rt.snap(info["long"])
    return values


def freeze(lab, file, tool):
    info = make_history(lab,tool)
    with closing(sqlite3.connect(lab.rt.dir/"workflows.sqlite3")) as src, closing(sqlite3.connect(file)) as db:
        src.backup(db)
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA foreign_keys=OFF")
        with closing(sqlite3.connect(file.parent/"v8-62.sqlite")) as prior:
            db.backup(prior)
            prior.execute("PRAGMA journal_mode=DELETE")
            for name in ("mcp_server_versions","resource_evidence"):
                prior.execute("DROP TABLE "+name)
            prior.commit()
        # 在私有副本中复现旧版表结构。不在源目录删表，不修改已确认的旧会话变量。
        for table in EXTRA["tables"]:
            db.execute("DROP TABLE IF EXISTS " + table)
        for index in EXTRA["indexes"]:
            db.execute("DROP INDEX IF EXISTS " + index["name"])
        db.execute("UPDATE agent_sessions SET created_ms=created_ms-? WHERE id=?", (8*DAY,info["aged"]))
        db.execute("UPDATE http_asset_heads SET archived=1 WHERE rowid=(SELECT MAX(rowid) FROM http_asset_heads)")
        db.execute("INSERT INTO agent_scoped_sessions VALUES(?,?)",
                   ("debug:"+uid(),'{"large":9007199254740993,"empty":"","nil":null,"zero":0}'))
        for table in ("agent_turns", "http_asset_heads", "taken_edges"):
            initial = db.execute("SELECT rowid FROM " + table + " ORDER BY rowid LIMIT 3").fetchall()
            for (key,), new in zip(initial, [-7, 0, 3]):
                db.execute("UPDATE "+table+" SET rowid=? WHERE rowid=?", (new,key))
        ids = [r["run"] for r in info["turns"] if r["channel"]=="debug"]
        db.execute("UPDATE runs SET created_ms=(SELECT created_ms FROM runs WHERE id=?) WHERE id IN (?,?,?)", (ids[0],*ids))
        db.commit()
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert db.execute("PRAGMA user_version").fetchone()==(8,)
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'")}
        assert names==set(OLD) and len(names)==56, names ^ set(OLD)
        assert sum(len(v["columns"]) for v in OLD.values())==420
        assert db.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL").fetchone()==(94,)
        info["http"] = [r[0] for r in db.execute("SELECT id FROM http_asset_heads WHERE NOT archived ORDER BY rowid DESC")]
        info["frozen"] = dict(db.execute("SELECT scope_key,vars_json FROM agent_scoped_sessions"))
        # 同毫秒反例修改了创建时刻，对比时以冻结副本为准。
        for rid in ids:
            info["traces"][rid]["snapshot"]["run"].pop("createdAt", None)
    return info



def extensions(root, jar, info):
    source = root/"v8-62.sqlite"
    cfg = root/"extensions"/"mysql.json"
    cfg.parent.mkdir()
    shutil.copyfile(jar,cfg.parent/jar.name)
    data = config(cfg)
    job(cfg,"init")
    for ordinal,(ddl,code) in enumerate([
        ("DROP TABLE catalog_bindings","SOURCE_INCOMPLETE_CATALOG"),
        ("DROP TABLE kb_library_scenes","SOURCE_INCOMPLETE_SCENES"),
        (EXTRA["tables"]["team_members"]["create"],"SOURCE_INCOMPLETE_TEAM")]):
        bad = root/("incomplete-"+str(ordinal)+".sqlite")
        shutil.copyfile(source,bad)
        with closing(sqlite3.connect(bad)) as db:
            db.execute(ddl)
            db.commit()
        job(cfg,"import",bad,expect=code)
        job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
    run=job(cfg,"import",source)
    stats,report=run[-3:-1]
    assert stats["sourceTables"]==62 and report["legacySessionGaps"]==0
    assert job(cfg,"reconcile",source)[-2]==report
    actual=set(dbsql("SELECT id FROM agent_expired_turns",data).splitlines())
    assert actual=={t["message"]["id"] for t in info["failed"]}
    job(cfg,"activate")
    lab=Lab(seed=False,jar=jar)
    attach(lab.rt,cfg)
    with lab:
        for t in info["failed"]:
            check_api(lab,"POST",info["sessions"]+"/"+info["empty"]+"/turns",t["message"],409)
        assert not lab.model.posts
    print("旧扩展表台账沿用两条原消息号，换会话重提阻断。不完整的分类、场景、团队表均拒绝导入和接管。",flush=True)
    return dict(stats=stats,report=report)


def variation(source, destination, wrong=False):
    shutil.copyfile(source, destination)
    ddl = next(row["definition"] for row in EXTRA["indexes"] if row["name"] == IDX)
    with closing(sqlite3.connect(destination)) as db:
        db.execute(ddl.replace("node.degraded","NODE.DEGRADED") if wrong else ddl)
        db.commit()
    return destination


def validate_source(cfg, data, source, n, info):
    run = job(cfg, "import", source)
    stats, report = run[-3:-1]
    assert [stats[k] for k in ("sourceTables", "columns", "sourceIndexes", "degradedIndex")] == [56,420,n,n==95], stats
    assert report["legacySessionGaps"]==3, report["legacySessionGaps"]
    assert report["tables"]==56 and report["verified"]
    assert job(cfg,"reconcile",source)[-2]==report
    assert job(cfg,"import",source)[-2]==report
    gaps = {info[k] for k in ["partial", "aged", "lost"]}
    actual = dbsql("SELECT id,session_id FROM agent_expired_turns",data).splitlines()
    assert {tuple(r.split("\t")) for r in actual} == {("legacy:"+sid,sid) for sid in gaps}
    print("核验原始表、列、索引、缺失旧会话与重提", stats, report["runId"],report["rows"],flush=True)
    if n==95:
        original = "legacy:"+info["lost"]
        dbsql(f"UPDATE agent_expired_turns SET id='altered' WHERE id='{original}'",data)
        job(cfg,"reconcile",source,expect="IMPORT_LEGACY_SESSION_MISMATCH")
        job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
        dbsql(f"UPDATE agent_expired_turns SET id='{original}' WHERE id='altered'",data)
        assert job(cfg,"reconcile",source)[-2]==report
    return dict(source=stats, report=report)




def projection(field,table):
    # 所有表、列取自仓库中的源清单。按旧列名读回长 ID，忽略新库另建的检索列。
    assert re.fullmatch(r"[a-z_0-9]+",field) and re.fullmatch(r"[a-z_0-9]+",table)
    destination = field
    expr = f"a.`{field}`"
    if field in {"secret","bearer"}:
        destination += "_ref"
        # 只读不透明的引用。凭据原值由 Java 在私有通道复核，原字段的摘要另行对账。
        expr = f"COALESCE(a.{destination},'')"
    elif (table,field) in {("run_nodes","node_id"),("taken_edges","edge_id"),
                          ("run_events","node_id"),("run_events","edge_id")}:
        expr = f"COALESCE(a.{field}_raw,a.{field})"
    elif field in ("node_id","from_node","to_node"):
        expr = f"COALESCE((SELECT b.node_id_raw FROM run_nodes b WHERE b.run_id=a.run_id AND b.node_id=a.{field}),a.{field})"
    return destination, f"IF({expr} IS NULL,'N',CONCAT('V',HEX(CAST({expr} AS BINARY))))"


def digest(rows, fields):
    sha=hashlib.sha256()
    nulls=[0]*len(fields)
    for row in rows:
        for index,v in enumerate(row):
            if v is None:
                nulls[index]+=1
                sha.update(b"n")
            else:
                assert isinstance(v,(str,int))
                raw=str(v).encode()
                sha.update(b"i" if isinstance(v,int) else b"s")
                sha.update(len(raw).to_bytes(8,"big"))
                sha.update(raw)
    return {"sha256":sha.hexdigest(),"nulls":dict(zip(fields,nulls)),"count":len(rows)}


def fields(source,data,run):
    types = {}
    defs = dbsql("SELECT table_name,column_name,data_type FROM information_schema.columns WHERE table_schema=DATABASE()",data)
    for line in defs.splitlines():
        table,col,kind=line.split("\t")
        types[table,col]=kind
    queries = []
    schema = {}
    original = {}
    migrated = {t:[] for t in OLD}
    with closing(sqlite3.connect(f"file:{source}?mode=ro&immutable=1",uri=True)) as db:
        for table,spec in OLD.items():
            columns=spec["columns"]
            meta=db.execute(f"PRAGMA table_info({table})").fetchall()
            assert [r[1] for r in meta]==columns
            keys=[r[0] for r in sorted(meta,key=lambda r:r[5]) if r[5]]
            explicit=table in {"taken_edges","agent_turns","http_asset_heads"}
            order = "source_order" if explicit else "store_seq" if table.startswith("quality_") else ""
            mapping = {}
            selectors = []
            numeric = []
            for _,name,kind,*_ in meta:
                target,selector=projection(name,table)
                actual=types[table,target]
                assert (kind=="INTEGER")== (actual in {"int","bigint","smallint","tinyint"}), (table,name,kind,actual)
                numeric.append(kind=="INTEGER")
                mapping[name]=target
                selectors.append(selector)
            queries.append(f"SELECT '{table}',"+",".join(selectors)+f" FROM {table} a"+(" ORDER BY "+order if order else ""))
            rows=db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
            if table=="mcp_servers":
                # 旧样本只有一条合成密钥。比对两端原值摘要后按迁移规则对比引用，不输出原值。
                assert len(rows)==1
                sha=hashlib.sha256()
                for v in rows[0]:
                    raw=str(v).encode()
                    sha.update(bytes([1 if isinstance(v,int) else 2])+len(raw).to_bytes(8,"big")+raw)
                stored=dbsql("SELECT HEX(target_digest) FROM helm_import_batches WHERE source_table='mcp_servers'",data)
                assert stored.strip().lower()==sha.hexdigest()
                rowid=db.execute("SELECT rowid FROM mcp_servers").fetchone()[0]
                ref="vault-v1-"+hashlib.sha256(f"{run}/{table}/{rowid}/bearer".encode()).hexdigest()
                rows=[tuple(ref if k=="bearer" else v for k,v in zip(columns,rows[0]))]
            if explicit:
                old_rows=[r[0] for r in db.execute(f"SELECT rowid FROM {table} ORDER BY rowid")]
                new_rows=[int(r) for r in dbsql(f"SELECT legacy_rowid FROM {table} ORDER BY source_order",data).splitlines()]
                assert old_rows==new_rows and new_rows[:3]==[-7,0,3],table
            original[table]=rows
            schema[table]=(keys,numeric,order,mapping)
    for row in dbsql(";\n".join(queries)+";",data).splitlines():
        table,*raw=row.split("\t")
        cols=schema[table][1]
        assert len(raw)==len(cols),table
        migrated[table].append(tuple(None if token=="N" else (int if integer else str)(bytes.fromhex(token[1:]).decode())
                                    for token,integer in zip(raw,cols)))
    evidence={}
    for table in OLD:
        keys,_,order,mapping=schema[table]
        ref,now=original[table],migrated[table]
        key=lambda row:tuple(row[k] for k in keys)
        assert len(set(map(key,ref)))==len(ref) and set(map(key,ref))==set(map(key,now)),table
        if not order:
            ref.sort(key=key)
            now.sort(key=key)
        expected=digest(ref,mapping)
        assert expected==digest(now,mapping),table
        evidence[table]=dict(mapping=mapping,**expected)
    return evidence


def plans(source,data,info):
    results=[]
    with closing(sqlite3.connect(f"file:{source}?mode=ro&immutable=1",uri=True)) as db:
        for item in info["turns"]:
            run=item["run"]
            observed=item["degraded"] or [origin_node(info["traces"][run]["snapshot"],info["workflow"],"function")]
            queries=[("count","SELECT COUNT(*) FROM run_events WHERE run_id=? AND kind='node.degraded'",[run])]
            queries += [("node","SELECT 1 FROM run_events WHERE run_id=? AND node_id=? AND kind='node.degraded' LIMIT 1",
                         [run,key]) for key in observed]
            for mode,sql,args in queries:
                expected=db.execute(sql,args).fetchall()
                assert expected==([(len(item["degraded"]),)] if mode=="count" else [(1,)] if item["degraded"] else [])
                statement=sql
                for val in args:
                    assert re.fullmatch(r"[A-Za-z0-9_.:-]+",val)
                    statement=statement.replace("?","'"+val+"'",1)
                assert dbsql(statement,data).splitlines()==[str(r[0]) for r in expected]
                before=[r[-1] for r in db.execute("EXPLAIN QUERY PLAN "+sql,args)]
                after=dbsql("EXPLAIN ANALYZE "+statement,data)
                assert "Table scan" not in after and ("run_events_by_" in after or "PRIMARY" in after), after
                scans=re.findall(r"rows=([0-9.e+]+) loops=(\d+)",after)
                assert scans,after
                index=re.findall(r"using (\w+)",after)
                results.append(dict(run=run,step=item["step"],channel=item["channel"],mode=mode,
                                    actualRows=float(scans[-1][0])*int(scans[-1][1]),
                                    index=index,sqlite=before,mysql=after))
    return results


def mysql_scope(data):
    rows=dbsql("SELECT scope_key,HEX(vars_json) FROM agent_scoped_sessions",data)
    return {k:bytes.fromhex(v).decode() for k,v in (line.split("\t") for line in rows.splitlines())}


def assert_equal(actual, expected, path=""):
    if actual == expected:
        return
    if isinstance(expected,dict) and isinstance(actual,dict):
        assert set(actual)==set(expected), (path,set(actual)^set(expected))
        for k,v in expected.items():
            assert_equal(actual[k],v,path+"/"+str(k))
    if isinstance(expected,list) and isinstance(actual,list):
        assert len(actual)==len(expected), (path,len(actual),len(expected))
        for i,v in enumerate(expected):
            assert_equal(actual[i],v,path+"/"+str(i))
    raise AssertionError(("历史不一致",path))


def inspect(lab, info):
    before=len(lab.model.reads)
    restored = traces(lab, info)
    for t in info["turns"]:
        if t["channel"]=="debug":
            restored[t["run"]]["snapshot"]["run"].pop("createdAt",None)
    assert_equal(restored,info["traces"])
    restored_quality(lab,info)
    assert not lab.model.posts
    expected = [t["run"] for t in info["turns"] if t["channel"]=="debug"]
    call = lambda k: check_api(lab,"GET",info["sessions"]+"/"+info[k])
    assert [x["runId"] for x in call("debug")["turns"]]==expected
    assert [r["id"] for r in check_api(lab,"GET","/http-apis")["items"]]==info["http"]
    for key in ["lost","partial","aged","other","empty","debug"]:
        data=call(key)
        assert bool(data["readOnly"])==(key in ["lost","partial","aged"]), key
        if key=="partial":
            assert [x["runId"] for x in data["turns"]]==[info["remaining"]["run"]]
    assert mysql_scope(lab.rt.mydb)==info["frozen"] and len(lab.model.reads)==before


def follow_up(lab, info):
    for name, original in zip(["lost","partial"],info["failed"]):
        path=info["sessions"]+"/"+info[name]+"/turns"
        for body in [original["message"],dict(id=uid(),message="请继续上次的订单")]:
            error=check_api(lab,"POST",path,body,409)["error"]
            assert error["code"]=="SESSION_HISTORY_INCOMPLETE" and original["message"]["message"] not in str(error)
    restored_quality(lab,info)
    assert not lab.model.posts
    for channel in ["debug","online"]:
        ask(lab,info,channel,info[channel],"同样的问题",channel+"后续订单")
    ask(lab,info,"debug",info["other"],"同样的问题","订单other")
    ask(lab,info,"debug",info["empty"],"同样的问题","")
    ask(lab,info,"online",uid(),"同样的问题","")
    new=add_api(lab,5)
    assert [r["id"] for r in check_api(lab,"GET","/http-apis")["items"]]==[new,*info["http"]]
    for table in ["taken_edges","agent_turns","http_asset_heads"]:
        assert dbsql(f"""SELECT MIN(source_order)>MAX(old.high) FROM {table}
             CROSS JOIN (SELECT MAX(source_order) AS high FROM {table} WHERE legacy_rowid IS NOT NULL) old
             WHERE legacy_rowid IS NULL""",lab.rt.mydb).strip()=="1",table


def replay(lab, info):
    baseline=mysql_scope(lab.rt.mydb)
    publish(lab)
    configure(lab,repairMode="auto",gates=[{"itemId":"refund","mode":"observe"}])
    history=[t for t in info["turns"] if t["channel"]=="online" and t["step"]==2][0]
    task=create(lab,CHANGES[1],cases=[dict(runId=history["run"])])
    repair=until(lab,"/repairs/"+task["repairId"],{"completed"})
    path="/replays/"+repair["batchIds"][0]
    batch=until(lab,path,{"completed"})
    sides=lab.call("GET",path+"/cases/"+batch["cases"][0]["caseId"])
    for name in ("baseline","candidate"):
        result=sides[name]
        assert not result.get("error"), (name,result.get("error",{}).get("code"))
        failed={step["nodeId"] for step in result["steps"] if
                step.get("output",{}).get("degradation",{}).get("nodeId")==step["nodeId"]}
        assert failed==set(history["degraded"]), (name,len(failed))
        assert result["sessionSnapshotAvailable"]
    assert mysql_scope(lab.rt.mydb)==baseline and len(lab.model.writes)==1
    print("历史输入回放两侧使用会话快照，均重现前置双降级，未写回线上会话。",flush=True)


def application(app, cfg, info):
    # 冻结版本保留原模型地址。沿用同一回环替身；服务进程和数据库切换，私有 SQLite 不再写入。
    app.model.posts.clear()
    initial = hashlib.sha256((app.rt.dir/"workflows.sqlite3").read_bytes()).digest()
    for role in ("verify","serving"):
        attach(app.rt,cfg,role)
        if role=="serving":
            job(cfg,"activate")
        app.rt.start()
        try:
            health=check_api(app,"GET","/health")
            assert health["database"]=="mysql" and health["writeReady"]==(role=="serving")
            inspect(app,info)
            if role=="serving":
                app.rt.end()
                app.rt.start()
                inspect(app,info)
                follow_up(app,info)
                replay(app,info)
                replay_tools(app,info)
        finally:
            app.rt.end()
        assert hashlib.sha256((app.rt.dir/"workflows.sqlite3").read_bytes()).digest()==initial
        print("已核对",role,"双通道图、经过边、节点诊断、质量调用与三种旧会话隔离。",flush=True)


def run():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",type=Path,help="只写入不存在的文件，保存合成样本对账摘要与实际执行计划。")
    args=parser.parse_args()
    if args.report and args.report.exists():
        parser.error("拒绝覆盖已有文件。")
    with tempfile.TemporaryDirectory(prefix="helm-legacy-") as tmp:
        root = Path(tmp)
        jar = service_snapshot(root)
        source = root/"v8-94.sqlite"
        results={"jarSha256":hashlib.sha256(jar.read_bytes()).hexdigest(),"variants":[]}
        with Lab(seed=False, jar=jar) as lab, closing(AuthoringFixture()) as tool:
            info = freeze(lab, source, tool)
            results["quality"]={k:info["tools"][k] for k in ("agent","run","stable","candidate","old","target","readMd5","repair","findingIds")}
            results["quality"]["historicalCases"]=list(info["tools"]["cases"])
            results["quality"]["syntheticExperiment"]=info["grouped"]["exp"]
            results["quality"]["syntheticCohorts"]={rid:r["arm"] for rid,r in info["grouped"]["runs"].items()}
            results["quality"]["historicalGraphVersion"]={
                role:{"debug":v[1]+1,"online":v[1]} for role,v in info["general"].items()}
            results["quality"]["wideInputMd5"]=[exact_input(c) for t in info["turns"] if t["channel"]=="online"
                   for c in info["traces"][t["run"]]["quality"]["calls"] if c["type"]=="function"]
            print("已生成 56 表冻结源。",flush=True)
            for n in (94,95):
                work=root/str(n)
                work.mkdir()
                cfg=work/"mysql.json"
                shutil.copyfile(jar,work/jar.name)
                data=config(cfg)
                job(cfg,"init")
                if n==94:
                    bad=variation(source, work/"wrong.sqlite", True)
                    job(cfg,"import",bad,expect="SOURCE_INDEX_MISMATCH")
                    job(cfg,"activate",expect="MYSQL_IMPORT_INCOMPLETE")
                snap=source if n==94 else variation(source,work/"v8-95.sqlite")
                sha=hashlib.sha256(snap.read_bytes()).hexdigest()
                meta=validate_source(cfg,data,snap,n,info)
                assert hashlib.sha256(snap.read_bytes()).hexdigest()==sha
                meta["snapshotSha256"]=sha
                meta.update(fields=fields(snap,data,meta["report"]["runId"]),plans=plans(snap,data,info))
                print("逐字段、顺序、空值、两类查询计划通过。",len(meta["plans"]),flush=True)
                results["variants"].append(meta)
                if n==95:
                    # 每轮导入的凭据引用使用独立编号，原始字段摘要在每轮均已与冻结源逐值核对。
                    for name,entry in meta["fields"].items():
                        if name!="mcp_servers":
                            assert results["variants"][0]["fields"][name]==entry,name
                    results["mysql"]=dbsql("SELECT VERSION()",data).strip()
                    application(lab,cfg,info)
                    results["quality"]["loopbackToolCalls"]=len(info["tool"].calls)
                    results["quality"]["loopbackHttpWrites"]=len(lab.model.writes)
            results["extensions"]=extensions(root,jar,info)
        if args.report:
            with args.report.open("x") as dest:
                json.dump(results,dest,indent=2,ensure_ascii=False)
        print("旧库兼容验收通过。",flush=True)


if __name__=="__main__":
    run()
