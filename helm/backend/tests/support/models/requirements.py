"""回放用的合成模型编号和工具策略。"""
from tests.support.quality.repairs import until

PRIMARY = "deepseek/deepseek-flash"
BACKUP = "deepseek/deepseek-v4-pro"
OTHER = "openai/gpt-6.2-sol"
NEW_BACKUP = "openai/gpt-6.2-astra"
REQUIRED = {"mode": "required", "batchSize": 1}
RECEIPT = {"mode": "receipt", "valuePath": "/content/0/text"}


def replay(lab, candidate, run, selected):
    request = dict(candidateId=candidate, baselineReleaseId=lab.release,
                   cases=[dict(runId=run)], selectedNodes=selected)
    batch = lab.call("POST", f"/agents/{lab.agent}/replays", request)
    root = "/replays/" + batch["batchId"]
    completed = until(lab, root, {"completed"})
    return lab.call("GET", root + "/cases/" + completed["cases"][0]["caseId"])
