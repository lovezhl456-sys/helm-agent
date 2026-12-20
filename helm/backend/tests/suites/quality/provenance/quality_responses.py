"""隔离服务仅访问本机 OpenAI 协议替身和 MCP 回显工具。"""
import json
import os
import shutil

from tests.support.authoring_fixture import AuthoringFixture
from tests.support.runtime_support import ROOT, Runtime, model_graph


def run():
    mock=AuthoringFixture()
    rt=Runtime(ROOT/"deploy/java-test-service.sh",mock)
    try:
        if jar:=os.getenv("MODEL_UI_QUALITY_JAR"):
            shutil.copy2(jar,rt.dir/"acceptance-service.jar")
        config=json.loads((rt.dir/"model.json").read_text())
        provider=config["providers"]["openai"]
        provider["base_url"]=mock.url+"/openai/v1"
        provider["models"].append("gpt-4o-mini")
        rt.write_config(config)
        rt.start()
        status,server=rt.api("POST","/mcp/servers",{"name":"回环回显","endpoint":mock.url+"/mcp",
                     "token":"test-mcp-credential","tools":[mock.echo]})
        assert status==200,server
        tool=server["id"]+"/echo"

        def execute(model="gpt-6.2-sol",effort="high",fast=True,tools=True,behavior="normal"):
            mock.behavior=behavior
            before,used=len(mock.rounds),len(mock.calls)
            req=model_graph("openai",model,effort,fast)
            if tools:
                req["graph"]["nodes"][1]["config"]["mcpTools"]=[tool]
            run_id=rt.create(req)
            result=rt.wait(run_id)
            return (result,rt.node(run_id,"p"),mock.paths[before:],mock.rounds[before:],mock.calls[used:])

        for model,effort,fast in [("gpt-6.2-sol","high",True),("gpt-6.2-astra",None,False)]:
            result,detail,paths,rounds,calls=execute(model,effort,fast)
            assert result["run"]["status"]=="succeeded",result.get("error")
            assert paths==["/openai/v1/responses"]*2,paths
            assert result["outputs"][0]["text"]==detail["output"]["text"]=="工具已收到 验收标记"
            assert len(calls)==1 and calls[0]["name"]=="echo" and calls[0]["arguments"]=={"text":"验收标记"}
            first,last=rounds
            for body in rounds:
                assert body["model"]==model and body["store"] is False
                assert "reasoning.encrypted_content" in body.get("include",[])
                assert body["service_tier"]==("priority" if fast else "default")
                if effort:assert body["reasoning"]["effort"]==effort
                assert body["max_output_tokens"]>0
                assert not {"messages","reasoning_effort","previous_response_id","max_completion_tokens"}&body.keys()
                definition=body["tools"][0]
                assert definition["type"]=="function" and definition["name"] and "function" not in definition
                assert definition["parameters"]==mock.echo["inputSchema"]
            source=json.dumps(first,ensure_ascii=False)
            assert "请回答" in source and "收到 验证新画布" in source
            original,answer=mock.responses[-2:]
            reasoning,call=original["output"]
            assert reasoning["type"]=="reasoning" and call["id"]!=call["call_id"]
            assert reasoning["encrypted_content"] not in json.dumps(detail)
            assert last["input"][:-1]==first["input"]+original["output"],last["input"]
            output=last["input"][-1]
            assert output["type"]=="function_call_output" and output["call_id"]==call["call_id"]
            assert json.loads(output["output"])["content"][0]["text"]==result["outputs"][0]["text"]
            assert [e["kind"] for e in detail["toolEvents"]]==["mcp.started","mcp.succeeded","model.continued"]
            receipt=detail["modelCall"]
            assert receipt["completionId"]==answer["id"] and receipt["returnedModel"]==model
            assert receipt["serviceTier"]==answer["service_tier"]
            assert receipt["usage"]=={"inputTokens":7,"outputTokens":6,"totalTokens":13}

        for behavior,count,invocations,code in [("second-http-error",2,1,"MODEL_OUTCOME_UNKNOWN"),
                ("duplicate-call",2,1,"MCP_CALL_INVALID"),("incomplete",1,0,"MODEL_FINISH_REASON")]:
            result,detail,paths,_,calls=execute(behavior=behavior)
            assert result["run"]["status"]=="failed" and detail["node"]["error"]["code"]==code,behavior
            assert paths==["/openai/v1/responses"]*count and len(calls)==invocations,(behavior,paths,calls)
            assert sum(e["kind"]=="mcp.started" for e in detail["toolEvents"])==invocations

        result,_,paths,rounds,calls=execute(tools=False)
        assert result["run"]["status"]=="succeeded" and paths==["/openai/v1/chat/completions"] and not calls
        assert rounds[0]["service_tier"]=="priority" and rounds[0]["reasoning_effort"]=="high"
        result,_,paths,rounds,calls=execute("gpt-4o-mini",None,False)
        assert result["run"]["status"]=="succeeded" and paths==["/openai/v1/chat/completions"]*2
        assert len(calls)==1 and rounds[1]["messages"][-1]["role"]=="tool"
        assert not mock.sessions
        return {"twoRoundResponses":2,"failureScenarios":3,"chatCompatibility":2,
                "toolCalls":len(mock.calls),"modelRequests":len(mock.rounds),"source":"loopback"}
    finally:
        try:rt.close()
        finally:mock.close()


if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False))
