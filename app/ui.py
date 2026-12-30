"""Server-rendered pages. Fonts are bundled, nothing loads from a CDN, so pages open fast after a cold start."""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime
from typing import Any

from app.judge import FACTORS, build_evidence
from app.signals import SIGNAL_IDS
from app.signals.base import is_informative

SOURCES = {"homepage": "Homepage", "careers": "Careers page", "knowledge": "Wikipedia and Wikidata",
           "policy": "Terms and privacy policy", "hn": "Hacker News", "github": "GitHub"}
SOURCE_BY_ID = {SIGNAL_IDS[k]: v for k, v in SOURCES.items()}
FIT_RANK = {"strong": 0, "moderate": 1, "weak": 2, "unknown": 3}
# data type -> (short name, css class, icon path)
VERTICALS = {
    "enterprise code": ("Code", "code", "M8 7l-5 5 5 5M16 7l5 5-5 5"),
    "operational records": ("Company ops", "ops", "M4 5h16v14H4zM4 10h16M10 10v9"),
    "clinical archive": ("Medical", "med", "M3 12h4l3-7 4 14 3-7h4"),
    "recorded audio": ("Audio", "aud", "M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"),
    "finance and legal documents": ("Finance and legal", "fin", "M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6zM9 12l2 2 4-4"),
}
NO_VERTICAL = ("No licensable data", "none", "M5 12h14")

CSS = """
@font-face{font-family:Inter;src:url(/static/inter.woff2) format("woff2");font-weight:100 900;font-display:swap}
@font-face{font-family:Plex;src:url(/static/plex-mono.woff2) format("woff2");font-display:swap}
@view-transition{navigation:auto}
:root{color-scheme:dark;--s1:#0a0a0d;--s2:#141417;--s3:#1d1d22;--line:rgba(255,255,255,.13);--ink:#fff;--soft:#a9a9b4;
--blue:#5ea2ff;--strong:#3ddc97;--moderate:#f2b34b;--weak:#ff7a72;--unknown:#9a9aa6;
--code:#5ea2ff;--ops:#86b6ff;--med:#ff7a72;--aud:#a78bff;--fin:#3ddc97;--none:#9a9aa6;
--mono:Plex,ui-monospace,Menlo,Consolas,monospace;--ease:cubic-bezier(.16,1,.3,1)}
@media(color-gamut:p3){:root{--blue:color(display-p3 .36 .63 1);--strong:color(display-p3 .3 .88 .58);--weak:color(display-p3 1 .46 .42);
--aud:color(display-p3 .65 .53 1);--moderate:color(display-p3 .97 .7 .27);--code:var(--blue);--med:var(--weak);--fin:var(--strong)}}
*{box-sizing:border-box}html{background:#000}body{margin:0;color:var(--ink);font:16px/1.55 Inter,"Segoe UI",system-ui,sans-serif;
-webkit-font-smoothing:antialiased;overflow-x:hidden}
body:before{content:"";position:absolute;inset:0 0 auto;height:760px;z-index:-1;
background:linear-gradient(var(--line) 1px,transparent 1px) 0 0/72px 72px,linear-gradient(90deg,var(--line) 1px,transparent 1px) 50% 0/72px 72px;
opacity:.55;mask-image:radial-gradient(80% 90% at 50% 0,#000 10%,transparent 78%)}
a{color:inherit;text-decoration-color:rgba(255,255,255,.35);text-underline-offset:4px;text-decoration-thickness:1px}a:hover{text-decoration-color:currentColor}
:focus-visible{outline:2px solid var(--blue);outline-offset:3px;border-radius:6px}
.wrap{max-width:1240px;margin:0 auto;padding:0 32px 80px}
nav{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:20px 0;view-transition-name:nav}
nav b{font-size:17px;letter-spacing:-.02em;font-weight:680}nav b a{text-decoration:none}
nav div{display:flex;gap:4px;padding:5px;border:1px solid var(--line);border-radius:99px;background:rgba(20,20,23,.8)}
nav div a{padding:8px 16px;border-radius:99px;text-decoration:none;font-size:14px;font-weight:550}nav div a:hover,nav a.on{background:#2a2a2f}
h1{font-size:clamp(38px,6vw,76px);line-height:1.02;letter-spacing:-.045em;font-weight:680;margin:0;text-wrap:balance}
h2{font-size:clamp(24px,2.6vw,34px);line-height:1.15;letter-spacing:-.03em;font-weight:650;margin:88px 0 24px}
h3{font-size:17px;letter-spacing:-.012em;font-weight:620;margin:0 0 18px}p{margin:0}
.soft{color:var(--soft)}.small{font-size:14px}.mono{font-family:var(--mono);font-size:13.5px}
.lead{font-size:19px;color:#d3d3db;margin-top:24px;max-width:46ch}
.card{background:linear-gradient(180deg,#111115,var(--s1));border:1px solid var(--line);border-radius:20px;padding:28px}
.hero{padding:76px 0 0}
form{display:grid;grid-template-columns:1.1fr 1fr auto;margin-top:36px;max-width:820px;background:#0e0e12;border:1px solid rgba(255,255,255,.24);
border-radius:18px;padding:7px;transition:border-color .2s,box-shadow .3s}form:focus-within{border-color:var(--blue);box-shadow:0 0 0 4px rgba(94,162,255,.16),0 0 70px rgba(94,162,255,.2)}
form div{padding:7px 16px}form div+div{border-left:1px solid var(--line)}label{display:block;font-size:13px;color:var(--soft)}
input{width:100%;font:500 17px/1.4 Inter,sans-serif;color:#fff;background:none;border:0;outline:0;padding:1px 0}
button{font:600 15px Inter,sans-serif;cursor:pointer}form button{background:#fff;color:#000;border:0;border-radius:12px;padding:0 24px;min-height:52px}
form button:hover{background:#dfe9ff}form button:disabled{opacity:.6;cursor:wait}#msg{color:var(--weak);min-height:24px;margin-top:12px}
.window{border:1px solid var(--line);border-radius:20px;background:#050507;overflow:hidden;position:relative}
.bar{display:flex;align-items:center;gap:14px;padding:15px 24px;background:var(--s2);border-bottom:1px solid var(--line);font-size:14px}
.bar b{font-weight:600;font-size:16px}.bar button{margin-left:auto;background:none;border:1px solid var(--line);color:#fff;border-radius:99px;padding:6px 14px;font-size:13px}
.bar button:hover{border-color:#fff}
.xray{position:relative;padding:10px 0;min-height:372px}.xray .beam{position:absolute;left:0;right:0;height:120px;top:-120px;pointer-events:none;
background:linear-gradient(transparent,rgba(94,162,255,.2));opacity:0}
.xray .beam:after{content:"";position:absolute;inset:auto 0 0;height:2px;background:linear-gradient(90deg,transparent,var(--blue) 8%,#dbe9ff 50%,var(--blue) 92%,transparent);box-shadow:0 0 26px 3px rgba(94,162,255,.75)}
.xray.go .beam{animation:beam var(--t) linear both}
.xc{display:grid;grid-template-columns:28px minmax(0,1fr) minmax(0,310px);gap:20px;padding:17px 28px;align-items:start}
.xc .t{font-size:19px;line-height:1.4;letter-spacing:-.012em;color:#8d8d98}.xc .t span{position:relative}
.xc .m{font-family:var(--mono);font-size:13.5px;color:var(--soft);opacity:0;padding-top:4px;overflow-wrap:anywhere}
.xc svg{width:22px;height:22px;margin-top:3px;fill:none;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round;opacity:0}
.xray.go .xc svg,.xray.go .xc .m{animation:pop .5s var(--ease) var(--d) both}.xray.go .ok .t{animation:lit .5s ease var(--d) both}
.xc.ok svg{stroke:var(--strong)}.xc.no svg{stroke:var(--weak)}.xc.no .m{color:var(--weak)}
.bardown{background:linear-gradient(#e9e9ee,#e9e9ee) no-repeat 0 50%/0 100%;border-radius:3px;padding:1px 4px;box-decoration-break:clone;-webkit-box-decoration-break:clone}
.xray.go .no .bardown{animation:redact .65s var(--ease) var(--d) both}
.still .xc svg,.still .xc .m{opacity:1}.still .ok .t{color:#fff}.still .bardown,.redact{background:#e9e9ee;color:#e9e9ee}
.redact{border-radius:3px;padding:1px 4px;box-decoration-break:clone;-webkit-box-decoration-break:clone;cursor:help;transition:color .2s}.redact:hover,.redact:focus{color:#000}
@keyframes beam{0%{top:-120px;opacity:0}6%{opacity:1}94%{opacity:1}100%{top:100%;opacity:0}}
@keyframes pop{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}@keyframes lit{to{color:#fff}}
@keyframes redact{to{background-size:100% 100%;color:#e9e9ee}}
.verts{display:grid;grid-template-columns:repeat(5,1fr);border:1px solid var(--line);border-radius:20px;overflow:hidden;background:var(--s1)}
.v{text-align:left;color:#fff;background:none;border:0;border-left:1px solid var(--line);padding:22px;transition:background .2s;position:relative}.v:first-child{border:0}
.v:hover,.v.on{background:var(--s2)}.v.on:after{content:"";position:absolute;inset:auto 0 0;height:2px;background:var(--c)}
.v b{display:block;font-size:16px;margin-top:16px;font-weight:620}.v span{font-weight:450;font-size:14px;color:var(--soft)}
.ic{width:44px;height:44px;border-radius:12px;display:grid;place-items:center;flex:none;border:1px solid color-mix(in srgb,var(--c) 45%,transparent);
background:color-mix(in srgb,var(--c) 13%,transparent)}.ic svg{width:21px;height:21px;fill:none;stroke:var(--c);stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.code{--c:var(--code)}.ops{--c:var(--ops)}.med{--c:var(--med)}.aud{--c:var(--aud)}.fin{--c:var(--fin)}.none{--c:var(--none)}
.strong{--f:var(--strong)}.moderate{--f:var(--moderate)}.weak{--f:var(--weak)}.unknown{--f:var(--unknown)}
.rows{border:1px solid var(--line);border-radius:20px;overflow:hidden;background:var(--s1);margin-top:14px}
.row{display:grid;grid-template-columns:44px 230px 116px minmax(0,1fr);gap:24px;padding:26px 28px;border-top:1px solid var(--line);text-decoration:none;
align-items:start;transition:background .2s}.row:first-child{border:0}.row:hover{background:var(--s2)}.row[hidden]{display:none}
.row .n{font-size:20px;font-weight:640;letter-spacing:-.022em;line-height:1.25;overflow-wrap:anywhere}.q{font-size:18px;line-height:1.42;letter-spacing:-.012em;font-weight:550}
.fit{color:var(--f);font-weight:640}.track{height:4px;border-radius:4px;background:#2a2a30;margin:9px 0 7px;overflow:hidden}
.track i{display:block;height:100%;background:var(--f);border-radius:4px;transform-origin:left;animation:grow 1s var(--ease) both}@keyframes grow{from{transform:scaleX(0)}}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.feed{font-family:var(--mono);font-size:13.5px;line-height:1.9;padding:16px 24px;min-height:300px}
.feed div{display:grid;grid-template-columns:minmax(0,1fr) 88px minmax(0,1.1fr);gap:14px}.feed div>*{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.feed .no{color:var(--moderate)}.feed .d{color:var(--soft)}.dot{width:9px;height:9px;border-radius:50%;background:#54545e}
.dot.on{background:var(--blue);animation:ping 1.6s infinite}@keyframes ping{0%{box-shadow:0 0 0 0 rgba(94,162,255,.6)}80%,100%{box-shadow:0 0 0 11px rgba(94,162,255,0)}}
table{width:100%;border-collapse:collapse;font-size:15px}th{font-weight:500;color:var(--soft);text-align:left;font-size:14px}
th,td{padding:12px 16px 12px 0;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border:0}.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.co{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:56px;align-items:center;padding:56px 0 44px}
.dial{position:relative;width:260px;margin:auto}.dial svg{width:100%;display:block;overflow:visible}.dial circle{fill:none;stroke-width:12;transform:rotate(-90deg);transform-origin:center}
.dial .bg{stroke:#212127}.dial .ghost{stroke:#4b4b55}.dial .val{stroke:var(--f);stroke-linecap:round;filter:drop-shadow(0 0 13px color-mix(in srgb,var(--f) 60%,transparent));animation:dial 1.4s var(--ease) both}
@keyframes dial{from{stroke-dasharray:0 1}}.dial div{position:absolute;inset:0;display:grid;place-content:center;text-align:center}
.dial b{font-size:52px;letter-spacing:-.05em;line-height:1;font-weight:680;font-variant-numeric:tabular-nums}
.big{font-size:clamp(24px,3vw,38px);line-height:1.22;letter-spacing:-.03em;font-weight:620;text-wrap:balance}
.ask{border-color:color-mix(in srgb,var(--blue) 45%,transparent);background:radial-gradient(90% 160% at 0 0,rgba(94,162,255,.15),transparent 60%),var(--s1);padding:36px}
.scores{display:grid;grid-template-columns:repeat(5,1fr);gap:22px;margin-top:34px}.seg{display:grid;grid-template-columns:repeat(5,1fr);gap:4px;margin-top:9px}
.seg i{height:6px;border-radius:3px;background:#2c2c33}.seg i.on{background:#fff}.low .seg i.on{background:var(--moderate)}
.claims{list-style:none;margin:0;padding:0;display:grid;gap:26px}.claims .c{font-size:17px;line-height:1.45;font-weight:530}
.src{font-family:var(--mono);font-size:13.5px;line-height:1.7;color:#8f8f9b;border-left:2px solid var(--line);padding:2px 0 2px 16px;margin:11px 0 9px;overflow-wrap:anywhere}
mark{background:rgba(94,162,255,.2);color:#fff;box-shadow:0 0 0 2px rgba(94,162,255,.2);border-radius:2px;animation:mark 1s ease .5s both}
@keyframes mark{from{background:transparent;box-shadow:none;color:inherit}}ul.plain{margin:0;padding-left:20px;display:grid;gap:9px}
details summary{cursor:pointer;color:var(--soft)}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.6 var(--mono);color:#c5c5ce;margin:12px 0 0}
.steps{list-style:none;margin:0;padding:0}.steps li{display:grid;grid-template-columns:26px minmax(0,1fr) minmax(0,auto);gap:18px;padding:0 0 25px;position:relative}
.steps li:before{content:"";position:absolute;left:12px;top:24px;bottom:-2px;width:2px;background:#26262c}.steps li:last-child:before{display:none}
.steps li.yes:before{background:var(--blue)}.steps .k{width:26px;height:26px;border-radius:50%;border:2px solid #34343c;background:#000;display:grid;place-items:center;font-size:13px;z-index:1}
.steps .yes .k{background:var(--blue);border-color:var(--blue);color:#000;font-weight:700}.steps .skip .k{border-color:var(--moderate);color:var(--moderate)}
.steps .now .k{border-color:var(--blue);animation:ping 1.4s infinite}.steps .wait{color:#80808b}.steps .d{text-align:right;color:var(--soft);font-size:14px;max-width:34ch}
footer{margin-top:88px;padding-top:26px;border-top:1px solid var(--line);color:var(--soft);font-size:14px}
@media(max-width:900px){.wrap{padding:0 18px 56px}h2{margin-top:60px}.hero{padding-top:36px}form{grid-template-columns:1fr}form div+div{border-left:0;border-top:1px solid var(--line)}
.verts{grid-template-columns:1fr 1fr}.v{border-left:0;border-top:1px solid var(--line);padding:18px}.row{grid-template-columns:44px minmax(0,1fr);gap:16px;padding:22px 18px}
.row>:nth-child(n+3){grid-column:2}.two,.co{grid-template-columns:minmax(0,1fr)}.co{gap:36px;padding:32px 0}.scores{grid-template-columns:1fr 1fr}
.xc{grid-template-columns:24px minmax(0,1fr);padding:15px 18px;gap:6px 14px}.xc .m{grid-column:2}.xc .t{font-size:17px}.card,.ask{padding:22px 18px}.scroll{overflow-x:auto}
nav{flex-wrap:wrap}nav div a{padding:8px 13px}.bar{padding:13px 18px}.feed{padding:14px 18px}.steps .d{grid-column:2;text-align:left}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}}
@media print{:root{color-scheme:light;--ink:#000;--soft:#444;--line:#ccc}html,.rows,.card{background:#fff}body{color:#000}body:before,nav,footer{display:none}}
"""

CHECK, CROSS = "M5 12.5l4.5 4.5L19 7.5", "M6 6l12 12M18 6L6 18"


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def svg(path: str) -> str:
    return f"<svg viewBox='0 0 24 24' aria-hidden='true'><path d='{path}'/></svg>"


def link(url: str | None, text: str) -> str:
    """Only http(s) links: the URL may come from a page we scraped."""
    ok = (url or "").startswith(("http://", "https://"))
    return f"<a href='{e(url)}' target='_blank' rel='noopener noreferrer'>{e(text)}</a>" if ok else e(text)


def ago(ts: datetime | None) -> str:
    if not ts:
        return "never"
    s = int((datetime.now(UTC) - (ts if ts.tzinfo else ts.replace(tzinfo=UTC))).total_seconds())
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if s >= n:
            return f"{s // n} {unit}{'s' if s // n > 1 else ''} ago"
    return "just now"


def site(c: dict) -> str:
    return re.sub(r"^https?://(www\.)?", "", c.get("website") or "no website found")


def vertical(c: dict) -> tuple[str, str, str]:
    return VERTICALS.get(c.get("data_type") or "", NO_VERTICAL)


def icon(c: dict) -> str:
    return f"<span class='ic {vertical(c)[1]}'>{svg(vertical(c)[2])}</span>"


def meter(c: dict) -> str:
    n = c.get("confidence") or 0
    return (f"<div class='{e(c['fit'])}'><div class='fit'>{e(c['fit']).capitalize()}</div>"
            f"<div class='track'><i style='width:{n * 100:.0f}%'></i></div><div class='small soft num'>{n:.2f} confidence</div></div>")


def in_context(text: str, quote: str, around: int = 90) -> str:
    """The quote where it stands in the saved text, so a reader sees it was not cut out of its meaning."""
    words = re.findall(r"\w+", quote.split("...")[0].split("…")[0])
    m = re.search(r"\W+".join(map(re.escape, words)), text, re.I) if words else None
    if not m:
        return f"<mark>{e(quote)}</mark>"
    # Stay inside the saved field the quote came from, and drop the field's name unless it is part of the quote.
    lo, hi = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
    hi = len(text) if hi < 0 else hi
    if (key := re.match(r"\w+: ", text[lo:m.start()])) is not None:
        lo += key.end()
    a, b = max(lo, m.start() - around), min(hi, m.end() + around)
    before = text[a:m.start()].split(" ", 1)[-1] if a > lo else text[a:m.start()]
    after = text[m.end():b].rsplit(" ", 1)[0] if b < hi else text[m.end():b]
    return f"{'… ' if a > lo else ''}{e(before)}<mark>{e(m.group(0))}</mark>{e(after)}{' …' if b < hi else ''}"


def page(title: str, body: str, script: str = "", here: str = "") -> str:
    tabs = "".join(f"<a href='{u}'{' class=on aria-current=page' if u == here else ''}>{t}</a>"
                   for u, t in (("/", "Prospects"), ("/brief", "Call list"), ("/docs", "API")))
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<link rel='icon' href='data:,'><link rel='preload' href='/static/inter.woff2' as='font' type='font/woff2' crossorigin>"
            f"<title>{e(title)}</title><style>{CSS}</style></head><body><div class='wrap'><nav><b><a href='/'>Data-partner agent</a></b><div>{tabs}</div></nav>"
            f"<main>{body}</main><footer>Built by Om Ji Kesharwani for the LH2 AI Labs automation intern task. Not an official LH2 product. "
            f"Public pages only, no logins.</footer></div>{f'<script>{script}</script>' if script else ''}</body></html>")


def ranked(comps: list[dict]) -> list[dict]:
    return sorted(comps, key=lambda c: (FIT_RANK.get(c["fit"], 9), -(c["confidence"] or 0)))


# Shown only until the first real verdict exists, and labelled as an example.
EXAMPLE = [{"name": "Example: an invented lab chain", "claims": [
    {"t": "It runs its own labs, so it created the records itself", "q": "we run 28 pathology labs of our own", "s": "Homepage", "ok": True},
    {"t": "The archive goes back to 2014", "q": "every report since 2014", "s": "Homepage", "ok": True},
    {"t": "It holds 12 million patient records", "q": "quote is not in the source", "s": "Homepage", "ok": False},
    {"t": "It is hiring people to work on radiology data", "q": "Radiology Data Associate", "s": "Careers page", "ok": True}]}]


def xray_data(comps: list[dict]) -> list[dict]:
    out = []
    for c in comps:
        good = [{"t": x["claim"], "q": x.get("quote", ""), "s": SOURCE_BY_ID.get(x["signal"], x["signal"]), "ok": True}
                for x in (c.get("evidence") or []) + (c.get("counter_evidence") or [])]
        bad = [{"t": x["claim"], "q": plain_reason(x["reason"]), "s": "", "ok": False} for x in c.get("rejected") or []]
        if len(good) + len(bad) >= 2:
            claims = good[:5 - min(2, len(bad))]
            for i, b in enumerate(bad[:2]):
                claims.insert(1 + 2 * i, b)
            out.append({"name": c["name"], "claims": claims, "bad": len(bad)})
    out.sort(key=lambda x: -min(1, x["bad"]))  # stable: companies where something was refused come first
    return out[:6] or EXAMPLE


def plain_reason(text: str) -> str:
    names = {"S1": "the homepage", "S2": "the careers page", "S3": "Wikipedia or Wikidata", "S4": "the terms or privacy policy", "S5": "Hacker News", "S6": "GitHub"}
    for sid, name in names.items():
        text = text.replace(sid, name)
    return text


HOME_JS = """
const f=document.getElementById('f'),m=document.getElementById('msg'),b=f.querySelector('button');
f.onsubmit=async ev=>{ev.preventDefault();b.disabled=true;b.textContent='Adding…';m.textContent='';
try{const r=await fetch('/api/submit',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({company:f.company.value,website:f.website.value})});const j=await r.json();
if(!r.ok)throw new Error(typeof j.detail==='string'?j.detail:'Check the company name and website.');location.href=j.key?'/company/'+encodeURIComponent(j.key):'/track/'+j.row_id}
catch(x){m.textContent=x.message;b.disabled=false;b.textContent='Check company'}};
addEventListener('pageshow',()=>{b.disabled=false;b.textContent='Check company'});
const el=(t,c,x)=>{const n=document.createElement(t);if(c)n.className=c;if(x!=null)n.textContent=x;return n};
const box=document.getElementById('x'),name=document.getElementById('xn'),pb=document.getElementById('xp'),calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
let i=0,paused=calm,timer;
function draw(){const d=DATA[i%DATA.length],T=d.claims.length*.62+.9;name.textContent=d.name;box.className='xray';box.style.setProperty('--t',T+'s');
const rows=d.claims.map((c,k)=>{const r=el('div','xc '+(c.ok?'ok':'no'));r.style.setProperty('--d',(.45+(k+.5)/d.claims.length*(T-.7))+'s');
const s=document.createElementNS('http://www.w3.org/2000/svg','svg');s.setAttribute('viewBox','0 0 24 24');s.setAttribute('role','img');s.setAttribute('aria-label',c.ok?'Kept':'Refused');
const p=document.createElementNS(s.namespaceURI,'path');p.setAttribute('d',c.ok?'CHECK':'CROSS');s.append(p);
const t=el('div','t');t.append(el('span',c.ok?'':'bardown',c.t));r.append(s,t,el('div','m',c.ok?'“'+c.q+'” '+c.s:'Refused: '+c.q));return r});
box.replaceChildren(el('div','beam'),...rows);void box.offsetWidth;box.classList.add(calm?'still':'go');clearTimeout(timer);
if(!paused&&DATA.length>0)timer=setTimeout(()=>{i++;draw()},(T+4.5)*1000)}
pb.textContent=paused?'Next':'Pause';
pb.onclick=()=>{if(calm){i++;return draw()}paused=!paused;pb.textContent=paused?'Play':'Pause';if(paused)clearTimeout(timer);else{i++;draw()}};
new IntersectionObserver((s,o)=>{if(s[0].isIntersecting){o.disconnect();draw()}},{threshold:.25}).observe(box);
const vs=[...document.querySelectorAll('.v')],rs=[...document.querySelectorAll('.row')],none=document.getElementById('nr');
vs.forEach(v=>v.onclick=()=>{const on=!v.classList.contains('on');vs.forEach(x=>{x.classList.toggle('on',x===v&&on);x.setAttribute('aria-pressed',x===v&&on)});
let n=0;rs.forEach(r=>{r.hidden=on&&r.dataset.v!==v.dataset.v;n+=!r.hidden});none.hidden=n>0||!rs.length});
const log=document.getElementById('log'),dot=document.getElementById('dot'),st=document.getElementById('state');
async function live(){if(document.hidden)return;try{const j=await(await fetch('/api/live')).json();dot.classList.toggle('on',j.running);st.textContent=j.running?'Working now':'Idle';
if(j.events.length)log.replaceChildren(...j.events.map(x=>{const d=el('div',x.ok?'':'no');d.append(el('span','',x.company),el('span','',x.stage),el('span','d',x.detail||''));return d}))}catch(_){}}
live();setInterval(live,4000);
"""


def dashboard(comps: list[dict], runs: list[dict]) -> str:
    comps = ranked(comps)
    kept = sum(len(c.get("evidence") or []) + len(c.get("counter_evidence") or []) for c in comps)
    refused = sum(len(c.get("rejected") or []) for c in comps)
    verts = ""
    for key, (label, cls, path) in VERTICALS.items():
        mine = [c for c in comps if c.get("data_type") == key]
        strong = sum(c["fit"] == "strong" for c in mine)
        verts += (f"<button class='v {cls}' data-v='{cls}' aria-pressed='false'><span class='ic'>{svg(path)}</span><b>{label}</b>"
                  f"<span>{f'{len(mine)} found, {strong} strong' if mine else 'none found yet'}</span></button>")
    rows = "".join(
        f"<a class='row' data-v='{vertical(c)[1]}' href='/company/{e(c['key'])}'>{icon(c)}<div><div class='n'>{e(c['name'])}</div>"
        f"<div class='small soft'>{e(vertical(c)[0])}</div></div>{meter(c)}<div><div class='q'>{e(c['follow_up_question'])}</div>"
        f"<p class='soft' style='margin-top:9px'>{e(c['summary'])}</p></div></a>" for c in comps
    ) or "<div class='card soft' style='border:0'>No companies yet. Add one above, or type a name into the Google Sheet.</div>"
    run_rows = "".join(
        f"<tr><td><a href='/api/runs/{r['id']}'>Run {r['id']}</a></td><td>{e(r['trigger']).replace('_', ' ')}</td><td>{e(r['status'])}</td>"
        f"<td class='num'>{r['succeeded'] or 0} of {r['processed'] or 0}</td><td class='num soft'>{r['llm_tokens'] or 0:,}</td><td class='num soft'>{ago(r['started_at'])}</td></tr>"
        for r in runs) or "<tr><td colspan=6 class='soft'>No runs yet.</td></tr>"
    tally = f"So far it has checked {kept + refused} claims and refused {refused}." if kept + refused else ""
    data = json.dumps(xray_data(comps), ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "").replace("\u2029", "")
    body = f"""<section class='hero'><h1>Find the companies whose data LH2 can license</h1>
<p class='lead'>Name a company. The agent reads its public evidence, decides if it owns private data worth licensing, and gives you the first question to ask.</p>
<form id='f'><div><label for='c'>Company</label><input id='c' name='company' required maxlength='80' autocomplete='off'></div>
<div><label for='w'>Website, if you have it</label><input id='w' name='website' maxlength='200' autocomplete='off'></div><button>Check company</button></form>
<div id='msg' role='alert'></div><p class='small soft'>A real browser starts on a fresh machine, so allow a few minutes. You can watch every step.</p></section>
<h2>The model has to prove every claim</h2>
<div class='window'><div class='bar'><span class='soft'>Checking</span><b id='xn'></b><button id='xp'>Pause</button></div><div id='x' class='xray'></div></div>
<p class='soft' style='margin-top:18px;max-width:70ch'>Each claim needs an exact quote, and code looks for that quote in the saved page. If it is not there, the claim is covered up and does not count. {tally}</p>
<h2>Prospects, best first</h2><div class='verts'>{verts}</div><div class='rows'>{rows}<div id='nr' class='card soft' style='border:0' hidden>None in this vertical yet. That is a gap to fill.</div></div>
<h2>The machine</h2><div class='two'><div class='window'><div class='bar'><span id='dot' class='dot'></span><b id='state'>Idle</b></div><div id='log' class='feed soft'>Nothing has run yet.</div></div>
<div class='card scroll'><h3>Recent runs</h3><table><tr><th>Run</th><th>Started by</th><th>Status</th><th>Judged</th><th>Tokens</th><th>When</th></tr>{run_rows}</table></div></div>"""
    script = f"const DATA={data};" + HOME_JS.replace("CHECK", CHECK).replace("CROSS", CROSS)
    return page("Data-partner agent", body, script, "/")


TRACK_JS = """
const id=document.querySelector('[data-id]').dataset.id,ol=document.getElementById('steps'),head=document.getElementById('head'),note=document.getElementById('note');
const S=[['queued','Added to the Google Sheet'],['started','Machine and browser are up'],['knowledge','Wikipedia and Wikidata'],['homepage','Homepage, in a real browser'],
['hn','Hacker News'],['github','GitHub'],['careers','Careers page, in a real browser'],['policy','Terms and privacy policy'],['stored','Everything saved to Postgres'],
['judging','The model reads the evidence'],['checked','Code checks every claim'],['done','Written back to the Sheet']];
const el=(c,x)=>{const n=document.createElement('span');n.className=c;if(x!=null)n.textContent=x;return n};let last='';const t0=Date.now();
async function tick(){let j;try{j=await(await fetch('/api/track/'+id)).json()}catch(_){return setTimeout(tick,4000)}
const by={};j.events.forEach(x=>by[x.stage]=x);const bad=by.duplicate||by.error||(by.waiting&&!by.checked?by.waiting:null);
let next=S.findIndex(([k])=>!by[k]);const sig=JSON.stringify(j.events);
if(sig!==last){last=sig;ol.replaceChildren(...S.map(([k,t],n)=>{const x=by[k],li=document.createElement('li');li.className=x?(x.ok?'yes':'skip'):(n===next&&!bad?'now':'wait');
li.append(el('k',x?(x.ok?'✓':'–'):''),el('',t),el('d',x?(x.detail||''):''));return li}))}
if(bad){head.textContent=by.duplicate?'This company is already in the Sheet':'This one did not finish';note.textContent=bad.detail;return}
if(by.done&&j.key){head.textContent='Done';location.replace('/company/'+encodeURIComponent(j.key));return}
if(!by.started&&Date.now()-t0>4*6e4)note.textContent='GitHub is taking longer than usual to start a machine. The company is safe in the Sheet, so you can leave this page. The next scheduled run will pick it up.';
setTimeout(tick,2500)}tick();
"""


def track(row_id: str, company_name: str) -> str:
    return page(f"Checking {company_name}", f"""<div data-id='{e(row_id)}' class='two' style='padding-top:56px;gap:56px'><div>
<h1 id='head' aria-live='polite' style='font-size:clamp(34px,4.4vw,58px)'>Checking {e(company_name)}</h1>
<p id='note' class='lead'>The first wait is the longest: GitHub is starting a clean machine for the browser. This page updates itself.</p></div>
<div class='card'><ol id='steps' class='steps'></ol></div></div>""", TRACK_JS)


def dial(v: dict) -> str:
    said, now = v.get("llm_confidence") or 0, v.get("confidence") or 0
    ghost = f"<circle class='ghost' cx='110' cy='110' r='96' pathLength='1' stroke-dasharray='{said:.3f} 1'/>" if said > now + 0.005 else ""
    val = f"<circle class='val' cx='110' cy='110' r='96' pathLength='1' stroke-dasharray='{now:.3f} 1'/>" if now else ""
    return (f"<div class='dial {e(v['fit'])}'><svg viewBox='0 0 220 220' role='img' aria-label='Confidence {now:.2f}'>"
            f"<circle class='bg' cx='110' cy='110' r='96'/>{ghost}{val}</svg><div><b>{now:.2f}</b><span class='fit' style='margin-top:9px'>{e(v['fit']).capitalize()}</span></div></div>")


def company(d: dict) -> str:
    c, v = d["company"], d["verdict"]
    if not v:
        return page(c["name"], f"<h1 style='padding-top:56px'>{e(c['name'])}</h1><p class='lead'>The evidence is saved. The verdict is still pending.</p>")
    urls = {SIGNAL_IDS[s["source"]]: s["url"] for s in d["signals"]}
    texts = build_evidence(c["name"], c["website"], d["signals"]).texts

    def claims(items: list[dict] | None, empty: str) -> str:
        return "<ul class='claims'>" + ("".join(
            f"<li><div class='c'>{e(x['claim'])}</div>"
            f"{f'<div class=src>{in_context(texts.get(x["signal"], ""), x["quote"])}</div>' if x.get('quote') else ''}"
            f"<div class='small soft'>{link(urls.get(x['signal']), SOURCE_BY_ID.get(x['signal'], x['signal']))}</div></li>"
            for x in items or []) or f"<li class='soft'>{empty}</li>") + "</ul>"

    def bullets(items: list[str] | None, empty: str) -> str:
        items = [i for i in items or [] if i]
        return f"<ul class='plain'>{''.join(f'<li>{e(i)}</li>' for i in items)}</ul>" if items else f"<p class='soft'>{empty}</p>"

    refused = "".join(f"<li><div class='c'><span class='redact' tabindex='0'>{e(x['claim'])}</span></div>"
                      f"<div class='small' style='margin-top:9px;color:var(--weak)'>Refused: {e(plain_reason(x['reason']))}</div></li>" for x in v.get("rejected") or [])
    refused_html = (f"<h2>Refused claims</h2><div class='card'><p class='soft' style='margin-bottom:22px'>The model wrote these, but they could not be traced "
                    f"to a source, so they do not count. Point at or tap a bar to read it.</p><ul class='claims'>{refused}</ul></div>") if refused else ""
    said, cap = v.get("llm_confidence") or 0, v.get("confidence_cap") or 0
    why = (f"The model said {said:.2f}. The evidence allows {cap:.2f}: {e(v.get('cap_reason'))}." if said > v["confidence"]
           else f"The evidence allows up to {cap:.2f}: {e(v.get('cap_reason'))}.")
    s = v.get("scores") or {}
    scores = "".join(f"<div class='{'low' if s[k] < 3 else ''}'><span class='small soft'>{k.capitalize()}</span> <b class='num'>{s[k]}</b>"
                     f"<div class='seg'>{''.join(f'<i class={"on" if n < s[k] else "off"}></i>' for n in range(5))}</div></div>" for k in FACTORS if k in s)
    sig = "".join(
        f"<tr><td>{link(x['url'], SOURCES[x['source']])}</td><td>{'found something' if is_informative(x) else 'nothing found' if x['ok'] else 'failed'}</td>"
        f"<td class='num soft'>{(x['duration_ms'] or 0) / 1000:.1f}s</td><td class='small soft'>{e(x['error'])}"
        f"{f'<details><summary>What was saved</summary><pre>{e(json.dumps(x["data"], indent=1, ensure_ascii=False, default=str)[:4000])}</pre></details>' if x['data'] else ''}</td></tr>"
        for x in sorted(d["signals"], key=lambda x: SIGNAL_IDS[x["source"]]))
    hist = "".join(f"<tr><td><a href='/api/runs/{h['run_id']}'>Run {h['run_id']}</a></td><td class='{e(h['fit'])}'><span class='fit'>{e(h['fit'])}</span></td>"
                   f"<td class='num'>{h['confidence']:.2f}</td><td class='num soft'>{ago(h['created_at'])}</td></tr>" for h in d["history"])
    body = f"""<div class='co'><div><div style='display:flex;gap:14px;align-items:center;margin-bottom:22px'>{icon(v)}<div><div style='font-weight:600'>{e(vertical(v)[0])}</div>
<div class='small soft'>{link(c['website'], site(c))}</div></div></div><h1>{e(c['name'])}</h1><p class='lead'>{e(v['summary'])}</p></div>
<div>{dial(v)}<p class='small soft' style='margin-top:18px;text-align:center;text-wrap:balance'>{why}</p></div></div>
<div class='card ask'><h3 style='color:var(--blue)'>Ask {f"the {e(v['contact_role'])}" if v.get('contact_role') else ''} first</h3><p class='big'>{e(v['follow_up_question'])}</p><div class='scores'>{scores}</div></div>
<div class='two' style='margin-top:16px'><div class='card'><h3>Why it fits</h3>{claims(v['evidence'], 'No supporting claim survived checking.')}</div>
<div class='card'><h3>Why it might not</h3>{claims(v['counter_evidence'], 'Nothing found against it.')}</div>
<div class='card'><h3>Data it may hold</h3>{bullets(v['data_assets'], 'None identified.')}<p class='small soft' style='margin-top:14px'>Guesses to confirm on the call.</p></div>
<div class='card'><h3>Gaps and risks</h3>{bullets((v.get('gaps') or []) + (v.get('risks') or []), 'None listed.')}</div></div>
{refused_html}<h2>Everything it looked at</h2><div class='card scroll'><table><tr><th>Source</th><th>Result</th><th>Time</th><th>Details</th></tr>{sig}</table></div>
<h2>History</h2><div class='card scroll'><p class='soft' style='margin-bottom:10px'>Last change: {e('; '.join(v.get('changes') or []))}</p><table>{hist}</table>
<p class='small soft' style='margin-top:14px'>Judged by {e(v['model'])}, prompt {e(v['prompt_version'])}.</p></div>"""
    return page(f"{c['name']}: {v['fit']}", body)


def brief(comps: list[dict]) -> str:
    comps = ranked(comps)
    call = [c for c in comps if c["fit"] in ("strong", "moderate")]
    moved = [c for c in comps if c.get("changes") and not set(c["changes"]) <= {"first run", "no material change"}]
    unknown = [c for c in comps if c["fit"] == "unknown"]
    weak = [c["name"] for c in comps if c["fit"] == "weak"]
    rows = "".join(
        f"<a class='row' href='/company/{e(c['key'])}'>{icon(c)}<div><div class='n'>{e(c['name'])}</div><div class='small soft'>Ask for the {e(c.get('contact_role') or 'founder')}</div></div>"
        f"{meter(c)}<div><div class='q'>{e(c['follow_up_question'])}</div><p class='soft' style='margin-top:9px'>{e(c['summary'])}</p></div></a>" for c in call
    ) or "<div class='card soft' style='border:0'>Nobody to call yet.</div>"

    def items(cs: list[dict], text, empty: str) -> str:
        return ("<ul class='plain'>" + "".join(f"<li><a href='/company/{e(c['key'])}'>{e(c['name'])}</a>: {e(text(c))}</li>" for c in cs) + "</ul>"
                if cs else f"<p class='soft'>{empty}</p>")

    body = f"""<div style='padding:56px 0 34px'><h1>{len(call)} to call, {len(weak)} to skip</h1>
<p class='lead'>{datetime.now(UTC):%d %B %Y}. {len(comps)} companies checked, ordered by fit and then confidence.</p></div>
<div class='rows'>{rows}</div><div class='two' style='margin-top:16px'>
<div class='card'><h3>Changed since the last check</h3>{items(moved, lambda c: '; '.join(c['changes']), 'Nothing yet.')}</div>
<div class='card'><h3>Needs a person</h3>{items(unknown, lambda c: 'too little public evidence', 'Nothing.')}</div></div>
<p class='small soft' style='margin-top:18px'>Skip: {e(', '.join(weak) or 'nobody')}.</p>"""
    return page("Call list", body, here="/brief")
