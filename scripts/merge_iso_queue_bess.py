#!/usr/bin/env python3
"""Append the staged ISO queue BESS rows to projects.json.

NOT RUN as part of the staging PR. Review data/staging/iso-queue-bess.json
first (and move any row you decide is a duplicate into the held file, or
delete it). Rows in data/staging/iso-queue-bess-held.json are never merged.

No interconnection queue publishes coordinates, so every staged row has
lat/lng = null. The map needs a point, so pick one:

  --county-centroids   fill lat/lng with the Census 2020 Gazetteer county
                       internal point (2020 vintage to match the county_fips
                       codes in staging; Connecticut still has 8 counties there) and set location_approximate: true
                       (same convention as the earlier iso-* rows). Rows
                       without a county are skipped and listed.
  --allow-null-coords  append rows with null lat/lng as they are (the map
                       will not plot them; exports and counts will include them)

Other transforms at merge time:
  * city: when the queue gives none, the county name without "County"
    (matches the earlier iso-spp-* rows)
  * keys whose value is null are dropped, except lat/lng under
    --allow-null-coords
  * ids already in projects.json are skipped (re-runs are safe)

Surgical text edit like scripts/merge_spp_queue.py: existing records stay
byte-for-byte identical; new records go just before the array closes.

Usage:
  python3 scripts/merge_iso_queue_bess.py --county-centroids [--dry-run]
"""

import argparse
import csv
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = ROOT / "projects.json"
STAGED = ROOT / "data/staging/iso-queue-bess.json"
GAZ_URL = ("https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
           "2020_Gazetteer/2020_Gaz_counties_national.zip")
GAZ_CACHE = ROOT / ".cache/census/2020_Gaz_counties_national.txt"


def project_to_lines(obj):
    out = ["    {"]
    items = list(obj.items())
    for i, (k, v) in enumerate(items):
        comma = "," if i < len(items) - 1 else ""
        out.append(f"      {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}{comma}")
    out.append("    }")
    return "\n".join(out)


def load_gazetteer():
    if not GAZ_CACHE.exists():
        GAZ_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(GAZ_URL, timeout=120) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        name = next(n for n in z.namelist() if n.endswith(".txt"))
        GAZ_CACHE.write_bytes(z.read(name))
    pts = {}
    rd = csv.reader(io.StringIO(GAZ_CACHE.read_text(encoding="utf-8", errors="replace")), delimiter="\t")
    h = [c.strip() for c in next(rd)]
    for r in rd:
        d = dict(zip(h, (c.strip() for c in r)))
        pts[d["GEOID"]] = (round(float(d["INTPTLAT"]), 4), round(float(d["INTPTLONG"]), 4))
    return pts


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--county-centroids", action="store_true")
    g.add_argument("--allow-null-coords", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not a.allow_null_coords:
        a.county_centroids = True  # default: county centre points, flagged approximate

    text = PROJECTS.read_text()
    existing_ids = {p["id"] for p in json.loads(text)["projects"]}
    staged = json.loads(STAGED.read_text())["projects"]
    pts = load_gazetteer() if a.county_centroids else {}

    add, skipped_dupe, skipped_nocounty = [], [], []
    for r in staged:
        if r["id"] in existing_ids:
            skipped_dupe.append(r["id"])
            continue
        r = dict(r)
        if not r.get("city") and r.get("county_name"):
            r["city"] = re.sub(r"\s+(County|Parish)$", "", r["county_name"])
        if a.county_centroids and (r.get("lat") is None or r.get("lng") is None):
            pt = pts.get(r.get("county_fips") or "")
            if not pt:
                skipped_nocounty.append(r["id"])
                continue
            r["lat"], r["lng"] = pt
            r["location_approximate"] = True
        keep_null = {"lat", "lng"} if a.allow_null_coords else set()
        r = {k: v for k, v in r.items() if v is not None or k in keep_null}
        add.append(r)

    print(f"[merge] staged rows: {len(staged)}  to append: {len(add)}  "
          f"already present: {len(skipped_dupe)}  skipped (no county point): {len(skipped_nocounty)}")
    for i in skipped_nocounty:
        print("   no county:", i)
    if a.dry_run or not add:
        return

    close = re.search(r"\n    \}\n  \],\n", text)
    if not close:
        sys.exit("could not find the closing `  ],` of the projects array")
    pos = close.start() + len("\n    }")
    text = text[:pos] + ",\n" + ",\n".join(project_to_lines(o) for o in add) + text[pos:]
    data = json.loads(text)
    ids = [p["id"] for p in data["projects"]]
    assert len(ids) == len(set(ids)), "duplicate ids after merge"
    PROJECTS.write_text(text)
    print(f"[merge] projects.json now has {len(ids)} projects")


if __name__ == "__main__":
    main()
