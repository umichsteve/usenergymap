#!/usr/bin/env bash
# Checks that the cloud session cannot run (eia.gov, FERC eLibrary are blocked there).
# Run from the repo root on your Mac. Read-only for projects.json.
#   1. EIA-860M: stages a check of every eia- and hand-curated bess- row.
#   2. FERC Form 556: lists the docket sheets still unverified so they can be
#      read in a browser (eLibrary pages need JavaScript).
#   3. Hidden rows: re-checks the no-source BESS rows that are kept in
#      projects.json but hidden from the site, and flags any that now have an
#      EIA-860M plant with a matching name within 25 km (a possible source).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

python3 -m pip install --quiet pandas openpyxl
python3 scripts/verify_bess_eia860m.py

python3 - <<'PY'
import json
rows = json.load(open("projects_staging.json"))["rows"]
todo = [r for r in rows if r["verdict"] == "could_not_verify" and "ferc" in r["id"]]
P = {p["id"]: p for p in json.load(open("projects.json"))["projects"]}
print(f"\nFERC Form 556 rows still unverified: {len(todo)}")
for r in todo:
    print(f'{r["id"]}\t{r["name"]}\t{P[r["id"]].get("source")}')
PY

python3 - <<'PY'
import json, re
staged = json.load(open("projects_staging.json"))["rows"]
P = {p["id"]: p for p in json.load(open("projects.json"))["projects"]}
hidden = sorted({p["id"] for p in P.values() if p.get("hidden")} |
                {r["id"] for r in staged if (r.get("fields") or {}).get("hidden", {}).get("new") is True})
eia = {r["project_id"]: r for r in json.load(open("data/staging/bess_verification_staging.json"))["rows"]}
print(f"\nHidden no-source BESS rows re-checked against EIA-860M: {len(hidden)}")
found = 0
for pid in hidden:
    m = eia.get(pid, {})
    note = m.get("notes") or ""
    g = re.search(r"Matched EIA plant (eia-\d+) '(.*)' by (name|proximity) \(([\d.]+) km\)", note)
    flag = "no EIA match"
    if g:
        same = g.group(3) == "name" and float(g.group(4)) <= 25
        flag = ("POSSIBLE SOURCE, review: " if same else "different plant: ") + f"{g.group(1)} {g.group(2)} ({g.group(3)}, {g.group(4)} km)"
        found += same
    print(f'{pid}\t{P[pid]["name"]}\t{P[pid].get("capacity_mw")} MW\t{P[pid]["state"]}\t{flag}')
print(f"Possible sources found: {found}")
PY
