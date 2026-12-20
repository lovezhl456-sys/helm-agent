"""在隔离数据库准备带标签的 FAQ 与表格切片。"""
import json
import sqlite3
from contextlib import closing


def seed(lab, library):
    # 固定长度 ID 使预期页码与稳定排序完全可比。
    def rows():
        for n in range(1,12038):
            faq = n <= 6000
            identity = f"10000000-0000-4000-8000-{n:012d}"
            alias = "别名金丝雀" if n == 1 else "验收"
            text = "款" if n == 2 else "办理说明"+str(n)
            title = "退" if n == 2 else ("问题" if faq else "表行")+str(n)
            query = "独有词%_退款" if n == 10001 else title
            record={"title":title,"searchText":query,"text":text,
                    "tags":["末页"] if n > 12030 else ["售后"],"metadata":{}}
            if faq:
                record.update(question=title,alternatives=[alias],answer=text)
            yield (identity,library,"faq" if faq else "table","FAQ" if faq else "出行.csv","",n,
                   json.dumps(record,ensure_ascii=False),1,int(n!=12036))
    with closing(sqlite3.connect(lab.rt.dir/'workflows.sqlite3')) as conn:
        conn.executemany("INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active) VALUES(?,?,?,?,?,?,?,?,?)",rows())
        conn.commit()
