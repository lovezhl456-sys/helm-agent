"""替身失败校验与独立、显式选择的真实提供方检查。报告仅投影不可复用的请求标识。"""
import argparse, json, os
from pathlib import Path
from urllib.parse import urlparse
from tests.support.quality.quality_support import Lab

def receipt(call):
    raw=call.get("result") or {}
    r=raw.get("receipt") or {}
    return dict(nodeId=call.get("nodeId"),attemptId=call.get("attemptId"),status=call.get("status"),
                requested=call.get("targetId"),returned=r.get("returnedModel"),http=r.get("httpStatus"),
                requestId=r.get("providerRequestId") or r.get("completionId"),
                error=(call.get("error") or {}).get("code"))

def run():
    with Lab() as lab:
        lab.model.status=503
        # 默认主图会分别以“未知意图”和“安全结束语”降级。调用失败必须与工作流技术状态分开。
        degraded=lab.wait(lab.turn()["runId"])
        assert degraded["request"]["status"]=="succeeded"
        output=degraded["request"]["outputs"][0]
        assert output["terminal"] and output["degradation"]["nodeId"]=="answer"
        attempts=[receipt(c) for c in degraded["calls"] if c["type"]=="llm"]
        assert {c["nodeId"] for c in attempts}=={"intent","answer"}
        assert all(c["status"]=="failed" and c["error"] and not c["returned"] for c in attempts)

        # 用另一份显式配置为停止的发布物保留原来请求必须失败的断言。
        lab.agent=lab.new_agent()
        agent=lab.rt.api("GET","/agents/"+lab.agent)[1]
        path="/workflows/"+agent["workflowId"]
        head=lab.rt.api("GET",path)[1]
        for node in head["graph"]["nodes"]:
            if node["type"]=="llm":
                node["config"]["onError"]={"mode":"stop"}
        assert lab.rt.api("PUT",path,{"revision":head["revision"],"graph":head["graph"]})[0]==200
        lab.release=lab.register(lab.agent)
        bad=lab.wait(lab.turn()["runId"])
        assert bad["request"]["status"]=="failed"
        failures=[receipt(c) for c in bad["calls"] if c["type"]=="llm"]
        assert failures and all(c["status"]=="failed" and c["error"] for c in failures)
        lab.model.status=200
        good=lab.wait(lab.turn()["runId"])
        calls=[receipt(c) for c in good["calls"] if c["type"]=="llm"]
        assert calls and all(c["requestId"] and c["returned"] and c["status"]=="succeeded" for c in calls)
        return dict(source="loopback",simulatedToolEvidence=False,degradedFailures=len(attempts),requests=len(calls),failure=failures[0]["error"],
                    live="未验证，需单独指定授权模型和本机配置")

def live(file,model):
    if os.getenv("CI") or os.getenv("HELM_FIXTURES_ONLY"):
        raise ValueError("自动化验收不读取实网模型配置。")
    provider,_,name=model.partition("/")
    user=json.loads(Path(file).read_text())
    config=user.get("providers",{}).get(provider,{})
    endpoint=urlparse(config.get("base_url",""))
    if not (name in config.get("models",[]) and config.get("api_key") and endpoint.scheme=="https" and
            endpoint.hostname in {"openai":"api.openai.com","deepseek":"api.deepseek.com"}.values() and
            endpoint.hostname=={"openai":"api.openai.com","deepseek":"api.deepseek.com"}.get(provider)):
        raise ValueError("模型、提供方或服务端配置不匹配，未调用")
    temp=Lab(seed=False)
    temp.rt.extra_env["MODEL_UI_TEST_MANUAL_PROVIDER"]="explicit-live"
    temp.rt.write_config({"default_model":model,"providers":{provider:{**config,"models":[name]}}})
    with temp as lab:
        lab.agent=lab.new_agent(dict(modelId=model,persona="只说明你可以帮助查询进度。没有订单数据时不得声称已到账。"))
        lab.release=lab.register(lab.agent)
        run_id=lab.turn("这是合成样本。请简要说明你能帮助查询什么。")["runId"]
        detail=lab.wait(run_id)
        calls=[receipt(c) for c in detail["calls"] if c["type"]=="llm"]
        ok=bool(calls and detail["request"]["status"]=="succeeded" and detail["request"].get("outputs")
                and all(c["requestId"] and c["returned"] and c["status"]=="succeeded" and c["requested"]==name for c in calls))
        return dict(source="live",provider=provider,model=name,runId=run_id,calls=calls,verified=ok,simulatedTools=0)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--live-config")
    parser.add_argument("--model",help="在明确授权后，指定配置内的 provider/model")
    args=parser.parse_args()
    if bool(args.live_config)!=bool(args.model):parser.error("真实检查同时要求 --live-config 与 --model")
    if not args.live_config:
        print(json.dumps(run(),ensure_ascii=False))
    else:
        try:result=live(args.live_config,args.model)
        except Exception as error:result={"source":"live","verified":False,"error":type(error).__name__}
        print(json.dumps(result,ensure_ascii=False))
        raise SystemExit(0 if result["verified"] else 1)
