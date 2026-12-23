"""观澜官方资料取数验证。唯一业务入口 collect；仅接隔离草稿库。"""
import hashlib, io, json, re, sqlite3, time, zipfile
import urllib.error as ue
import urllib.request as ur
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import openpyxl
from lxml import html

NBS = "https://www.stats.gov.cn/sj/zxfb/"
MOF = "https://gks.mof.gov.cn/tongjishuju/"
BJ = "https://tjj.beijing.gov.cn/"
UA = "Guanlan/0.2 (public statistics verification)"
LIMIT = 5 * 1024**2
REV = "trial-1"
def check(ok, reason):
    if not ok:
        raise ValueError(reason)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def clean(s):
    return re.sub(r"[\s\xad\u200b]", "", str(s))

def text(n):
    return clean(n.text_content())

def number(x):
    v = clean(x)
    check(re.fullmatch(r"-?\d+(\.\d+)?", v), "缺值或异常数字 " + v[:30])
    return Decimal(v)

def one(items, reason):
    values = set(items)
    check(len(values) == 1, reason)
    return values.pop()

def parse(b):
    doc = html.fromstring(b.decode("utf-8-sig"))
    check(not re.search("验证码|访问受限|captcha|access denied", text(doc)[:800], re.I), "需人工验证")
    return doc

def allow_rules(raw, url):
    s = raw.decode("utf-8-sig")
    check(re.search(r"(?im)^\s*user-agent\s*:", s) and "<html" not in s.lower(), "规则未核")
    parser = RobotFileParser()
    parser.parse(s.splitlines())
    check(parser.can_fetch(UA, url), "站点规则禁止")

class NoRedirect(ur.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

class Fetch:
    """单批、串行、无重试。提供 cache 时严格离线，不向网络补取。"""
    def __init__(self, cache=None, trial=False):
        self.cache, self.trial = cache, trial
        self.rules, self.requests = {}, []
        self.opener = ur.build_opener(NoRedirect())
        self.saved = {}
        self.last = 0

    def _get(self, url):
        check(len(self.requests) < 20, "本批请求上限")
        time.sleep(max(0, 1.5 - (time.monotonic() - self.last)))
        self.requests.append(url)
        self.last = time.monotonic()
        try:
            with self.opener.open(ur.Request(url, headers={"User-Agent": UA}), timeout=12) as f:
                check(f.status == 200 and f.url == url, "状态或跳转异常")
                raw = f.read(LIMIT + 1)
                check(0 < len(raw) <= LIMIT, "长度异常")
                check(not f.headers.get("Content-Length") or int(f.headers["Content-Length"]) == len(raw), "未下载完整")
                return raw
        except ue.HTTPError as e:
            if url.endswith("/robots.txt") and e.code == 404:
                return None
            raise

    def read(self, url, prefix):
        check(prefix in (NBS, MOF, BJ, PBC) and url.startswith(prefix) and
              re.fullmatch(r"[/A-Za-z0-9_.-]+", urlsplit(url).path) and
              ".." not in url and not any(c in url for c in "?#@"), "来源或路径未登记")
        if url not in self.saved:
            if self.cache is not None:
                raw, at = self.cache[url]
            else:
                check(self.trial and prefix in (NBS, BJ), "未开放联网验证")
                if prefix not in self.rules:
                    self.rules[prefix] = self._get(urljoin(prefix, "/robots.txt"))
                if self.rules[prefix] is not None:
                    allow_rules(self.rules[prefix], url)
                at = datetime.now(timezone.utc).isoformat()
                raw = self._get(url)
            check(raw and len(raw) <= LIMIT, "原件异常")
            self.saved[url] = (raw, at)
        return self.saved[url][0]

def find(doc, base, pattern, suffix=False):
    links = (urljoin(base, a.get("href")) for a in doc.xpath("//a[@href]")
             if re.fullmatch(pattern, a.get("href") if suffix else text(a)))
    return one(links, "未找到唯一匹配的官方链接")

def sheet(raw,regional=False):
    check(raw.startswith(b"PK\x03\x04"), "未收到 Excel")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        check(len(z.infolist()) < 100 and sum(i.file_size for i in z.infolist()) < 4_000_000
              and "xl/workbook.xml" in z.namelist() and not any(i.lower().endswith(".bin") and not (regional and i=="xl/printerSettings/printerSettings1.bin") for i in z.namelist()), "异常工作簿")
    w = openpyxl.load_workbook(io.BytesIO(raw), data_only=False, keep_links=False)
    if regional:
        check(w.sheetnames == ["2026年一季度地区社会融资规模增量","地区公布表式"], "工作表名称变化")
        return w.worksheets[0]
    check(len(w.worksheets) == 1, "工作表改变")
    return w.active

def grid(tab):
    return [[text(c) for c in r.xpath("./td|./th")] for r in tab.xpath(".//tr")]

def cpi(doc, raw, year, month):
    s = sheet(raw)
    check((s.max_row, s.max_column) == (50, 4) and clean(s["A1"].value) ==
          f"{year}年{month}月份居民消费价格主要数据", "CPI 报告期或版式改变")
    header = ["", "环比涨跌幅（%）", "同比涨跌幅（%）", f"1—{month}月同比涨跌幅（%）"]
    check([clean(str(s[x+"2"].value)+str(s[x+"3"].value)) for x in "BCD"] == header[1:], "Excel 表头改变")
    tables = [grid(t) for t in doc.xpath("//table")]
    check(tables and all(len(t) == 48 and t[0] == header for t in tables), "网页表头或行数改变")
    seen = set()
    for i in range(4,51):
        label = clean(s.cell(i, 1).value)
        check(label and label not in seen and all(len(t[i-3]) == 4 and t[i-3][0] == label for t in tables),
              f"分类不一致 A{i}")
        seen.add(label)
        if i == 12:
            check(label == "按类别分" and all(s[x+"12"].value is None for x in "BCD")
                  and all(t[i-3][1:] == [""]*3 for t in tables), "分隔行改变")
            continue
        for j, kind in enumerate(("环比", "同比", "年初至今平均同比"),1):
            cell = s.cell(i, j+1)
            val = number(cell.value)
            check(all(number(t[i-3][j]) == val for t in tables), "网页与原表不符 " + cell.coordinate)
            if i == 4 and j == 2:
                rates = re.findall(fr"{year}年{month}月份，全国居民消费价格同比(上涨|下降)([\d.]+)%", text(doc))
                check(rates and all(number(n) * (1 if d == "上涨" else -1) == val for d,n in rates), "正文同比不符")
            yield "全国", label, kind, "%", val, f"{s.title}!{cell.coordinate} / 网页表第{i-2}行第{j+1}列"

def article(doc, family, period):
    fiscal = family == "budget"
    keys = (["全国一般公共预算收入","全国一般公共预算支出","全国税收收入","非税收入",
             "中央一般公共预算收入","地方一般公共预算本级收入","中央一般公共预算本级支出","地方一般公共预算支出"]
            if fiscal else ["社会消费品零售总额"])
    totals = []
    for k in keys:
        hits = []
        for i,p in enumerate(doc.xpath("//p"),1):
            s = text(p)
            if not s.startswith(period + "，"):
                continue
            for a,d,r in re.findall(k+r"(\d+)亿元，同比(增长|下降)(\d+(?:\.\d+)?)%", s):
                hits.append((number(a), number(r) * (1 if d=="增长" else -1), i))
        a,r = one((v[:2] for v in hits), "缺失或歧义 " + k)
        totals.append(a)
        loc = f"p[{hits[0][2]}] {k}"
        for kind,u,v in [("累计","亿元",a),("累计同比","%",r)]:
            yield "全国" if fiscal else "北京", k, kind, u, v, loc
    if fiscal:
        a,b,c,d,e,f,g,h = totals
        check(a == c+d == e+f and b == g+h, "财政分项与总额不符")

def housing(doc, year, month):
    for i, name in enumerate(("新建商品住宅销售价格指数","二手住宅销售价格指数"),1):
        label = f"表{i}：{year}年{month}月70个大中城市{name}"
        tabs = [grid(p.xpath("following::table[1]")[0]) for p in doc.xpath("//p") if text(p) == label]
        check(tabs and all(t == tabs[0] for t in tabs), "房价表缺失或重复内容冲突 " + label)
        t = tabs[0]
        check(len(t) == 37 and t[0] == ["城市","环比","同比",f"1-{month}月平均"]*2 and
              t[1] == ["上月=100","上年同月=100","上年同期=100"]*2, "房价表头变化")
        cities = set()
        for row, cells in enumerate(t[2:],3):
            check(len(cells)==8, "城市列变化")
            for offset in (0,4):
                city = cells[offset]
                check(city and city not in cities, "城市缺失或重复")
                cities.add(city)
                for j in range(1,4):
                    # 两个城市各占四列，城市标题跨行，第二行只有两组三列基期。
                    yield city,name,t[0][offset+j],t[1][j-1],number(cells[offset+j]),f"表{i} 第{row}行第{offset+j+1}列"
        if i == 1:
            new = cities
        else:
            check(cities == new, "两表城市不一致")


PBC = "https://www.pbc.gov.cn/diaochatongjisi/116219/116225/2026051115390846961/"

families={
 "cpi":(NBS,"国家统计局","居民消费价格主要数据 · Excel 与正文",r"(\d{4})年(\d{1,2})月份居民消费价格同比"),
 "housing":(NBS,"国家统计局","70 城住宅价格 · 网页表",r"(\d{4})年(\d{1,2})月份?70个大中城市商品住宅销售价格变动情况"),
 "retail":(BJ,"北京市统计局","北京消费市场 · 正文",r"(\d{4})年(1[—\-至－–~～]\d{1,2}月|前三季度|上半年|全年)北京消费市场运行情况")
}
entries=[['官方发布','月度',org,desc,org+' / '+desc,'末级',key,'',prefix] for key,(prefix,org,desc,rx) in families.items()]
def discover(key,client):
    prefix,org,desc,rx=families[key]
    hits=[]
    for i in range(1 if key=='retail' else 4):
        home=prefix+('index_'+str(i)+'.html' if i else '')
        root=parse(client.read(home,prefix))
        for a in root.xpath('//a[@href]'):
            match=re.search(rx,clean(a.get('title',''))+' '+text(a))
            if not match:continue
            year=int(match[1]);label=match[2]
            month={'前三季度':9,'上半年':6,'全年':12}.get(label)
            if not month:month=int(re.findall(r'\d+',label)[-1])
            if 1<=month<=12:hits.append((year,month,urljoin(home,a.get('href')),label))
        if hits:break
    check(hits,'在近期发布目录未找到匹配标题，请核对官网')
    year,month,url,period=max(hits)
    doc=parse(client.read(url,prefix))
    link=''
    if key=='retail':
        vals=list(article(doc,key,period))
    elif key=='housing':vals=list(housing(doc,year,month))
    else:
        link=one((urljoin(url,a.get('href')) for a in doc.xpath('//a[@href]') if a.get('href').lower().endswith('.xlsx')),'未找到唯一 Excel 附件')
        vals=list(cpi(doc,client.read(link,prefix),year,month))
    check(len(vals)==dict(cpi=138,housing=420,retail=2)[key],'发布内容条数变化')
    names=[f'{place} · {name} · {kind} ({unit})' for place,name,kind,unit,v,pos in vals]
    return dict(state='读到数值',url=url,notes=url+' '+link,data=[[f'{year}年{month}月'],names,[[str(v)] for *_,v,pos in vals]],positions=[v[-1] for v in vals])
def evidence(client,meta):
    f=io.BytesIO()
    with zipfile.ZipFile(f,'w',zipfile.ZIP_DEFLATED) as z:
        trace=[]
        for i,(url,(b,at)) in enumerate(client.saved.items()):
            name=str(i)+('.xlsx' if url.endswith('.xlsx') else '.html')
            z.writestr(name,b)
            trace.append([name,url,at,sha(b)])
        z.writestr('manifest.json',json.dumps([trace,meta],ensure_ascii=False))
    return f.getvalue()
