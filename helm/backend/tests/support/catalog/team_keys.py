"""可在 SQLite、MySQL 两种场景复算的团队目录标识。"""



def key(n):
    return f"10000000-0000-4000-8000-{n:012d}"
