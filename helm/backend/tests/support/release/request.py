"""向实验提交当前阶段的放量申请。"""



def submit(lab, exp, code=201):
    path = '/experiments/' + exp
    data = lab.call('GET', path)
    return lab.call('POST', path + '/approvals', dict(stageId=data['nextStageId'],
                    expectedRevision=data['revision'], targetBps=data['targetBps'],
                    fromBps=data['activeBps'], reportDigest=data['reportDigest']), code=code)
