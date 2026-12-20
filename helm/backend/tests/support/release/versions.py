"""版本中心查询、草稿更新与实验注册。"""
import json
from urllib.parse import urlencode
from tests.support.quality.knowledge import asset
from tests.support.runtime_support import FIXTURE_KEY


def ap(lab):
    return "/agents/"+lab.agent


def versions(lab, **kwargs):
    route=ap(lab)+"/versions"
    data=lab.call("GET", route+("?"+urlencode(kwargs) if kwargs else ""))
    assert data["agentId"]==lab.agent
    rendered=json.dumps(data,ensure_ascii=False)
    assert FIXTURE_KEY not in rendered and lab.key not in rendered and lab.model.url not in rendered
    return data


def draft(lab):
    return lab.call("GET",ap(lab)+"/draft-preview")


def set_agent(lab, **changes):
    current=asset(lab,"GET",ap(lab))
    return asset(lab,"PUT",ap(lab),dict(revision=current["revision"],config=dict(current["config"],**changes)))


def experiment(lab, candidate, gate, code=201, gradual=True):
    steps=[dict(targetBps=100,metrics=[dict(metricId="successRate",absoluteLimit=95)])] if gradual else []
    return lab.call("POST",ap(lab)+"/experiments",dict(candidateId=candidate["candidateId"],
            baselineReleaseId=lab.release,gateId=gate["gateId"],reportDigest=gate["reportDigest"],
            routingMode="upstream" if gradual else "user_hash",stages=[*steps,dict(targetBps=10000)]),code)
