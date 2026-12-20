"""可选的渲染器同步工具，使用兼容的 Wire Lab 源码目录。常规构建使用仓内已生成的脚本。"""
import argparse
from pathlib import Path
import shutil

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("source", type=Path, help="已核对的 Wire Lab 源码目录，包含 electric-arc.js 和 vendor")
source = parser.parse_args().source.resolve()
if not (source / "electric-arc.js").is_file() or not (source / "vendor").is_dir():
    parser.error("请选择包含 electric-arc.js 和 vendor 的 Wire Lab 源码目录")
target = Path(__file__).resolve().parents[2] / "frontend"


def read(name):
    return (source / name).read_text()


def section(text, start, end):
    return text[text.index(start):text.index(end)]


arc = read("electric-arc.js").replace("export function", "function")
particles = "\n".join(line for line in read("vendor/link-effects.js").splitlines() if not line.startswith("export {")).replace("export const", "const")
routing = read("smart-routing.js").replace("export function", "function")
playground = read("playground.js").split("const notes=", 1)[1]
playground = ("const notes=" + playground).replace("export class Playground", "class Playground")
playground = playground.replace("document.getElementById('play-world')", "board.playWorld")
playground = playground.replace("'var(--'+name", "'var(--wf-'+name")
playground = playground.replace("tone(e.tone)", "tone(this.board.edgeViews.get(e.id).tone)")
playground = playground.replace("notes[node.type]", "notes[types[node.type].instrument]")
# 公开版上游的教学面板会累计触发次数。Helm 没有该面板，只保留音符位置。
playground = playground.replace("this.lastGesture=null;", "")
playground = playground.replace("    if(this.board.guided)this.lastGesture={moved,notes:h.notes||0};\n", "")
playground = playground.replace("if(this.hold){this.hold.lastNote=node.id;this.hold.notes=(this.hold.notes||0)+1;}",
                                "if(this.hold)this.hold.lastNote=node.id;")
hand = read("vendor/gloves.js").split("export {", 1)[0]
rope = read("vendor/aemotion-physics.js")
rope = "\n".join(line for line in rope.splitlines() if not line.startswith("import ")).replace("export ", "")
bezier = read("vendor/xy-bezier.js").replace("export function", "function")
geometry = read("geometry.js")
sampling = section(read("effects.js"), "function sampledPath", "const painters")
geometry = (section(geometry, "export const NS=", "export function port") +
            geometry[geometry.index("export function curve"):]).replace("export ", "")

parts = [
    "// 来源：Wire Lab。由 helm/backend/deploy/sync_wire_renderers.py 同步，来源声明与许可证见 helm/frontend/wire-licenses/。",
    '(function () {\n"use strict";',
    arc, bezier, geometry, sampling,
    "const routedPath=(()=>{", routing, "return routedPath;})();",
    "function makeCables(wake) {\nconst L={physicsProfile:'rope',physicsAmount:1},live={wires:0};",
    rope, "return {configure(profile,amount){L.physicsProfile=profile;L.physicsAmount=amount;},startWires,wireOf,hang,endWires,stepWires,get awake(){return live.wires>0;}};\n}",
    "const {stardust,merkabaBeads,cometTrails}=(()=>{", particles, "return {stardust,merkabaBeads,cometTrails};})();",
    "function makePlayground(board,types){", playground, "return new Playground(board);}",
    "const hands = (()=>{", hand, "return {build,glove,clasp,shine};\n})();",
    "window.WireLabRenderers={createArcPainter,stardust,merkabaBeads,cometTrails,hands,makeCables,makePlayground,routedPath,curve,cableBase,sampledPath,arcPath,measurePath,overlaps,nearestPoint,crosses,openInsertionSpace};\n})();\n",
]
renderer = target / "shared" / "canvas" / "wire-renderers.js"
renderer.parent.mkdir(parents=True, exist_ok=True)
renderer.write_text("\n".join(parts))
licenses = target / "wire-licenses"
licenses.mkdir(exist_ok=True)
for name in ("AEMOTION-LICENSE.txt", "XYFLOW-LICENSE.txt"):
    shutil.copyfile(source / "vendor" / name, licenses / name)
