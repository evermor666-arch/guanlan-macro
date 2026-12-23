"""Read-only audit of public National Data pages. Run from the project root."""
import os, sys, json, hashlib, re, csv, time, datetime as dt, urllib.request as req, urllib.error, urllib.robotparser
from pathlib import Path
from collections import Counter
from playwright.sync_api import sync_playwright, TimeoutError
tree,candidates=json.loads(Path(__file__).with_name("directory.json").read_text("utf8"))
leaves=[r for r in tree if r[0] in ("全国月度数据","全国季度数据","全国年度数据") and r[5]=="末级"]
keys={x[6]:x for x in tree if x[0] in ("全国月度数据","全国季度数据","全国年度数据")}
assert len(leaves)==2909
rep={}
for r in leaves[:721]: rep.setdefault((r[1],r[2]),r)
reps=list(rep.values())
assert len(reps)==22
def now():return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")
def save(p,d):
 q=p.with_suffix(".tmp")
 q.write_text(json.dumps(d,ensure_ascii=False),'utf8')
 q.replace(p)
def get(p):return json.loads(p.read_text('utf8'))
def log(*args):
 with (root/'run.log').open('a',encoding='utf8') as f:print(now(),*args,file=f)
def hashdata(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
snap="""() => {
let tbls=Array.from(document.querySelectorAll('table')).filter(t=>t.offsetHeight>0);
let ts=tbls.map(t=>Array.from(t.rows,r=>Array.from(r.cells,c=>c.innerText.trim())));
return {tables:ts,selected:Array.from(document.querySelectorAll('.el-tree-node.is-current')).map(n=>n.getAttribute('node-key')),text:document.body.innerText.split('添加收藏').pop().slice(-1900),busy:[...document.querySelectorAll('.el-loading-mask')].some(x=>x.offsetHeight>0)}
}"""
class Halt(Exception):pass
def check():
 if blocked:raise Halt('网站限制 '+str(blocked))
 if p.locator("input[type=password]:visible").count() or re.search("访问受限|请输入验证码|请完成验证|请求过于频繁|请输入密码",p.locator('body').inner_text()[:1250]):raise Halt("出现验证或登录要求")
def readtable(d,freq):
 t=d['tables']
 if len(t)!=4:return None
 a,v,h,l=t
 if not(a and l and len(a)==1 and len(v)==len(l) and len(a[0])>=2 and h and h[0][0]=='指标'):return None
 years=a[0][1:]
 if not all(re.fullmatch(r'\d{4}年'+{'年度':'','月度':r'\d{1,2}月','季度':r'第[一二三四1234]季度'}[freq],x) for x in years):return None
 if any(len(r)!=len(years)+1 for r in v) or any(not row[0] for row in l):return None
 vals=[row[1:] for row in v]
 names=[row[0] for row in l]
 return [years,names,vals]
def goto(u):
 p.goto('about:blank')
 res=p.goto(u,wait_until='commit',timeout=40000)
 if not res or res.status!=200:raise Halt("异常入口")
 p.locator('.el-tree-node:visible').first.wait_for(timeout=40000)
 p.wait_for_timeout(1500)
 check()
def sel(k):return p.locator('[node-key="'+k+'"]:visible').first
def locate(row):
 chain=[];r=row
 while r[7] in keys:
  r=keys[r[7]];chain.insert(0,r)
 for par in chain:
  node=sel(par[6]);node.wait_for(timeout=2800)
  if node.get_attribute("aria-expanded")!="true":
   node.locator(':scope > .el-tree-node__content > .el-tree-node__expand-icon').click(timeout=3500)
   p.wait_for_timeout(400)
 target=sel(row[6])
 target.wait_for(timeout=4500)
 title=target.locator(':scope > .el-tree-node__content').inner_text().strip()
 if ''.join(title.split())!=''.join(row[4].split()):raise ValueError("目录标题变化 "+title)
 return target
def loadone(row,folder,period=None):
 global last
 k=row[6];out=root/folder/(k+'.json');out.parent.mkdir(exist_ok=True)
 started=time.time()
 meta=dict(key=k,path=row[3],url=row[-1],at=now(),period=period or '默认',state="异常")
 try:
  check()
  node=locate(row)
  before=p.evaluate(snap)
  same=k in before['selected']
  while time.monotonic()-last<2.5:p.wait_for_timeout(120)
  last=time.monotonic()
  if not same:node.locator(':scope > .el-tree-node__content .text-panel').click(timeout=4000)
  if not same:p.wait_for_timeout(850)
  if period:
   p.wait_for_timeout(1400)
   p.get_by_placeholder("请选择",exact=True).filter(visible=True).first.click(timeout=3600)
   p.wait_for_timeout(400)
   opts=p.locator('.el-select-dropdown:visible').all_inner_texts()
   meta['options']=opts
   save(root/('options'+row[1]+'.json'),[opts,p.locator('body').inner_text()[-480:]])
   if period.startswith('最近'):
    p.get_by_text(period,exact=True).filter(visible=True).first.click(timeout=3600)
   else:
    box=p.get_by_placeholder('时间',exact=True).filter(visible=True).first
    box.fill(period,timeout=4000)
    p.get_by_text('确定',exact=True).filter(visible=True).first.click(timeout=3500)
   p.wait_for_timeout(1100)
  wait=time.monotonic();previous=None;data=None;slow=False
  while time.monotonic()-wait<6.2:
   p.wait_for_timeout(240)
   d=p.evaluate(snap)
   if d['busy'] or k not in d['selected']:continue
   data=readtable(d,row[1])
   changed=before['tables']!=d['tables']
   if previous==d['tables'] and (data or time.monotonic()-wait>2) and (changed or same or time.monotonic()-wait>3):break
   previous=d['tables']
  check()
  if period and not changed and not same:raise ValueError("选期未变化，请检查时期")
  meta['selected']=d['selected']
  meta['notes']=d['text'].split("注:")[-1].split("国家统计局")[0].strip()[:1800] if "注:" in d['text'] else ''
  if k not in d['selected'] or d['busy']:meta['state']='未确认选中'
  elif not same and not changed:meta['state']='与前表相同待核'
  elif data:
   dates,names,values=data
   cells=[s for v in values for s in v]
   numbers=sum(bool(re.fullmatch(r'[-+]?\d+(?:\.\d+)?',v.replace(',',''))) for v in cells)
   meta.update(n=numbers,empty=cells.count(""),hash=hashdata(data))
   if not numbers:meta['state']='无数值'
   elif len(set(dates))!=len(dates) or any(('季度' in x)!=(row[1]=='季度') for x in dates):meta['state']='时期异常'
   else:meta['state']='读到数值'
  else:meta['state']='表型待核'
  if data:meta['data']=data
  if meta['state']!='读到数值':meta['sample']=str(d)[:600]
 except Halt:raise
 except Exception as e:
  meta['error']=str(e)[:210]
 meta['seconds']=round(time.time()-started,2)
 save(out,meta)
 return meta
def start():
 global p,b,blocked,last
 blocked=[];last=0
 base='https://data.stats.gov.cn/'
 try:
  with req.urlopen(base+'robots.txt',timeout=12) as r:
   rules=urllib.robotparser.RobotFileParser();rules.parse(r.read().decode().splitlines())
   if not all(rules.can_fetch('*',item[-1]) for item in leaves):raise Halt('规则限制')
 except urllib.error.HTTPError as e:
  if e.code!=404:raise
 b=pw.chromium.launch(channel=os.getenv("GL_CHANNEL") or None,headless=True)
 p=b.new_page(viewport={"width":1550,"height":1000},locale="zh-CN",service_workers="block")
 p.set_default_timeout(17000)
 p.context.route("**/*",lambda r:r.continue_() if r.request.url.startswith(base) else r.abort())
 p.on("response",lambda r:blocked.append(r.status) if r.status in (403,429) and r.request.resource_type in ('xhr','fetch','document') else None)
