"""取出预览回执中的修订和依赖摘要，提交时防止覆盖其他编辑。"""



def envelope(preview):
    return {k:preview[k] for k in ("agentRevision","workflowRevision","dependencyDigest")}
