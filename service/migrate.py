import sqlite3,contextlib,hashlib
from pathlib import Path
def migrate(src,dst):
    if not src.is_file() or dst.exists():raise ValueError("找不到原库或目标已存在")
    with contextlib.closing(sqlite3.connect(src)) as s,contextlib.closing(sqlite3.connect(dst)) as d:
        if s.execute('pragma user_version').fetchone()[0]!=2:raise ValueError("仅支持 V0.2")
        s.backup(d)
        if d.execute("pragma integrity_check").fetchone()[0]!='ok':raise ValueError('完整性校验失败')
        for t in ('jobs','files','watch','snap','draft','config','cycles','holds'):
            q='select count(*) from '+t
            if s.execute(q).fetchone()!=d.execute(q).fetchone():raise ValueError(t)
            print(t,d.execute(q).fetchone()[0])
        missing=d.execute("select count(*) from jobs left join files on jobs.raw=files.h where jobs.snap is not null and files.h is null").fetchone()[0]
        if missing:raise ValueError("旧库有成功记录缺来源文件，请保留旧库核实")
        for h,b in d.execute("select h,b from files"):
            if hashlib.sha256(b).hexdigest()!=h:raise ValueError('原件不一致')
if __name__=="__main__":migrate(Path('/old/draft.sqlite3'),Path('/data/draft.sqlite3'))
