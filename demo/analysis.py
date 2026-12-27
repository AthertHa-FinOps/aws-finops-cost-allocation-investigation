"""Reconcile a small synthetic cost ledger in memory with integer cents."""
from __future__ import annotations

import csv
import sqlite3
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data" / "costs.csv"
FIELDS = (
    "line_item_usage_account_id", "line_item_product_code", "line_item_resource_id",
    "line_item_usage_start_date", "line_item_line_item_type", "line_item_unblended_cost",
    "resource_tags_user_environment", "resource_tags_user_project", "resource_tags_user_owner",
)

def cents(raw):
    """Reject sub-cent, nonfinite and out-of-range amounts; no floating arithmetic."""
    try:
        value = Decimal(raw)
        if not value.is_finite() or value < 0 or value > Decimal("1000000000"):
            raise ValueError("Cost outside the demo range")
        if value != value.quantize(Decimal(".01")):
            raise ValueError("Cost must have at most two decimal places")
        return int(value * 100)
    except (InvalidOperation, TypeError) as error:
        raise ValueError("Invalid cost") from error


def load_costs(path=DATA):
    rows = []
    with Path(path).open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Unexpected cost dataset schema")
        for row in reader:
            if None in row or any(row[k] is None for k in FIELDS):
                raise ValueError("Unexpected number of columns")
            account, service, resource, day, kind, cost, *tags = (row[k].strip() for k in FIELDS)
            if not (account and service and resource and kind):
                raise ValueError("Incomplete resource identity")
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError("Date must use YYYY-MM-DD")
            rows.append((account, service, resource, day, kind, cents(cost), *tags))
    return rows


def reconcile(path=DATA, month="2026-01"):
    """Usage-only attribution; blank or whitespace-only required tags are missing."""
    if date.fromisoformat(month + "-01").isoformat()[:7] != month:
        raise ValueError("Month must use YYYY-MM")
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE costs(
            account TEXT, service TEXT, resource TEXT, day TEXT, kind TEXT,
            cents INTEGER, environment TEXT, project TEXT, owner TEXT)""")
        data = load_costs(path)
        db.executemany("INSERT INTO costs VALUES (?,?,?,?,?,?,?,?,?)", data)
        db.execute("""CREATE VIEW classified AS SELECT *,
            CASE WHEN environment='' OR project='' OR owner='' THEN 0 ELSE 1 END AS allocated
            FROM costs WHERE kind='Usage'""")
        services = [dict(row) for row in db.execute("""
            SELECT service, SUM(cents) AS billed_cents,
                SUM(CASE WHEN allocated=1 THEN cents ELSE 0 END) AS allocated_cents,
                SUM(CASE WHEN allocated=0 THEN cents ELSE 0 END) AS unallocated_cents
            FROM classified WHERE substr(day,1,7)=? GROUP BY service ORDER BY service
        """, (month,))]
        exceptions = [dict(row) for row in db.execute("""
            SELECT account, service, resource, environment, project, owner, SUM(cents) AS cents
            FROM classified WHERE substr(day,1,7)=? AND allocated=0
            GROUP BY account, service, resource, environment, project, owner
            ORDER BY cents DESC, account, resource
        """, (month,))]
        total = {key: sum(row[key] for row in services)
                 for key in ("billed_cents", "allocated_cents", "unallocated_cents")}
        source_total = sum(row[5] for row in data if row[3][:7] == month and row[4] == "Usage")
        if (total["billed_cents"] != source_total or
            total["allocated_cents"] + total["unallocated_cents"] != source_total or
            sum(row["cents"] for row in exceptions) != total["unallocated_cents"]):
            raise RuntimeError("Control totals do not reconcile")
        def share(part):
            return str((Decimal(part) * 100 / source_total).quantize(Decimal(".1"))) if source_total else None
        return {"month": month, **total,
                "allocation_coverage_pct": share(total["allocated_cents"]),
                "allocation_gap_pct": share(total["unallocated_cents"]),
                "annualised_gap_cents": 12 * total["unallocated_cents"],
                "service_totals": services, "exceptions": exceptions}
