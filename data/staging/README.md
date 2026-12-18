# Staging: standalone BESS from ISO/RTO interconnection queues

Nothing in this folder is live. `projects.json` is untouched by this batch.

| File | What it is |
|---|---|
| `iso-queue-bess.json` | 751 candidate rows in the `projects.json` schema, ready to review |
| `iso-queue-bess-held.json` | 225 suspected duplicates of rows already in `projects.json`, each with `held_match_id` and `held_reason` |
| `../../scripts/ingest_iso_queue_bess.py` | Builds both files from the raw queue files (read-only for `projects.json`) |
| `../../scripts/fetch-iso-queues.sh` | zsh, for the Mac: downloads all queue files into `data/queues/raw/` and re-runs the ingest |
| `../../scripts/merge_iso_queue_bess.py` | Appends the staged rows to `projects.json`. **Not run.** |

Snapshot pulled 2026-12-16 straight from each operator's own published file.

## Counts by ISO

| ISO | Staged | Staged MW | With MWh | Held | Source file |
|---|---|---|---|---|---|
| CAISO | 66 | 18,038 | 0 | 21 | [publicqueuereport.xlsx](https://www.caiso.com/documents/publicqueuereport.xlsx) (run 2026-12-16) |
| ERCOT | 483 | 96,578 | 0 | 76 | [Co-located Battery Identification Report](https://www.ercot.com/misapp/GetReports.do?reportTypeId=15933), "Stand-Alone" sheet (November 2026 GIS Report) |
| SPP | 78 | 13,498 | 0 | 123 | [GenerateActiveCSV](https://opsportal.spp.org/Studies/GenerateActiveCSV) (updated 2026-12-15) |
| NYISO | 80 | 12,465 | 78 | 4 | [NYISO-Interconnection-Queue.xlsx](https://www.nyiso.com/documents/20142/1407078/NYISO-Interconnection-Queue.xlsx) |
| ISO-NE | 44 | 9,925 | 0 | 1 | [IRTT public queue](https://irtt.iso-ne.com/reports/external) (15) plus [cluster queue xlsx](https://www.iso-ne.com/static-assets/documents/100042/interconnection-cluster-public-queue.xlsx) (29) |
| MISO | 0 | | | | Not reached from the cloud session (Cloudflare challenge). Run `scripts/fetch-iso-queues.sh` on the Mac |
| PJM | 0 | | | | Not reached from the cloud session (export API needs a key). Run `scripts/fetch-iso-queues.sh` on the Mac |
| **Total** | **751** | **150,504** | **78** | **225** | |

## Counts by status

Every row carries `status: "queued"` (the site's convention for all `iso-*`
rows). The ISO's own wording is kept verbatim in `queue_status`, and
`queue_stage` normalizes it:

| ISO | in_study | ia_pending | ia_executed | under_construction | suspended | unknown |
|---|---|---|---|---|---|---|
| CAISO | 16 | 0 | 49 | 0 | 1 | 0 |
| ERCOT | 385 | 0 | 98 | 0 | 0 | 0 |
| SPP | 63 | 6 | 3 | 0 | 2 | 5 |
| NYISO | 62 | 8 | 5 | 5 | 0 | 0 |
| ISO-NE | 44 | 0 | 0 | 0 | 0 | 0 |
| MISO | 107 | 0 | 3 | 0 | 0 | 0 |
| **Total** | **677** | **14** | **158** | **5** | **3** | **5** |

Stage rules: CAISO from the Interconnection Agreement Status and Suspension
Status columns; ERCOT `ia_executed` when an IA signed date, financial security and
notice to proceed, or energization approval is published (ERCOT publishes no
construction status, so none is inferred; the detail stays in `queue_status`);
rows whose queue file gives no state (104 MISO requests) are held, not staged; SPP from its Status text; NYISO from the
numeric project status code (10 = IA in progress, 11 = IA completed, 12 to 13
= construction or test; cluster projects are all in study); ISO-NE from the
IA and FAC columns.

## What counts as standalone

| ISO | Rule |
|---|---|
| CAISO | Every filled Type-1/2/3 column is "Storage" |
| ERCOT | Listed on ERCOT's own "Stand-Alone" sheet (no other project at the same POI with a similar name and same owner) |
| SPP | Generation Type = "Battery/Storage" (hybrids are "Hybrid") |
| NYISO | Type/Fuel = "ES" |
| ISO-NE | Fuel = "BAT" only; capacity-only (CNR, 0 net MW) requests tied to another queue position are skipped |
| MISO | fuelType = "Battery Storage" (reader written, not yet run on real data) |
| PJM | Fuel = "Storage" (reader written, not yet run on real data) |

Excluded everywhere: withdrawn, completed, in service / commercial operation.

## Row fields

Same schema as `projects.json`, with id `iso-<iso>-<queue id>` (matches the
earlier `iso-caiso-*`, `iso-ercot-*`, `iso-spp-*` rows). Added fields:
`requested_in_service_date` (as the queue publishes it; NYISO gives month
only), `queue_status`, `queue_stage`, `standalone`, and `queue_poi` and other
`queue_*` extras where published. `capacity_mwh` appears only where the queue
publishes it (NYISO). SPP and the ISO-NE cluster file publish no project name,
so those rows are named `"<ISO> queue <id> (<county>, <state>)"`, the same
pattern as the existing SPP rows.

- **Coordinates:** `lat` and `lng` are `null` on every row. No queue publishes them.
- **County:** `county_fips` comes from the Census 2020 county code list by
  name. 72 rows have no county (70 SPP rows list a nearest town instead; the
  raw text is in `city` or `queue_location_text`).
- **Capacity:** 7 rows have no MW (ERCOT reports self-limiting batteries as 0 MW).

## Duplicate check (held file)

Each staged row was compared with every BESS row in `projects.json`:

| Reason | Held |
|---|---|
| Same ISO and queue ID (already ingested earlier: 119 SPP, 13 CAISO, 8 ERCOT) | 140 |
| Same name and county (mostly EIA-860M rows) | 71 |
| Same county and near-identical capacity (rows with no published name) | 9 |
| Similar name (ratio 0.80 or higher) in same county | 4 |
| Same name and capacity | 1 |

Rows from the same ISO are matched only by queue ID, and names that differ
only by a phase number ("KCE NY 21" vs "KCE NY 29") are not treated as the
same project.

## Merging (after review)

```zsh
cd ~/path/to/usenergymap
python3 scripts/merge_iso_queue_bess.py --dry-run
python3 scripts/merge_iso_queue_bess.py
```

`--county-centroids` places each row at its Census 2020 county internal point
and sets `location_approximate: true`, like the earlier `iso-*` rows; rows with
no county are skipped and listed. `--allow-null-coords` appends rows with null
coordinates instead (they will not plot on the map). After merging, run
`python3 scripts/build_pages.py` and `npm run build:sample` as the EIA refresh
workflow does.
