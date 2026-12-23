"""Single-user trial archive. No production fact store or approval route."""
from pathlib import Path
import json, os, sqlite3, time, datetime as dt, hashlib, re, shutil, io, csv, zipfile, contextlib
from decimal import Decimal
from national import leaves, reps, candidates
import reports
leaves=leaves+reports.entries
annual=[r[6] for r in leaves if r[1]=="年度"]
gdp=next(r[6] for r in leaves if r[1]=="年度" and r[4]=="国内生产总值")
pilot=[gdp,"retail","cpi","housing",reps[0][6],reps[14][6]]
plans={"pilot":pilot,"current":candidates,"annual":annual,"all":[r[6] for r in leaves]}
rows={r[6]:r for r in leaves}
root=Path(os.environ.get("GL_DATA","data")).resolve()
root.mkdir(parents=True,exist_ok=True)
zone=dt.timezone(dt.timedelta(hours=8))
def now():
    return dt.datetime.now(zone).strftime("%Y-%m-%d %H:%M:%S")
def digest(b):return hashlib.sha256(b).hexdigest()
@contextlib.contextmanager
def db():
    c=sqlite3.connect(root/'draft.sqlite3',timeout=15)
    c.row_factory=sqlite3.Row
    try:
        with c:yield c
    finally:c.close()
def init():
    with db() as c:
        c.execute('pragma journal_mode=WAL')
        c.executescript("""
        create table if not exists jobs(id integer primary key, k text, period text, created text, started text, ended text, status text, msg text, snap integer, raw text, source text, batch text);
        create index if not exists jobs_key on jobs(k,id);
        create table if not exists files(h text primary key, b blob not null);
        create table if not exists snap(id integer primary key,k text,stamp text, fingerprint text, content text,raw text,unique(k,fingerprint));
        create table if not exists draft(sid integer,name text,period text,seq integer,value text,primary key(sid,name,period));
        create table if not exists watch(k text primary key);
        create table if not exists config(k text primary key,v text);
        create table if not exists holds(site text primary key,reason text);
        create table if not exists cycles(day text primary key,plan text,total integer,added integer,batch text);
        create table if not exists retries(child integer primary key,parent integer not null);
        create table if not exists recovery(job integer primary key,n integer default 0);
        create table if not exists uploads(job integer primary key,filename text);
        create index if not exists job_success on jobs(k,period,id) where snap is not null;
        create index if not exists job_batch on jobs(batch,status);
        create index if not exists job_status on jobs(status,id);
        create index if not exists job_raw on jobs(raw);
        pragma user_version=3;
        """)
def cfg(c,k,default=''):
    t=c.execute('select v from config where k=?',(k,)).fetchone()
    return t[0] if t else default
def setcfg(c,k,v):c.execute('insert or replace into config values(?,?)',(k,v))
def periodnum(x,month):
    m=re.fullmatch(r'(\d{4})年(1[0-2]|0?[1-9])月' if month else r'(\d{4})年第([一二三四1-4])季度',x)
    if not m:raise ValueError('时期格式不符，请核对频率和表头')
    y,n=m.groups()
    return int(y)*(12 if month else 4)+(int(n) if n.isdigit() else '一二三四'.index(n)+1)
def site(k):return rows[k][-1].split('/')[2]
def enqueue(c,ks,year='',source='官网'):
    if year and (not re.fullmatch('[0-9]{4}',year) or not 1949<=int(year)<=int(now()[:4])):raise ValueError('年份超出范围')
    group=os.urandom(6).hex()
    pending={r[0] for r in c.execute("select k from jobs where period=? and status in ('排队','读取中')",(year,))}
    for k in dict.fromkeys(ks):
        if year and k in reports.families:raise ValueError("发布稿仅支持自动查找近期报告，请清空年份")
        if k not in rows:raise ValueError('未找到官方目录')
        if k not in pending:
            c.execute("insert into jobs(k,period,created,status,msg,batch,source) values(?,?,?,'排队','等待处理',?,?)",(k,year,now(),group,source))
    return group
def target(c):
    key=cfg(c,'plan','watch')
    return key,plans.get(key,[x[0] for x in c.execute('select k from watch')])
def schedule(c):
    day=now()[:10]
    if cfg(c,'auto')=='1' and now()[11:16]>='18:00' and cfg(c,'last')!=day and cfg(c,'pause')!='1':
        plan,ks=target(c)
        batch=enqueue(c,ks,source='每日')
        n=c.execute("select count(*) from jobs where batch=?",(batch,)).fetchone()[0]
        c.execute("insert or ignore into cycles values(?,?,?,?,?)",(day,plan,len(ks),n,batch))
        setcfg(c,'last',day)
def keep(c,b):
    h=digest(b)
    c.execute('insert or ignore into files values(?,?)',(h,b))
    return h
def audit(c,id):
    job=c.execute('select * from jobs where id=?',(id,)).fetchone()
    if not job:raise ValueError('任务不存在')
    def evidence(j):
        if not j:return ''
        if not j['raw']:return '没有留存原件'
        blob=c.execute('select b from files where h=?',(j['raw'],)).fetchone()
        if not blob:return '原件缺失'
        if digest(blob[0])!=j['raw']:return '原件校验失败'
        if j['k'] in reports.families and not j['snap']:return '仅保存访问过程，发布内容未核实'
        return '摘要一致'
    prev=c.execute("select * from jobs where k=? and period=? and snap is not null and id<? order by id desc limit 1",(job['k'],job['period'],id)).fetchone()
    def field(q):return [r[0] for r in c.execute(q,(id,))]
    links=field('select parent from retries where child=?')+field('select child from retries where parent=?')
    first=c.execute("select min(id) from jobs where raw=? and k=? and snap is not null",(job['raw'],job['k'])).fetchone()[0]
    out=dict(job=dict(job),proof=evidence(job),oldproof=evidence(prev),prior=dict(prev) if prev else None,links=links,first=first,
             recovered=sum(field('select n from recovery where job=?')),filename=field('select filename from uploads where job=?'),diff=[],stats={})
    if not job['snap']:return out
    def values(j):
        return {(v[0],v[1]):v[2] for v in c.execute("select name,period,value from draft where sid=?",(j['snap'],))} if j else {}
    before=values(prev);after=values(job)
    if not prev:out['stats']={'首次收件':len(after)};return out
    def note(j):return json.loads(c.execute("select content from snap where id=?",(j['snap'],)).fetchone()[0])[1]
    out['notechange']=note(job)!=note(prev)
    for k in sorted(before.keys()|after.keys()):
        a=before.get(k);b=after.get(k)
        if k not in before:label='新增位置'
        elif k not in after:label='本次未返回'
        elif a==b:continue
        elif a is None:label='补空'
        elif b is None:label='变空'
        elif Decimal(a.replace(',',''))==Decimal(b.replace(',','')):label='格式变化'
        else:label='数值变化'
        out['stats'][label]=out['stats'].get(label,0)+1
        if len(out['diff'])<300:out['diff'].append([label,*k,a,b])
    return out

def requeue(c):
    c.execute("insert into recovery(job,n) select id,1 from jobs where status='读取中' on conflict(job) do update set n=n+1")
    c.execute("update jobs set status='排队',msg='中断后续跑' where status='读取中'")

def retry_job(c,id):
    old=c.execute("select * from jobs where id=? and status='异常'",(id,)).fetchone()
    if not old or old['source'] in ('xlsx','csv'):raise ValueError('请重新上传正确的原件')
    batch=enqueue(c,[old['k']],old['period'],'重试')
    j=c.execute('select id from jobs where batch=?',(batch,)).fetchone()
    if not j:raise ValueError('同表同期已有任务在处理')
    c.execute('insert into retries values(?,?)',(j[0],id))

def save(c,j,m,raw):
    if not raw or not c.execute('select 1 from files where h=?',(raw,)).fetchone():raise ValueError('原件缺失，未写入草稿')
    k=j['k']
    dates,names,values=m['data']
    seq=[int(t[:4]) if rows[k][1]=='年度' and re.fullmatch(r'\d{4}年',t) else periodnum(t,rows[k][1]=='月度') for t in dates]
    if rows[k][1]=='年度' and any(not re.fullmatch(r'\d{4}年',t) for t in dates):raise ValueError('年度列不符')
    if not names or not seq or len(set(seq))!=len(seq) or len(set(names))!=len(names) or len(names)!=len(values):
        raise ValueError('行名或日期重复、缺失，需核对原件')
    if j['period'] and any(not t.startswith(j['period']+'年') for t in dates):
        raise ValueError('网站返回了所选年份以外的数据，已拒绝合并')
    facts=[];n=0
    for name,vs in zip(names,values):
        if not name or len(vs)!=len(dates):raise ValueError('表格行列错位')
        for t,p,v in zip(dates,seq,vs):
            s=str(v).strip()
            if s:
                if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?',s):raise ValueError('存在非数字标记，原件已留存，请核对')
                n+=1
            facts.append((name,t,p,s or None))
    if not n:raise ValueError('当前期间没有数值，可换历史年份再查')
    if j['source'] not in ('csv','xlsx') and k in reports.families:
        previous=c.execute('select content from snap where k=? order by id desc limit 1',(k,)).fetchone()
        if previous and periodnum(json.loads(previous[0])[0][0][0],True)>seq[0]:raise ValueError('官网本期早于已收记录，已隔离')
    content=json.dumps([m['data'],m.get('notes','')],ensure_ascii=False)
    fp=digest(content.encode())
    prev=c.execute('select id from snap where k=? and fingerprint=?',(k,fp)).fetchone()
    old=c.execute('select snap from jobs where k=? and period=? and snap is not null order by id desc limit 1',(k,j['period'])).fetchone()
    if prev:sid=prev[0]
    else:
        sid=c.execute('insert into snap(k,stamp,fingerprint,content,raw) values(?,?,?,?,?)',(k,now(),fp,content,raw)).lastrowid
        c.executemany('insert into draft values(?,?,?,?,?)',((sid,*v) for v in facts))
    prior={(x[0],x[1]):x[2] for x in c.execute("select name,period,value from draft where sid=?",(old[0] if old else -1,))}
    def comparable(v):return Decimal(v.replace(',','')) if v else None
    changed=sum((a,t) in prior and comparable(prior[a,t])!=comparable(v) for a,t,_,v in facts)
    added=sum((a,t) not in prior for a,t,_,v in facts)
    missing=len(set(prior)-{(a,t) for a,t,_,_ in facts})
    status='无变化' if old and old[0]==sid else '待核对'
    msg=m.get('retry','')+f'{n} 个数字，{len(facts)-n} 格空白，新增 {added}，变化 {changed}，未返回 {missing}'
    c.execute("update jobs set ended=?,status=?,msg=?,snap=?,raw=? where id=?",(now(),status,msg,sid,raw,j['id']))
def parse(b,ext):
    if ext=='xlsx':
        import openpyxl
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            if len(z.infolist())>500 or sum(a.file_size for a in z.infolist())>25000000:raise ValueError('文件展开后过大')
        book=openpyxl.load_workbook(io.BytesIO(b),read_only=True,data_only=False,keep_links=False)
        if len(book.worksheets)!=1:raise ValueError('多工作表原件已保存，需拆为单表')
        ws=book.active
        if not ws.max_column or ws.max_column>500 or ws.max_row>3000 or ws.max_column*ws.max_row>150000:raise ValueError('工作表过大')
        lines=list(ws.values);book.close()
    else:
        try:text=b.decode('utf-8-sig')
        except UnicodeError:text=b.decode('gb18030')
        lines=list(csv.reader(io.StringIO(text)))
    lines=[['' if v is None else str(v).strip() for v in r] for r in lines if r and any(v is not None and str(v).strip() for v in r)]
    idx=next((i for i,x in enumerate(lines[:25]) if x[0]=='指标'),None)
    if idx is None:raise ValueError('需有“指标”表头，右侧为月份或季度')
    dates=lines[idx][1:]
    while dates and not dates[-1]:dates.pop()
    names=[];values=[];notes=lines[:idx]
    for x in lines[idx+1:]:
        if x[0].startswith(('注：','注:','数据来源','说明')) or (not any(x[1:]) and re.match(r'^\d+[.、]',x[0])):
            notes.append(x);continue
        if any(x[len(dates)+1:]):raise ValueError('存在未命名的数据列')
        names.append(x[0]);values.append((x[1:]+['']*len(dates))[:len(dates)])
    return {'data':[dates,names,values],'notes':'\n'.join(' '.join(x).strip() for x in notes)}
def tick():
    with db() as c:
        c.execute("begin immediate")
        setcfg(c,'beat',now());schedule(c)
        if cfg(c,'pause')=='1':return False
        held={x[0] for x in c.execute("select site from holds")}
        j=next((it for it in c.execute("select * from jobs where status='排队' order by id") if it['raw'] or site(it['k']) not in held),None)
        if not j:return False
        c.execute("update jobs set status='读取中',started=?,msg='正在核对表头和时期' where id=?",(now(),j['id']))
    import national as N
    blocked=False;raw=j['raw']
    try:
        if shutil.disk_usage(root).free<300*1024**2:raise N.Halt('剩余磁盘不足 300 MB')
        if j['k'] in reports.families:
            client=reports.Fetch(trial=True)
            m={}
            try:m=reports.discover(j['k'],client)
            finally:
                with db() as c:raw=keep(c,reports.evidence(client,m))
        elif raw:
            with db() as c:pair=c.execute('select b from files where h=?',(raw,)).fetchone()
            if pair is None:raise ValueError('上传原件缺失，请补传')
            b=pair[0]
            if digest(b)!=raw:raise ValueError('原件校验失败')
            m=parse(b,j['source'])
        else:
            try:m=fetch(j)
            except N.TimeoutError:
                N.check()
                if getattr(N,'b',None):N.b.close()
                time.sleep(5)
                m=fetch(j)
                m['retry']='入口超时后重试成功' 
            with db() as c:raw=keep(c,json.dumps(m,ensure_ascii=False).encode())
            if m['state']!='读到数值':raise ValueError('未能核实网页表格 · '+m['state']+'，可改选年份或补传文件')
        with db() as c:save(c,j,m,raw)
    except Exception as e:
        blocked=isinstance(e,N.Halt) or any(t in str(e) for t in ('403','429','规则','人工验证'))
        msg=str(e)[:150] if isinstance(e,(N.Halt,ValueError)) else '读取失败 · '+type(e).__name__+'，请检查网络、浏览器和文件格式'
        if j['k'] in reports.families and hasattr(e,'code'):msg='官方站点返回 HTTP '+str(e.code)
        with db() as c:
            c.execute("update jobs set status='异常',msg=?,ended=?,raw=? where id=?",(msg,now(),raw,j['id']))
            recent=[]
            for it in c.execute("select k,status,source from jobs where ended is not null and status!='已取消' order by ended desc,id desc limit 5000"):
                if site(it[0])==site(j['k']) and it[2] not in ('csv','xlsx'):recent.append(it[1])
                if len(recent)==3:break
            if "磁盘" in msg:setcfg(c,'pause','1')
            elif blocked or recent==['异常']*3:
                c.execute("insert or replace into holds values(?,?)",(site(j['k']),msg))
                if getattr(N,'b',None):N.b.close();N.b=None
    return True

import tempfile,sys
def fetch(j):
    import national as N
    r=rows[j['k']];y=j['period']
    opt=(y+'01-'+y+'12' if r[1]=='月度' else y+'A-'+y+'D') if y else None
    if y and r[1]=='年度':opt=y
    if not getattr(N,'b',None) or not N.b.is_connected():
        N.start()
    if N.p.url!=r[-1] or y or getattr(N,'custom',False):N.goto(r[-1])
    N.custom=bool(y)
    with tempfile.TemporaryDirectory() as t:
        N.root=Path(t)
        m=N.loadone(r,'reply',opt)
        N.check()
        return m
def worker():
    import national as N
    init()
    with db() as c:requeue(c)
    with N.sync_playwright() as N.pw:
        while True:
            active=tick()
            if not active and getattr(N,'b',None):
                N.b.close();N.b=None
            time.sleep(2 if active else 5)
def backup():
    name=root/('backup-'+str(time.time_ns())+'.sqlite')
    with db() as c,contextlib.closing(sqlite3.connect(name)) as d:
        c.backup(d)
        assert d.execute('pragma integrity_check').fetchone()[0]=='ok'
        for h,b in d.execute('select h,b from files'):assert digest(b)==h
    print(name)
if __name__=='__main__':
    if sys.argv[1]=='worker':worker()
    elif sys.argv[1]=='backup':backup()
    elif sys.argv[1]=='init':init()
