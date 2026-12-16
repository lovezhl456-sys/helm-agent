"""独立选择验收套件，失败时保留异常并继续其余独立套件。"""
import argparse,importlib,json,os,sys,time,traceback
from pathlib import Path
evidence=['stage_safety','outcome_evidence','tool_evidence','knowledge_evidence']
names=['foundation']+['us'+str(i) for i in range(1,9)]+['chain','faults','load','partner_contract','provider_evidence','responses','responses_replay','missing_input']+evidence
review=['review_control','review_integrity','review_runtime','review_knowledge']
browser=['review_desktop','review_control_ui']
groups={'all':names+review,'review':review+browser,'full':names+review+browser+['desktop'],'evidence':evidence}
# Linux 宿主没有容器中的 Jep 进程。us4 由独立 macOS 作业执行，不能降级到无隔离 Python。
groups['portable']=[case for case in groups['full'] if case!='us4']

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--suite',choices=names+review+browser+['desktop']+list(groups),default='all')
    p.add_argument('--report',type=Path,help='保存不含模型密钥或业务正文的逐项结果')
    p.add_argument('--baseline',type=Path,help='用于迁移和同负载对比的旧版运行包')
    args=p.parse_args()
    if args.baseline:
        if not args.baseline.is_file():p.error("找不到旧版运行包")
        os.environ["MODEL_UI_QUALITY_BASELINE"]=str(args.baseline.resolve())
    results={}
    for name in groups.get(args.suite,[args.suite]):
        start=time.monotonic()
        try:
            mod=importlib.import_module('quality_'+name)
            output=mod.run()
            results[name]={'passed':True,'seconds':round(time.monotonic()-start,2),'details':output}
        except Exception as error:
            results[name]={'passed':False,'failure':type(error).__name__}
            traceback.print_exc()
        print(json.dumps({name:results[name]},ensure_ascii=False,default=str),flush=True)
        if args.report:
            args.report.write_text(json.dumps(results,ensure_ascii=False,indent=2,default=str)+"\n")
    return int(any(not v['passed'] for v in results.values()))
if __name__=='__main__':sys.exit(main())
