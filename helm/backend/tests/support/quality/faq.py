"""生成新增 FAQ 的候选变更。"""



def faq(library_id, question='换货窗口', answer='签收起三天内可换货', **extra):
    return dict(objectKind='knowledge', resourceId=library_id, fieldPath='content',
                after=dict(question=question, answer=answer, active=True, **extra))
