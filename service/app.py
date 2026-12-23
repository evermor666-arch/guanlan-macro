import os,sys,secrets,time,threading
from archive import *
from django.conf import settings
pw=os.environ['GL_PASSWORD']
if len(pw)<16:raise RuntimeError('请先设置至少16位登录密码')
settings.configure(SECRET_KEY=secrets.token_hex(36),ROOT_URLCONF=__name__,ALLOWED_HOSTS=['127.0.0.1','localhost','[::1]'],
    MIDDLEWARE=['django.middleware.security.SecurityMiddleware','django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware'],
    DATA_UPLOAD_MAX_MEMORY_SIZE=6100000,CSRF_COOKIE_SAMESITE='Strict',USE_TZ=True)
from django.core.wsgi import get_wsgi_application
from django.urls import path
from django.http import HttpResponse,JsonResponse
from django.middleware.csrf import get_token,rotate_token
tokens={};guard=threading.Lock();fail=[]
def result(**data):return JsonResponse(data,json_dumps_params={'ensure_ascii':False,'separators':(',',':')},headers={'Cache-Control':'no-store'})
def directory(ks):
    return [[k,rows[k][1],rows[k][2],rows[k][4],rows[k][3],rows[k][-1]] for k in ks if k in rows]
def show(c,i):
    a=c.execute("select * from jobs where id=? and snap is not null",(i,)).fetchone()
    if not a:raise ValueError('未找到快照')
    content=c.execute('select content from snap where id=?',(a['snap'],)).fetchone()[0]
    return dict(head=dict(a),content=json.loads(content),history=[list(x) for x in c.execute("select id,created,period,status from jobs where k=? and snap is not null order by id desc limit 100",(a['k'],))])
def auth(q):
    return tokens.get(q.COOKIES.get('gl'),0)>time.time()
def page(q):
    get_token(q)
    return HttpResponse(Path(__file__).with_name('index.html').read_bytes(),headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; img-src 'self' data:; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
def health(q):
    with db() as c:
        bt=cfg(c,'beat')
        good=bt and (dt.datetime.now(zone)-dt.datetime.fromisoformat(bt).replace(tzinfo=zone)).total_seconds()<220
    return HttpResponse('ok' if good else 'worker unavailable',status=200 if good else 503)
def api(q):
    start=time.perf_counter()
    r=dispatch(q)
    r['Server-Timing']='app;dur=%.2f'%((time.perf_counter()-start)*1000)
    return r
def dispatch(q):
    if q.method!='POST':return HttpResponse(status=405)
    p=q.POST;op=p.get('op');k=p.get('k','')
    if op=='login':
        with guard:
            fail[:]=[t for t in fail if time.time()-t<60]
            if len(fail)>=6:return result(error='请稍等一分钟再试')
            if not secrets.compare_digest(p.get('password','').encode(),pw.encode()):
                fail.append(time.time());return result(error='密码不正确')
            token=secrets.token_urlsafe(36);tokens[token]=time.time()+43200
        rotate_token(q);res=result(ok=True);res.set_cookie('gl',token,httponly=True,samesite='Strict',max_age=43200);return res
    if not auth(q):return result(login=True)
    if op=='logout':tokens.pop(q.COOKIES.get('gl'),None);return result(login=True)
    with db() as c:
        try:
            if op=='first':
                c.execute("begin")
                recent=[dict(x) for x in c.execute("select k,max(id) id from jobs where snap is not null group by k order by id desc limit 25")]
                return result(latest=recent,view=show(c,recent[0]['id']) if recent else None,
                              directory=directory(dict.fromkeys([leaves[0][6]]+[v['k'] for v in recent])),
                              watch=[r[0] for r in c.execute('select k from watch')],jobs=[])
            if op=='catalog':
                return result(directory=directory(rows),latest=[dict(x) for x in c.execute("select k,max(id) id from jobs where snap is not null group by k order by id desc")])
            if op=='audit':return result(**audit(c,int(p['id'])))
            if op=='state': 
                limit=4000 if p.get('more') else 60
                jobs=[dict(x) for x in c.execute('select * from jobs order by id desc limit ?',(limit,))]
                plan,ks=target(c)
                cycle=[dict(x) for x in c.execute("select * from cycles order by day desc limit 7")]
                for a in cycle:a['states']=dict(c.execute('select status,count(*) from jobs where batch=? group by status',(a['batch'],)))
                return result(jobs=jobs,plan=plan,total=len(ks),last=cfg(c,'last'),cycles=cycle,counts=dict(c.execute("select status,count(*) from jobs group by status")),holds=dict(c.execute("select * from holds")),beat=cfg(c,'beat'),auto=cfg(c,'auto')=='1',pause=cfg(c,'pause')=='1',
                    latest=[dict(x) for x in c.execute('select k,max(id) id from jobs where snap is not null group by k order by id desc')],
                    watch=[x[0] for x in c.execute('select k from watch')],directory=[[r[6],r[1],r[2],r[4],r[3],r[-1]] for r in leaves] if p.get('full') else [])
            if op=='view':
                a=c.execute('select * from jobs where id=?',(int(p['id']),)).fetchone()
                if not a or not a['snap']:raise ValueError('未找到快照')
                content=c.execute('select content from snap where id=?',(a['snap'],)).fetchone()[0]
                return result(head=dict(a),content=json.loads(content),history=[list(x) for x in c.execute("select id,created,period,status from jobs where k=? and snap is not null order by id desc limit 100",(a['k'],))])
            c.execute('begin immediate')
            if op=='retry':retry_job(c,int(p['id']))
            elif op=='resume':
                c.execute('delete from holds where site=?',(p['site'],))
            elif op=='plan':
                if p['group'] not in ('watch','pilot','current','annual','all'):raise ValueError('计划无效')
                setcfg(c,'plan',p['group'])
            elif op in ('pause','auto'):
                setcfg(c,op,'1' if p.get('on')=='1' else '0')
            elif op=='cancel':c.execute("update jobs set ended=?,status='已取消',msg='手动取消排队' where status='排队'",(now(),))
            elif op=='start':
                selection={**plans,'reps':[r[6] for r in reps],'watch':[x[0] for x in c.execute('select k from watch')],'current':candidates,'all':list(rows)}.get(p.get('group'),[k])
                if not selection:raise ValueError('请先添加关注表')
                enqueue(c,selection,p.get('year',''))
            elif k not in rows:raise ValueError('请先选择目录')
            elif op=='watch':
                if p.get('on')=='1':c.execute('insert or ignore into watch values(?)',(k,))
                else:c.execute('delete from watch where k=?',(k,))
            elif op=='upload':
                if k in reports.families:raise ValueError('发布稿自动核对正文和附件，补传表格请选择国家数据目录')
                f=q.FILES.get('file')
                if not f or f.size>5000000 or f.name.lower().split('.')[-1] not in ('xlsx','csv'):raise ValueError('请上传 5 MB 内的 XLSX 或 CSV')
                h=keep(c,f.read())
                receipt=c.execute("insert into jobs(k,period,created,status,msg,source,raw) values(?,'',?,'排队','补件待检查',?,?)",(k,now(),f.name.lower().split('.')[-1],h))
                c.execute('insert into uploads values(?,?)',(receipt.lastrowid,Path(f.name).name[:250]))
            else:raise ValueError('未知操作')
            return result(ok=True)
        except (ValueError,KeyError) as e:
            c.rollback();return result(error=str(e))
def download(q,i):
    if not auth(q):return HttpResponse(status=403)
    with db() as c:
        a=c.execute("select b,source,k from files join jobs on raw=h where jobs.id=?",(i,)).fetchone()
        if not a:return HttpResponse(status=404)
        if digest(a[0])!=c.execute('select raw from jobs where id=?',(i,)).fetchone()[0]:return HttpResponse(status=409)
        ext='zip' if a[2] in reports.families else a[1] if a[1] in ('csv','xlsx') else 'json'
        return HttpResponse(a[0],content_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="source-{i}.{ext}"','Cache-Control':'no-store'})
urlpatterns=[path('',page),path('api',api),path('health',health),path('raw/<int:i>',download)]
application=get_wsgi_application()
if __name__=='__main__':
    from waitress import serve
    init()
    serve(application,host=os.getenv('GL_BIND','127.0.0.1'),port=int(os.getenv('GL_PORT','8080')),max_request_body_size=6200000)
