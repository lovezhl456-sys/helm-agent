"""通过运行 ID 读取 HTTP/SSE 样本，并按 JSON Schema 2020-12 验证。"""
import argparse
import json
from urllib.request import urlopen

from tests.paths import BACKEND


def validate(origin, runs):
    # 只有手动运行协议检查时才需要 JSON Schema 依赖。
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource
    from referencing.jsonschema import DRAFT202012

    document = BACKEND / "specs/001-workflow-execution/contracts/openapi.json"
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "components": json.loads(document.read_text())["components"],
    }
    resource = Resource.from_contents(schema, default_specification=DRAFT202012)
    registry = Registry().with_resource("urn:model-ui:contract", resource)
    base = origin + "/api/model-ui/v1"
    counts = {}

    def check(name, data):
        reference = {"$ref": "urn:model-ui:contract#/components/schemas/" + name}
        Draft202012Validator(reference, registry=registry).validate(data)
        counts[name] = counts.get(name, 0) + 1

    def read(path):
        with urlopen(base + path, timeout=8) as reply:
            return json.load(reply)

    check("Health", read("/health"))
    check("RunPage", read("/runs?limit=10"))
    for run_id in runs:
        path = "/runs/" + run_id
        snapshot = read(path)
        check("RunSnapshot", snapshot)
        for node in snapshot["graph"]["nodes"]:
            check("NodeDetail", read(path + "/nodes/" + node["id"]))
        with urlopen(base + path + "/events?after=0", timeout=8) as reply:
            for line in reply:
                if line.startswith(b"data: "):
                    check("RunEvent", json.loads(line[6:]))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("run", nargs="+")
    args = parser.parse_args()
    print(json.dumps(validate(args.origin, args.run)))
