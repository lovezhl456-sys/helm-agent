"""质量策略、审核标准与结束会话的地址。"""


def policy(lab, **sections):
    path = f"/agents/{lab.agent}/policy"
    old = lab.call("GET", path)
    return lab.call("PUT", path, {"expectedRevision": old["revision"], "sections": sections})


def publish(lab, item="refund", **extra):
    base = f"/agents/{lab.agent}/standards/drafts"
    items = [{"itemId": item, "title": "核对退款状态", "condition": "询问退款时间",
              "judge": "核实实际到账时间", "evidence": ["退款回执"]}]
    draft = lab.call("POST", base, {"generationMode": "manual", "items": items})
    return lab.call("POST", base + "/" + draft["draftId"] + "/decisions",
                    {"decision": "approve", "expectedRevision": draft["revision"], **extra})


def end(lab, turn):
    return f"/agents/{lab.agent}/sessions/{turn['sessionKey']}/end"
