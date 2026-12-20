"""合成请求的唯一标识和毫秒级 UTC 时间戳，不依赖具体场景或运行时。"""
from datetime import datetime, timezone
from uuid import uuid4


def uid():
    return str(uuid4())


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
