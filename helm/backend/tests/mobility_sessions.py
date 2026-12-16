"""五组连续对话。运行发布的选路函数，后续输入只沿用上一轮实际登记的测试出口。"""
from mobility_routing import configure, turns
import handoff
import dispatch
import branch
import complaint
import cancel


def conversations():
    def session(module):
        published={}
        exec(configure.policy_code(module),published)
        history=[]
        def ask(text, facts, expected, terminal, *, upset=False, rewrite=None, new=False):
            nonlocal history
            emotions={"label":"frustrated","intensity":"high"} if upset else {"label":"neutral","intensity":"low"}
            data={"original":text,"session":{"sceneHistory":history},
                  "facts":{"relation":"new" if new or not history else "same",**facts},
                  "system":{"rewrite":rewrite or text,"emotion":emotions}}
            plan=published["main"](data)
            assert plan["route"]==expected,(text,expected,plan)
            source={"workflowId":"fixture-"+expected}
            selected={"kind":"intent","condition":{"intent":expected},"workflow":source}
            msg={"routePlan":plan}
            if terminal:
                msg["sceneResult"]={"origin":source,"terminals":[terminal],"outputs":["测试出口 "+terminal]}
            else:
                selected={"kind":"default"}
            prev=history[:]
            history=turns.record_case(dict(message=msg,selected=selected,session=data["session"]))["history"]
            if terminal:
                assert history[-1]["outcome"]==terminal
                if not plan["continues"]:assert len(history)==1
                elif prev:assert plan["priorOutcome"]==prev[-1]["outcome"]
            else:assert history==prev
            return plan
        return ask

    talk=session(handoff)
    person=dict(intent=handoff.FIRST,preference="person")
    talk("请转人工",person,handoff.FIRST,"retention_known")
    talk("还是找个人吧",person,handoff.DIRECT,"quiet_handoff")

    driver=session(dispatch)
    driver("今天一直没单",dict(intent=dispatch.WAIT),dispatch.WAIT,"ask_readiness")
    driver("上一步查过也没用，很生气",dict(intent=dispatch.WAIT,feedback="last_tried"),dispatch.REVIEW,"collect_for_support",upset=True)
    driver("又出现账号审核提示",dict(intent=dispatch.ACCOUNT),dispatch.ACCOUNT,"eligibility_check")

    district=session(branch)
    district("这边有分公司吗",dict(intent=branch.LOCATION,area="incomplete",update="none"),branch.LOCATION,"district_unknown")
    district("仍然找不到，真烦",dict(intent=branch.LOCATION,area="incomplete",update="still_blocked"),branch.REVIEW,"review_material",upset=True)
    district("换个区，东区呢",dict(intent=branch.LOCATION,area="covered",update="supplied"),branch.DISTRICT,"branch_resolved",new=True)

    feedback=session(complaint)
    fee="complaint_billing_dispute"
    feedback("扣费有争议",dict(intent=fee,turn="ask"),fee,"verify_fields")
    feedback("还是无法核对，太糟了",dict(intent=fee,turn="retry"),"complaint_material_handoff","review_material",upset=True)
    case="complaint_case_followup"
    t=feedback("另一个回执 TS81002 呢",dict(intent=case,filing="reference",turn="status"),case,"receipt_lookup",new=True)
    assert t["refs"]==["TS81002"] and not t["continues"]

    passenger=session(cancel)
    quote="cancellation_fee_preview"
    passenger("订单 C81002 的费用",dict(intent=quote,phase="before",turn="ask"),quote,"negative")
    passenger("不要取消",dict(intent="passenger_cancel",phase="before",turn="withdraw"),"other",None)
    t=passenger("换单 C81006 的费用",dict(intent=quote,phase="before",turn="ask"),quote,"negative",rewrite="C81002 的费用")
    assert t["refs"]==["C81006"] and not t["continues"] and "C81002" not in t["lookupQuestion"]
    print("5 组 14 轮选路和测试回执承接通过。未连接实际业务执行器。")


if __name__=="__main__":
    conversations()
