"""011 / 012 规模副本的逐页有序清单核对。只读 HTTP，拒绝连接桌面正式服务。"""
import json
from pathlib import Path
import sys
from tests.support.catalog.audit import http


if __name__=="__main__":
    result=http(sys.argv[1])
    if len(sys.argv)>2:Path(sys.argv[2]).write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
