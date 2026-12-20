"""012 AC-017 复用 011 浏览器步骤，保留每个会话的原始耗时并独立复算百分位。"""
import argparse
import json
from pathlib import Path
import re
from tests.support.deploy.catalog_metrics import PLAN, LIMITS, read, source, summarize, check


def emit(directory, instance):
    origin = instance["origin"]
    assert re.fullmatch(r"http://127\.0\.0\.1:[0-9]+",origin) and not origin.endswith((":8080",":8794"))
    for index, (group,entry,width,theme) in enumerate(PLAN):
        test = source(group)
        assert test.count("return {raw,")==1
        arg = "test" if group=="catalog" else "entry"
        page = f"{origin}/fixture/refund?{arg}={entry}&width={width}&theme={theme}"
        wrapper = f"async page=>{{await page.goto({json.dumps(page)});return ({test})(page)}}"
        with (directory/f"plan-{index:02d}.cjs").open("x",encoding="utf-8") as f:
            f.write(wrapper)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("emit","summarize","verify"))
    parser.add_argument("directory",type=Path,help="原始结果目录，verify 模式下改传已归档的 JSON")
    args=parser.parse_args()
    if args.mode=="verify":
        overview=read(args.directory)
        assert overview["limits"]==LIMITS and overview["concurrency"]==5 and overview["iterations"]==20
        calculated=check(overview["results"],overview["pages"])
        assert all(value==overview[key] for key,value in calculated.items())
        print(json.dumps(overview["groups"],ensure_ascii=False))
        raise SystemExit(1 if calculated["exceptions"] else 0)
    instance=read(args.directory/"instance.json")
    if args.mode=="emit":
        emit(args.directory,instance)
    else:
        overview=summarize(args.directory,instance)
        rows=overview.pop("results")
        # 每个桌面组合独占一行，便于复核与版本差异比较。
        print(json.dumps(overview,ensure_ascii=False,indent=2)[:-2]+',\n  "results": [')
        print(",\n".join("    "+json.dumps(r,ensure_ascii=False,separators=(",",":")) for r in rows))
        print("  ]\n}")
        if overview["exceptions"]:
            raise SystemExit(1)
