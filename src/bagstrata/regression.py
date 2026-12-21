"""Baseline-relative histories and explicit, fail-closed regression gates."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import Any

from .analysis import compare
from .model import SEC, Report, Sample

METRICS = ("rate_hz", "max_gap_ms", "p95_gap_ms", "p95_abs_age_ms")


def distribution(rows: Iterable[Sample]) -> dict[str, list[int]]:
    """Histogram of nonnegative adjacent recorder gaps, zero then powers of two ns."""
    previous: dict[str, int] = {}
    result: dict[str, list[int]] = {}
    for row in rows:
        t = row.time_ns
        if row.topic not in result:
            result[row.topic] = [0] * 66
        if row.topic in previous:
            delta = t - previous[row.topic]
            if delta >= 0:
                result[row.topic][delta.bit_length()] += 1
        previous[row.topic] = t
    return result


def _metric(topic: Mapping[str, Any], name: str) -> Fraction | None:
    if topic[name] is None:
        return None
    if name == "rate_hz":
        return Fraction((topic["count"] - 1) * SEC, topic["last_ns"] - topic["first_ns"])
    return Fraction(str(topic[name]))


def _distance(left: list[int], right: list[int]) -> Fraction | None:
    if not left or not right:
        return None
    if len(left) != len(right) or any(type(n) is not int or n < 0 for n in left + right):
        raise ValueError("expected matching histograms of nonnegative counts")
    a, b = sum(left), sum(right)
    if not a or not b:
        return None
    return Fraction(sum(abs(x * b - y * a) for x, y in zip(left, right)), 2 * a * b)


def history(
    baseline: Report,
    candidates: Iterable[tuple[str, Report]],
    *,
    thresholds: Mapping[str, float] | None = None,
    histograms: Mapping[str, dict[str, list[int]]] | None = None,
    baseline_name: str = "baseline",
) -> dict[str, Any]:
    """Compare runs in supplied order. Positive regressions are bad in each gate."""
    limits = dict(thresholds or {})
    valid = set(METRICS) | {k + "_pct" for k in METRICS} | {"gap_tv"}
    for key, limit in limits.items():
        if (
            key not in valid
            or type(limit) not in (int, float)
            or not math.isfinite(limit)
            or limit < 0
        ):
            raise ValueError(f"invalid regression threshold {key}")
    if "gap_tv" in limits and histograms is None:
        raise ValueError("gap_tv requires interval histograms")
    bounds = {key: Fraction(str(value)) for key, value in limits.items()}
    by_name = {baseline_name: baseline.topics}
    runs = []
    for name, report in candidates:
        if histograms is not None and by_name.setdefault(name, report.topics) != report.topics:
            raise ValueError("different reports require distinct histogram names")
        diff = compare(baseline, report)
        failures = (
            [{"topic": t, "reason": "removed"} for t in diff["removed"]] if limits else []
        )
        topics: dict[str, Any] = {}
        for topic in diff["delta"]:
            old, new = baseline.topics[topic], report.topics[topic]
            metrics: dict[str, Any] = {}
            for metric in METRICS:
                a, b = _metric(old, metric), _metric(new, metric)
                delta = None if a is None or b is None else b - a
                pct = 100 * delta / a if a and delta is not None else None
                metrics[metric] = {
                    "baseline": old[metric],
                    "value": new[metric],
                    "delta": float(delta) if delta is not None else None,
                    "percent": float(pct) if pct is not None else None,
                }
                for key, value in ((metric, delta), (metric + "_pct", pct)):
                    if key not in limits:
                        continue
                    if (
                        value is None
                        or (-value if metric == "rate_hz" else value) > bounds[key]
                    ):
                        failures.append(
                            {
                                "topic": topic,
                                "reason": key if value is not None else "missing:" + key,
                            }
                        )
            if histograms is not None:
                tv = _distance(
                    histograms.get(baseline_name, {}).get(topic, []),
                    histograms.get(name, {}).get(topic, []),
                )
                metrics["gap_tv"] = float(tv) if tv is not None else None
                if "gap_tv" in limits and (tv is None or tv > bounds["gap_tv"]):
                    failures.append(
                        {
                            "topic": topic,
                            "reason": "gap_tv" if tv is not None else "missing:gap_tv",
                        }
                    )
            topics[topic] = metrics
        runs.append(
            {
                "name": name,
                "duration_ns": report.end_ns - report.start_ns,
                "messages": sum(t["count"] for t in report.topics.values()),
                "findings": len(report.findings),
                "topics": topics,
                "added": diff["added"],
                "removed": diff["removed"],
                "finding_delta": diff["finding_delta"],
                "failures": failures,
                "passed": not failures,
            }
        )
    if not runs:
        raise ValueError("expected at least one candidate")
    return {
        "schema": 1,
        "baseline": baseline_name,
        "thresholds": limits,
        "passed": all(run["passed"] for run in runs),
        "runs": runs,
    }


def comparison_html(result: dict[str, Any]) -> str:
    """Offline side-by-side table with switchable metrics and topic filtering."""
    data = json.dumps(result, allow_nan=False).replace("<", r"\u003c")
    return (
        """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bagstrata | Regression history</title>
<style>
*{box-sizing:border-box}
body{font:15px system-ui;margin:0;background:#0d1926;color:#ecf5f5}
header{padding:16px 4%;background:#14283b;display:flex;align-items:center;gap:12px}
b{font-size:20px}header span{margin-left:auto;color:#88d7cf}
main{padding:24px 4%}h1{font-size:25px;margin:0 0 12px}
section{overflow:auto;border:1px solid #304658;border-radius:12px;margin:14px 0}
table{width:100%;border-collapse:collapse;background:#172839;font-variant-numeric:tabular-nums}
th,td{padding:16px;text-align:left;border-bottom:1px solid #304658;min-width:148px}
tr:first-child{background:#1c3348}tr:last-child>*{border:0}
th{overflow-wrap:anywhere}td:nth-child(2){color:#a3bbd2}
select,input{font:inherit;color:inherit;margin:8px 12px 8px 4px;padding:8px 12px;
background:#1c3348;border:1px solid #476278;border-radius:6px;max-width:65%}
.bad{color:#ff918f}.ok{color:#65d6bd}p,label{font-size:14px;color:#b9cedf}
small{display:block;color:#a3bbd2;margin-top:4px;font-weight:400}
</style>
<header><b>bagstrata</b><span>Offline comparison</span></header>
<main><h1>Regression history</h1>
<p id="limits"></p>
<label>Metric <select id="metric"></select></label>
<label>Topic <input type="search" id="filter" placeholder="Filter by name"></label>
<section><table id="grid"></table></section>
<p>Δ shows candidate minus baseline. Gate results cover all configured metrics.
A dash means the value is unavailable.</p></main>
<script type="application/json" id="data">"""
        + data
        + """</script><script>
const d=JSON.parse(document.getElementById('data').textContent);
const grid=document.getElementById('grid'),sel=document.getElementById('metric'),
q=document.getElementById('filter');
function add(p,t,v){const n=document.createElement(t);n.textContent=v;p.append(n);return n}
for(const k of ['rate_hz','max_gap_ms','p95_gap_ms','p95_abs_age_ms','gap_tv'])
add(sel,'option',k);
const limits=Object.entries(d.thresholds);
document.getElementById("limits").textContent=limits.length?
  "Maximum regressions · "+limits.map(([k,v])=>k+" ≤ "+v).join(" · "):
  "Exploratory comparison · no regression thresholds configured";
const fmt=x=>x==null?'—':Number(x.toPrecision(6)).toString();
function draw(){
grid.replaceChildren();const h=grid.insertRow();add(h,'th','Topic');
add(add(h,'th',d.baseline),'small','Baseline');
const names=new Set();
for(const r of d.runs){
 const a=add(h,'th',r.name);add(a,'small',r.messages+' messages · '+r.findings+' findings');
 if(limits.length)add(a,'div',r.passed?'Passed':'Regression').className=r.passed?'ok':'bad';
 for(const t of [...Object.keys(r.topics),...r.added,...r.removed])names.add(t)}
for(const t of [...names].sort()){
 if(!t.includes(q.value))continue;
 const row=grid.insertRow();add(row,'th',t);const base=add(row,'td','—');
 for(const r of d.runs){
 const cell=row.insertCell();
 if(r.added.includes(t)){cell.textContent='Added';continue}
 if(r.removed.includes(t)){cell.textContent='Removed';continue}
 if(!Object.hasOwn(r.topics,t)){cell.textContent='—';continue}
 const m=r.topics[t][sel.value];
 if(sel.value==='gap_tv'){cell.textContent=fmt(m)}
 else{base.textContent=fmt(m.baseline);cell.textContent=fmt(m.value);
 add(cell,'small','Δ '+fmt(m.delta)+(m.percent==null?'':' · '+fmt(m.percent)+'%'))}
 for(const f of r.failures)if(f.topic===t)add(cell,'div',f.reason).className='bad'
}}}
sel.onchange=q.oninput=draw;draw()</script></html>"""
    )
