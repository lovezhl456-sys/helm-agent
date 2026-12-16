"""通过运行 ID 读取 HTTP/SSE 样本，并按 JSON Schema 2020-12 验证。"""
import argparse
import json
from pathlib import Path
from urllib.request import urlopen
from jsonschema import Draft202012Validator
from referencing import Registry,Resource
from referencing.jsonschema import DRAFT202012

parser=argparse.ArgumentParser()
parser.add_argument("origin")
parser.add_argument("run",nargs="+")
args=parser.parse_args()
doc=json.loads((Path(__file__).resolve().parents[1]/"specs/001-workflow-execution/contracts/openapi.json").read_text())
schema={"$schema":"https://json-schema.org/draft/2020-12/schema","components":doc["components"]}
reg=Registry().with_resource("urn:model-ui:contract",Resource.from_contents(schema,default_specification=DRAFT202012))
base=args.origin+"/api/model-ui/v1"
counts={}

def check(name,data):
    Draft202012Validator({"$ref":"urn:model-ui:contract#/components/schemas/"+name},registry=reg).validate(data)
    counts[name]=counts.get(name,0)+1

def read(path):
    with urlopen(base+path,timeout=8) as f:return json.load(f)

check("Health",read("/health"))
check("RunPage",read("/runs?limit=10"))
for id in args.run:
    path="/runs/"+id
    snapshot=read(path);check("RunSnapshot",snapshot)
    for n in snapshot["graph"]["nodes"]:
        check("NodeDetail",read(path+"/nodes/"+n["id"]))
    with urlopen(base+path+"/events?after=0",timeout=8) as f:
        for line in f:
            if line.startswith(b"data: "):check("RunEvent",json.loads(line[6:]))
print(json.dumps(counts))
