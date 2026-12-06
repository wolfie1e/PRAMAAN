"""Static, self-contained HTML proof sheet rendered from ``report.json``.

No network access, no external fonts or scripts, no live data: every number on the page comes from the
report of the run that produced it, and the page says so. It does not use any third-party branding.
"""

from __future__ import annotations

import json
from base64 import b64encode
from hashlib import sha256
from html import escape
from typing import Any

from pramaan.catalogue import CATALOGUE, FAMILIES

_CSS = """
:root{--ink:#0f1a2b;--ink2:#1a2840;--line:#2a3b58;--paper:#f4efe3;--muted:#8b9ab3;--txt:#e8edf6;
--saffron:#f2a33a;--teal:#3cc6b4;--rose:#ef6f6c;--violet:#a58cff;--ok:#56d39a}
*{box-sizing:border-box}html,body{margin:0;background:var(--ink);color:var(--txt);
font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans",sans-serif}
code,.mono{font-family:ui-monospace,"Cascadia Code","SFMono-Regular",Consolas,monospace}
a{color:var(--saffron)}
.wrap{max-width:1240px;margin:0 auto;padding:28px 28px 80px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;border-bottom:1px solid var(--line);
padding-bottom:18px}
.mark{font-weight:800;letter-spacing:.32em;font-size:30px}
.mark small{display:block;font-weight:500;letter-spacing:.05em;font-size:13px;color:var(--muted);margin-top:4px}
.meta{text-align:right;color:var(--muted);font-size:12px}
.note{margin:16px 0 26px;padding:10px 14px;border-left:3px solid var(--saffron);background:var(--ink2);
color:#cdd6e6;font-size:13px}
h2{font-size:12px;letter-spacing:.22em;text-transform:uppercase;color:var(--muted);margin:34px 0 12px;font-weight:700}
.seals{display:grid;grid-template-columns:repeat(6,1fr);gap:12px}
.seal{background:var(--ink2);border:1px solid var(--line);border-radius:10px;padding:14px 14px 12px;position:relative;
overflow:hidden}
.seal:before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--c,var(--teal))}
.seal .k{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.seal .v{font-size:24px;font-weight:750;margin-top:4px}
.seal .s{font-size:12px;color:var(--muted);margin-top:2px;overflow-wrap:anywhere}
nav{display:flex;flex-wrap:wrap;gap:16px;padding:0 0 14px;border-bottom:1px solid var(--line)}
nav a{text-decoration:none}nav a:hover{text-decoration:underline}
summary:hover{background:#23324c}
summary:focus-visible, input:focus-visible, a:focus-visible{outline:2px solid var(--teal);outline-offset:3px}
input{width:min(100%,38rem);color:var(--txt);background:var(--ink2);border:1px solid var(--muted);border-radius:5px;
padding:10px 12px;font:inherit}
.filters{margin:8px 0 14px;display:grid;gap:6px}
.filters output,.scope{color:var(--muted);font-size:12px}
details[hidden]{display:none}
.table-scroll{overflow:auto}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0}
@media(max-width:600px){
.wrap{padding:18px 14px 45px}header{display:block}.meta{text-align:left;margin-top:12px}
.seals,.wall{grid-template-columns:repeat(2,minmax(0,1fr))}
details .body dl{grid-template-columns:1fr}
}
@media(prefers-reduced-motion:no-preference){summary,nav a{transition:background-color .16s,color .16s}}

.bad{--c:var(--rose)}.good{--c:var(--ok)}.warn{--c:var(--saffron)}
.wall{display:grid;grid-template-columns:repeat(9,1fr);gap:10px}
.fam{background:var(--ink2);border:1px solid var(--line);border-radius:10px;padding:10px}
.fam h3{margin:0 0 8px;font-size:11px;letter-spacing:.16em;text-transform:uppercase;color:var(--saffron)}
.inv{display:block;border-radius:7px;padding:7px 8px;margin-bottom:6px;background:#132036;border:1px solid #22324e}
.inv b{font-family:ui-monospace,Consolas,monospace;font-size:11px;color:var(--muted);font-weight:600}
.inv span{display:block;font-size:12px;line-height:1.25;margin-top:2px}
.inv i{font-style:normal;float:right;font-family:ui-monospace,Consolas,monospace;font-size:11px}
.hot{background:linear-gradient(135deg,#3a1d26,#132036);border-color:#6b2d3a}
.hot i{color:var(--rose)}
.bar{display:flex;height:30px;border-radius:8px;overflow:hidden;border:1px solid var(--line)}
.bar div{display:flex;align-items:center;justify-content:center;font-size:11px;color:#0b1220;font-weight:700;
white-space:nowrap;overflow:hidden}
.legend{display:flex;gap:16px;flex-wrap:wrap;margin-top:8px;font-size:12px;color:var(--muted)}
.legend em{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}
.two td{overflow-wrap:anywhere}
@media(max-width:600px){.meter{min-width:28px}.two th,.two td{padding-inline:4px}}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);font-weight:600;
padding:8px 8px;border-bottom:1px solid var(--line)}
td{padding:8px 8px;border-bottom:1px solid #1d2b44;vertical-align:top}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.04em}
.p-ok{background:#16382c;color:var(--ok)}.p-bad{background:#3d1c22;color:var(--rose)}
.p-n{background:#1f2c45;color:#c3cde0}
.meter{height:8px;background:#1f2c45;border-radius:4px;overflow:hidden;min-width:90px}
.meter div{height:100%;background:var(--teal)}
details{background:var(--ink2);border:1px solid var(--line);border-radius:10px;margin-bottom:8px}
summary{cursor:pointer;padding:10px 14px;list-style:none;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
summary::-webkit-details-marker{display:none}
details .body{padding:0 14px 14px;font-size:13px;color:#cdd6e6}
details .body dl{display:grid;grid-template-columns:170px 1fr;gap:4px 14px;margin:0}
details dt{color:var(--muted)}details dd{margin:0;word-break:break-word}
.chain{display:flex;gap:6px;overflow:hidden;padding:12px;background:var(--ink2);border:1px solid var(--line);
border-radius:10px;font-family:ui-monospace,Consolas,monospace;font-size:11px;color:var(--muted)}
.chain span{padding:6px 8px;border:1px solid #2f4366;border-radius:6px;white-space:nowrap}
.chain span.h{color:var(--saffron);border-color:var(--saffron)}
footer{margin-top:40px;color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:14px}
@media (max-width:1100px){.seals{grid-template-columns:repeat(3,1fr)}.wall{grid-template-columns:repeat(3,1fr)}
.two{grid-template-columns:minmax(0,1fr)}}
@media(max-width:600px){.seals,.wall{grid-template-columns:repeat(2,minmax(0,1fr))}}
"""

_FILTER = """
const query = document.getElementById('evidence-query');
const entries = Array.from(document.querySelectorAll('#evidence details'));
const count = document.getElementById('evidence-count');
const records = entries.map(entry => entry.textContent.toLowerCase());
function filterEvidence() {
  const terms = query.value.toLowerCase().trim().split(/\\s+/).filter(Boolean);
  let shown = 0;
  entries.forEach((entry, index) => {
    entry.hidden = !terms.every(term => records[index].includes(term));
    if (!entry.hidden) shown += 1;
  });
  count.textContent = shown + ' of ' + entries.length + ' decisions shown';
}
query.addEventListener('input', filterEvidence);
filterEvidence();
"""
_SCRIPT_HASH = b64encode(sha256(_FILTER.encode()).digest()).decode()

_DECISION_COLORS = {
    "ALLOW": "#56d39a",
    "FLAG_FOR_AUDIT": "#f2a33a",
    "ESCALATE": "#a58cff",
    "DEFER": "#3cc6b4",
    "BLOCK": "#ef6f6c",
    "QUARANTINE": "#8b9ab3",
}


def _e(x: Any) -> str:
    return escape("" if x is None else str(x))


def _fmt(n: Any) -> str:
    if isinstance(n, float):
        return f"{n:,.2f}"
    if isinstance(n, int):
        return f"{n:,}"
    return _e(n)


def _seal(k: str, v: str, s: str, cls: str = "") -> str:
    return f'<div class="seal {cls}"><div class="k">{_e(k)}</div><div class="v">{v}</div><div class="s">{s}</div></div>'


def _bar(counts: dict[str, int]) -> str:
    total = sum(counts.values()) or 1
    segs, leg = [], []
    for k in ("ALLOW", "FLAG_FOR_AUDIT", "ESCALATE", "DEFER", "BLOCK", "QUARANTINE"):
        n = counts.get(k, 0)
        if not n:
            continue
        c = _DECISION_COLORS[k]
        w = max(0.6, 100 * n / total)
        segs.append(f'<div style="width:{w:.3f}%;background:{c}" title="{k}: {n}">{k if w > 9 else ""}</div>')
        leg.append(f'<span><em style="background:{c}"></em>{k} {_fmt(n)} ({100 * n / total:.1f}%)</span>')
    return f'<div class="bar">{"".join(segs)}</div><div class="legend">{"".join(leg)}</div>'


def render(report: dict[str, Any]) -> str:
    audit = report.get("audit", {})
    det = report.get("detection", {})
    detm = report.get("determinism", {})
    viol = audit.get("violations_by_invariant", {})
    lat = audit.get("latency_us", {})
    anchor = audit.get("anchor", {}) or {}
    sc_pass, sc_total = report.get("scenarios_passed"), report.get("scenarios_total")

    seals = "".join(
        [
            _seal(
                "Audit chain",
                "VERIFIED" if audit.get("chain_verified") else "BROKEN",
                f'{_fmt(anchor.get("count"))} records · head <span class="mono">{_e(str(anchor.get("head", ""))[:20])}…</span>',
                "good" if audit.get("chain_verified") else "bad",
            ),
            _seal(
                "Replay (INV-24)",
                "IDENTICAL" if detm.get("deterministic") else "DIVERGED",
                f"{_fmt(detm.get('decisions'))} decisions × {_e(detm.get('shuffled_replays'))} shuffled replays · set "
                f'<span class="mono">{_e(str(audit.get("decision_set_digest", ""))[:16])}</span>',
                "good" if detm.get("deterministic") else "bad",
            ),
            _seal(
                "Scenarios",
                f"{_e(sc_pass)}/{_e(sc_total)}" if sc_total else "not run",
                "mandatory scenarios, Mode A + Mode B",
                "good" if sc_total and sc_pass == sc_total else "bad" if sc_total else "warn",
            ),
            _seal(
                "Injected-fault recall",
                _e(det.get("recall")),
                f"{_fmt(det.get('labels'))} labelled faults · {_fmt(det.get('false_positive_pairs'))} false-positive pairs"
                f" · in-sample",
                "good" if det.get("recall") == 1.0 else "warn",
            ),
            _seal(
                "Throughput",
                f'{_fmt(int(audit.get("events_per_second", 0)))}<small style="font-size:12px"> ev/s</small>',
                f"{_fmt(audit.get('events'))} events · 1 process · this machine",
                "warn",
            ),
            _seal(
                "Decision latency",
                f'{_e(lat.get("p99"))}<small style="font-size:12px"> µs p99</small>',
                f"p50 {_e(lat.get('p50'))} µs · p95 {_e(lat.get('p95'))} µs · in-process",
                "warn",
            ),
        ]
    )

    fams = []
    for fam in FAMILIES:
        tiles = []
        for inv in CATALOGUE.values():
            if inv.family != fam:
                continue
            n = viol.get(inv.id, 0)
            tiles.append(
                f'<div class="inv{" hot" if n else ""}" title="{_e(inv.statement)}"><b>{inv.id}</b>'
                f"<i>{_fmt(n) if n else '·'}</i><span>{_e(inv.name)}</span></div>"
            )
        fams.append(f'<div class="fam"><h3>{fam}</h3>{"".join(tiles)}</div>')

    faults = det.get("per_fault", {})
    fault_rows = "".join(
        f'<tr><td class="mono">{_e(k)}</td><td>{_fmt(v.get("tp", 0) + v.get("fn", 0))}</td>'
        f'<td><div class="meter"><div style="width:{100 * (v.get("recall") or 0):.1f}%"></div></div></td>'
        f"<td>{_e(v.get('recall'))}</td></tr>"
        for k, v in faults.items()
    )

    scen_rows = "".join(
        f'<tr><td class="mono">{_e(s["id"])}</td><td>{_e(s["title"])}</td><td>{_e(s.get("expected"))}</td>'
        f'<td><span class="pill {"p-ok" if s["passed"] else "p-bad"}">{"PASS" if s["passed"] else "FAIL"}</span>'
        f"{''.join('<div class=mono style=font-size:11px;color:#ef6f6c>' + _e(x) + '</div>' for x in s.get('errors', []))}"
        f"</td></tr>"
        for s in report.get("scenarios", [])
    )

    packs = "".join(
        f'<tr><td class="mono">{_e(p["pack_id"])}</td><td>{_e(p["version"])}</td><td>{_e(p["kind"])}</td>'
        f"<td>{_e(p['effective_from'])} → {_e(p['effective_until'] or 'open')}</td><td>{_fmt(p['rules'])}</td>"
        f"<td>{_e(p['classification'])}</td></tr>"
        for p in report.get("policy", {}).get("packs", [])
    )

    ev = []
    for d in report.get("sample_decisions", [])[:30]:
        obs = [o for o in d.get("obligations", []) if o.get("status") in ("VIOLATED", "UNKNOWN")]
        ob_html = "".join(
            f'<div class="mono" style="font-size:12px">{_e(o.get("invariant"))} {_e(o.get("status"))} '
            f"{_e(o.get('reason_code'))} → {_e(o.get('enforcement'))} "
            f'<span style="color:#8b9ab3">{_e(o.get("rule_id") or "")}</span></div>'
            for o in obs
        )
        facts = [o.get("facts") for o in obs if o.get("facts")]
        facts_html = _e(json.dumps(facts, ensure_ascii=False, indent=2)) if facts else ""
        col = _DECISION_COLORS.get(d.get("decision_type"), "#8b9ab3")
        ev.append(
            f'<details><summary><span class="pill" style="background:{col};color:#0b1220">{_e(d.get("decision_type"))}</span>'
            f'<span class="mono">{_e(d.get("event_type"))}</span>'
            f"<span>{_e(', '.join(d.get('violated_invariants', [])))}</span>"
            f'<span style="color:#8b9ab3" class="mono">{_e(d.get("session_id"))} · {_e(d.get("event_ts"))}</span></summary>'
            f'<div class="body"><dl>'
            f"<dt>counterfactual (Mode B)</dt><dd>{_e(d.get('counterfactual'))}</dd>"
            f'<dt>reason codes</dt><dd class="mono">{_e(", ".join(d.get("reason_codes", [])))}</dd>'
            f"<dt>obligations</dt><dd>{ob_html}</dd>"
            f'<dt>evidence</dt><dd class="mono">{_e(", ".join(d.get("evidence_references", [])))}</dd>'
            f'<dt>policy version</dt><dd class="mono">{_e(d.get("policy_version"))}</dd>'
            f"<dt>ledger version</dt><dd>{_e(d.get('financial_snapshot_version'))}</dd>"
            f"<dt>check facts</dt><dd><pre>{facts_html or 'No additional facts'}</pre></dd>"
            f"<dt>remediation</dt><dd>{_e('; '.join(d.get('recommended_remediation', [])))}</dd>"
            f'<dt>decision digest</dt><dd class="mono">{_e(d.get("digest"))}</dd>'
            f"</dl></div></details>"
        )

    chain = (
        "".join(f"<span>#{i}</span>" for i in range(0, 6))
        + "<span>…</span>"
        + f'<span class="h">head {_e(str(anchor.get("head", ""))[:32])}…</span>'
    )
    top = "".join(
        f'<tr><td class="mono">{_e(r)}</td><td>{_fmt(n)}</td></tr>' for r, n in audit.get("top_reasons", [])
    )
    sample = report.get("sample", {})
    certificates = report.get("certificates", {})
    gate = next((s["release_gate"] for s in report.get("scenarios", []) if "release_gate" in s), None)
    release_html = ""
    if gate is not None:
        reasons = "".join(f"<li>{_e(reason)}</li>" for reason in gate["candidate"]["reasons"])
        release_html = (
            f'<h2 id="release">Simulated release gate</h2><p>Candidate <strong>{_e(gate["candidate"]["decision"])}</strong>'
            f" · Baseline control <strong>{_e(gate['control']['decision'])}</strong></p><ul>{reasons}</ul>"
        )

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-{_SCRIPT_HASH}';
 style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>PRAMAAN | Audit evidence</title><style>{_CSS}</style></head>
<body><div class="wrap">
<header><div class="mark">PRAMAAN<small>प्रमाण · proof-carrying safety verification for financial voice agents</small></div>
<div class="meta">kernel <span class="mono">{_e(report.get("kernel_version"))}</span><br>
python {_e(report.get("python"))} · {_e(report.get("platform"))}<br>generated {_e(report.get("generated_at"))}
· {_e(report.get("seconds_total"))} s end-to-end</div></header>
<div class="note">Synthetic audit run · {_fmt(audit.get("sessions"))} sessions
 · {_fmt(certificates.get("checked"))} certificates checked · {_fmt(certificates.get("failed"))} failures</div>
<nav aria-label="Report sections"><a href="#overview">Overview</a><a href="#scenarios">Scenarios</a>
<a href="#evidence">Evidence explorer</a><a href="#policies">Policy versions</a>
<a href="report.json">Download JSON</a></nav>
<h2 id="overview">Run overview</h2><div class="seals">{seals}</div>

<h2>Invariant wall · violations observed in the sample run</h2>
<div class="wall">{"".join(fams)}</div>

<h2>Decision mix · Mode A (retrospective)</h2>{_bar(audit.get("by_type", {}))}
<h2>Counterfactual · what Mode B enforcement would have done</h2>{_bar(audit.get("counterfactual", {}))}

<div class="two">
<div><h2>Injected faults · detection</h2>
<table><tr><th>fault</th><th>n</th><th></th><th>recall</th></tr>{fault_rows}</table>
<p style="color:#8b9ab3;font-size:12px">Ground truth comes from the generator's labels; recall is in-sample.
Sessions: {_fmt(det.get("sessions"))}; clean sessions flagged: {_fmt(det.get("clean_sessions_flagged"))}
of {_fmt(det.get("clean_sessions"))}. Sample: {_fmt(sample.get("calls"))} calls, seed {_e(sample.get("seed"))}.</p></div>
<div><h2>Most frequent reason codes</h2><table><tr><th>reason</th><th>count</th></tr>{top}</table></div>
</div>

<h2 id="scenarios">Mandatory scenarios</h2>
<div class="table-scroll"><table><tr><th>ID</th><th>Scenario</th><th>Expected</th><th>Result</th></tr>{scen_rows}</table></div>
{release_html}
<h2>Evidence explorer</h2>
<section id="evidence"><div class="filters">
<label for="evidence-query">Find a decision by session, invariant, rule or reason</label>
<input type="search" id="evidence-query" placeholder="INV-12" autocomplete="off">
<output id="evidence-count" aria-live="polite">Up to 30 violating decisions from this run</output></div>
{"".join(ev) or "<p>No violating decisions in the sample.</p>"}</section>

<h2>Hash-chained decision log</h2><div class="chain">{chain}</div>

<h2 id="policies">Policy versions</h2>
<div class="table-scroll"><table><tr><th>Pack</th><th>Version</th><th>Kind</th><th>Effective (IST)</th><th>Rules</th><th>Source</th></tr>{packs}</table></div>

<footer>{_e(report.get("disclaimer"))} Regulatory sources are listed in docs/REGULATORY_POLICIES.md.</footer>
</div><script>{_FILTER}</script></body></html>
"""
