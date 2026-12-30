"""Server-rendered dashboard. No external scripts, fonts or CDNs: it loads fast even on a cold start."""

from __future__ import annotations

import html
import json
from datetime import UTC, datetime

from app.signals import SIGNAL_IDS

FACTOR_LABELS = {"vertical": "Vertical", "data_depth": "Data depth", "rights": "Rights",
                 "openness": "Openness", "reachability": "Reach"}
SOURCE_LABELS = {"homepage": "Homepage", "careers": "Careers", "knowledge": "Wikipedia/Wikidata",
                 "news": "News", "hn": "Hacker News", "github": "GitHub"}

CSS = """
:root{--bg:#07090d;--panel:#0e1117;--panel2:#131722;--line:#1d2330;--text:#e8ebf1;--muted:#8b93a7;
--a1:#7c5cff;--a2:#22d3ee;--strong:#22c55e;--moderate:#f5a524;--weak:#f05252;--unknown:#64748b}
*{box-sizing:border-box}html,body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Inter,sans-serif;-webkit-font-smoothing:antialiased}
a{color:inherit;text-decoration:none}
body:before{content:"";position:fixed;inset:-20% -10% auto;height:520px;z-index:-1;
background:radial-gradient(600px 300px at 20% 0%,rgba(124,92,255,.22),transparent 70%),
radial-gradient(500px 260px at 85% 10%,rgba(34,211,238,.14),transparent 70%)}
.wrap{max-width:1240px;margin:0 auto;padding:28px 28px 60px}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:20px;flex-wrap:wrap;margin-bottom:22px}
.brand{display:flex;gap:14px;align-items:center}
.logo{width:42px;height:42px;border-radius:12px;background:linear-gradient(135deg,var(--a1),var(--a2));
box-shadow:0 8px 30px rgba(124,92,255,.35);display:grid;place-items:center;font-weight:800;color:#06070a}
h1{font-size:22px;margin:0;letter-spacing:-.02em}.sub{color:var(--muted);font-size:13px;margin-top:2px}
.links a{color:var(--muted);font-size:13px;margin-left:16px}.links a:hover{color:var(--text)}
.grid{display:grid;gap:14px}.kpis{grid-template-columns:repeat(5,1fr)}
@media(max-width:900px){.kpis{grid-template-columns:repeat(2,1fr)}}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:16px;padding:16px 18px;
animation:up .5s cubic-bezier(.2,.7,.2,1) both;animation-delay:calc(var(--i,0)*45ms)}
.kpi .v{font-size:28px;font-weight:700;letter-spacing:-.03em;margin-top:4px}
.kpi .l{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.08em}
.kpi .h{color:var(--muted);font-size:12px}
.grad{background:linear-gradient(90deg,var(--a1),var(--a2));-webkit-background-clip:text;background-clip:text;color:transparent}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:middle}
.live{background:var(--a2);box-shadow:0 0 0 0 rgba(34,211,238,.6);animation:pulse 1.6s infinite}
.flow{display:flex;align-items:center;gap:0;margin:18px 0 26px;overflow-x:auto;padding:4px 0}
.node{flex:none;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:9px 12px;font-size:12.5px;white-space:nowrap}
.node b{display:block;font-size:11px;color:var(--muted);font-weight:500}
.pipe{flex:1;min-width:28px;height:2px;background:linear-gradient(90deg,var(--line),var(--a1),var(--a2),var(--line));
background-size:300% 100%;animation:flow 2.4s linear infinite}
h2{font-size:15px;margin:26px 0 12px;letter-spacing:-.01em;display:flex;align-items:center;gap:10px}
.filters{display:flex;gap:6px;margin-left:auto}
.f{border:1px solid var(--line);background:var(--panel);color:var(--muted);border-radius:999px;padding:4px 12px;font-size:12px;cursor:pointer}
.f.on{color:var(--text);border-color:var(--a1);background:rgba(124,92,255,.12)}
.prospects{grid-template-columns:repeat(auto-fill,minmax(360px,1fr))}
.p{display:flex;flex-direction:column;gap:12px;transition:transform .2s,border-color .2s}
.p:hover{transform:translateY(-2px);border-color:#2b3346}
.ph{display:flex;gap:14px;align-items:center}.ph .n{font-weight:650;font-size:15px}.ph .d{color:var(--muted);font-size:12px}
.pill{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;padding:3px 9px;border-radius:999px;
border:1px solid currentColor;margin-left:auto}
.strong{color:var(--strong)}.moderate{color:var(--moderate)}.weak{color:var(--weak)}.unknown{color:var(--unknown)}
.ring{flex:none}.ring circle{fill:none;stroke-width:6}.ring .bg{stroke:var(--line)}
.ring .fg{stroke-linecap:round;transform:rotate(-90deg);transform-origin:50% 50%;animation:ring 1.1s cubic-bezier(.2,.7,.2,1) both}
.ring text{fill:var(--text);font-size:15px;font-weight:700;text-anchor:middle;dominant-baseline:central}
.scores{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}
.s .t{font-size:10.5px;color:var(--muted);margin-bottom:4px;white-space:nowrap}
.bar{height:5px;border-radius:9px;background:var(--line);overflow:hidden}
.bar i{display:block;height:100%;border-radius:9px;background:linear-gradient(90deg,var(--a1),var(--a2));animation:grow .9s cubic-bezier(.2,.7,.2,1) both}
.why{color:#c9cfdb;font-size:13px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{font-size:11.5px;padding:3px 9px;border-radius:8px;background:rgba(124,92,255,.10);border:1px solid rgba(124,92,255,.25);color:#cfc6ff}
.ask{font-size:12.5px;border-left:2px solid var(--a2);padding:2px 0 2px 10px;color:#d8f7fd}
.ask b{color:var(--muted);font-weight:500}
table{width:100%;border-collapse:collapse;font-size:13px}
th{color:var(--muted);font-weight:500;text-align:left;font-size:11.5px;text-transform:uppercase;letter-spacing:.06em;padding:8px 10px;border-bottom:1px solid var(--line)}
td{padding:10px;border-bottom:1px solid var(--line);vertical-align:top}tr:last-child td{border-bottom:0}
.mini{width:110px}.ok{color:var(--strong)}.bad{color:var(--weak)}.muted{color:var(--muted)}
.health{grid-template-columns:repeat(6,1fr)}@media(max-width:900px){.health{grid-template-columns:repeat(3,1fr)}}
.health .card{padding:12px 14px}.health .v{font-size:18px;font-weight:700}
.sid{font:600 11px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--a2)}
.hero{display:flex;gap:26px;align-items:center;flex-wrap:wrap}
.two{grid-template-columns:1fr 1fr}@media(max-width:900px){.two{grid-template-columns:1fr}}
ul.ev{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:9px}
ul.ev li{display:flex;gap:10px;align-items:flex-start}
.tag{flex:none;font:700 10.5px ui-monospace,monospace;padding:2px 6px;border-radius:6px;background:rgba(34,211,238,.12);color:var(--a2);border:1px solid rgba(34,211,238,.3)}
.tag.neg{background:rgba(240,82,82,.10);color:#ff9b9b;border-color:rgba(240,82,82,.3)}
details summary{cursor:pointer;color:var(--muted);font-size:12px}pre{white-space:pre-wrap;font-size:11.5px;color:#aab2c4;margin:8px 0 0}
.empty{padding:40px;text-align:center;color:var(--muted)}
footer{margin-top:40px;color:var(--muted);font-size:12px;text-align:center}
@keyframes up{from{opacity:0;transform:translateY(10px)}}
@keyframes grow{from{width:0}}
@keyframes ring{from{stroke-dashoffset:var(--c)}}
@keyframes flow{from{background-position:100% 0}to{background-position:0 0}}
@keyframes pulse{70%{box-shadow:0 0 0 8px rgba(34,211,238,0)}100%{box-shadow:0 0 0 0 rgba(34,211,238,0)}}
@media print{body{background:#fff;color:#111}body:before{display:none}.card{background:#fff;border-color:#ddd;animation:none}
.links,.filters,.flow{display:none}.muted,.why{color:#555}.ask{color:#111}.chip{color:#3b2db0}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
"""


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def ring(conf: float, fit: str, size: int = 64) -> str:
    r = size / 2 - 5
    c = 2 * 3.14159 * r
    off = c * (1 - max(0.0, min(1.0, conf or 0)))
    return (f"<svg class='ring' width='{size}' height='{size}' viewBox='0 0 {size} {size}'>"
            f"<circle class='bg' cx='{size/2}' cy='{size/2}' r='{r}'/>"
            f"<circle class='fg' cx='{size/2}' cy='{size/2}' r='{r}' style='stroke:var(--{e(fit)});--c:{c:.1f};"
            f"stroke-dasharray:{c:.1f};stroke-dashoffset:{off:.1f}'/>"
            f"<text x='50%' y='50%' style='font-size:{max(15, size // 4)}px'>{round((conf or 0) * 100)}</text></svg>")


def score_bars(scores: dict | None) -> str:
    if not scores:
        return ""
    cells = "".join(
        f"<div class='s'><div class='t'>{FACTOR_LABELS[k]} {scores[k]}/5</div>"
        f"<div class='bar'><i style='width:{scores[k] * 20}%'></i></div></div>"
        for k in FACTOR_LABELS if k in scores
    )
    return f"<div class='scores'>{cells}</div>"


def ago(ts) -> str:
    if not ts:
        return "never"
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    s = int((datetime.now(UTC) - ts).total_seconds())
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{s // n}{unit} ago"
    return "just now"


def page(title: str, body: str, refresh: bool = False) -> str:
    meta = "<meta http-equiv='refresh' content='20'>" if refresh else ""
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>{meta}<title>{e(title)}</title>"
            f"<style>{CSS}</style></head><body><div class='wrap'>{body}"
            "<footer>Built by Om Ji Kesharwani for the LH2 AI Labs Founder's Office assignment · "
            "public pages and free APIs only · every claim cites its source signal</footer></div></body></html>")


def header(sub: str) -> str:
    return (f"<div class='top'><div class='brand'><div class='logo'>DP</div><div><h1>Data-Partner Intelligence</h1>"
            f"<div class='sub'>{sub}</div></div></div><div class='links'><a href='/'>Dashboard</a>"
            "<a href='/brief'>Founder brief</a><a href='/api/companies'>API</a><a href='/api/runs'>Runs</a><a href='/docs'>Docs</a></div></div>")


FLOW = [("Google Sheet", "source"), ("Playwright", "S1–S2 browser"), ("Public APIs", "S3–S6"),
        ("Postgres", "every signal"), ("LLM judge", "Groq → Gemini"), ("Grounding", "rules in code"),
        ("Sheet + API", "sync back")]


FIT_RANK = {"strong": 0, "moderate": 1, "weak": 2, "unknown": 3}


def dashboard(comps: list[dict], runs: list[dict], health: dict[str, dict[str, int]]) -> str:
    comps = sorted(comps, key=lambda c: (FIT_RANK.get(c["fit"], 9), -(c["confidence"] or 0)))
    judged = [c for c in comps if c["fit"] != "unknown"]
    strong = sum(c["fit"] == "strong" for c in comps)
    avg = sum(c["confidence"] for c in judged) / len(judged) if judged else 0
    ok = sum(h["ok"] for h in health.values())
    tot = sum(h["total"] for h in health.values())
    last = runs[0] if runs else None
    running = bool(last and last["status"] == "running")
    status = (f"<span class='dot {'live' if running else ''}' style='background:{'' if running else 'var(--strong)'}'></span>"
              f"{e(last['status'])} · {ago(last['started_at'])}") if last else "no runs yet"
    kpis = [("Companies judged", len(comps), "in the database"), ("Strong data partners", strong, "fit = strong"),
            ("Avg confidence", f"{avg:.2f}", "after evidence caps"),
            ("Signals succeeded", f"{(ok / tot * 100) if tot else 0:.0f}%", f"{ok}/{tot} in recent runs"),
            ("Last run", last["trigger"] if last else "—", status)]
    kpi_html = "".join(
        f"<div class='card kpi' style='--i:{i}'><div class='l'>{e(label)}</div>"
        f"<div class='v {'grad' if i == 1 else ''}'>{e(v)}</div><div class='h'>{h if i == 4 else e(h)}</div></div>"
        for i, (label, v, h) in enumerate(kpis)
    )
    flow = "<div class='pipe'></div>".join(f"<div class='node'>{e(a)}<b>{e(b)}</b></div>" for a, b in FLOW)

    cards = []
    for i, c in enumerate(comps):
        assets = "".join(f"<span class='chip'>{e(a)}</span>" for a in (c.get("data_assets") or [])[:2])
        cards.append(
            f"<a class='card p' data-fit='{e(c['fit'])}' href='/company/{e(c['key'])}' style='--i:{i % 12}'>"
            f"<div class='ph'>{ring(c['confidence'], c['fit'])}<div><div class='n'>{e(c['name'])}</div>"
            f"<div class='d'>{e((c.get('website') or c['key']).replace('https://', ''))}</div></div>"
            f"<span class='pill {e(c['fit'])}'>{e(c['fit'])}</span></div>"
            f"{score_bars(c.get('scores'))}<div class='why'>{e(c.get('summary'))}</div>"
            f"{f'<div class=chips>{assets}</div>' if assets else ''}"
            f"<div class='ask'><b>Ask first{(' · ' + e(c['contact_role'])) if c.get('contact_role') else ''}:</b> "
            f"{e(c.get('follow_up_question'))}</div></a>"
        )
    grid = "".join(cards) or "<div class='card empty'>No verdicts yet. Add a company to the Sheet and it appears here.</div>"

    hl = "".join(
        f"<div class='card' style='--i:{i}'><div class='sid'>{SIGNAL_IDS[s]} · {e(SOURCE_LABELS[s])}</div>"
        f"<div class='v'>{(health.get(s, {}).get('ok', 0) / health[s]['total'] * 100) if health.get(s, {}).get('total') else 0:.0f}%</div>"
        f"<div class='bar'><i style='width:{(health.get(s, {}).get('ok', 0) / health[s]['total'] * 100) if health.get(s, {}).get('total') else 0:.0f}%'></i></div></div>"
        for i, s in enumerate(SIGNAL_IDS)
    )
    run_rows = "".join(
        f"<tr><td><a href='/api/runs/{r['id']}'>#{r['id']}</a></td><td>{e(r['trigger'])}</td>"
        f"<td class='{'ok' if r['status'] == 'done' else 'bad' if r['status'] == 'failed' else 'muted'}'>{e(r['status'])}</td>"
        f"<td class='muted'>{ago(r['started_at'])}</td>"
        f"<td>{r['succeeded'] or 0}/{r['processed'] or 0}<div class='bar mini'><i style='width:"
        f"{((r['succeeded'] or 0) / r['processed'] * 100) if r['processed'] else 0:.0f}%'></i></div></td>"
        f"<td class='muted'>{r['llm_calls'] or 0} calls · {r['llm_tokens'] or 0:,} tok</td>"
        f"<td class='muted'>{e('; '.join(r['notes'] or [])[:140])}</td></tr>"
        for r in runs
    )
    filters = "".join(f"<button class='f{' on' if f == 'all' else ''}' data-f='{f}'>{f}</button>"
                      for f in ("all", "strong", "moderate", "weak", "unknown"))
    js = """<script>document.querySelectorAll('.f').forEach(b=>b.onclick=()=>{document.querySelectorAll('.f')
.forEach(x=>x.classList.toggle('on',x===b));document.querySelectorAll('.p').forEach(p=>p.style.display=
(b.dataset.f==='all'||p.dataset.fit===b.dataset.f)?'':'none')})</script>"""
    body = (header("Which companies hold data LH2 can license, how sure we are, and what to ask first")
            + f"<div class='grid kpis'>{kpi_html}</div><div class='flow'>{flow}</div>"
            + "<h2>Prospects <span class='muted' style='font-weight:400'>best prospects first: by fit, then confidence</span>"
            + f"<span class='filters'>{filters}</span></h2><div class='grid prospects'>{grid}</div>"
            + f"<h2>Signal health</h2><div class='grid health'>{hl}</div>"
            + "<h2>Recent runs</h2><div class='card' style='padding:6px 8px'><table><tr><th>Run</th><th>Trigger</th>"
            + "<th>Status</th><th>Started</th><th>Succeeded</th><th>LLM usage</th><th>Notes</th></tr>"
            + (run_rows or "<tr><td colspan=7 class='muted'>No runs yet</td></tr>") + "</table></div>" + js)
    return page("Data-Partner Intelligence", body, refresh=running)


def spark(history: list[dict]) -> str:
    pts = list(reversed(history))
    if len(pts) < 2:
        return "<span class='muted'>first verdict</span>"
    w, h = 220, 44
    xy = [(i * (w - 8) / (len(pts) - 1) + 4, h - 4 - (p["confidence"] or 0) * (h - 8)) for i, p in enumerate(pts)]
    path = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}" for i, (x, y) in enumerate(xy))
    dots = "".join(f"<circle cx='{x:.1f}' cy='{y:.1f}' r='3' fill='var(--{e(p['fit'])})'/>" for (x, y), p in zip(xy, pts, strict=True))
    return (f"<svg width='{w}' height='{h}'><path d='{path}' fill='none' stroke='url(#g)' stroke-width='2'/>{dots}"
            "<defs><linearGradient id='g'><stop offset='0' stop-color='#7c5cff'/><stop offset='1' stop-color='#22d3ee'/>"
            "</linearGradient></defs></svg>")


def company(d: dict) -> str:
    c, v = d["company"], d["verdict"] or {}
    fit = v.get("fit", "unknown")
    urls = {SIGNAL_IDS.get(s["source"]): s["url"] for s in d["signals"] if s["ok"] and s.get("url")}

    def claims(items, neg=False):
        if not items:
            return "<li class='muted'>None</li>"
        return "".join(
            f"<li><a class='tag{' neg' if neg else ''}' href='{e(urls.get(x['signal'], '#'))}' target='_blank'>{e(x['signal'])}</a>"
            f"<span>{e(x['claim'])}</span></li>" for x in items)

    sig_cards = "".join(
        f"<div class='card' style='--i:{i}'><div style='display:flex;justify-content:space-between'>"
        f"<span class='sid'>{SIGNAL_IDS.get(s['source'], '')} · {e(SOURCE_LABELS.get(s['source'], s['source']))}</span>"
        f"<span class='{'ok' if s['ok'] else 'bad'}'>{'● ok' if s['ok'] else '● failed'}</span></div>"
        f"<div class='muted' style='font-size:12px;margin:4px 0'>{e(s['method'])} · {s['duration_ms'] or 0} ms"
        f"{(' · <a href=' + chr(39) + e(s['url']) + chr(39) + ' target=_blank>source ↗</a>') if s.get('url') else ''}</div>"
        f"{('<div class=bad style=font-size:12px>' + e(s['error']) + '</div>') if s.get('error') else ''}"
        f"<details><summary>raw data</summary><pre>{e(json.dumps(s['data'], indent=1, default=str)[:2500])}</pre></details></div>"
        for i, s in enumerate(sorted(d["signals"], key=lambda s: SIGNAL_IDS.get(s["source"], "S9")))
    )
    assets = "".join(f"<span class='chip'>{e(a)}</span>" for a in v.get("data_assets") or []) or "<span class='muted'>—</span>"
    risks = "".join(f"<li>{e(r)}</li>" for r in v.get("risks") or []) or "<li class='muted'>None listed</li>"
    body = (
        header("<a href='/'>← all prospects</a>")
        + f"<div class='card hero'>{ring(v.get('confidence', 0), fit, 120)}<div style='flex:1;min-width:260px'>"
        + f"<div style='display:flex;gap:12px;align-items:center'><h1 style='font-size:28px'>{e(c['name'])}</h1>"
        + f"<span class='pill {e(fit)}' style='margin-left:0'>{e(fit)}</span></div>"
        + f"<div class='muted'>{e(c.get('website'))} · confidence {v.get('confidence', 0):.2f} "
        + f"(LLM said {v.get('llm_confidence') or 0:.2f}, evidence cap {v.get('confidence_cap') or 0:.2f}) · "
        + f"{e(v.get('model'))} · prompt {e(v.get('prompt_version'))}</div>"
        + f"<p class='why' style='font-size:15px'>{e(v.get('summary'))}</p>{score_bars(v.get('scores'))}</div>"
        + f"<div><div class='muted' style='font-size:12px'>Confidence over runs</div>{spark(d['history'])}</div></div>"
        + "<div class='card' style='margin-top:14px'><div class='ask' style='font-size:14px'><b>Ask first"
        + f"{(' · ' + e(v['contact_role'])) if v.get('contact_role') else ''}:</b> {e(v.get('follow_up_question'))}</div></div>"
        + "<div class='grid two' style='margin-top:14px'>"
        + f"<div class='card'><h2 style='margin-top:0'>Evidence for</h2><ul class='ev'>{claims(v.get('evidence'))}</ul></div>"
        + f"<div class='card'><h2 style='margin-top:0'>Evidence against</h2><ul class='ev'>{claims(v.get('counter_evidence'), True)}</ul></div>"
        + f"<div class='card'><h2 style='margin-top:0'>Likely data assets</h2><div class='chips'>{assets}</div></div>"
        + f"<div class='card'><h2 style='margin-top:0'>Risks</h2><ul style='margin:0;padding-left:18px'>{risks}</ul>"
        + f"<p class='muted' style='margin-bottom:0'>What changed: {e('; '.join(v.get('changes') or []))}</p></div></div>"
        + "<h2>Signals behind this verdict</h2><div class='grid health' style='grid-template-columns:repeat(auto-fill,minmax(280px,1fr))'>"
        + f"{sig_cards}</div>"
    )
    return page(f"{c['name']} · Data-Partner Intelligence", body)


def brief(comps: list[dict], runs: list[dict], health: dict[str, dict[str, int]]) -> str:
    """The page a founder reads on Monday: who to call, in what order, what to ask, what changed."""
    comps = sorted(comps, key=lambda c: (FIT_RANK.get(c["fit"], 9), -(c["confidence"] or 0)))
    calls = [c for c in comps if c["fit"] in ("strong", "moderate")]
    weak = [c for c in comps if c["fit"] == "weak"]
    unknown = [c for c in comps if c["fit"] == "unknown"]
    moved = [c for c in comps if c.get("changes") and not set(c["changes"]) <= {"first run", "no material change"}]
    ok = sum(h["ok"] for h in health.values())
    tot = sum(h["total"] for h in health.values())
    strong_n = sum(c["fit"] == "strong" for c in comps)
    today = datetime.now(UTC).strftime("%d %b %Y")

    rows = "".join(
        f"<tr><td class='muted'>{i}</td><td><a href='/company/{e(c['key'])}'><b>{e(c['name'])}</b></a>"
        f"<div class='muted' style='font-size:12px'>{e((c.get('website') or c['key']).replace('https://', ''))}</div></td>"
        f"<td><span class='pill {e(c['fit'])}' style='margin-left:0'>{e(c['fit'])}</span>"
        f"<div class='muted' style='font-size:12px;margin-top:4px'>{c['confidence']:.2f}</div></td>"
        f"<td>{e(c.get('summary'))}<div class='chips' style='margin-top:6px'>"
        f"{''.join(f'<span class=chip>{e(a)}</span>' for a in (c.get('data_assets') or [])[:2])}</div></td>"
        f"<td>{e(c.get('contact_role') or '—')}</td><td class='ask' style='border:0;padding:10px'>{e(c.get('follow_up_question'))}</td></tr>"
        for i, c in enumerate(calls, 1)
    ) or "<tr><td colspan=6 class='muted'>No strong or moderate partners yet.</td></tr>"
    moved_html = "".join(
        f"<li><a href='/company/{e(c['key'])}'><b>{e(c['name'])}</b></a> · {e('; '.join(c['changes']))}</li>" for c in moved
    ) or "<li class='muted'>Nothing material changed since the last check.</li>"
    attention = "".join(
        f"<li><a href='/company/{e(c['key'])}'><b>{e(c['name'])}</b></a> · too little public evidence; "
        "add its website in the Sheet or check it by hand</li>" for c in unknown
    ) or "<li class='muted'>None.</li>"
    skip = ", ".join(e(c["name"]) for c in weak) or "none"
    lead = (f"{len(comps)} companies screened, <span class='grad'>{strong_n} strong data partner"
            f"{'s' if strong_n != 1 else ''}</span>. Call them in the order below; each row says what to ask first.")
    body = (
        header(f"Founder brief · {today}")
        + f"<div class='card'><div style='font-size:20px;font-weight:650;letter-spacing:-.01em'>{lead}</div>"
        + f"<div class='muted' style='margin-top:6px'>Skip for now: {skip}. Pipeline health: {(ok / tot * 100) if tot else 0:.0f}% "
        + f"of signals succeeded across the last {len(runs)} run{'s' if len(runs) != 1 else ''}.</div></div>"
        + "<h2>Call list</h2><div class='card' style='padding:6px 8px'><table><tr><th>#</th><th>Company</th><th>Fit</th>"
        + f"<th>Why</th><th>Contact</th><th>Ask first</th></tr>{rows}</table></div>"
        + "<div class='grid two' style='margin-top:14px'>"
        + f"<div class='card'><h2 style='margin-top:0'>What changed</h2><ul style='margin:0;padding-left:18px'>{moved_html}</ul></div>"
        + f"<div class='card'><h2 style='margin-top:0'>Needs a human</h2><ul style='margin:0;padding-left:18px'>{attention}</ul></div>"
        + "</div><p class='muted' style='font-size:12px'>Fit = how likely the company owns licensable data LH2 can turn "
        + "into training data, and how reachable a partnership is. Confidence is capped by how much independent evidence exists.</p>"
    )
    return page(f"Founder brief · {today}", body)
