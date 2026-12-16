"""复用画布浏览器验收入口，只替换本机模型对自然语言函数请求的固定答复。"""
import json
import runpy
from pathlib import Path
from unittest.mock import patch
from functions_acceptance import DRAFT
from runtime_support import Mock

class FunctionMock(Mock):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.text=json.dumps(DRAFT,ensure_ascii=False)

if __name__=="__main__":
    with patch("runtime_support.Mock",FunctionMock):
        runpy.run_path(str(Path(__file__).with_name("browser_fixture.py")),run_name="__main__")
