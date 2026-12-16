"""012 AC-018。在同一隔离网关完成独立历史导入、万条业务链和重建读回。"""
import argparse
import hashlib
import http.client
import json
from types import SimpleNamespace
import time
from urllib.parse import urlencode
import uuid

from gateway_cluster import Cluster, fixture
from knowledge_protected_batch import sheet
from knowledge_vector_scale import QUESTION
from quality_review_control import submit
from quality_review_knowledge import impact,prepare,published
from quality_support import Lab, uid
from quality_us4 import create
from quality_us7 import create as experiment
from runtime_support import await_value,TERMINAL

PREFIX="/api/model-ui/v1"


class Gateway(Lab):
    def __init__(self,services):
        self.services=services
        self.key=services.keys["signature"]
        self.origin="http://127.0.0.1:"+str(services.port)
        self.rt=self
        self.model=SimpleNamespace(answers={})
        self.reset()

    def reset(self):
        if hasattr(self,"client"):self.client.close()
        self.client=http.client.HTTPConnection("127.0.0.1",self.services.port,timeout=160)

    def raw(self,method,path,data=None,headers=None):
        self.client.request(method,PREFIX+path,data,headers or {})
        r=self.client.getresponse()
        body=r.read()
        self.services.clean_check(body.decode())
        return r.status,{k.lower():v for k,v in r.getheaders()},body

    def api(self,method,path,data=None,key=None):
        c,_,raw=self.raw(method,path,None if data is None else json.dumps(data,ensure_ascii=False).encode(),
                         {"Content-Type":"application/json","Origin":self.origin,"Idempotency-Key":key or uid()})
        if c>=500:
            raise RuntimeError((method,path,c,self.services.diagnostics(),raw[:250]))
        return c,json.loads(raw) if raw else None

    def send(self,path,data=None,method=None,key=None,expected=(200,201,202)):
        code,value=self.api(method or ("GET" if data is None else "POST"),path,data,key)
        assert code in expected,(path,code,str(value)[:280])
        return value

    def directory(self,collection,**filters):
        return self.send("/catalog/"+collection+"/items?"+urlencode(filters))["items"]

    def history(self):
        old=dict(name="门店换货",endpoint=fixture.A+"/mcp/old",tools=[],token=self.services.keys["tool1"])
        old["tools"]=self.send("/mcp/discover",old)["tools"]
        mcp=self.send("/mcp/servers",old)
        self.mcp=mcp["id"]
        api=self.send("/http-apis",dict(id=uid(),secret=self.services.keys["v1"],
             definition=dict(name="核验门店",url=fixture.A+"/old",method="GET",timeoutMs=3500,
                             auth=dict(mode="bearer"),inputs=[],outputs=[dict(name="state",type="string",path="/state")])))
        self.aid=api["id"]
        self.old_svc=mcp
        self.free_mcp=self.send("/mcp/servers",dict(old,name="无认证",endpoint=fixture.A+"/mcp/anonymous",token=""))["id"]
        self.free_api=self.send("/http-apis",dict(id=uid(),definition=dict(name="无认证查询",url=fixture.A+"/anonymous",
              method="GET",timeoutMs=3500,auth=dict(mode="none"),inputs=[],
              outputs=[dict(name="state",type="string",path="/state")])))["id"]
        self.agent=self.new_agent(dict(name="历史查单助手"))
        self.release=self.register(self.agent)
        test,gate=experiment(self,"user_hash",[dict(targetBps=100)])
        route="/experiments/"+test
        pending=submit(self,route)
        self.original=dict(request=gate["runId"],approval=pending["approvalId"],experiment=test)
        self.recheck()
        print("history",json.dumps(self.original),flush=True)

    def recheck(self):
        assert not self.send("/http-apis/"+self.free_api)["credentialConfigured"]
        assert not next(m for m in self.send("/mcp/servers")["items"] if m["id"]==self.free_mcp)["authenticated"]
        if self.services.active_mysql:
            refs=self.services.sql("SELECT secret_ref FROM http_asset_credentials UNION ALL SELECT bearer_ref FROM mcp_servers UNION ALL SELECT bearer_ref FROM mcp_server_versions")
            self.services.clean_check(refs)
            assert all(v.startswith("vault") or v=="NULL" for v in refs.splitlines()),"凭据没有隔离保存"
        rid=self.original["request"]
        assert self.send("/runs/"+rid)["run"]["status"]=="succeeded"
        assert rid in json.dumps(self.send("/request-logs/"+rid))
        state=self.call("GET","/experiments/"+self.original["experiment"])
        assert state["activeBps"]==0 and state["targetBps"]==100
        assert self.original["approval"] in json.dumps(state["pendingApproval"])
        assert not state.get("effects")


    def seed(self,policy):
        kb="/knowledge-bases/"+policy
        faq_count=20 if self.services.args.smoke else 6000
        target_rank=25 if self.services.args.smoke else 10001
        chunks=[37] if self.services.args.smoke else [500]*12+[37]
        base=[]
        revision=1
        # 全部通过正式接口写入。先拿 FAQ 的随机 ID，再按提交编号预计算表格顺序，第一万零一项固定为一条有来源的表格行。
        for i in range(faq_count):
            row=self.send(kb+"/faqs",dict(question=QUESTION if i==0 else f"商品柜号 PA{i:05d}",
                    answer="越界内容" if i==0 else "柜台资料",tags=["退款" if i==0 else "换货"],revision=revision))
            base.append((row["id"],None,None))
            revision=row["library"]["revision"]
            if (i+1)%1000==0:print("faqs",i+1,flush=True)
        for attempt in range(30):
            keys=[uid() for _ in chunks]
            rows=base.copy()
            for k,n in enumerate(chunks):
                for j in range(n):
                    raw=f"{policy}/{keys[k]}/{j+2}".encode()
                    identity=str(uuid.UUID(bytes=hashlib.md5(raw).digest(),version=3))
                    rows.append((identity,k,j))
            target,found,line=sorted(rows)[target_rank-1]
            if found is not None:break
        else:raise AssertionError("无法定位表格行")
        for k,n in enumerate(chunks):
            contents=[(str(j+1),QUESTION if (k,j)==(found,line) else f"PN{k:02d}{j:04d} 配件仓架",
                       "通过订单联系门店" if (k,j)==(found,line) else "仓架说明") for j in range(n)]
            data=sheet(revision,contents,tags=["换货"])
            data["filename"]=f"门店{k:02d}.csv"
            result=self.send(kb+"/import",data,key=keys[k])
            assert result["imported"]==n
            revision=result["library"]["revision"]
        page=(target_rank-1)//50+1
        listing=self.send(kb+"/chunks?sort=id&page="+str(page))
        source=listing["chunks"][(target_rank-1)%50]
        assert source["id"]==target and source["line"]==line+2 and source["tags"]==["换货"]
        detail=self.send(kb+"/chunks/"+target)
        assert detail["original"]["问题"]==QUESTION and detail["kind"]=="table"
        again=self.send(kb+"/chunks?"+urlencode(dict(sort="id",page=page,snapshot=listing["snapshot"])))
        assert source==again["chunks"][(target_rank-1)%50]
        assert listing["total"]==sum(chunks)+faq_count
        filtered=self.send(kb+"/chunks?"+urlencode(dict(q=QUESTION,tags="换货")))
        assert filtered["total"]==1 and filtered["chunks"][0]["id"]==target
        print("library",listing["total"],target_rank,target,detail["source"],detail["line"],flush=True)
        return detail

    def configure(self):
        cats={}
        for kind in ("agents","workflows","knowledge","functions"):
            uri="/catalog/"+kind+"/categories"
            root=self.send(uri,dict(name="客服"))["id"]
            cats[kind]=self.send(uri,dict(name="售后",parentId=root))["id"]
        self.cats=cats
        kb="/knowledge-bases"
        common=self.send(kb,dict(name="通用须知"))["id"]
        other=self.send(kb,dict(name="其他门店"))["id"]
        self.send(kb+"/"+other+"/faqs",dict(question=QUESTION,answer="未授权门店",tags=["换货"],revision=1))
        policy=self.send(kb,dict(name="换货政策",categoryId=cats["knowledge"]))["id"]
        self.lib=policy
        self.other=other
        self.chunk=self.seed(policy)
        scene,training=[self.send("/catalog/knowledge/scenes",dict(name=x))["id"] for x in ("售后","培训")]
        for selected in [policy,other]:
            self.send("/catalog/knowledge/items/"+selected+"/scenes",dict(expected=[],scenes=[scene]),"PUT")
        template=dict(name="换货客服",persona="结合门店政策与核验结果，通过工具核对信息。",opening="您好，请问您要办理什么？",
                      libraries=[common],contentTags=["换货"])
        agent=self.send("/agents",dict(id=uid(),categoryId=cats["agents"],config=template))
        aid=agent["id"]
        self.main_id=aid
        self.ap="/agents/"+aid
        def draft(ver):
            return dict(name="换货判定",code=f"import pandas as pd\ndef main(inputs): return {{'selected':int(pd.Series([{ver}]).sum())}}",
                    inputSchema={"type":"object","properties":{},"required":[]},
                    outputSchema={"type":"object","properties":{"selected":{"type":"integer"}},"required":["selected"]})
        fun=self.send("/functions",dict(id=uid(),categoryId=cats["functions"],draft=draft(1)))
        self.fid=fun["id"]
        fp="/functions/"+self.fid
        first=self.send(fp+"/publish",dict(revision=fun["revision"]))
        second=self.send(fp,dict(revision=first["revision"],draft=draft(2)),"PUT")
        assert self.send(fp+"/publish",dict(revision=second["revision"]))["latestVersion"]==2
        assert self.send(fp+"/versions/1")["definition"]==draft(1)
        graph=dict(name="换货核验",version=1,nodes=[
            dict(id="s",type="start",name="开始",x=10,y=0,config={}),
            dict(id="f",type="function",name="换货判定",x=250,y=0,config=dict(functionId=self.fid,functionVersion="1",bindings={})),
            dict(id="lookup",type="api",name="核对门店",x=500,y=0,config=dict(apiId=self.aid,bindings={})),
            dict(id="exit",type="end",name="返回核验",x=750,y=0,config=dict(template="{{apiResult.state}}"))],
            edges=[dict(id=a+b,port="next",to=b,**{"from":a}) for a,b in [("s","f"),("f","lookup"),("lookup","exit")]])
        graph["edges"][-1]["breakpoint"]={"mode":"always"}
        self.child=self.send("/workflows",dict(graph=graph,categoryId=cats["workflows"]))["id"]
        data=[("agents","换货客服",aid,{}),("workflows","换货核验",self.child,dict(type="ordinary",kind="scenario")),
              ("functions","换货判定",self.fid,{}),("knowledge","换货政策",policy,dict(scene=scene))]
        for kind,name,obj,extra in data:
            entries=self.directory(kind,category=cats[kind],q=name,**extra)
            assert len(entries)==1 and entries[0]["id"]==obj,(kind,entries)
        paths=self.directory("workflows",type="agent")
        assert any(item.get("agentId")==aid and item["id"]==agent["workflowId"] for item in paths)
        template.update(libraries=[common,policy],tools=[self.mcp+"/echo"],
                        flows=[dict(workflowId=self.child,intent="exchange",description="换货",priority=1)])
        changed=self.send(self.ap,dict(revision=agent["revision"],config=template),"PUT")
        assert changed["workflowId"]==agent["workflowId"]
        self.main="/workflows/"+changed["workflowId"]
        form=self.send(self.main)
        nodes=form["graph"]["nodes"]
        assert next(n["config"]["functionVersion"] for n in nodes if n["type"]=="function")=="1"
        assert next(n["config"]["libraries"] for n in nodes if n["type"]=="recall")==[common,policy]
        # 共享知识由已登记的独立引用方保护，待测 Agent 使用自己的调试会话。
        prepare(self,dict(name="知识回归",libraries=[policy],contentTags=["换货"]))
        stable=self.call("GET","/agents/"+self.agent+"/releases")
        self.send("/catalog/knowledge/items/"+policy+"/scenes",dict(expected=[scene],scenes=[training]),"PUT")
        self.send("/catalog/knowledge/assign",dict(items=[dict(id=policy,expected=cats["knowledge"])],categoryId=""))
        assert self.send(self.main)==form
        assert self.send(self.ap)["workflowRevision"]==changed["workflowRevision"]
        current=self.call("GET","/agents/"+self.agent+"/releases")
        assert all(current[k]==stable[k] for k in ("stableReleaseId","workflowRevision","dependencyDigest"))
        assert self.directory("knowledge",scene=training,q="换货政策")[0]["id"]==policy
        assert not self.directory("knowledge",scene=scene,q="换货政策")
        print("bindings",aid,changed["workflowId"],self.child,self.fid,flush=True)


    def execute(self):
        from collections import Counter
        counts=Counter(self.services.counts())
        applied=self.send(self.ap+"/sessions",dict(id=uid()))
        now=time.monotonic()
        run=self.send(self.ap+"/sessions/"+applied["id"]+"/turns",dict(id=uid(),message=QUESTION))["runId"]
        self.new=run
        path="/runs/"+run
        seq=[]
        def stream(after,key=None):
            con=http.client.HTTPConnection("127.0.0.1",self.services.port,timeout=45)
            headers={"Origin":self.origin}
            if key is not None:headers["Last-Event-ID"]=str(key)
            con.request("GET",PREFIX+path+"/events?after="+str(after),headers=headers)
            reply=con.getresponse()
            assert reply.status==200
            return con,reply
        def receive(reply):
            while True:
                line=reply.readline()
                assert line,"断点恢复前未收到完整事件"
                if not line.startswith(b"data: "):continue
                data=json.loads(line[6:])
                assert data["runId"]==run and data["seq"]==len(seq)+1
                seq.append(data)
                return data["kind"]
        conn,events=stream(0)
        with events:
            receive(events)
            receive(events)
        conn.close()
        snap=await_value(lambda:self.send(path),lambda s:s.get("pendingBreakpoint") or s["run"]["status"] in TERMINAL,timeout=150)
        assert snap["pendingBreakpoint"],(snap["run"]["status"],snap.get("error"))
        edge=snap["pendingBreakpoint"]["edgeId"]
        # 在断点处重连。游标必须续上，恢复前不能重复执行刚刚完成的业务请求。
        conn,events=stream(999999,len(seq))
        with events:
            while receive(events)!="edge.breakpoint_hit":pass
            assert seq[-1]["edgeId"]==edge
            assert self.services.counts()["api.old"]==counts["api.old"]+1
            self.send(path+"/breakpoints/"+edge+"/release",{})
            while not receive(events).startswith(("run.succeeded","run.failed","run.cancelled")):pass
        conn.close()
        elapsed=round(time.monotonic()-now,3)
        snap=self.send(path)
        assert snap["run"]["status"]=="succeeded",snap.get("error")
        assert len(seq)==snap["run"]["lastSeq"] and seq[-1]["kind"]=="run.succeeded"
        assert [x["kind"] for x in seq if x.get("edgeId")==edge]==["edge.taken","edge.breakpoint_hit","edge.breakpoint_released"]
        assert {e["edgeId"] for e in seq if e["kind"]=="edge.taken"}==set(snap["takenEdges"])
        nodes={n["type"]:n["nodeId"] for n in snap["nodes"] if n["state"]=="succeeded"}
        self.nodes=nodes
        def node(name):
            return self.send(path+"/nodes/"+nodes[name])
        hits=node("recall")["output"]["hits"]
        assert hits and hits[0]["id"]==self.chunk["id"] and hits[0]["tags"]==["换货"],hits
        assert all(x["libraryId"]==self.lib and x["tags"]==["换货"] for x in hits)
        assert self.chunk["source"]==hits[0]["source"] and self.chunk["line"]==hits[0]["line"]
        self.hit=hits[0]
        f=node("function")
        assert f["origin"]["workflowId"]==self.child and f["output"]["functionCall"]["id"]==self.fid
        assert f["output"]["functionCall"]["version"]==f["output"]["result"]["selected"]==1
        api=node("api")
        assert api["output"]["apiCall"]["revision"]==1 and api["output"]["apiResult"]=={"state":"old"}
        tool=self.send(path+"/nodes/answer")
        assert any(x["kind"]=="mcp.succeeded" for x in tool["toolEvents"])
        assert snap["outputs"][0]["text"]==node("end")["output"]["text"]=="收到"
        trace=self.send("/request-logs/"+run)
        raw=json.dumps([snap,trace,hits],ensure_ascii=False)
        assert run in raw and "越界内容" not in raw and "未授权门店" not in raw and self.other not in raw
        assert run in json.dumps(self.send("/request-logs?"+urlencode(dict(q=run))))
        change=Counter(self.services.counts())-counts
        assert change["api.old"]==change["mcp.old.tools/call"]==1 and change["model.deepseek"]>=2 and not change["wrongCredential"]
        self.proof=dict(run=run,seconds=elapsed,edges=len(snap["takenEdges"]),edge=edge,events=len(seq),output="收到",
                        chunk=hits[0]["id"],source=hits[0]["source"],line=hits[0]["line"],
                        function=nodes["function"],api=nodes["api"],mcp="answer",sent=change)
        print("gateway",json.dumps(self.proof,ensure_ascii=False),flush=True)

    def shared(self):
        # 通过简短引用图单独核对知识替换，历史请求保留旧证据。
        kb="/knowledge-bases/"+self.lib
        saved=self.send(kb+"/chunks/"+self.chunk["id"])
        value="请联系原订单所属门店"
        self.send(kb+"/chunks/"+self.chunk["id"],dict(saved,text=value),"PUT",expected=(409,))
        change=dict(objectKind="knowledge",resourceId=self.lib,fieldPath="content",chunkId=self.chunk["id"],
                    sourceRevision=saved["revision"],after=dict(text=value))
        job,route,check=impact(self,create(self,change))
        assert check["canPublish"] and check["results"][0]["previewCovered"]
        assert self.send(kb+"/chunks/"+self.chunk["id"])["text"]==saved["text"]
        publication=published(self,route,check)
        assert publication["status"]=="published"
        current=self.send(kb+"/chunks/"+self.chunk["id"])
        assert current["revision"]==saved["revision"]+1 and current["text"]==value
        result=self.send(kb+"/search",dict(query=QUESTION,topK=3,contentTags=["换货"]))
        assert any(hit["id"]==self.chunk["id"] and hit["text"]==value for hit in result["hits"])
        definition=dict(name="核验门店",url=fixture.B+"/new",method="GET",timeoutMs=3500,
                        auth=dict(mode="bearer"),inputs=[],outputs=[dict(name="state",type="string",path="/state")])
        assert self.send("/http-apis/"+self.aid,dict(definition=definition,revision=1,secret=self.services.keys["v2"]),"PUT")["revision"]==2
        assert self.send("/mcp/servers/"+self.mcp,dict(self.old_svc,endpoint=fixture.B+"/mcp/new",token=self.services.keys["tool2"]),"PUT")["revision"]==2
        print("shared",job["knowledgeChangeId"],"revision",current["revision"],flush=True)

    def reopened(self):
        self.recheck()
        run=self.new
        detail=self.send("/runs/"+run)
        assert detail["run"]["status"]=="succeeded" and detail["run"]["lastSeq"]==self.proof["events"]
        assert self.send("/runs/"+run+"/nodes/recall")["output"]["hits"][0]==self.hit
        assert self.send("/runs/"+run+"/nodes/"+self.nodes["end"])["output"]["text"]=="收到"
        assert self.send("/http-apis/"+self.aid+"/versions/1")["credentialConfigured"]
        assert any(m["id"]==self.mcp and m["authenticated"] for m in self.send("/mcp/servers")["items"])
        assert self.send("/functions/"+self.fid+"/versions/1")["version"]==1
        assert run in json.dumps(self.send("/request-logs/"+run))
        assert self.send("/knowledge-bases/"+self.lib+"/chunks/"+self.hit["id"])["revision"]==self.hit["revision"]+1
        assert not self.services.counts(),"重建后读取历史不能再派发模型或业务请求"
        original=self.send("/http-apis/"+self.aid+"/versions/1")
        assert original["url"]==fixture.A+"/old" and self.send("/http-apis/"+self.aid)["url"]==fixture.B+"/new"
        assert self.send("/http-apis/"+self.aid+"/debug",dict(revision=2,values={}))["mapped"]["state"]=="new"
        assert self.services.counts()=={"api.new":1},"重建后单独试调改版接口时发生冗余派发"
        if self.services.active_mysql:
            # 只读交叉检查投影与实际缓存，和 API 逐 ID 对照分开。
            sql=self.services.sql
            lib=uuid.UUID(self.lib)
            intended=57 if self.services.args.smoke else 12037
            amount,computed=map(int,sql("SELECT COUNT(*),SUM(vector IS NOT NULL) FROM kb_chunks WHERE library_id='"+str(lib)+"'").split())
            assert amount==intended and computed==amount-1
            assert int(sql("SELECT COUNT(*) FROM kb_chunk_catalog WHERE library_id='"+str(lib)+"'"))==intended
            assert int(sql("SELECT COUNT(*) FROM kb_chunk_tag_links t JOIN kb_chunks k ON k.id=t.chunk_id WHERE k.library_id='"+str(lib)+"'"))==intended
            sequence=sql("SELECT kind,seq FROM run_events WHERE run_id='"+str(uuid.UUID(run))+"' AND kind IN "
                         "('edge.breakpoint_hit','edge.breakpoint_released','mcp.succeeded','run.succeeded') ORDER BY seq")
            assert [v.split()[0] for v in sequence.splitlines()]==["edge.breakpoint_hit","edge.breakpoint_released","mcp.succeeded","run.succeeded"]
            print("mysql",sql("SELECT VERSION()"),computed,"vectors",sequence.splitlines(),flush=True)
        print("history/current/approval",self.original["request"],run,self.original["approval"],"0 bps",flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--backend",required=True)
    p.add_argument("--frontend",required=True)
    p.add_argument("--nginx",default="nginx:stable-alpine")
    p.add_argument("--mysql")
    p.add_argument("--smoke",action="store_true",help="先用小数据验证部署和联调，不计作万条验收")
    p.add_argument("--browser",action="store_true")
    args=p.parse_args()
    with Cluster(args) as cluster:
        cluster.setup()
        print("ready",cluster.port,flush=True)
        lab=Gateway(cluster)
        lab.history()
        cluster.migrate()
        lab.reset()
        lab.recheck()
        print("reopened",cluster.jobs,flush=True)
        lab.configure()
        lab.execute()
        lab.shared()
        cluster.restart()
        lab.reset()
        lab.reopened()
        if args.browser:
            print(lab.origin+"/practice/model-ui/logs.html?"+urlencode(dict(
                runId=lab.new,old=lab.original["request"],exp=lab.original["experiment"])),flush=True)
            input()
        lab.client.close()


if __name__=="__main__":
    main()
