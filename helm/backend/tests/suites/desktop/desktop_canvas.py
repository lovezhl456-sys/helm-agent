"""010 复杂画布与执行记录。临时业务图在两处调用同一个检查流程，只让第二次核验降级。"""
import json
from tests.support.quality.quality_support import Lab
from tests.support.desktop.canvas_scenario import prepare


if __name__=="__main__":
    with Lab(seed=False) as lab:
        print(json.dumps(prepare(lab)))
