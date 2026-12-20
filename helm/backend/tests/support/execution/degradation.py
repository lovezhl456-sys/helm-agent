"""情绪识别正常与异常的合成样本及节点诊断。"""
import json


GOOD_EMOTION = {"label": "anxious", "intensity": "high", "reason": "用户明确表示很着急。"}
BAD_EMOTION = '{"label":"anxious","intensity":"high","reason":"用户明确着急。"]}'
SAFE = "这次未能核对订单状态，请先查看原订单记录。"


def origin_node(snap, origin, kind):
    return next(n["id"] for n in snap["graph"]["nodes"]
                if n["type"] == kind and n["config"].get("origin", {}).get("workflowId") == origin)


def diagnostics(lab, run):
    return [json.loads(row[0]) for row in lab.sql(
        "SELECT payload_json FROM run_events WHERE run_id=? AND kind='node.degraded' ORDER BY seq", (run,))]
