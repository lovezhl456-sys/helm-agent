"""构造可直接提交的表格导入请求。"""
import base64


def sheet(revision, rows, **fields):
    text="编号,问题,答案\n"+"".join(",".join(row)+"\n" for row in rows)
    return dict(revision=revision,filename="换货政策.csv",data=base64.b64encode(text.encode()).decode(),
                mapping={"identityColumn":"编号","search":["问题"],"display":["答案"],"metadata":["编号"]},**fields)
