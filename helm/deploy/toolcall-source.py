"""将独立 Java 组件的固定源码快照纳入离线构建。省略 --sync 只核对文件和摘要。"""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import shutil
import xml.etree.ElementTree as et

root = Path(__file__).resolve().parents[1] / 'backend'
relative = Path('src/main/java/dev/toolcall/compat')
target = root / relative
lock = root / 'tool-call-compat.lock.json'


def digest(folder):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(folder.glob('*.java'))}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--sync', type=Path, metavar='SOURCE')
    source = args.parse_args().sync
    current = digest(target)
    if source:
        pom = et.parse(source / 'pom.xml').getroot()
        gav = ':'.join(pom.findtext('{*}'+field) for field in ['groupId', 'artifactId', 'version'])
        files = digest(source / relative)
        if not gav.startswith('dev.toolcall:tool-call-compat:') or 'ToolCallStream.java' not in files:
            raise SystemExit('请选择工具兼容组件仓库根目录。')
        if current and (not lock.exists() or json.loads(lock.read_text())['files'] != current):
            raise SystemExit('本地副本有未同步的修改，请先核对。')
        if current.keys() - files.keys():
            raise SystemExit('上游删除了源码文件，请先核对。')
        target.mkdir(parents=True, exist_ok=True)
        for name in files:
            shutil.copyfile(source / relative / name, target / name)
        lock.write_text(json.dumps(dict(artifact=gav, files=files), indent=2)+'\n')
    expected = json.loads(lock.read_text())
    if not expected['files'] or expected['files'] != digest(target):
        raise SystemExit('组件源码与锁定的 SHA-256 不一致。')
    print(expected['artifact'], len(expected['files']), 'sources OK')


if __name__ == '__main__':
    main()
