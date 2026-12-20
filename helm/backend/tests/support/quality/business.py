"""带读写接口、工具和可选函数的隔离业务流程。"""


def boot_business(lab, tool, function=None):
    from tests.support.identity import uid
    from tests.support.agent_workspace import graph
    server = lab.rt.api('POST', '/mcp/servers', {'name':'验收工具','endpoint':tool.url+'/mcp',
                         'token':'test-mcp-credential','tools':[tool.echo]})[1]
    def asset(name, method, path, output, datatype):
        definition = {'name':name, 'url':lab.model.url + path, 'method':method, 'auth':{'mode':'none'},
                      'inputs':[{'name':'customer','in':'body' if method=='POST' else 'query',
                                 'target':'customer','type':'string'}],
                      'outputs':[{'name':output,'type':datatype,'path':output}]}
        status, data = lab.rt.api('POST','/http-apis', {'id':uid(),'definition':definition})
        assert status == 201, data
        return data['id']
    write = asset('发券', 'POST', '/issue','status','string')
    read = asset('查券', 'GET', '/lookup','count','integer')
    sandbox = asset('隔离查券', 'GET', '/isolated','count','integer')
    flow = graph('发券流程', '{{apiResult.count}}')
    for name, target in [('issue',write),('lookup',read)]:
        flow['nodes'].append({'id':name,'type':'api','x':100,'y':20,'config':{'apiId':target,
                              'bindings':{'customer':{'source':'literal','value':'U17'}}}})
    flow['edges']=[{'id':a+'_'+b,'from':a,'to':b,'port':'next'} for a,b in
                   [('in','issue'),('issue','lookup'),('lookup','out')]]
    if function:
        flow['nodes'].append({'id':'calculate','type':'function','x':170,'y':100,
                              'config':{'functionId':function,'functionVersion':'1',
                                        'bindings':{'value':{'source':'literal','value':17}}}})
        flow['edges'][-1].update(to='calculate')
        flow['edges'].append({'id':'to_out','from':'calculate','to':'out','port':'next'})
    status, saved=lab.rt.api('POST','/workflows',{'graph':flow},uid())
    assert status==201,saved
    cfg={'tools':[server['id']+'/echo'],'flows':[{'workflowId':saved['id'],'intent':'refund',
         'description':'办理退款','priority':10,'rule':{'kind':'rule','priority':90,
         'field':'question','op':'contains','value':'退款'}}]}
    lab.agent=lab.new_agent(cfg)
    lab.release=lab.register(lab.agent)
    lab.model.tool=True
    lab.model.intent='refund'
    return write,read,sandbox,server,saved
