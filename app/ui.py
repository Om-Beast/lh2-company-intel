"""Server-rendered pages. No CDN, no build step, so they open fast even right after a cold start."""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime
from typing import Any

from app.judge import FACTORS
from app.signals import SIGNAL_IDS
from app.signals.base import is_informative

SOURCES = {"homepage": "Homepage, in a browser", "careers": "Careers page, in a browser", "knowledge": "Wikipedia and Wikidata",
           "news": "Google News", "hn": "Hacker News", "github": "GitHub"}
FIT_RANK = {"strong": 0, "moderate": 1, "weak": 2, "unknown": 3}

CSS = """
:root{color-scheme:light;--bg:#e9eff3;--card:#fff;--ink:#0b1c28;--soft:#526675;--line:#cfdae2;--blue:#0f4bd8;
--strong:#0a7347;--moderate:#8f5700;--weak:#ad2f27;--unknown:#546775;--mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:16px/1.5 "Inter","Segoe UI",system-ui,-apple-system,Roboto,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--blue);text-underline-offset:3px;text-decoration-thickness:1px}
:focus-visible{outline:3px solid var(--blue);outline-offset:2px;border-radius:3px}
.wrap{max-width:1160px;margin:0 auto;padding:0 28px 72px}
nav{display:flex;gap:24px;align-items:center;padding:20px 0;font-size:15px}nav b{margin-right:auto;font-size:16px;letter-spacing:-.01em}
nav a{color:var(--ink);text-decoration:none}nav a:hover{text-decoration:underline}
h1{font-size:clamp(32px,4.6vw,52px);line-height:1.06;letter-spacing:-.035em;margin:0;font-weight:680;text-wrap:balance}
h2{font-size:21px;letter-spacing:-.018em;margin:44px 0 14px;font-weight:650}h3{font-size:16px;margin:0 0 12px;font-weight:650}
p{margin:0}.soft{color:var(--soft)}.small{font-size:14px}.mono{font-family:var(--mono);font-size:13px}
.card{background:var(--card);border-radius:10px;padding:22px 24px}
.hero{display:grid;grid-template-columns:1.25fr 1fr;gap:40px;padding:32px 0 8px;align-items:start}
.hero p{margin-top:16px;max-width:54ch;font-size:17px;color:var(--soft)}.hero .small{font-size:14px}
.hero.co{grid-template-columns:1fr 280px;padding-bottom:28px}
form{display:grid;grid-template-columns:1fr 1fr auto;gap:8px;margin-top:26px}
label{font-size:13px;color:var(--soft);display:block;margin-bottom:4px}
input{width:100%;font:inherit;padding:11px 13px;border:1px solid #9fb1bd;border-radius:7px;background:#fff;color:var(--ink)}
button{font:inherit;font-weight:600;padding:11px 18px;border:1px solid var(--blue);border-radius:7px;background:var(--blue);color:#fff;
cursor:pointer;align-self:end;white-space:nowrap}button:hover{background:#0a3bb0}button:disabled{opacity:.6;cursor:wait}
#msg{min-height:22px;margin-top:10px;font-size:15px;color:var(--weak)}
.log{background:var(--ink);color:#d5e2ea;font-family:var(--mono);font-size:13px;line-height:1.75;min-height:292px}
.log h3{font:600 14px/1.4 "Inter",system-ui,sans-serif;color:#fff;display:flex;justify-content:space-between}
.log h3 span{font-weight:400;color:#9db3c1}.log div{display:grid;grid-template-columns:minmax(0,9em) 7.5em minmax(0,1fr);gap:10px}
.log div>*{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.log .no{color:#f2b37f}.log .d{color:#9db3c1}
.row{display:grid;grid-template-columns:210px 132px 1fr;gap:24px;padding:20px 24px;background:var(--card);border-top:1px solid var(--line);
color:inherit;text-decoration:none}.rows{border-radius:10px;overflow:hidden}.row:first-child{border-top:0}
a.row:hover{background:#f6f9fb}.row .n{font-weight:650;font-size:18px;letter-spacing:-.015em}
.ask{margin-top:10px;font-weight:550}
.fit{font-weight:650}.strong{color:var(--strong)}.moderate{color:var(--moderate)}.weak{color:var(--weak)}.unknown{color:var(--unknown)}
.meter{height:6px;border-radius:3px;background:#d9e3e9;margin:7px 0 6px;overflow:hidden}.meter i{display:block;height:100%;background:currentColor}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.claims{list-style:none;padding:0;margin:0;display:grid;gap:18px}.claims q{display:block;font-family:var(--mono);font-size:13px;
line-height:1.55;background:#eef3f6;padding:7px 10px;border-radius:5px;margin-top:6px;overflow-wrap:anywhere}
.redact{background:var(--ink);color:var(--ink);border-radius:2px;cursor:help;box-decoration-break:clone;-webkit-box-decoration-break:clone;
padding:1px 4px;transition:color .15s}.redact:hover,.redact:focus{color:#fff}
.scores{display:grid;grid-template-columns:repeat(5,1fr);gap:18px;margin-top:24px}.scores b{display:block;font-size:22px;letter-spacing:-.02em}
ul.plain{margin:0;padding-left:20px;display:grid;gap:6px}
table{width:100%;border-collapse:collapse;font-size:15px}th{text-align:left;font-weight:500;color:var(--soft);font-size:14px}
th,td{padding:10px 14px 10px 0;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border:0}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12.5px;margin:8px 0 0}
.steps{list-style:none;padding:0;margin:0;display:grid;gap:2px}.steps li{display:grid;grid-template-columns:28px 1fr auto;gap:10px;padding:11px 0;
border-bottom:1px solid var(--line)}.steps li:last-child{border:0}.steps li>:last-child{text-align:right;max-width:26ch}.steps .wait{color:#8fa1ad}
.steps .now i{display:inline-block;width:12px;height:12px;border-radius:50%;border:2px solid var(--blue);border-right-color:transparent;animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(1turn)}}footer{margin-top:56px;font-size:14px;color:var(--soft)}
@media(max-width:860px){.hero,.hero.co,.two{grid-template-columns:1fr}.hero{gap:24px;padding-top:16px}form{grid-template-columns:1fr}
.row{grid-template-columns:1fr;gap:10px}.scores{grid-template-columns:repeat(2,1fr)}.wrap{padding:0 18px 48px}nav{gap:16px;flex-wrap:wrap}
.scroll{overflow-x:auto}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
@media print{body{background:#fff}nav,.log,form,footer{display:none}.card,.row{padding-left:0;padding-right:0;break-inside:avoid}}
"""


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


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
    return (c.get("website") or "no website found").replace("https://", "").replace("www.", "")


def meter(c: dict) -> str:
    n = c.get("confidence") or 0
    return (f"<div class='{e(c['fit'])}'><span class='fit'>{e(c['fit']).capitalize()}</span>"
            f"<div class='meter'><i style='width:{n * 100:.0f}%'></i></div></div><div class='small soft'>{n:.2f} confidence</div>")


def page(title: str, body: str, script: str = "") -> str:
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<link rel='icon' href='data:,'><title>{e(title)}</title><style>{CSS}</style></head><body><div class='wrap'><nav><b>Data-partner agent</b>"
            "<a href='/'>Prospects</a><a href='/brief'>Call list</a><a href='/docs'>API</a></nav>"
            f"<main>{body}</main><footer>Built by Om Ji Kesharwani for the LH2 AI Labs automation intern task. "
            f"Public pages only, no logins.</footer></div>{f'<script>{script}</script>' if script else ''}</body></html>")


def ranked(comps: list[dict]) -> list[dict]:
    return sorted(comps, key=lambda c: (FIT_RANK.get(c["fit"], 9), -(c["confidence"] or 0)))


HOME_JS = """
const f=document.getElementById('f'),m=document.getElementById('msg'),b=f.querySelector('button'),log=document.getElementById('log');
f.onsubmit=async ev=>{ev.preventDefault();b.disabled=true;b.textContent='Adding…';m.textContent='';
try{const r=await fetch('/api/submit',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({company:f.company.value,website:f.website.value})});const j=await r.json();
if(!r.ok)throw new Error(typeof j.detail==='string'?j.detail:'Check the company name and website.');location.href=j.key?'/company/'+encodeURIComponent(j.key):'/track/'+j.row_id}
catch(x){m.textContent=x.message;b.disabled=false;b.textContent='Check company'}};
async function live(){try{const j=await(await fetch('/api/live')).json();document.getElementById('state').textContent=j.running?'working now':'idle';
if(j.events.length)log.replaceChildren(...j.events.map(x=>{const d=document.createElement('div');if(!x.ok)d.className='no';
for(const[t,c]of[[x.company,''],[x.stage,''],[x.detail||'','d']]){const s=document.createElement('span');s.textContent=t;s.className=c;d.append(s)}return d}))}catch(_){}}
live();setInterval(live,4000);
"""


def dashboard(comps: list[dict], runs: list[dict]) -> str:
    comps = ranked(comps)
    kept = sum(len(c.get("evidence") or []) + len(c.get("counter_evidence") or []) for c in comps)
    rejected = sum(len(c.get("rejected") or []) for c in comps)
    rows = "".join(
        f"<a class='row' href='/company/{e(c['key'])}'><div><div class='n'>{e(c['name'])}</div><div class='small soft'>{e(site(c))}</div>"
        f"<div class='small' style='margin-top:8px'>{e(c['data_type'] if c.get('data_type') not in (None, 'none') else 'no licensable data seen')}</div></div>"
        f"<div>{meter(c)}</div><div><p>{e(c['summary'])}</p>"
        f"<p class='ask'><span class='soft' style='font-weight:400'>Ask first:</span> {e(c['follow_up_question'])}</p></div></a>" for c in comps
    ) or "<div class='card soft'>No companies yet. Add one above, or type a name into the Google Sheet.</div>"
    run_rows = "".join(
        f"<tr><td><a href='/api/runs/{r['id']}'>{r['id']}</a></td><td>{e(r['trigger']).replace('_', ' ')}</td><td>{e(r['status'])}</td>"
        f"<td class='num'>{ago(r['started_at'])}</td><td class='num'>{r['succeeded'] or 0} of {r['processed'] or 0}</td>"
        f"<td class='num'>{r['llm_calls'] or 0} call{'' if r['llm_calls'] == 1 else 's'}, {r['llm_tokens'] or 0:,} tokens</td>"
        f"<td class='small soft'>{e('; '.join(r['notes'] or [])[:160])}</td></tr>" for r in runs)
    checked = (f"<p class='soft'>The code checked {kept + rejected} claims against their sources and rejected {rejected}.</p>"
               if kept + rejected else "")
    body = f"""<section class='hero'><div><h1>Which companies hold private data LH2 could license?</h1>
<p>Give it a company. It reads the public evidence, makes the call, and tells you what to ask first.</p>
<form id='f'><div><label for='c'>Company</label><input id='c' name='company' required maxlength='80' autocomplete='off'></div>
<div><label for='w'>Website, if you have it</label><input id='w' name='website' maxlength='200' autocomplete='off'></div>
<button>Check company</button></form><div id='msg' role='alert'></div>
<div class='small soft'>A browser has to start on a fresh machine, so allow a few minutes. You can watch each step.</div></div>
<div class='card log'><h3>Live activity <span id='state'>…</span></h3><section id='log'>Nothing has run yet.</section></div></section>
<h2>Prospects, best first</h2>{checked}<div class='rows' style='margin-top:14px'>{rows}</div>
<h2>Recent runs</h2><div class='card scroll'><table><tr><th>Run</th><th>Started by</th><th>Status</th><th>When</th><th>Judged</th>
<th>LLM use</th><th>Notes</th></tr>{run_rows or "<tr><td colspan=7 class='soft'>No runs yet.</td></tr>"}</table></div>"""
    return page("Data-partner agent", body, HOME_JS)


TRACK_JS = """
const id=document.body.querySelector('[data-id]').dataset.id,ol=document.getElementById('steps'),head=document.getElementById('head');
const S=[['queued','In the Google Sheet'],['started','Machine and browser ready'],['knowledge','Wikipedia and Wikidata'],['homepage','Homepage, in a browser'],
['news','Google News'],['hn','Hacker News'],['github','GitHub'],['careers','Careers page, in a browser'],['stored','Saved to Postgres'],
['judging','LLM reads the evidence'],['checked','Code checks every claim'],['done','Written back to the Sheet']];
const t0=Date.now();
async function tick(){let j;try{j=await(await fetch('/api/track/'+id)).json()}catch(_){return}
const by={};j.events.forEach(x=>by[x.stage]=x);const bad=by.duplicate||by.error||(by.waiting&&!by.checked?by.waiting:null);
let next=S.findIndex(([k])=>!by[k]);if(next<0)next=S.length;
ol.replaceChildren(...S.map(([k,t],i)=>{const x=by[k],li=document.createElement('li'),a=document.createElement('span'),n=document.createElement('span'),d=document.createElement('span');
if(x)a.textContent=x.ok?'✓':'–';else if(i===next&&!bad){li.className='now';a.append(document.createElement('i'))}else li.className='wait';
n.textContent=t;d.className='small soft';d.textContent=x?(x.detail||''):'';li.append(a,n,d);return li}));
if(bad){head.textContent=by.duplicate?'This company is already in the Sheet':'This one did not finish';document.getElementById('note').textContent=bad.detail;return}
if(by.done&&j.key){head.textContent='Done';location.href='/company/'+encodeURIComponent(j.key);return}
setTimeout(tick,2500)}tick();
"""


def track(row_id: str, company_name: str) -> str:
    return page(f"Checking {company_name}", f"""<div data-id='{e(row_id)}' style='max-width:640px;padding-top:28px'>
<h1 id='head'>Checking {e(company_name)}</h1><p id='note' class='soft' style='margin:14px 0 24px'>
The longest wait is the first one: GitHub is starting a clean machine for the browser. This page updates itself.</p>
<div class='card'><ol id='steps' class='steps'></ol></div></div>""", TRACK_JS)


def company(d: dict) -> str:
    c, v = d["company"], d["verdict"]
    if not v:
        return page(c["name"], f"<h1 style='padding-top:28px'>{e(c['name'])}</h1><p class='soft'>Signals are saved. The verdict is still pending.</p>")
    urls = {SIGNAL_IDS[s["source"]]: s["url"] for s in d["signals"]}
    names = {SIGNAL_IDS[s]: t for s, t in SOURCES.items()}

    def claims(items: list[dict] | None, empty: str) -> str:
        return "<ul class='claims'>" + ("".join(
            f"<li>{e(x['claim'])}{f'<q>{e(x["quote"])}</q>' if x.get('quote') else ''}"
            f"<div class='small' style='margin-top:5px'>{link(urls.get(x['signal']), names.get(x['signal'], x['signal']))}</div></li>"
            for x in items or []) or f"<li class='soft'>{empty}</li>") + "</ul>"

    def bullets(items: list[str] | None, empty: str) -> str:
        items = [i for i in items or [] if i]
        return f"<ul class='plain'>{''.join(f'<li>{e(i)}</li>' for i in items)}</ul>" if items else f"<p class='soft'>{empty}</p>"

    def reason(text: str) -> str:
        for sid, name in names.items():
            text = text.replace(sid, name.split(",")[0])
        return text

    rejected = "".join(f"<li><span class='redact' tabindex='0'>{e(x['claim'])}</span><div class='small soft' style='margin-top:5px'>"
                       f"Rejected: {e(reason(x['reason']))}</div></li>" for x in v.get("rejected") or [])
    rejected_html = (f"<h2>Claims the code refused</h2><div class='card'><p class='soft' style='margin-bottom:16px'>The model wrote these, but "
                     f"they could not be traced to a source, so they do not count. Point at or tap a bar to read it.</p><ul class='claims'>{rejected}</ul></div>") if rejected else ""
    said, cap = v.get("llm_confidence") or 0, v.get("confidence_cap") or 0
    why = (f"The model said {said:.2f}. The limit was {cap:.2f}: {e(v.get('cap_reason'))}." if said > v["confidence"]
           else f"Below the evidence limit of {cap:.2f}: {e(v.get('cap_reason'))}.")
    scores = "".join(f"<div><span class='small soft'>{k.capitalize()}</span><b>{v['scores'][k]}<span class='soft small'> / 5</span></b></div>"
                     for k in FACTORS if k in (v.get("scores") or {}))
    sig = "".join(
        f"<tr><td>{link(s['url'], SOURCES[s['source']])}</td><td>{'found something' if is_informative(s) else 'nothing found' if s['ok'] else 'failed'}</td>"
        f"<td class='num'>{(s['duration_ms'] or 0) / 1000:.1f}s</td><td class='small'>{e(s['error'])}"
        f"{f'<details><summary>What was stored</summary><pre>{e(json.dumps(s["data"], indent=1, ensure_ascii=False, default=str)[:4000])}</pre></details>' if s['data'] else ''}</td></tr>"
        for s in sorted(d["signals"], key=lambda s: SIGNAL_IDS[s["source"]]))
    hist = "".join(f"<tr><td><a href='/api/runs/{h['run_id']}'>Run {h['run_id']}</a></td><td>{e(h['fit'])}</td>"
                   f"<td class='num'>{h['confidence']:.2f}</td><td class='num'>{ago(h['created_at'])}</td></tr>" for h in d["history"])
    body = f"""<div class='hero co'><div><h1>{e(c['name'])}</h1>
<p style='color:var(--ink)'>{e(v['summary'])}</p><p class='small' style='margin-top:10px'>{link(c['website'], site(c))}</p></div>
<div style='padding-top:10px'>{meter(v)}<p class='small soft' style='margin-top:8px'>{why}</p></div></div>
<div class='card'><h3>Ask first{f", to the {e(v['contact_role'])}" if v.get('contact_role') else ''}</h3>
<p style='font-size:20px;letter-spacing:-.01em'>{e(v['follow_up_question'])}</p><div class='scores'>{scores}</div></div>
<div class='two' style='margin-top:14px'><div class='card'><h3>For</h3>{claims(v['evidence'], 'No supporting claim survived checking.')}</div>
<div class='card'><h3>Against</h3>{claims(v['counter_evidence'], 'Nothing found against it.')}</div>
<div class='card'><h3>Data it may hold{f": {e(v['data_type'])}" if v.get('data_type') not in (None, 'none') else ''}</h3>{bullets(v['data_assets'], 'None identified.')}
<p class='small soft' style='margin-top:10px'>Guesses to confirm on the call.</p></div>
<div class='card'><h3>Gaps and risks</h3>{bullets((v.get('gaps') or []) + (v.get('risks') or []), 'None listed.')}</div></div>
{rejected_html}<h2>Every signal, including the failures</h2><div class='card scroll'><table><tr><th>Source</th><th>Result</th><th>Time</th><th>Details</th></tr>{sig}</table></div>
<h2>History</h2><div class='card scroll'><p class='soft' style='margin-bottom:8px'>Last change: {e('; '.join(v.get('changes') or []))}</p><table>{hist}</table>
<p class='small soft' style='margin-top:12px'>Model {e(v['model'])}, prompt {e(v['prompt_version'])}.</p></div>"""
    return page(f"{c['name']}: {v['fit']}", body)


def brief(comps: list[dict]) -> str:
    comps = ranked(comps)
    call = [c for c in comps if c["fit"] in ("strong", "moderate")]
    moved = [c for c in comps if c.get("changes") and not set(c["changes"]) <= {"first run", "no material change"}]
    unknown = [c for c in comps if c["fit"] == "unknown"]
    weak = [c["name"] for c in comps if c["fit"] == "weak"]
    rows = "".join(
        f"<a class='row' href='/company/{e(c['key'])}'><div><div class='n'>{i}. {e(c['name'])}</div><div class='small soft'>{e(c.get('contact_role') or 'contact unknown')}</div></div>"
        f"<div>{meter(c)}</div><div><p class='ask' style='margin:0;font-size:18px'>{e(c['follow_up_question'])}</p>"
        f"<p class='soft' style='margin-top:8px'>{e(c['summary'])}</p></div></a>" for i, c in enumerate(call, 1)
    ) or "<div class='card soft'>Nobody to call yet.</div>"

    def items(cs: list[dict], text, empty: str) -> str:
        return ("<ul class='plain'>" + "".join(f"<li><a href='/company/{e(c['key'])}'>{e(c['name'])}</a>: {e(text(c))}</li>" for c in cs) + "</ul>"
                if cs else f"<p class='soft'>{empty}</p>")

    body = f"""<div style='padding:28px 0 24px'><h1>{len(call)} to call, {len(weak)} to skip</h1>
<p class='soft' style='margin-top:12px'>{datetime.now(UTC):%d %B %Y}. {len(comps)} companies checked. Ordered by fit, then confidence.</p></div>
<div class='rows'>{rows}</div><div class='two' style='margin-top:14px'>
<div class='card'><h3>What changed since the last check</h3>{items(moved, lambda c: '; '.join(c['changes']), 'Nothing yet.')}</div>
<div class='card'><h3>Needs a person</h3>{items(unknown, lambda c: 'too little public evidence', 'Nothing.')}</div></div>
<p class='small soft' style='margin-top:16px'>Skip: {e(', '.join(weak) or 'nobody')}.</p>"""
    return page("Call list", body)
