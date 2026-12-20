"""目录检索性能的场景、样本和独立统计。"""
from tests.paths import BACKEND, BROWSER
import hashlib
import json


SOURCES = {"picker":("lib","flow","pre","kb","fn","slot"),
           "catalog":("agents","functions","knowledge","workflows","chunks"),
           "native":("agents","functions","knowledge","workflows")}
PLAN = [(group, entry, width, theme) for group, entries in SOURCES.items() for entry in entries
        for width in (1280,1920) for theme in ("light","dark")]
LIMITS = {"search":2000,"next":1000,"jump":2000}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source(group):
    return (BROWSER / "catalog" / f"browser_{group}_latency.cjs").read_text(encoding="utf-8")


def summarize(directory, instance):
    source_info, import_check, imported = read(directory/"import.json")
    _, reconcile, verified = read(directory/"reconcile.json")
    activated = read(directory/"activate.json")[-1]
    assert all(x["ok"] for x in (imported,verified,activated))
    assert import_check["verified"] and reconcile["verified"] and import_check["counts"]==reconcile["counts"]
    assert import_check["rows"]==reconcile["rows"] and reconcile["legacySessionGaps"]==0
    pages = read(directory/"pages.json")
    batches = [read(directory/f"measure-{i:02d}.json") for i in range(len(PLAN))]
    return dict(images=instance["images"],sourceSha256=instance["sourceSha256"],
                scriptsSha256={k:hashlib.sha256(source(k).encode()).hexdigest() for k in SOURCES},
                mysql=verified["version"],targetTables=verified["tables"],source=source_info,
                migration=reconcile,pages=pages,unit="ms",concurrency=5,iterations=20,
                order="会话顺序，每个会话按操作发生顺序各 20 值。null 表示未完成，排序时置于所有完成项之后。",
                limits=LIMITS,**check(batches,pages))


def check(batches, pages):
    reference = read(BACKEND/"specs/011-resource-catalog-search/mysql-pages.json")
    assert set(pages)==set(SOURCES["catalog"])
    for key, data in pages.items():
        assert data["items"]==12037 and data["pages"]==241 and data["lastPage"]==37
        assert data["sha256"]==reference[key]["sha256"]
    results, summary, exceptions = [], {}, []
    total = 0
    assert len(batches)==len(PLAN)
    for index, (group,entry,width,theme) in enumerate(PLAN):
        result = batches[index]
        assert result.get("group",group)==group and result.get("entry",result.get("kind"))==entry
        assert result["width"]==width and result.get("theme",result.get("colorScheme"))==theme
        raw=result["raw"]
        assert set(raw)==({"search","next"} if group=="picker" else set(LIMITS))
        counts=summary.setdefault(group,{"groups":0,"failed":0})
        counts["groups"]+=1
        failed=0
        p95={}
        for action, times in raw.items():
            assert len(times)==100 and all(ms is None or type(ms) is int and ms>=0 for ms in times)
            total+=len(times)
            completed=sorted(ms for ms in times if ms is not None)
            failed+=100-len(completed)
            rank=completed[94] if len(completed)>=95 else None
            assert result["p95"][action]==rank
            p95[action]=rank
            if rank is None or rank>LIMITS[action]:
                exceptions.append([index,action,rank])
            if action not in counts or rank is None:
                counts[action]=rank
            elif counts[action] is not None:
                counts[action]=max(counts[action],rank)
        assert failed==result["failed"]
        counts["failed"]+=failed
        issues=result.get("issues",result.get("browserIssues",[]))
        errors=result.get("errors",result.get("first",[]))
        if failed or issues or errors:
            exceptions.append([index,"failed",failed,errors,issues])
        results.append(dict(index=index,group=group,entry=entry,width=width,height=800 if width==1280 else 1080,
                            theme=theme,p95=p95,failed=failed,issues=issues,errors=errors,raw=raw))
    assert total==15600
    return dict(sampleCount=total,groups=summary,exceptions=exceptions,results=results)
