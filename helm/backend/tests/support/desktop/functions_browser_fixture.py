"""复用画布浏览器验收入口，替换自然语言生成函数的固定答复。"""
import json

from tests.support.desktop.browser_fixture import main
from tests.support.functions import DRAFT
from tests.support.runtime_support import Mock


class FunctionMock(Mock):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.text = json.dumps(DRAFT, ensure_ascii=False)


if __name__ == "__main__":
    main(model_factory=FunctionMock)
