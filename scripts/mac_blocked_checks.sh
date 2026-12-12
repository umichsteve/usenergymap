#!/usr/bin/env bash
# Checks that the cloud session cannot run (eia.gov, FERC eLibrary are blocked there).
# Run from the repo root on your Mac. Read-only for projects.json.
#   1. EIA-860M: stages a check of every eia- and hand-curated bess- row.
#   2. FERC Form 556: lists the docket sheets still unverified so they can be
#      read in a browser (eLibrary pages need JavaScript).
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
