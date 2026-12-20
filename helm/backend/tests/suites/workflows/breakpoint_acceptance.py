"""在独立 SQLite 运行库中验证选线断点的放行、取消和重启。"""
import copy
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from tests.support.runtime_support import Runtime, await_value, request_of, ROOT


def verify(binary):
    rt = Runtime(binary)
    rt.start()
    try:
        case = request_of()
        edges = case["graph"]["edges"]
        edges[0].update(points=[{"x":125,"y":-52.5}], breakpoint={"mode":"always"})
        edges[1]["breakpoint"] = {"mode":"condition","field":"question","op":"eq","value":case["input"]}
        run = rt.create(case)
        snap = lambda: rt.snap(run)
        wait_edge = lambda key: await_value(snap, lambda s: (s["pendingBreakpoint"] or {}).get("edgeId") == key)
        first = wait_edge("e1")
        assert first["pendingBreakpoint"]["payload"]["text"] == case["input"]
        assert [n["state"] for n in first["nodes"]] == ["succeeded","pending","pending"]
        rt.end(crash=True)
        rt.start()
        assert snap()["pendingBreakpoint"] == first["pendingBreakpoint"]
        def release(key):
            return rt.api("POST",f"/runs/{run}/breakpoints/{key}/release",{})
        assert release("e2")[0] == 409
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert all(r[0] == 200 for r in pool.map(release,["e1","e1"]))
        assert wait_edge("e2")["nodes"][-1]["state"] == "pending"
        assert release("e1")[0] == 200 and snap()["pendingBreakpoint"]["edgeId"] == "e2"
        assert release("e2")[0] == 200
        end = rt.wait(run)
        assert end["outputs"] and end["graph"]["edges"][0]["points"] == edges[0]["points"]
        _,timeline = rt.api("GET",f"/runs/{run}/timeline?limit=100")
        events = [(e["kind"],e["edgeId"],e["nodeId"]) for e in timeline["items"]]
        for edge in edges:
            def pos(kind):return events.index((kind,edge["id"],None))
            assert pos("edge.taken") < pos("edge.breakpoint_hit") < pos("edge.breakpoint_released") < events.index(("node.started",None,edge["to"]))
            assert events.count(("node.started",None,edge["to"])) == 1
        for field,op,value,hit in [("text","eq","不同的输入",False),("vars.missing","exists","",False),("text","gte","1",False),("text","ne","不同",True),("vars","exists","",True)]:
            other=copy.deepcopy(case)
            other["graph"]["edges"][0]["breakpoint"]={"mode":"condition","field":field,"op":op,"value":value}
            del other["graph"]["edges"][1]["breakpoint"]
            run=rt.create(other)
            if hit:
                wait_edge("e1")
                assert rt.api("POST",f"/runs/{run}/cancel",{})[0] == 200
                assert snap()["run"]["status"] == "cancelled" and snap()["pendingBreakpoint"] is None
                assert release("e1")[0] == 409
            else: assert rt.wait(run)["run"]["status"] == "succeeded"
        measured=request_of()
        measured["graph"]["nodes"][1].update(type="tool",config={"tool":"length","argument":"abc"})
        measured["graph"]["edges"][1]["breakpoint"]={"mode":"condition","field":"toolResult.count","op":"gte","value":"3"}
        paused=[]
        for _ in range(2):
            run=rt.create(measured)
            assert wait_edge("e2")["pendingBreakpoint"]["payload"]["toolResult"]["count"] == 3
            paused.append(run)
        assert rt.wait(rt.create(request_of()))["run"]["status"]=="succeeded"
        for run in paused:
            assert release("e2")[0]==200 and rt.wait(run)["outputs"][0]["text"]=="3"
        graph=json.loads((ROOT/"tests/fixtures/wire-lab-refund.json").read_text())
        next(e for e in graph["edges"] if e["id"]=="refundYes")["breakpoint"]={"mode":"always"}
        run=rt.create({"graph":graph,"input":"普通咨询"})
        assert rt.wait(run)["run"]["status"]=="succeeded"
        print("后端断点验收通过，已核对条件、未走分支、重启、并发放行、取消、执行顺序与图快照")
    finally:
        rt.close()


if __name__ == "__main__":
    verify(sys.argv[1])
