#!/bin/zsh
# Download every ISO/RTO interconnection queue file used by
# scripts/ingest_iso_queue_bess.py into data/queues/raw/ (gitignored), then
# re-run the ingest so data/staging/iso-queue-bess*.json cover all seven ISOs.
#
# Run from anywhere inside the repo on the Mac:
#   zsh scripts/fetch-iso-queues.sh
#
# Optional: export PJM_API_KEY=... first (free key from https://apiportal.pjm.com)
# so the PJM New Services Queue can be pulled without a browser.
#
# Read-only for projects.json. MISO and PJM could not be reached from the cloud
# session (MISO answers with a Cloudflare challenge, PJM's export API needs a
# key), which is why this script exists. The other five were fetched in the
# cloud and are re-fetched here so the staging files can be rebuilt in one go.

emulate -L zsh
setopt err_exit no_unset pipe_fail

cd "$(git rev-parse --show-toplevel)"
RAW=data/queues/raw
mkdir -p "$RAW" .cache/census
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"
typeset -a FAILED
FAILED=()

fetch() {
  # fetch NAME URL OUTFILE EXPECT   (EXPECT: xlsx | csv | json | html)
  local name=$1 url=$2 out=$3 expect=$4
  print -- "-> $name"
  if ! curl -fsSL --max-time 180 -A "$UA" -c .cache/cookies.txt -b .cache/cookies.txt -o "$out.tmp" "$url"; then
    print -- "   FAILED to download $url"; FAILED+=("$name"); rm -f "$out.tmp"; return 0
  fi
  local kind
  kind=$(file -b "$out.tmp")
  case $expect in
    xlsx) [[ $kind == *Excel* || $kind == *OOXML* || $kind == *Zip* ]] || { print -- "   not an xlsx ($kind)"; FAILED+=("$name"); rm -f "$out.tmp"; return 0 } ;;
    json) head -c 1 "$out.tmp" | grep -q '[[{]' || { print -- "   not JSON (probably a Cloudflare challenge)"; FAILED+=("$name"); rm -f "$out.tmp"; return 0 } ;;
    *) ;;
  esac
  mv "$out.tmp" "$out"
  print -- "   saved $out ($(wc -c < "$out" | tr -d ' ') bytes)"
}

# Census county codes (county name -> FIPS lookup)
fetch "Census county codes" \
  "https://www2.census.gov/geo/docs/reference/codes2020/national_county2020.txt" \
  .cache/census/national_county2020.txt txt

# CAISO public queue report
fetch CAISO "https://www.caiso.com/documents/publicqueuereport.xlsx" "$RAW/caiso.xlsx" xlsx

# ERCOT: newest "Co-located Battery Identification Report" (MIS report type 15933),
# whose "Stand-Alone" sheet is ERCOT's own standalone battery list.
print -- "-> ERCOT (finding newest Co-located Battery Identification Report)"
ERCOT_LIST=$(curl -fsSL --max-time 120 -A "$UA" "https://www.ercot.com/misapp/GetReports.do?reportTypeId=15933" || true)
ERCOT_ID=$(print -r -- "$ERCOT_LIST" | tr '<' '\n' \
  | awk '/Co-located_Battery_Identification_Report/{f=1} f && /doclookupId=/{print; exit}' \
  | grep -o 'doclookupId=[0-9]*' | cut -d= -f2 || true)
if [[ -n $ERCOT_ID ]]; then
  fetch ERCOT "https://www.ercot.com/misdownload/servlets/mirDownload?mimic_duns=000000000&doclookupId=$ERCOT_ID" "$RAW/ercot_standalone.xlsx" xlsx
else
  print -- "   could not find the report link"; FAILED+=(ERCOT)
fi

# SPP active queue CSV
fetch SPP "https://opsportal.spp.org/Studies/GenerateActiveCSV" "$RAW/spp.csv" csv

# NYISO interconnection queue workbook
fetch NYISO "https://www.nyiso.com/documents/20142/1407078/NYISO-Interconnection-Queue.xlsx" "$RAW/nyiso.xlsx" xlsx

# ISO-NE: legacy IRTT public queue (HTML table) plus the cluster queue workbook
fetch "ISO-NE (IRTT)" "https://irtt.iso-ne.com/reports/external" "$RAW/isone_irtt.html" html
fetch "ISO-NE (cluster)" "https://www.iso-ne.com/static-assets/documents/100042/interconnection-cluster-public-queue.xlsx" "$RAW/isone_cluster.xlsx" xlsx

# MISO GI queue JSON (the data behind the GI Interactive Queue page)
fetch MISO "https://www.misoenergy.org/api/giqueue/getprojects" "$RAW/miso.json" json

# PJM New Services Queue export
print -- "-> PJM"
if [[ -n ${PJM_API_KEY:-} ]]; then
  if curl -fsSL --max-time 300 -X POST -H "Ocp-Apim-Subscription-Key: $PJM_API_KEY" \
       -H "Content-Type: application/json" -d '{}' \
       -o "$RAW/pjm.xlsx.tmp" "https://services.pjm.com/PJMPlanningApi/api/Queue/ExportToXls" \
     && [[ $(file -b "$RAW/pjm.xlsx.tmp") == *Excel* || $(file -b "$RAW/pjm.xlsx.tmp") == *Zip* ]]; then
    mv "$RAW/pjm.xlsx.tmp" "$RAW/pjm.xlsx"; print -- "   saved $RAW/pjm.xlsx"
  else
    rm -f "$RAW/pjm.xlsx.tmp"; FAILED+=(PJM)
  fi
else
  print -- "   PJM_API_KEY not set"; FAILED+=(PJM)
fi

print
if (( ${#FAILED} )); then
  print -- "Not downloaded: ${(j:, :)FAILED}"
  print -- "Manual fallback:"
  print -- "  MISO: open https://www.misoenergy.org/api/giqueue/getprojects in Safari or Chrome,"
  print -- "        File > Save As  ->  $PWD/$RAW/miso.json"
  print -- "  PJM:  open https://www.pjm.com/planning/service-requests/services-request-status,"
  print -- "        click Export (Excel)  ->  save as $PWD/$RAW/pjm.xlsx"
  print -- "  Then re-run: python3 scripts/ingest_iso_queue_bess.py"
  print
fi

# Homebrew Python refuses system-wide installs (PEP 668), so install for the
# current user only, and only when openpyxl is missing.
python3 -c "import openpyxl" 2>/dev/null || python3 -m pip install --user --break-system-packages --quiet openpyxl
python3 scripts/ingest_iso_queue_bess.py
