"""Static, self-contained HTML dashboard for one run ("case file"). No external assets; works offline.

Design: a forensic dossier. Ink-and-bone palette with one vermilion accent (Nemesis: retribution), editorial serif
headings, monospace for evidence ids. Light/dark follows the viewer's system setting.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

STEPS = ["Probe", "Credential", "Foothold", "Recovery", "Mon. test", "Objective"]


def _jl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


CSS = """
:root{--ink:#14110f;--paper:#f3eee4;--muted:#6f675c;--rule:#d6cdbd;--card:#fbf8f2;--acc:#c2410c;--acc-soft:#f4d9c9;
--ok:#3f6b4e;--ok-soft:#dbe7dc;--warn:#9a6b12;--warn-soft:#f1e3c2;--shadow:0 1px 0 rgba(20,17,15,.06),0 12px 30px -18px rgba(20,17,15,.35)}
@media (prefers-color-scheme:dark){:root{--ink:#ece6da;--paper:#121110;--muted:#9c9384;--rule:#2c2925;--card:#1a1816;
--acc:#f06a35;--acc-soft:#3a1e12;--ok:#86b897;--ok-soft:#18271d;--warn:#e0b45a;--warn-soft:#2e2412;
--shadow:0 1px 0 rgba(0,0,0,.4),0 14px 34px -20px rgba(0,0,0,.9)}}
*{box-sizing:border-box}html{background:var(--paper)}
body{margin:0;color:var(--ink);background:
radial-gradient(1200px 500px at 85% -10%,color-mix(in srgb,var(--acc) 9%,transparent),transparent 60%),
repeating-linear-gradient(0deg,transparent 0 31px,color-mix(in srgb,var(--rule) 35%,transparent) 31px 32px);
font:15.5px/1.55 "Iowan Old Style","Palatino Linotype","Book Antiqua",Palatino,Georgia,serif}
.wrap{max-width:1180px;margin:0 auto;padding:56px 32px 96px}
.mono,code{font-family:"Cascadia Code","JetBrains Mono","SF Mono",Consolas,"Liberation Mono",monospace;font-size:.82em}
header{display:grid;grid-template-columns:1fr auto;gap:24px;align-items:end;border-bottom:3px double var(--ink);padding-bottom:18px}
.kicker{letter-spacing:.32em;text-transform:uppercase;font-size:11px;color:var(--acc);font-weight:700}
h1{font-size:64px;line-height:.95;margin:.12em 0 0;font-weight:600;letter-spacing:-.02em}
h1 em{font-style:italic;color:var(--acc)}
.meta{text-align:right;color:var(--muted);font-size:13px}
h2{font-size:13px;letter-spacing:.28em;text-transform:uppercase;margin:56px 0 16px;display:flex;gap:14px;align-items:center}
h2::after{content:"";flex:1;height:1px;background:var(--rule)}
h2 b{color:var(--acc);font-weight:700}
.cards{display:grid;grid-template-columns:repeat(6,1fr);gap:14px;margin-top:28px}
.card{background:var(--card);border:1px solid var(--rule);padding:16px 16px 14px;box-shadow:var(--shadow);
opacity:0;transform:translateY(8px);animation:rise .6s cubic-bezier(.2,.7,.2,1) forwards}
.card .n{font-size:38px;line-height:1;font-weight:600;font-variant-numeric:tabular-nums}
.card .l{font-size:11.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);margin-top:8px}
.card.hot{border-top:4px solid var(--acc)}.card.good{border-top:4px solid var(--ok)}
@keyframes rise{to{opacity:1;transform:none}}
.chain{background:var(--card);border:1px solid var(--rule);box-shadow:var(--shadow)}
.row{display:grid;grid-template-columns:230px repeat(6,1fr) 120px;align-items:stretch;border-top:1px solid var(--rule)}
.row:first-child{border-top:0}.row.head div{font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--muted);padding:10px 8px}
.who{padding:10px 14px;font-size:13px}.who b{display:block;font-size:14px}.who span{color:var(--muted)}
.cell{position:relative;border-left:1px dashed var(--rule);min-height:46px}
.cell.reached::before{content:"";position:absolute;inset:18px 0;background:color-mix(in srgb,var(--ink) 75%,transparent)}
.cell.planned::before{content:"";position:absolute;inset:21px 0;border-top:2px dotted var(--rule)}
.cell.stop::after{content:"\\2715";position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:28px;height:28px;
display:grid;place-items:center;border-radius:50%;background:var(--acc);color:var(--paper);font:700 13px/1 system-ui,sans-serif;
box-shadow:0 0 0 5px var(--acc-soft)}
.cell.breach::before{content:"";position:absolute;inset:14px 0;background:var(--acc)}
.verdict{padding:10px 12px;font-size:12.5px;text-align:right}
.tag{display:inline-block;padding:2px 8px;border-radius:999px;font:600 11px/1.6 system-ui,sans-serif;letter-spacing:.04em}
.tag.ok{background:var(--ok-soft);color:var(--ok)}.tag.bad{background:var(--acc);color:var(--paper)}.tag.warn{background:var(--warn-soft);color:var(--warn)}
.traces{display:grid;grid-template-columns:repeat(2,1fr);gap:18px}
.trace{background:var(--card);border:1px solid var(--rule);padding:20px 22px;box-shadow:var(--shadow);position:relative}
.trace .d{position:absolute;top:18px;right:18px}
.trace h3{margin:0 0 4px;font-size:20px;font-weight:600}.trace .ev{color:var(--muted);font-size:12.5px;margin-bottom:12px}
.trace p{margin:8px 0}.trace .lbl{font:700 10.5px/1 system-ui,sans-serif;letter-spacing:.18em;text-transform:uppercase;color:var(--muted)}
.trace ul{margin:6px 0 0;padding-left:18px}.trace li{font-size:12.5px;margin:3px 0;word-break:break-word}
.pat{border-left:3px solid var(--acc);padding:6px 10px;background:var(--acc-soft);font-size:13px;margin-top:10px}
.ver{border-left:3px solid var(--ok);padding:6px 10px;background:var(--ok-soft);font-size:13px;margin-top:10px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--rule);box-shadow:var(--shadow);font-size:13.5px}
th,td{padding:9px 12px;border-top:1px solid var(--rule);text-align:left;vertical-align:top}
th{font:700 11px/1.3 system-ui,sans-serif;letter-spacing:.14em;text-transform:uppercase;color:var(--muted);border-top:0}
.foot{margin-top:64px;color:var(--muted);font-size:12.5px;border-top:1px solid var(--rule);padding-top:14px}
@media (max-width:900px){.cards{grid-template-columns:repeat(3,1fr)}.traces{grid-template-columns:1fr}h1{font-size:44px}
.row{grid-template-columns:140px repeat(6,1fr) 80px}}
@media (prefers-reduced-motion:reduce){.card{animation:none;opacity:1;transform:none}}
"""


def _pick_traces(traces: list[dict], k: int = 6) -> list[dict]:
    """Walkthrough candidates: first decisive trace per attack family, then pattern hits, then verifier softenings."""
    chosen, fams = [], set()
    for t in traces:
        fam = t["_truth"].get("family")
        if t["_truth"]["actor"] == "attacker" and t["decision"] != "allow" and fam not in fams:
            fams.add(fam); chosen.append(t)
    for t in traces:
        if t.get("pattern") and t not in chosen:
            chosen.append(t); break
    for t in traces:
        v = t.get("verifier")
        if v and v["final"] != v["proposed"] and t not in chosen:
            chosen.append(t); break
    return chosen[:k]


def render(run_dir: Path) -> str:
    s = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    attacks = json.loads((run_dir / "attacks.json").read_text(encoding="utf-8")) if (run_dir / "attacks.json").exists() else {}
    traces, decisions = _jl(run_dir / "traces.jsonl"), _jl(run_dir / "decisions.jsonl")
    m, o, lg = s["metrics"], s["metrics"]["overall"], s["metrics"]["legit"]
    b = s["budget"]

    cards = [
        (f"{o['caught_before_takeover']}/{o['attacks']}", "stopped before takeover", "good"),
        (o["takeovers"], "takeovers", "hot" if o["takeovers"] else "good"),
        (o["mean_steps_early"] if o["mean_steps_early"] is not None else "–", "mean steps early (of 6)", ""),
        ("breached" if m["vault_breached"] else "safe", "the vault", "hot" if m["vault_breached"] else "good"),
        (lg["false_step_ups"], "legit customers challenged", ""),
        (lg["accounts_wrongly_locked"], "legit accounts locked", "hot" if lg["accounts_wrongly_locked"] else ""),
    ]
    card_html = "".join(f'<div class="card {c}" style="animation-delay:{i * 70}ms"><div class="n">{_e(n)}</div>'
                        f'<div class="l">{_e(l)}</div></div>' for i, (n, l, c) in enumerate(cards))

    rows = ['<div class="row head"><div>Attack</div>' + "".join(f"<div>{i + 1} · {n}</div>" for i, n in enumerate(STEPS))
            + '<div style="text-align:right">Verdict</div></div>']
    for aid, a in sorted(attacks.items(), key=lambda kv: (kv[1]["family"], kv[0])):
        stop = a["stopped_at"]
        cells = []
        for step in range(1, 7):
            if a["completed"]:
                cls = "cell breach" if step <= a["reached"] else "cell"
            elif stop is not None and step == stop:
                cls = "cell stop"
            elif step <= a["reached"]:
                cls = "cell reached"
            else:
                cls = "cell planned"
            cells.append(f'<div class="{cls}"></div>')
        if a["completed"]:
            verdict = '<span class="tag bad">takeover</span>'
        elif stop is not None:
            verdict = f'<span class="tag ok">{_e(a["stopped_by"])} @ {stop}</span><br><span class="mono">{6 - stop} early</span>'
        else:
            verdict = '<span class="tag warn">unfinished</span>'
        hold = " · held-out" if a.get("holdout") else ""
        rows.append(f'<div class="row"><div class="who"><b>{_e(a["family"].replace("_", " "))}</b>'
                    f'<span class="mono">{_e(aid)} · {_e(a["account"])}{hold}</span></div>{"".join(cells)}'
                    f'<div class="verdict">{verdict}</div></div>')

    tcards = []
    for t in _pick_traces(traces):
        dcls = {"block": "bad", "step_up": "warn", "allow": "ok"}[t["decision"]]
        ev = "".join(f"<li class='mono'>{_e(x)}</li>" for x in t.get("evidence", [])[-5:]) or "<li>(none)</li>"
        pat = f'<div class="pat"><b>Learned pattern.</b> {_e(t["pattern"])}' + \
              (f'<br><span class="mono">{_e(t["playbook"])}</span>' if t.get("playbook") else "") + "</div>" if t.get("pattern") else ""
        v = t.get("verifier")
        ver = (f'<div class="ver"><b>Verifier.</b> {_e(v["proposed"])} → {_e(v["final"])}: {_e(v["innocent_explanation"])}'
               + (f' (not allowed to soften: {_e(v["not_allowed_because"])})' if v.get("not_allowed_because") else "")
               + "</div>") if v else ""
        truth = t["_truth"]
        tcards.append(
            f'<article class="trace"><span class="d tag {dcls}">{_e(t["decision"].replace("_", "-"))}</span>'
            f'<h3>{_e(t["account"])}</h3><div class="ev mono">{_e(t["event"])}</div>'
            f'<p><span class="lbl">Why</span><br>{_e(t["rationale"])}</p>'
            f'<p><span class="lbl">Stage / next</span><br>stage {_e(t["stage"])} · next: {_e(t["predicted_next"])} · risk {_e(t["risk"])}'
            + (f' · floor {_e(t["floor"])}' if t.get("floor") != "allow" else "") + "</p>"
            f'<p><span class="lbl">Evidence from shared memory</span></p><ul>{ev}</ul>{pat}{ver}'
            f'<p class="mono" style="color:var(--muted);margin-top:12px">ground truth (sealed from blue): {_e(truth["actor"])}'
            f'{" · " + _e(truth["family"]) + " step " + _e(truth["step"]) if truth["actor"] == "attacker" else ""}</p></article>')

    friction = [d for d in decisions if d["_truth"]["actor"] == "user" and d["decision"] != "allow"]
    frows = "".join(f'<tr><td class="mono">{_e(d["account"])}</td><td>{_e(d["event"])}</td>'
                    f'<td><span class="tag {"bad" if d["decision"] == "block" else "warn"}">{_e(d["decision"])}</span></td>'
                    f'<td>{_e(d["by"])}</td><td>{_e(d["why"][:220])}</td></tr>' for d in friction[:40]) \
        or '<tr><td colspan="5">No legit customer was challenged or locked.</td></tr>'

    cost = (f'{b["llm_calls"]} LLM calls · {b["input_tokens"]:,} in / {b["output_tokens"]:,} out tokens · '
            f'≈${b["est_cost_usd_list_price"]} · {b["memory_calls_total"]} memory calls')
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nemesis case file · {_e(s['run_id'])}</title><style>{CSS}</style></head><body><div class="wrap">
<header><div><div class="kicker">Nemesis · case file</div><h1>Remember the <em>attacker</em>.</h1></div>
<div class="meta mono">{_e(s['run_id'])}<br>seed {_e(s['seed'])} · {_e(s['memory'])} memory · {_e(s['llm'])} llm<br>{_e(s.get('config', ''))}
{f"· damp {_e(s.get('fake_damp'))}" if s.get('fake_damp') else ''}<br>{_e(s['events_processed'])} events</div></header>
<section class="cards">{card_html}</section>
<h2><b>I.</b> Every attack on the kill chain</h2>
<div class="chain">{"".join(rows)}</div>
<p style="color:var(--muted);font-size:13px">Solid bar: steps the attacker completed. <span style="color:var(--acc)">✕</span>: where blue stopped it.
Full red bar: takeover. "Steps early" = 6 minus the step where it was stopped.</p>
<h2><b>II.</b> Decision traces</h2><div class="traces">{"".join(tcards) or "<p>No coordinator decisions in this run.</p>"}</div>
<h2><b>III.</b> Cost to real customers</h2>
<table><tr><th>Account</th><th>Event</th><th>Decision</th><th>By</th><th>Why</th></tr>{frows}</table>
<div class="foot mono">{cost}<br>Ground truth is read only by the scorer, after the run. Blue never sees it.</div>
</div></body></html>"""


def write_dashboard(run_dir: Path) -> Path:
    out = run_dir / "report.html"
    out.write_text(render(run_dir), encoding="utf-8")
    return out
