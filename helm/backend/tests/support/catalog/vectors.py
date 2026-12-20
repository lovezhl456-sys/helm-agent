"""大规模混合检索的固定语料、编码与穷举对照。"""
import array
import base64
from collections import Counter
from contextlib import closing
import json
import math
import re
import sqlite3
import subprocess
import unicodedata
from tests.support.runtime_support import ROOT


ENCODER = ROOT / "target/knowledge-runtime"
QUESTION = "换货找谁办理"
PARAPHRASE = "尺码不合适想调大一号，联系哪儿"
UNRELATED = "银河系中心黑洞质量"
TARGET = 10001


def identity(i):
    return f"10000000-0000-4000-8000-{i:012d}"


def corpus(n):
    samples = {3: "换货找谁办理，门店客服", 4: "换货找谁办理，快递客服",
               5: "换货找谁办理，网店客服", 6: "换货找谁办理，个人渠道",
               7: "换货找谁办理，已停用", 8: "换货找谁办理，其他标签",
               TARGET: QUESTION, 12036: "衣服尺码不合适，换大号请在订单中找卖家",
               12035: "尺寸不合适换大一号可以咨询商家",
               12034: "尺码太小联系卖家调整为大一号"}
    return samples.get(n, f"PN{n:05d} 配件仓架")


def seed(rt, library, start=1, stop=12037):
    def rows():
        for n in range(start, stop+1):
            is_faq=n<=6000
            value=corpus(n)
            tags=["换货"] if n!=8 else ["退款"]
            if n==4:tags.append("仅此条")
            row=dict(title=value if is_faq else f"门店.csv · 第 {n-5999} 行",
                     text="柜台答复 "+str(n), searchText=value, tags=tags, metadata={})
            if is_faq:
                row.update(question=value,answer=row["text"],alternatives=[])
            else:
                row.update(original={"编号":str(n),"问题":value,"答复":row["text"]},
                           mapping={"identityColumn":"编号","search":["问题"],"display":["答复"],"metadata":[]})
            yield (identity(n),library,"faq" if is_faq else "table",
                   "FAQ" if is_faq else "门店.csv","",0 if is_faq else n-5999,
                   json.dumps(row,ensure_ascii=False),1,int(n!=7))
    with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as db:
        db.executemany("""INSERT INTO kb_chunks(id,library_id,kind,source,sheet,line,content,revision,active)
                      VALUES(?,?,?,?,?,?,?,?,?)""", rows())
        db.commit()


def vector(text):
    values=array.array("f")
    values.frombytes(base64.b64decode(text))
    assert len(values)==512
    return values


def encode_query(query):
    text=json.dumps(["为这个句子生成表示以用于检索相关文章："+query]).encode()
    return vector(json.loads(subprocess.check_output([str(ENCODER/"python/bin/python"),"-I",str(ENCODER/"encode.py")],
                  input=text,timeout=60))[0])


def terms(text):
    value=unicodedata.normalize("NFKC",text).lower().strip()
    out=set()
    for part in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+",value):
        if len(part)>1 and "\u4e00"<=part[0]<="\u9fff":
            out.update(part[i:i+2] for i in range(len(part)-1))
        else:out.add(part)
    return out


def exhaustive(rt,library,query,wanted,limit):
    # 独立遍历所有可用行和持久化文档向量，用全排序和独立编码的查询作对照。
    q=encode_query(query)
    words=terms(query)
    docs=[]
    frequencies=Counter()
    with closing(sqlite3.connect(rt.dir/"workflows.sqlite3")) as db:
        for key,rev,content,stored in db.execute("SELECT id,revision,content,vector FROM kb_chunks WHERE library_id=? AND active=1",(library,)):
            row=json.loads(content)
            if wanted and not set(wanted).intersection(row["tags"]):continue
            idx=row["searchText"]
            matched=words & terms(idx)
            frequencies.update(matched)
            cos=sum(a*b for a,b in zip(q,vector(stored)))
            docs.append((key,rev,row["tags"],matched,idx,cos))
    weights={w:math.log1p((len(docs)+.5)/(frequencies[w]+.5)) for w in words}
    total=sum(weights.values())
    results=[]
    for key,rev,tags,matched,idx,cos in docs:
        lex=sum(weights[w] for w in matched)/total if total else 0
        if words and query in idx:lex=1
        if lex<.14:lex=0
        sem=(min(1,cos)-.32)/.68 if cos>=.48 else 0
        score=.45*lex+.55*sem
        if score>0:results.append((score,key,rev,tags))
    return sorted(results,key=lambda x:(-x[0],x[1]))[:limit]
