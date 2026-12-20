import copy,json,sys
from tests.support.runtime_support import Runtime, model_graph
from tests.support.authoring_fixture import AuthoringFixture
def exercise(binary):
    mock=AuthoringFixture();rt=Runtime(binary,mock)
    try:
        rt.start()
        def api(method,path,data=None,status=200):
            got,v=rt.api(method,path,data);assert got==status,(method,path,got,v);return v
        v={"name":"文本工具","endpoint":mock.url+"/mcp","token":"test-mcp-credential","tools":[]}
        assert api("POST","/mcp/discover",dict(v,token="bad"),422)["error"]["code"]=="MCP_HTTP"
        v["tools"]=api("POST","/mcp/discover",v)["tools"]; assert [t["name"] for t in v["tools"]]==["echo","upper"]
        description="回显工具。"*213
        v["tools"][0]["description"]=description
        s=api("POST","/mcp/servers",v);assert "test-mcp-credential" not in json.dumps(s)
        assert "test-mcp-credential" not in json.dumps(api("GET","/mcp/servers"))
        endpoint="/mcp/servers/"+s["id"];key=s["id"]+"/echo"
        s=api("PUT",endpoint,dict(s,name="复核工具"));assert s["authenticated"]
        api("PUT",endpoint,dict(s,revision=1),409)
        g=api("POST","/canvas/generate",{"prompt":"接收文本、调用模型回答，再输出","mcpTools":[key]})["graph"]
        assert g["nodes"][1]["config"]["mcpTools"]==[key] and len(g["nodes"])==3 and g["nodes"][1]["x"]>g["nodes"][0]["x"]
        mock.behavior="bad-graph";api("POST","/canvas/generate",{"prompt":"测试格式错误"},422)
        def run(provider,model,behavior):
            mock.behavior=behavior
            req=model_graph(provider,model);req["graph"]["nodes"][1]["config"]["mcpTools"]=[key]
            rid=rt.create(req);return rt.wait(rid),rt.node(rid,"p")
        for provider,model in [("deepseek","deepseek-flash"),("openai","gpt-6.2-sol")]:
            snap,d=run(provider,model,"normal")
            assert snap["outputs"][0]["text"]=="工具已收到 验收标记" and d["output"]["text"]==snap["outputs"][0]["text"]
            assert [e["kind"] for e in d["toolEvents"]]==["mcp.started","mcp.succeeded","model.continued"]
            last=mock.rounds[-1]
            assert len(last["tools"])==1
            if mock.paths[-1].endswith("/responses"):
                assert provider=="openai" and last["input"][-1]["type"]=="function_call_output"
                assert last["tools"][0]["description"]==description[:1024]
            else:
                assert last["messages"][-1]["role"]=="tool"
                assert last["tools"][0]["function"]["description"]==(description[:1024] if provider=="openai" else description)
            assert d["modelCall"]["request"]["tools"]==last["tools"]
            if provider=="deepseek":assert mock.rounds[-1]["messages"][-2]["reasoning_content"]=="test-reasoning"
        import urllib.parse
        marker=urllib.parse.quote("复核工具")
        assert len(api("GET","/request-logs?q="+marker)["items"])==2
        found=api("GET","/request-logs/"+snap["run"]["runId"]+"?q="+marker)
        assert [n["nodeId"] for n in found["nodes"] if n["matches"]]==["p"]
        for behavior,code,count in [("unknown","MCP_NOT_SELECTED",0),("tool-error","MCP_TOOL_ERROR",1),("repeat","MCP_LIMIT",4)]:
            before=len(mock.calls);snap,d=run("openai","gpt-6.2-sol",behavior)
            assert d["node"]["error"]["code"]==code and len(mock.calls)-before==count,(behavior,d)
        rt.end();rt.start();assert api("GET","/mcp/servers")["items"][0]["tools"]==v["tools"]
        api("DELETE",endpoint,{"revision":s["revision"]})
        snap,d=run("openai","gpt-6.2-sol","normal");assert d["node"]["error"]["code"]=="MCP_CHANGED"
        assert not mock.sessions
        print("MCP CRUD/auth/JSON/SSE/pagination; selected tools and answers for two provider protocols; unknown/error/round limit; graph validation and restart passed")
    finally:rt.close();mock.close()
if __name__=="__main__":exercise(sys.argv[1])
