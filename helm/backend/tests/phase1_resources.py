"""R09/R10/R14–R16。真实 BGE、回环 HTTP、临时数据库。可附加无头桌面和本机 Jep 测试。"""
import argparse
import base64
import hashlib
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.server import ThreadingHTTPServer
from pathlib import Path

from mysql_support import temporary_mysql, dbsql
from quality_browser_fixture import Hub
from quality_review_knowledge import asset
from quality_support import Lab, uid
from runtime_support import ROOT, request_of


def service():
    base = ROOT / "target/knowledge-runtime"
    for file in ("model/model.onnx", "model/tokenizer.json", "python/bin/python"):
        if not (base / file).is_file():
            raise RuntimeError(f"需要真实 BGE 运行时 {base/file}")
    lab = Lab(seed=False)
    # 只在临时实例打包本次脚本，不覆盖正在使用的运行时或模型。
    runtime = lab.rt.dir / "phase1-encoder"
    runtime.mkdir()
    for name in ("python", "model"):
        (runtime / name).symlink_to(base / name, target_is_directory=True)
    shutil.copyfile(ROOT / "src/knowledge/encode.py", runtime / "encode.py")
    lab.rt.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"] = str(runtime)
    return lab


def create_library(lab, name):
    return "/knowledge-bases/" + asset(lab, "POST", "/knowledge-bases", dict(name=name))["id"]


def csv_data(rows, **mapping):
    return dict(filename="手册.csv", data=base64.b64encode(rows.encode()).decode(),
                mapping=dict(metadata=[], **mapping), revision=1)


def search(lab, path, query, k=3, tags=None):
    return asset(lab, "POST", path+"/search", dict(query=query, topK=k, contentTags=tags or []))


def workflow(lab, path, query, k=1, tags=None):
    request = request_of()
    request["input"] = query
    request["graph"]["nodes"][1].update(
        type="knowledge", config=dict(libraryId=path.rsplit("/", 1)[1], query="{{question}}",
                                     topK=str(k), contentTags=tags or []))
    run = lab.rt.create(request)
    result = lab.rt.wait(run)
    assert result["run"]["status"] == "succeeded", result.get("error")
    output = lab.rt.node(run, "p")["output"]
    assert output["text"] == result["outputs"][0]["text"]
    return output


def idempotent(lab):
    key, body = uid(), dict(name="响应丢失的建库", tags=["售后"])
    def submit(_):
        status, receipt = lab.rt.api("POST", "/knowledge-bases", body, key)
        assert status == 201, receipt
        return receipt
    with ThreadPoolExecutor(4) as pool:
        attempts = list(pool.map(submit, range(6)))
    assert all(item == attempts[0] for item in attempts)
    status, other = lab.rt.api("POST", "/knowledge-bases", dict(body, tags=["变更"]), key)
    assert status == 409 and other["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    original = attempts[0]
    path = "/knowledge-bases/" + original["id"]
    asset(lab, "POST", path + "/faqs", dict(question="如何退款", answer="请申请", revision=1))
    assert submit(None) == original and asset(lab, "GET", path)["revision"] == 2
    same_name = asset(lab, "POST", "/knowledge-bases", body)
    assert same_name["id"] != original["id"]
    copies = [lib for lib in asset(lab, "GET", "/knowledge-bases")["items"] if lib["name"] == body["name"]]
    assert len(copies) == 2
    print("R14 同键并发、原回执、同键异文拒绝、显式同名新建通过", flush=True)


def identifiers(lab):
    path = create_library(lab, "型号与售后")
    def row(code, answer, revision, tag):
        return asset(lab, "POST", path+"/faqs",
                     dict(revision=revision, question=f"型号 {code} 的保修政策", answer=answer, tags=[tag]))
    row("K1009", "错误型号两年", 1, "厨具")
    assert search(lab, path, "K100")["hits"] == []
    assert "核对" in workflow(lab, path, "K100")["text"]
    row("K100", "正确型号一年", 2, "厨具")
    entries = sorted(asset(lab, "GET", path)["chunks"], key=lambda x: x["id"])
    for order in [entries, entries[::-1]]:
        for item, code, answer in zip(order, ["K1009", "K100"], ["错误型号两年", "正确型号一年"]):
            asset(lab, "PUT", path+"/chunks/"+item["id"], dict(
                question=f"型号 {code} 的保修政策", answer=answer, active=True, revision=item["revision"]))
            item["revision"] += 1
        for query in ("K100", "ｋ１００", "产品K100的保修期", "k100 保修多久"):
            assert [h["text"] for h in search(lab, path, query)["hits"]] == ["正确型号一年"]
        assert workflow(lab, path, "K100")["text"] == "正确型号一年"
    row("K100", "路由器三年", 7, "网络")
    assert "补充" in workflow(lab, path, "K100")["text"]
    assert "补充" in workflow(lab, path, "K100 保修多久")["text"]
    assert workflow(lab, path, "K100", tags=["网络"])["text"] == "路由器三年"
    table = create_library(lab, "精确标识列")
    body = csv_data("型号,说明\nK1009,兼容 K100\nK100,独立一年\n", search=["型号", "说明"], display=["说明"], exact=["型号"])
    asset(lab, "POST", table+"/import", body)
    assert asset(lab, "POST", table+"/preview", body)["exactColumns"] == ["型号"]
    assert "独立一年" in workflow(lab, table, "K100")["text"]
    assert not search(lab, table, "K10")["hits"]
    print("R09 型号邻项、互换编号、全角、标签消歧、精确列和端到端答复通过", flush=True)


def byte_cases(lab):
    def body(size):
        left = 8_100
        right = size - left - len("说明：\n条款：".encode())
        def fill(n):
            return "规" * (n//3) + "x" * (n % 3)
        return fill(left) + "," + fill(right)
    for limit in (65536, 65537, 68482):
        path = create_library(lab, f"正文预算{limit}")
        base = (limit-6)//4
        rows = [body(base)]*3 + [body(limit-3*base-6)]
        raw = "项目,说明,条款\n" + "".join(f"退款办理{i},"+line+"\n" for i,line in enumerate(rows))
        asset(lab, "POST", path + "/import", csv_data(raw, search=["项目"], display=["说明","条款"]))
        trial = search(lab, path, "退款办理", 4)
        budget = trial["budget"]
        assert budget["requestedBytes"] == limit and budget["requestedHits"] == 4, budget
        assert len(trial["hits"]) == (4 if limit == 65536 else 3)
        assert len(budget["excluded"]) == 4-len(trial["hits"])
        actual = workflow(lab, path, "退款办理", 4)
        assert actual["knowledge"]["budget"] == budget
        assert actual["text"] == "\n\n".join(hit["text"] for hit in trial["hits"])
        assert budget["usedBytes"] == len(actual["text"].encode()) <= 65536
    # 记录上限也保护元数据，单条过大时不能只悄悄去掉部分条款。
    path = create_library(lab, "记录超限")
    columns = [f"备注{i}" for i in range(26)]
    data = "问题,"+",".join(columns)+"\n退款办理,"+",".join(["甲"*3500]*26)+"\n"
    body = csv_data(data, search=["问题"], display=["问题"])
    body["mapping"]["metadata"] = columns
    asset(lab, "POST", path+"/import", body)
    trial = search(lab, path, "退款办理", 1)
    assert trial["hits"] == [] and trial["budget"]["excluded"][0]["reason"] == "record"
    assert "超过" in workflow(lab, path, "退款办理")["text"]
    print("R15 UTF-8 中文、分隔符、65536/65537 字节、整条排除、单条超限和结束节点通过", flush=True)


def semantic(lab):
    topic, query = "退款到账时间", "钱什么时候回来"
    neutral = "门店营业时间、位置、停车场和周边公交线路，购票和入场须知，儿童票与老年票规定。"
    pad = "".join(f"第{i}段。"+neutral for i in range(16))
    path = create_library(lab, "长段语义")
    body = csv_data("项目,答复\n"+pad+topic+",已收到申请\n", search=["项目"], display=["答复"])
    plan = asset(lab, "POST", path+"/preview", body)["indexing"]
    assert plan["maxTokens"] > 510 and plan["splitRows"] == 1 and 1 < plan["segments"] <= 32, plan
    fragmented = "".join("测试"+str(i)+"。" for i in range(800))
    cap = asset(lab, "POST", path+"/index-preview", dict(searchText=fragmented))
    assert cap["maxTokens"] > 510 and 1 < cap["segments"] <= 32
    asset(lab, "POST", path+"/import", dict(body, tags=["退款"]))
    row = asset(lab, "GET", path)["chunks"][0]
    source = path+"/chunks/"+row["id"]
    def digest():
        sql = "SELECT vector FROM kb_chunks WHERE id='"+row["id"]+"'"
        vec = dbsql(sql, lab.rt.mydb).strip() if getattr(lab.rt, "mydb", None) else lab.sql(sql)[0][0]
        return hashlib.sha256(vec.encode()).hexdigest()
    def change(value):
        asset(lab, "PUT", source, dict(revision=row["revision"], active=True, searchText=value, text="已收到申请"))
        row["revision"] += 1
    change(pad)
    assert not search(lab, path, query)["hits"]
    original = digest()
    for value in (pad+topic, topic+"。"+pad, pad[:pad.index("第8段")]+topic+"。"+pad[pad.index("第8段"):],
                  "甲"*506+"。"+topic+"。"+"乙"*70):
        change(value)
        preview = asset(lab, "POST", path+"/index-preview", dict(searchText=value))
        found = search(lab, path, query, tags=["退款"])["hits"]
        assert len(found) == 1 and found[0]["keywordScore"] == 0 and found[0]["semanticScore"] > 0, found
        hit = found[0]
        assert hit["id"] == row["id"] and hit["revision"] == row["revision"]
        assert preview["segments"] == hit["semanticSegments"] <= 32
        assert hit["semanticTokens"] == preview["maxTokens"] > 510
        assert 1 <= hit["semanticSegment"] <= hit["semanticSegments"] and digest() != original
        assert not search(lab, path, query, tags=["非退款"])["hits"]
        assert workflow(lab, path, query)["text"] == "已收到申请"
    prior = digest()
    lab.rt.end()
    # 016 的旧单向量仍带原模型标识。应用升级后，长行须重算；业务修订保持不变。
    old_vector = base64.b64encode(bytes(512*4)).decode()
    old_model = "BGE-small-zh-v1.5 · ONNX INT8 · 75c43b069aac"
    if getattr(lab.rt, "mydb", None):
        assert lab.rt.mydb.startswith("qa_")
        dbsql("UPDATE kb_chunks SET vector='"+old_vector+"',vector_model='"+old_model+"' WHERE id='"+row["id"]+"'", lab.rt.mydb)
    else:
        lab.edit("UPDATE kb_chunks SET vector=?,vector_model=? WHERE id=?", (old_vector,old_model,row["id"]))
    assert prior != digest()
    lab.rt.start()
    rebuilt = search(lab, path, query)["hits"][0]
    assert rebuilt["id"] == row["id"] and rebuilt["revision"] == row["revision"] and digest() == prior
    print("R16 真实 BGE 首、中、尾、跨原窗口、内容标签、同义问、旧索引重建与重启通过", flush=True)


def evidence(lab):
    target = uid()
    definition = dict(name="核对售后状态", method="GET", url=lab.model.url+"/refund", timeoutMs=3000,
                      auth=dict(mode="none"), inputs=[],
                      outputs=[dict(name="state", type="string", path="/status", required=True)])
    asset(lab, "POST", "/http-apis", dict(id=target, definition=definition))
    request = request_of()
    node = request["graph"]["nodes"][1]
    node.update(type="api", name="读取退款", config=dict(apiId=target, bindings={}))
    request["graph"]["nodes"][2]["config"] = {"template":"{{apiResult.state}}"}
    def latest():
        return asset(lab, "GET", "/resource-impact/apis/"+target)["evidence"]
    for state, outcome in (("accepted","succeeded"),(42,"failed")):
        lab.model.state = state
        result = lab.rt.wait(lab.rt.create(request))
        assert result["run"]["status"] == outcome, result["run"]
        current = latest()
        if outcome == "succeeded":
            assert current["state"] == "verified"
            first = current["latest"]["at"]
        else:
            assert result["error"]["code"] == "API_OUTPUT_TYPE"
            assert current["state"] == "failed" and current["lastSuccess"]["at"] == first
            assert current["latest"]["result"] == "HTTP 200 · API_OUTPUT_TYPE"
    node["config"]["onError"] = dict(mode="reply", text="尚未确认")
    assert lab.rt.wait(lab.rt.create(request))["outputs"][0]["text"] == "尚未确认"
    assert latest()["state"] == "failed"
    asset(lab, "POST", "/http-apis/"+target+"/debug", dict(revision=1, values={}))
    assert latest()["latest"]["result"] == "HTTP 200 · API_OUTPUT_TYPE"
    lab.model.state = "complete"
    assert lab.rt.wait(lab.rt.create(request))["run"]["status"] == "succeeded"
    assert latest()["state"] == "verified"
    sql = "SELECT COUNT(*) FROM resource_evidence WHERE resource_id='"+target+"'"
    count = int(dbsql(sql,lab.rt.mydb)) if getattr(lab.rt,"mydb",None) else lab.sql(sql)[0][0]
    assert count == 5, count
    print("R10 接口成功、硬失败、降级、单独调试、恢复共五次各一份记录通过", flush=True)


def function_evidence(lab):
    key = uid()
    def schema(t):
        return dict(type="object", properties=dict(value=dict(type=t)), required=["value"])
    draft = dict(name="核对输入值",code="def main(inputs): return {'value': inputs['value'] or '无结果'}",
                 inputSchema=schema("integer"), outputSchema=schema("integer"))
    saved = asset(lab,"POST","/functions",dict(id=key,draft=draft))
    asset(lab,"POST","/functions/"+key+"/publish",dict(revision=saved["revision"]))
    for number in (3,0,4):
        request = request_of()
        request["graph"]["nodes"][1].update(type="function",config=dict(
            functionId=key, functionVersion="1", bindings={"value":dict(source="literal", value=number)}))
        result = lab.rt.wait(lab.rt.create(request))
        verdict = asset(lab,"GET","/resource-impact/functions/"+key)["published"]
        if number:
            assert result["run"]["status"] == "succeeded" and verdict["state"] == "verified"
        else:
            assert result["run"]["status"] == "failed" and verdict["state"] == "failed"
            assert verdict["latest"]["result"] == "FIELD_VALUE_INVALID" and verdict["lastSuccess"]
    print("R10 Jep 同一函数版本的输出失败及恢复通过", flush=True)


def desktop(lab):
    target = uid()
    definition = dict(name="桌面状态核验", method="GET", url=lab.model.url+"/refund", timeoutMs=3000,
                      auth=dict(mode="none"), inputs=[],
                      outputs=[dict(name="state",type="string",path="/status",required=True)])
    asset(lab,"POST","/http-apis",dict(id=target,definition=definition))
    for value in ("ok",42):
        lab.model.state = value
        asset(lab,"POST","/http-apis/"+target+"/debug",dict(revision=1,values={}))
    with ThreadingHTTPServer(("127.0.0.1",0),Hub) as server:
        assert server.server_port not in (8080,18080)
        server.rt = lab.rt
        server.meta = dict(origin=f"http://127.0.0.1:{server.server_port}", fixture="phase1-resources")
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            subprocess.run(["node","browser_phase1_resources.cjs",server.meta["origin"]],
                           cwd=Path(__file__).parent,timeout=125,check=True)
        finally:
            server.shutdown()
            thread.join(4)


def run():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mysql",action="store_true")
    cli.add_argument("--desktop",action="store_true")
    cli.add_argument("--jep",action="store_true")
    cli.add_argument("--only", choices=["desktop","jep","retrieval","evidence","retry"])
    args = cli.parse_args()
    real_encoder = args.only in (None,"desktop","retrieval") or args.desktop
    with temporary_mysql() if args.mysql else nullcontext(), service() if real_encoder else Lab(seed=False) as lab:
        assert lab.rt.port not in (8080,18080)
        assert not args.mysql or lab.rt.mydb.startswith("qa_")
        if args.only in (None,"retry"):
            idempotent(lab)
        if args.only in (None,"evidence"):
            evidence(lab)
        if args.only in (None,"retrieval"):
            identifiers(lab)
            byte_cases(lab)
            semantic(lab)
        if args.jep or args.only=="jep":
            function_evidence(lab)
        if args.desktop or args.only=="desktop":
            desktop(lab)


if __name__ == "__main__":
    run()
