"""用真实服务和临时数据库验证 XLSX 公式拒绝、覆盖导入和重启读回。无需检索模型。"""
import argparse
from contextlib import nullcontext

from tests.support.identity import uid
from tests.support.catalog.workbooks import amounts, formula_sample, workbook
from tests.support.mysql_support import temporary_mysql
from tests.support.runtime_support import ROOT, Runtime


def run():
    service = Runtime(ROOT / "deploy/java-test-service.sh")
    service.extra_env["MODEL_UI_KNOWLEDGE_RUNTIME"] = str(service.dir / "no-embedding-service")

    def api(method, suffix, body=None, expected=200, key=None):
        status, data = service.api(method, "/knowledge-bases" + suffix, body, key)
        assert status == expected, (suffix, status, str(data)[:350])
        return data

    def reject(suffix, body, address, key=None):
        error = api("POST", suffix, body, 422, key)["error"]
        assert error["code"] == "TABLE_INVALID", error
        assert all(value in error["message"] for value in ("规则", address, "公式", "纯值")), error
        assert "2+3" not in error["message"], "拒绝信息不应回显公式内容"

    try:
        service.start()
        library = api("POST", "", {"name": "表格导入回归"}, 201)
        path = "/" + library["id"]
        mapping = {"search": ["编号", "金额"], "display": ["编号", "金额"], "metadata": [],
                   "identityColumn": "编号"}
        original = dict(amounts(), mapping=mapping, revision=library["revision"])
        # 不经过预览直接提交同样必须失败，修正文件后允许重试同一提交编号。
        submission = uid()
        reject(path + "/import", {**original, **formula_sample()}, "B2", submission)
        assert api("GET", path)["revision"] == library["revision"]
        assert api("POST", path + "/preview", amounts())["rowCount"] == 5
        assert api("POST", path + "/import", original, key=submission)["imported"] == 5
        before = api("GET", path)
        rows = sorted(before["chunks"], key=lambda chunk: chunk["line"])
        assert [chunk["line"] for chunk in rows] == [2, 3, 4, 5, 6]
        assert all(chunk["original"]["金额"] == "5" for chunk in rows)

        replacement = dict(mapping=mapping, revision=before["revision"], replace=True)
        for endpoint in ("/preview", path + "/preview", path + "/import-preview",
                         path + "/import", path + "/import-review"):
            reject(endpoint, {**replacement, **formula_sample()}, "B2", uid())
        # 分别验证第一处公式，覆盖正确缓存、错误缓存、整行空白、共享公式及无显式坐标。
        for address, changes in (
            ("B2", {"B2": '<c r="B2"><f>2+3</f><v>5</v></c>'}),
            ("B3", {"B3": '<c r="B3"><f>2+3</f></c>'}),
            ("B4", {"B4": '<c r="B4"><f>2+3</f><v>4</v></c>'}),
            ("A5", {"A5": '<c r="A5"><f>2+1</f><v/></c>', "B5": '<c r="B5"><f>2+3</f></c>'}),
            ("B1", {"B1": '<c r="B1" t="str"><f>"金额"</f><v>金额</v></c>'}),
            ("B6", {"B6": '<c><f t="shared" si="1"/><v>5</v></c>'}),
        ):
            reject(path + "/import", {**replacement, **amounts(changes)}, address)
        late_formula = workbook(
            '<row r="1"><c t="inlineStr"><is><t>编号</t></is></c></row>'
            + "".join(f'<row r="{i}"><c><v>{i}</v></c></row>' for i in range(2, 8))
            + '<row r="9"><c r="Z9"><v>1</v></c><c><f>2+3</f></c></row>')
        reject(path + "/preview", late_formula, "AA9")

        # 普通数值检查不变，映射后全空仍不能覆盖已有切片。
        empty = dict(amounts({"B3": '<c r="B3"/>'}), **replacement)
        empty["mapping"] = {**mapping, "display": ["金额"]}
        error = api("POST", path + "/import", empty, 400)["error"]
        assert "第 3 行" in error["message"], error
        assert api("GET", path) == before
        service.end()
        service.start()
        assert api("GET", path) == before
        # 同源数据转为纯值后可正常更改原行，失败不影响后续合法提交。
        updated = dict(amounts({"B3": '<c r="B3"><v>7</v></c>'}), **replacement)
        assert api("POST", path + "/import-preview", updated)["updated"] == 1
        api("POST", path + "/import", updated, key=uid())
        saved = api("GET", path)
        assert saved["revision"] == before["revision"] + 1 and saved["chunkCount"] == 5
        line = next(chunk for chunk in saved["chunks"] if chunk["id"] == rows[1]["id"])
        assert line["original"]["金额"] == "7" and line["line"] == 3
        print("XLSX 首次写入、两类预览、覆盖与共享审核拒绝、5 行原值和修订重启读回、纯值重试通过")
    finally:
        service.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql", action="store_true", help="只使用本次启动的独立 MySQL 8.4")
    args = parser.parse_args()
    if not __debug__:
        parser.error("请启用 Python 断言")
    with (temporary_mysql() if args.mysql else nullcontext()):
        run()
