"""Generate readable offline reports. No network, credentials or deployment."""
from __future__ import annotations
import argparse
import html
import json
from decimal import Decimal
from pathlib import Path

from analysis import reconcile
from controls import run_fixture

HERE = Path(__file__).resolve().parent

# Reuse the CRM portfolio's static cards, restrained colours, responsive grids,
# escaped text and table pattern. This report is read-only and needs no server.
CSS = """
:root{color-scheme:light;--ink:#193248;--muted:#526575;--line:#e2e8ee;--bg:#f3f6f9;--accent:#166b64;--nav:#17354c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,Segoe UI,sans-serif}
header{background:var(--nav);color:white;padding:20px 5vw;display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
header strong{font-size:20px}header a{color:#d9e8f1}nav{display:flex;gap:20px}
main{max-width:1200px;margin:auto;padding:24px 5vw 40px}h1{margin:0;font-size:31px;letter-spacing:-.8px}h2{font-size:20px;margin:0 0 10px}h3{font-size:15px;margin-bottom:6px}
p{margin:8px 0 12px}.muted{color:var(--muted);font-size:14px}.banner{background:#e4f3ef;color:#1c6055;border-radius:8px;padding:12px 15px;margin:15px 0 20px}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:18px}.stat,.card{background:white;border:1px solid var(--line);border-radius:10px;padding:18px}
.stat b{display:block;font-size:27px;letter-spacing:-.5px}.stat span{font-size:13px;color:var(--muted)}.card{margin-bottom:18px}
.bar-row{display:grid;grid-template-columns:45px 1fr 60px;gap:12px;align-items:center;margin:12px 0;font-size:13px}.bar-bg{height:12px;display:flex;background:#edf1f5;overflow:hidden;border-radius:4px}.allocated{background:#2c8b80}.gap{background:#d39543}
.table-wrap{overflow:auto}.table-wrap:focus{outline:3px solid #d39543;outline-offset:2px}.scroll-hint{display:none}table{width:100%;min-width:470px;border-collapse:collapse;font-size:13px;text-align:left}#exceptions table{min-width:550px}#controls table{min-width:790px}td,th{padding:10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word}th{background:#f2f6f9;color:var(--muted)}td.num,th.num{text-align:right;white-space:nowrap}.warn{color:#855105;font-weight:600}.good{color:#266a4d;font-weight:600}
footer{font-size:12px;color:var(--muted)}a:focus{outline:3px solid #d39543;outline-offset:2px}
@media(max-width:760px){.stats{grid-template-columns:1fr 1fr}main{padding:20px}.stat,.card{padding:14px}h1{font-size:25px}.scroll-hint{display:block;color:var(--muted);font-size:13px;margin:8px 0}}
"""
def esc(value):
    return html.escape(str(value), quote=True)

def money(value):
    return f"${Decimal(value)/100:,.2f}"

def pct(value):
    return "N/A" if value is None else esc(value) + "%"

def report(data, events):
    cards = (
        ("Scenario spend", money(data["billed_cents"])),
        ("Allocated", money(data["allocated_cents"])),
        ("Unallocated", money(data["unallocated_cents"])),
        ("Allocation gap", pct(data["allocation_gap_pct"])),
    )
    stats = "".join(f'<div class="stat"><span>{esc(label)}</span><b>{esc(value)}</b></div>' for label, value in cards)
    bars = ""
    service_rows = ""
    for row in data["service_totals"]:
        billed = row["billed_cents"]
        allocated = row["allocated_cents"]
        gap = row["unallocated_cents"]
        width = allocated / billed * 100 if billed else 0
        bars += (f'<div class="bar-row"><span>{esc(row["service"])}</span>'
                 f'<div class="bar-bg" aria-hidden="true"><div class="allocated" style="width:{width:.2f}%"></div>'
                 f'<div class="gap" style="width:{100-width if billed else 0:.2f}%"></div></div>'
                 f'<span>{width:.1f}%</span></div>')
        service_rows += (f'<tr><td>{esc(row["service"])}</td><td class="num">{money(billed)}</td>'
                         f'<td class="num">{money(allocated)}</td><td class="num">{money(gap)}</td></tr>')
    exception_rows = "".join(
        f'<tr><td>{esc(row["resource"])}</td><td>{esc(row["service"])}</td>'
        f'<td class="warn">{esc(", ".join(k.title() for k in ("environment","project","owner") if not row[k]))}</td>'
        f'<td class="num">{money(row["cents"])}</td></tr>' for row in data["exceptions"])
    event_rows = "".join(
        f'<tr><td>{esc(row["event_id"])}</td><td>{esc(row["region"])}</td>'
        f'<td>{esc(row["resource"] or "—")}</td>'
        f'<td class="{"good" if row["action"] == "compliant" else "warn" if row["action"] in ("mock_alert","coverage_gap","manual_review") else ""}">{esc(row["action"].replace("_"," ").title())}</td>'
        f'<td>{esc(", ".join(row["missing_tags"]) or row["reason"] or "—")}</td></tr>' for row in events)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>FinOps allocation review</title><style>{CSS}</style></head>
<body><header><strong>FinOps allocation review</strong><nav aria-label="Report navigation"><a href="#allocation">Allocation</a><a href="#exceptions">Exceptions</a><a href="#controls">Control replay</a></nav></header>
<main><h1>Cost allocation investigation</h1><p class="muted">Monthly sample · {esc(data["month"])} · Required tags: Environment, Project and Owner</p>
<div class="banner">Synthetic costs and simulated events only. No AWS calls, cloud deployment, billed savings or real notifications.</div>
<div class="stats">{stats}</div>
<section class="card" id="allocation"><h2>Service reconciliation</h2><p class="muted">Allocation coverage by service</p>{bars}
<p class="scroll-hint">Scroll table horizontally to see all amounts.</p><div class="table-wrap" tabindex="0" role="region" aria-label="Service totals"><table><thead><tr><th>Service</th><th class="num">Scenario spend</th><th class="num">Allocated</th><th class="num">Unallocated</th></tr></thead><tbody>{service_rows}</tbody></table></div>
<p class="muted">If this month's gap repeats for 12 months: {money(data["annualised_gap_cents"])} unattributed spend (illustrative annualisation).</p></section>
<section class="card" id="exceptions"><h2>Allocation exceptions</h2><p class="scroll-hint">Scroll table horizontally for missing tags and amounts.</p><div class="table-wrap" tabindex="0" role="region" aria-label="Resource exception details"><table><thead><tr><th>Resource (fictional)</th><th>Service</th><th>Missing tags</th><th class="num">Unallocated</th></tr></thead><tbody>{exception_rows}</tbody></table></div></section>
<section class="card" id="controls"><h2>Simulated detection control</h2><p class="muted">Five-minute grace period for S3 bucket creation, then a simulated tag-state sweep. Coverage gaps and unreadable events are flagged for review.</p>
<p class="scroll-hint">Scroll table horizontally for outcomes and details.</p><div class="table-wrap" tabindex="0" role="region" aria-label="Simulated event outcomes"><table><thead><tr><th>Event</th><th>Region</th><th>Resource</th><th>Outcome</th><th>Details</th></tr></thead><tbody>{event_rows}</tbody></table></div></section>
<footer>Offline portfolio sample · No database or source updates · Alerts shown here are mock results</footer></main></body></html>"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "output")
    args = parser.parse_args()
    folder = args.output.resolve()
    source_files = {(HERE / "data" / x).resolve() for x in ("costs.csv", "events.json")}
    if any((folder / name).resolve() in source_files for name in ("analysis.json", "index.html")):
        raise ValueError("Refusing to overwrite a source file")
    folder.mkdir(parents=True, exist_ok=True)
    data, events = reconcile(), run_fixture()
    (folder / "analysis.json").write_text(json.dumps({"costs": data, "events": events}, indent=2)+"\n", encoding="utf-8")
    (folder / "index.html").write_text(report(data, events), encoding="utf-8")
    print(f"Scenario: {money(data['billed_cents'])} spend, {money(data['unallocated_cents'])} unallocated ({pct(data['allocation_gap_pct'])})")
    print(f"Report: {folder / 'index.html'}")

if __name__ == "__main__":
    main()
