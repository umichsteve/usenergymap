#!/usr/bin/env python3
"""
Verify BESS rows in projects.json against the latest EIA-860M workbook.

Read-only for projects.json. Writes staging files only:
  data/staging/bess_verification_staging.json   one row per checked project
  data/staging/bess_verification_staging.csv
  data/staging/bess_verification_fixes.json     FIX entries for hand-curated bess- rows
                                                (same shape as data/research/record_fixes.json)

What it checks
  eia-  rows: the plant (by EIA Plant ID) in the Operating / Planned sheets, aggregated
              exactly as scripts/ingest_eia.py does. Compares status, capacity_mw,
              capacity_mwh, state, operator, county and year_online. A plant that has
              left both sheets is looked up in "Retired" and "Canceled or Postponed".
  bess- rows: hand-curated BESS matched to an EIA plant in the same state by name
              (strong containment) or proximity (<10 km). Compares status and capacity_mw
              (10% tolerance). No match -> could_not_verify (EIA has no such plant).

Run (needs network access to www.eia.gov):
  python3 -m pip install pandas openpyxl
  python3 scripts/verify_bess_eia860m.py
Env: EIA_MONTH=october_generator2026 to pin a file (same as ingest_eia.py).

Promote the hand-curated fixes after review:
  node scripts/apply-record-fixes.mjs --fixes data/staging/bess_verification_fixes.json
"""

import csv
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest_eia as ie  # noqa: E402

import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
TODAY = date.today().isoformat()
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
CAP_TOL = 0.10


def slug_month(slug):
    m = re.match(r"([a-z]+)_generator(\d{4})", slug)
    if not m or m.group(1) not in MONTHS:
        return None
    return f"{m.group(2)}-{MONTHS.index(m.group(1)) + 1:02d}"


def norm_name(s):
    s = re.sub(r"\b(bess|energy storage|storage|battery|solar\s*\+?\s*storage|project|center|facility|llc|phase\s*\w+)\b",
               "", str(s).lower())
    return re.sub(r"[^a-z0-9]+", "", s)


def km(a_lat, a_lng, b_lat, b_lng):
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = math.radians(b_lat - a_lat), math.radians(b_lng - a_lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def cap_close(a, b):
    if a is None or b is None:
        return a == b
    return abs(a - b) <= CAP_TOL * max(a, b)


def sheet(xlsx, name):
    try:
        df = pd.read_excel(xlsx, sheet_name=name, header=2)
    except ValueError:
        return pd.DataFrame()
    return df[df.get("Technology") == "Batteries"] if "Technology" in df.columns else pd.DataFrame()


def side_lookup(df, label):
    """Plant ID -> (label, plant name, state) for the Retired / Canceled sheets."""
    out = {}
    if df.empty:
        return out
    for _, r in df.iterrows():
        try:
            out[f"eia-{int(r['Plant ID'])}"] = (label, str(r.get("Plant Name", "")).strip(),
                                               str(r.get("Plant State", "")).strip())
        except (TypeError, ValueError):
            continue
    return out


def base_row(p, verdict, src_url, src_date, slug):
    return {
        "project_id": p["id"], "project_type": p["type"], "name": p["name"],
        "current_status": p.get("status"), "current_capacity_mw": p.get("capacity_mw"),
        "current_city": p.get("city"), "current_state": p.get("state"),
        "current_operator": p.get("operator"), "current_year_online": p.get("year_online"),
        "current_source": p.get("source"),
        "verdict": verdict, "reason": None,
        "source_status": None, "source_capacity_mw": None, "source_location": None,
        "source_developer": None, "source_in_service": None,
        "source_url": src_url, "source_title": f"EIA-860M {slug}", "source_date": src_date,
        "source_type": "eia", "changes_json": "{}", "promote": "n/a", "hold_reason": None,
        "notes": None, "checked_at": TODAY, "method": "scripts/verify_bess_eia860m.py",
    }


def fill_source(row, e):
    row["source_status"] = e["status"]
    row["source_capacity_mw"] = e.get("capacity_mw")
    row["source_location"] = f"{e.get('city')}, {e.get('state')}"
    row["source_developer"] = e.get("operator")
    row["source_in_service"] = e.get("year_online")


def main():
    slug, url = ie.latest_workbook()
    print(f"[verify] EIA-860M {slug}")
    xlsx = ie.download(slug, url)
    src_date = slug_month(slug)

    op_df, pl_df = sheet(xlsx, "Operating"), sheet(xlsx, "Planned")
    if op_df.empty:
        raise SystemExit("[verify] no battery rows in the Operating sheet; wrong file?")
    op = ie.aggregate_plants(op_df, status_override="operating")
    pl = ie.aggregate_plants(pl_df, status_override=None) if not pl_df.empty else []
    eia = {e["id"]: e for e in ie.merge_duplicate_eia_plants(op + pl)}
    gone = {}
    gone.update(side_lookup(sheet(xlsx, "Retired"), "retired"))
    gone.update(side_lookup(sheet(xlsx, "Canceled or Postponed"), "canceled or postponed"))
    print(f"[verify] {len(eia)} active EIA battery plants, {len(gone)} retired/canceled")

    data = json.loads((ROOT / "projects.json").read_text())
    projects = data["projects"]
    rows, fixes = [], []

    # eia- rows
    for p in (x for x in projects if x["id"].startswith("eia-")):
        e = eia.get(p["id"])
        if e is None:
            if p["id"] in gone:
                label = gone[p["id"]][0]
                row = base_row(p, "changed", url, src_date, slug)
                row["source_status"] = label
                row["changes_json"] = json.dumps({"status": {"old": p.get("status"), "new": label}})
                row["promote"] = "hold"
                row["hold_reason"] = "dataset has no retired/canceled status; next refresh drops the row"
                row["notes"] = f"Plant is in the EIA-860M '{label}' sheet."
            else:
                row = base_row(p, "could_not_verify", url, src_date, slug)
                row["reason"] = "other: plant ID not in any battery sheet of this file"
            rows.append(row)
            continue
        changes = {}
        for k in ("status", "capacity_mw", "capacity_mwh", "state", "operator", "year_online", "city"):
            if p.get(k) != e.get(k):
                changes[k] = {"old": p.get(k), "new": e.get(k)}
        row = base_row(p, "changed" if changes else "confirmed", url, src_date, slug)
        fill_source(row, e)
        if changes:
            row["changes_json"] = json.dumps(changes, sort_keys=True)
            row["promote"] = "hold"
            row["hold_reason"] = "eia- rows are rewritten by the monthly refresh workflow"
        rows.append(row)

    # hand-curated bess- rows
    by_state = {}
    for e in eia.values():
        by_state.setdefault(e["state"], []).append(e)
    for p in (x for x in projects if x["type"] == "bess" and x["id"].startswith("bess-")):
        pn, best = norm_name(p["name"]), None
        for e in by_state.get(p["state"], []):
            en = norm_name(e["name"])
            d = km(p["lat"], p["lng"], e["lat"], e["lng"])
            name_hit = en and pn and min(len(en), len(pn)) >= 8 and (en in pn or pn in en)
            if name_hit or d < 10:
                score = (0 if name_hit else 1, d)
                if best is None or score < best[0]:
                    best = (score, e, d, name_hit)
        if best is None:
            row = base_row(p, "could_not_verify", url, src_date, slug)
            row["reason"] = "other: no EIA-860M battery plant matches by name or within 10 km"
            rows.append(row)
            continue
        _, e, d, name_hit = best
        changes = {}
        if p.get("status") != e["status"]:
            changes["status"] = {"old": p.get("status"), "new": e["status"]}
        if not cap_close(p.get("capacity_mw"), e.get("capacity_mw")):
            changes["capacity_mw"] = {"old": p.get("capacity_mw"), "new": e.get("capacity_mw")}
        row = base_row(p, "changed" if changes else "confirmed", url, src_date, slug)
        fill_source(row, e)
        row["notes"] = (f"Matched EIA plant {e['id']} '{e['name']}' by "
                        f"{'name' if name_hit else 'proximity'} ({d:.1f} km).")
        if changes:
            row["changes_json"] = json.dumps(changes, sort_keys=True)
            # Proximity-only matches can hit a neighbouring plant: hold those for review.
            row["promote"] = "ready" if name_hit else "hold"
            if not name_hit:
                row["hold_reason"] = "matched by proximity only"
            else:
                fields = {k: v["new"] for k, v in changes.items()}
                fields["source"] = ie.SOURCE_URL
                fixes.append({"id": p["id"], "action": "FIX", "new_id": None, "fields": fields,
                              "sources": [url],
                              "rationale": f"EIA-860M {slug}: {row['notes']}"})
        rows.append(row)

    rows.sort(key=lambda r: -(r["current_capacity_mw"] or 0))
    STAGING.mkdir(parents=True, exist_ok=True)
    (STAGING / "bess_verification_staging.json").write_text(json.dumps(
        {"table": "bess_verification_staging", "generated": TODAY, "eia_file": slug, "rows": rows}, indent=2))
    with open(STAGING / "bess_verification_staging.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (STAGING / "bess_verification_fixes.json").write_text(json.dumps(fixes, indent=2))

    from collections import Counter
    print(f"[verify] {len(rows)} rows:", dict(Counter(r["verdict"] for r in rows)),
          "| ready fixes:", len(fixes))


if __name__ == "__main__":
    main()
