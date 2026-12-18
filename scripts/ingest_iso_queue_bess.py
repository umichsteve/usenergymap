#!/usr/bin/env python3
"""Stage standalone battery storage (BESS) projects from the ISO/RTO
interconnection queues, straight from each operator's own published file.

Read-only for projects.json. Writes:
  data/staging/iso-queue-bess.json       candidate rows (projects.json schema)
  data/staging/iso-queue-bess-held.json  suspected duplicates of existing rows,
                                         each with the matching existing row id

Raw queue files are expected in --raw-dir (default data/queues/raw/, which is
gitignored). scripts/fetch-iso-queues.sh downloads them on the Mac. Any ISO
whose file is missing is skipped and reported.

  CAISO   caiso.xlsx            https://www.caiso.com/documents/publicqueuereport.xlsx
  ERCOT   ercot_standalone.xlsx Co-located Battery Identification Report
                                (sheet "Stand-Alone"), ERCOT MIS report type 15933
  SPP     spp.csv               https://opsportal.spp.org/Studies/GenerateActiveCSV
  NYISO   nyiso.xlsx            https://www.nyiso.com/documents/20142/1407078/NYISO-Interconnection-Queue.xlsx
  ISO-NE  isone_irtt.html       https://irtt.iso-ne.com/reports/external (legacy QP queue)
          isone_cluster.xlsx    https://www.iso-ne.com/static-assets/documents/100042/interconnection-cluster-public-queue.xlsx
  MISO    miso.json             https://www.misoenergy.org/api/giqueue/getprojects
  PJM     pjm.xlsx              PJM New Services Queue export (planning API)

Standalone rule per ISO (hybrids and co-located batteries are excluded):
  CAISO   every Type-1/2/3 that is filled in is "Storage"
  ERCOT   listed on ERCOT's own "Stand-Alone" sheet
  SPP     Generation Type == "Battery/Storage"
  NYISO   Type/Fuel == "ES"
  ISO-NE  Fuel Type == "BAT" (not "SUN BAT", "WAT BAT", ...)
  MISO    fuelType == "Battery Storage"
  PJM     Fuel == "Storage"

Coordinates are never invented: lat/lng stay null (no queue publishes them).
county_fips is looked up from the Census 2020 county code list by county name.

Usage:
  python3 scripts/ingest_iso_queue_bess.py [--raw-dir DIR] [--census FILE]
"""

import argparse
import csv
import datetime as dt
import difflib
import html
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = ROOT / "projects.json"
OUT = ROOT / "data/staging/iso-queue-bess.json"
HELD = ROOT / "data/staging/iso-queue-bess-held.json"
CENSUS_URL = "https://www2.census.gov/geo/docs/reference/codes2020/national_county2020.txt"

SRC = {
    "CAISO": ("https://www.caiso.com/documents/publicqueuereport.xlsx",
              "CAISO queue (current)"),
    "ERCOT": ("https://www.ercot.com/misapp/GetReports.do?reportTypeId=15933",
              "ERCOT GIS Report (Stand-Alone Battery list)"),
    "SPP": ("https://opsportal.spp.org/Studies/GenerateActiveCSV",
            "SPP interconnection queue (current)"),
    "NYISO": ("https://www.nyiso.com/documents/20142/1407078/NYISO-Interconnection-Queue.xlsx",
              "NYISO interconnection queue (current)"),
    "ISO-NE": ("https://irtt.iso-ne.com/reports/external",
               "ISO-NE interconnection request queue (current)"),
    "ISO-NE-CLUSTER": ("https://www.iso-ne.com/static-assets/documents/100042/interconnection-cluster-public-queue.xlsx",
                       "ISO-NE interconnection request queue (current)"),
    "MISO": ("https://www.misoenergy.org/planning/resource-utilization/GI_Queue/gi-interactive-queue/",
             "MISO generator interconnection queue (current)"),
    "PJM": ("https://www.pjm.com/planning/service-requests/services-request-status",
            "PJM New Services Queue (current)"),
}

STAGES = ["in_study", "ia_pending", "ia_executed", "under_construction", "suspended", "unknown"]


# ---------------------------------------------------------------- helpers

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-")


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def clean_mw(v):
    f = num(v)
    if not f:
        return None  # ERCOT reports self-limiting batteries as 0 MW
    return int(f) if f == int(f) else round(f, 2)


def to_date(v):
    """Return ISO date string (or YYYY-MM when only month is published)."""
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        if v.year <= 1900:
            return None
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v).strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%Y %I:%M:%S %p"):
        try:
            d = dt.datetime.strptime(s, fmt)
            return None if d.year <= 1900 else d.date().isoformat()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})-(\d{4})", s)  # NYISO "MM-YYYY"
    if m:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    return None


def year_of(d):
    return int(d[:4]) if d else None


def clean_text(s):
    """Collapse whitespace and turn en/em dashes into plain hyphens."""
    return re.sub(r"\s+", " ", str(s or "")).replace("\u2013", "-").replace("\u2014", "-").strip()


def title(s):
    s = clean_text(s)
    if s.isupper() and len(s) > 4:
        s = s.title()
        s = re.sub(r"\b(Bess|Llc|Ii|Iii|Iv|Lp|Ess)\b", lambda m: m.group(1).upper(), s)
    return s


class Counties:
    def __init__(self, path):
        self.by = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines()[1:]:
            p = line.split("|")
            if len(p) < 5:
                continue
            st, fips, name = p[0], p[1] + p[2], p[4]
            self.by[(st, self.key(name))] = (name, fips)

    @staticmethod
    def key(name):
        s = str(name or "").lower().replace("st.", "saint").replace("ste.", "sainte")
        s = re.sub(r"\b(county|parish|borough|city and borough|census area|municipality)\b", "", s)
        return re.sub(r"[^a-z]", "", s)

    def lookup(self, state, county):
        if not county or not state:
            return None, None
        raw = str(county).strip()
        if raw.upper() in ("NA", "N/A", "TBD", ""):
            return None, None
        # Some queues list two counties ("Kern/Tulare"); use the first.
        if re.fullmatch(r"l\.?\s*a\.?( county)?", raw, re.I):
            raw = "Los Angeles"
        first = re.split(r"\s*(?:/|;|,| and | & )\s*", raw)[0]
        hit = self.by.get((state, self.key(first)))
        if not hit and state == "NY" and self.key(first) == "nassu":  # NYISO typo
            hit = self.by.get((state, "nassau"))
        return hit if hit else (None, None)


# ---------------------------------------------------------------- readers

def xlsx_rows(path, sheet):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    return [list(r) for r in wb[sheet].iter_rows(values_only=True)]


def read_caiso(raw, asof_hint):
    f = raw / "caiso.xlsx"
    if not f.exists():
        return None
    rows = xlsx_rows(f, "Grid GenerationQueue")
    m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", str(rows[0][0]))
    asof = to_date(m.group(1)) if m else asof_hint
    h = [str(x or "").replace("\n", " ").strip() for x in rows[3]]
    ix = {k: h.index(k) for k in h if k}
    out = []
    for r in rows[4:]:
        if r[ix["Queue Position"]] is None:
            continue
        types = [r[ix[t]] for t in ("Type-1", "Type-2", "Type-3") if r[ix[t]]]
        if not types or any(t != "Storage" for t in types):
            continue
        app = str(r[ix["Application Status"]] or "").strip()
        ia = str(r[ix["Interconnection Agreement  Status"]] or "").strip() if "Interconnection Agreement  Status" in ix else ""
        susp = str(r[ix["Suspension Status"]] or "").strip()
        stage = ("ia_executed" if ia == "Executed" else
                 "ia_pending" if ia in ("In Progress", "Filed Unexecuted") else "in_study")
        if susp and susp.lower() not in ("not suspended", "none"):
            stage = "suspended"
        cod = to_date(r[ix["Current On-line Date"]])
        out.append(dict(
            iso="CAISO", queue_id=str(r[ix["Queue Position"]]).strip(),
            name=title(r[ix["Project Name"]]), operator=None,
            state=str(r[ix["State"]] or "").strip() or None,
            county=r[ix["County"]], city=None,
            mw=clean_mw(r[ix["Net MWs to Grid"]]), mwh=None,
            queue_status=", ".join(x for x in (app, ("IA " + ia) if ia else "", susp) if x),
            stage=stage, in_service=cod, asof=asof,
            extra={"poi": r[ix["Station or Transmission Line"]], "utility": r[ix["Utility"]]},
        ))
    return out


def read_ercot(raw, asof_hint):
    f = raw / "ercot_standalone.xlsx"
    if not f.exists():
        return None
    rows = xlsx_rows(f, "Stand-Alone")
    asof = asof_hint
    for r in rows[:10]:
        m = re.search(r"Based on (?:the )?(\w+) (\d{4}) GIS Report", str(r[0] or ""))
        if m:
            asof = dt.datetime.strptime(m.group(1)[:3] + " 1 " + m.group(2), "%b %d %Y").date().isoformat()[:7]
    hi = next(i for i, r in enumerate(rows) if r and r[0] == "INR")
    h = [str(x or "").strip() for x in rows[hi]]
    out = []
    for r in rows[hi + 1:]:
        inr = r[0]
        if not inr or not re.match(r"\d\dINR\d+", str(inr)):
            continue
        ia = r[h.index("IA Signed")]
        ia_d = to_date(ia)
        fin = str(r[12] or "").strip()  # Financial Security and Notice to Proceed
        energized = to_date(r[h.index("Approved for Energization")])
        # ERCOT does not publish a construction status. Financial security,
        # notice to proceed and energization approval are kept verbatim in
        # queue_status; the normalized stage stays at ia_executed so the site
        # never claims "under construction" on an inference.
        stage = "ia_executed" if (ia_d or energized or fin == "Yes") else "in_study"
        status_bits = [str(r[h.index("Project Status")] or "").strip()]
        status_bits.append(f"IA signed {ia_d}" if ia_d else "no IA")
        if fin == "Yes":
            status_bits.append("financial security and NTP provided")
        if energized:
            status_bits.append(f"approved for energization {energized}")
        cod = to_date(r[h.index("Projected COD")])
        out.append(dict(
            iso="ERCOT", queue_id=str(inr).strip(), name=title(r[1]),
            operator=title(r[h.index("Interconnecting Entity")]) or None,
            state="TX", county=r[h.index("County")], city=None,
            mw=clean_mw(r[h.index("Capacity (MW)")]), mwh=None,
            queue_status="; ".join(status_bits), stage=stage, in_service=cod, asof=asof,
            extra={"poi": r[h.index("POI Location")], "ia_signed_date": ia_d,
                   "cdr_zone": r[h.index("CDR Reporting Zone")]},
        ))
    return out


def read_spp(raw, asof_hint):
    f = raw / "spp.csv"
    if not f.exists():
        return None
    lines = f.read_text(encoding="utf-8-sig").splitlines()
    m = re.search(r"(\d{1,2}/\d{1,2}/\d{4})", lines[0])
    asof = to_date(m.group(1)) if m else asof_hint
    rd = list(csv.reader(lines[1:]))
    h = [x.strip() for x in rd[0]]
    out = []
    for r in rd[1:]:
        if len(r) < len(h):
            continue
        d = dict(zip(h, r))
        if d["Generation Type"].strip().lower() != "battery/storage":
            continue
        st = d["Status"].strip()
        if "COMMERCIAL OPERATION" in st or d["Date Withdrawn"].strip():
            continue
        stage = ("suspended" if "SUSPENSION" in st else
                 "ia_executed" if "IA FULLY EXECUTED" in st else
                 "ia_pending" if st == "IA PENDING" else
                 "unknown" if st in ("", "None") else "in_study")
        loc = d["Nearest Town or County"].strip()
        county = loc if re.search(r"county|parish", loc, re.I) else None
        city = None if county else (title(loc) or None)
        cod = to_date(d["In-Service Date"]) or to_date(d["Commercial Operation Date"])
        out.append(dict(
            iso="SPP", queue_id=d["Generation Interconnection Number"].strip(),
            name=None, operator=None, state=d["State"].strip() or None,
            county=county, city=city, mw=clean_mw(d["Capacity"] or d["MAX Summer MW"]),
            mwh=None, queue_status=st or "None", stage=stage, in_service=cod, asof=asof,
            extra={"poi": d["Substation or Line"], "cluster": d["Current Cluster"]},
        ))
    return out


NYISO_STATUS = {
    1: ("Scoping meeting pending", "in_study"), 2: ("FES pending", "in_study"),
    3: ("FES in progress", "in_study"), 4: ("SRIS/SIS pending", "in_study"),
    5: ("SRIS/SIS in progress", "in_study"), 6: ("SRIS/SIS approved", "in_study"),
    7: ("FS pending", "in_study"), 8: ("Rejected cost allocation / next FS", "in_study"),
    9: ("FS in progress", "in_study"), 10: ("Accepted cost allocation / IA in progress", "ia_pending"),
    11: ("IA completed", "ia_executed"), 12: ("Under construction", "under_construction"),
    13: ("In service for test", "under_construction"),
}


def read_nyiso(raw, asof_hint):
    f = raw / "nyiso.xlsx"
    if not f.exists():
        return None
    out = []
    for sheet, cluster in (("Interconnection Queue", False), (" Cluster Projects", True)):
        rows = xlsx_rows(f, sheet)
        h = [str(x or "").strip() for x in rows[0]]
        ix = {k: i for i, k in enumerate(h)}
        for r in rows[1:]:
            if not r or not r[0] or str(r[ix["Type/ Fuel"]] or "").strip() != "ES":
                continue
            code = int(num(r[ix["Project Status #"]]) or 0)
            if code in (0, 14, 15):
                continue
            if cluster:
                label, stage = f"Cluster study (NYISO status {code})", "in_study"
            else:
                label, stage = NYISO_STATUS.get(code, (f"NYISO status {code}", "unknown"))
                label = f"{label} (NYISO status {code})"
            upd = to_date(r[ix["Last Updated Date"]])
            cod = to_date(r[ix["Proposed COD"]])
            dev_col = "Interconnection Customer Name" if cluster else "Developer/Interconnection Customer"
            out.append(dict(
                iso="NYISO", queue_id=str(r[0]).strip(), name=title(r[ix["Project Name"]]),
                operator=title(r[ix[dev_col]]) or None, state=str(r[ix["State"]] or "").strip() or None,
                county=r[ix["County"]], city=None, mw=clean_mw(r[ix["SP (MW)"]]),
                mwh=clean_mw(r[ix["Energy Storage Capability"]]), queue_status=label, stage=stage,
                in_service=cod, asof=asof_hint,
                extra={"poi": r[ix["Points of Interconnection"]], "zone": r[ix["NYISO Zone"]],
                       "queue_last_updated": upd,
                       "min_duration_hours": num(r[ix["Minimum_Duration Full Discharge"]])},
            ))
    return out


def read_isone(raw, asof_hint):
    out = []
    found = False
    f = raw / "isone_irtt.html"
    if f.exists():
        found = True
        t = f.read_text(encoding="utf-8", errors="replace")
        ths = [html.unescape(re.sub("<[^>]+>", "", x)).strip()
               for x in re.findall(r"<th[^>]*>(.*?)</th>", t, re.S)]
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S):
            c = [html.unescape(re.sub("<[^>]+>", "", x)).strip()
                 for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if len(c) < 30:
                continue
            d = dict(zip(ths[:len(c)], c))
            if c[29] != "A" or c[7] != "BAT":
                continue
            net = num(c[8]) or 0
            if net == 0 and c[17] == "CNR":
                continue  # capacity-only request for an existing queue position
            ia, fac, sis = c[27], c[26], c[18]
            stage = ("ia_executed" if ia else "ia_pending" if fac else "in_study")
            out.append(dict(
                iso="ISO-NE", queue_id=c[1], name=title(c[5]), operator=None,
                state=c[12] or None, county=c[11], city=None, mw=clean_mw(c[8] or c[9]),
                mwh=None,
                queue_status="Active" + (f", {c[0]}" if c[0] else "") + f", service {c[17]}"
                             + (f", IA {ia}" if ia else ""),
                stage=stage, in_service=to_date(c[13]), asof=asof_hint,
                extra={"poi": c[16], "load_zone": c[22], "queue_last_updated": to_date(c[2]),
                       "_src": "ISO-NE"},
            ))
    f = raw / "isone_cluster.xlsx"
    if f.exists():
        found = True
        rows = xlsx_rows(f, "Public Queue")
        for r in rows[3:]:
            if not r or not r[3] or r[8] != "BAT" or r[7] != "BAT":
                continue
            if r[0] and str(r[0]).lower().startswith("withdraw"):
                continue
            stage_map = {"CEW": "in_study", "Cluster Study": "in_study", "Cluster Restudy": "in_study",
                         "Facilities Study": "in_study", "IA Negotiation": "ia_pending"}
            out.append(dict(
                iso="ISO-NE", queue_id=str(r[3]).strip(), name=None, operator=None,
                state=r[16], county=r[15], city=None, mw=clean_mw(r[11] or r[13]), mwh=None,
                queue_status=f"{r[0]} ({r[1]})", stage=stage_map.get(r[0], "unknown"),
                in_service=to_date(r[23]) if len(r) > 23 else None,
                asof=asof_hint,
                extra={"poi": r[18], "load_zone": r[17], "_src": "ISO-NE-CLUSTER"},
            ))
    return out if found else None


def read_miso(raw, asof_hint):
    """MISO GI queue JSON (array of objects). Field names follow MISO's public
    API; the reader tolerates missing keys. Untested against a live pull from
    this session (MISO blocks cloud IPs)."""
    f = raw / "miso.json"
    if not f.exists():
        return None
    data = json.loads(f.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("data") or data.get("projects") or []
    out = []
    for d in data:
        if str(d.get("fuelType", "")).strip().lower() != "battery storage":
            continue
        app = str(d.get("applicationStatus", "")).strip()
        if app.lower() in ("withdrawn", "done", "completed", "in service"):
            continue
        post = str(d.get("postGIAStatus") or "").strip()
        phase = str(d.get("studyPhase") or "").strip()
        stage = ("ia_executed" if "GIA" in app or post else
                 "suspended" if "suspend" in (app + post).lower() else "in_study")
        cod = to_date(d.get("negInService") or d.get("inService"))
        out.append(dict(
            iso="MISO", queue_id=str(d.get("projectNumber", "")).strip(), name=None,
            operator=None, state=d.get("state"), county=d.get("county"), city=None,
            mw=clean_mw(d.get("summerNetMW") or d.get("winterNetMW")), mwh=None,
            queue_status=", ".join(x for x in (app, phase, post) if x) or "Active",
            stage=stage, in_service=cod, asof=asof_hint,
            extra={"poi": d.get("poiName"), "utility": d.get("transmissionOwner")},
        ))
    return out


def read_pjm(raw, asof_hint):
    """PJM New Services Queue export (xlsx). Column names are matched loosely.
    Untested against a live pull from this session (PJM's API needs a key)."""
    f = raw / "pjm.xlsx"
    if not f.exists():
        return None
    import openpyxl
    ws = openpyxl.load_workbook(f, read_only=True, data_only=True).worksheets[0]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    hi = next(i for i, r in enumerate(rows) if r and any(str(x or "").strip() in ("Project ID", "Queue Number") for x in r))
    h = [str(x or "").strip() for x in rows[hi]]

    def col(*names):
        for n in names:
            if n in h:
                return h.index(n)
        return None
    c_id, c_name = col("Project ID", "Queue Number"), col("Name", "Project Name")
    c_st, c_cty, c_stat = col("State"), col("County"), col("Status")
    c_fuel, c_mw = col("Fuel", "Fuel Type"), col("MW Energy", "Maximum Facility Output", "MFO")
    c_cod = col("Projected In Service Date", "Revised In Service Date", "Projected In-Service Date")
    c_to = col("Transmission Owner")
    out = []
    for r in rows[hi + 1:]:
        if not r or c_id is None or not r[c_id]:
            continue
        if str(r[c_fuel] or "").strip().lower() != "storage":
            continue
        st = str(r[c_stat] or "").strip()
        if st.lower() in ("withdrawn", "in service", "deactivated", "retracted"):
            continue
        stage = ("under_construction" if "construction" in st.lower() else
                 "suspended" if "suspend" in st.lower() else
                 "ia_executed" if st.lower() in ("engineering and procurement", "partially in service - under construction") else
                 "in_study")
        out.append(dict(
            iso="PJM", queue_id=str(r[c_id]).strip(), name=title(r[c_name]) if c_name is not None else None,
            operator=None, state=r[c_st] if c_st is not None else None,
            county=r[c_cty] if c_cty is not None else None, city=None,
            mw=clean_mw(r[c_mw]) if c_mw is not None else None, mwh=None,
            queue_status=st or "Active", stage=stage,
            in_service=to_date(r[c_cod]) if c_cod is not None else None, asof=asof_hint,
            extra={"utility": r[c_to] if c_to is not None else None},
        ))
    return out


READERS = [("CAISO", read_caiso), ("ERCOT", read_ercot), ("SPP", read_spp),
           ("NYISO", read_nyiso), ("ISO-NE", read_isone), ("MISO", read_miso), ("PJM", read_pjm)]


# ---------------------------------------------------------------- build rows

def build_row(c, counties):
    iso = c["iso"]
    src_key = c["extra"].pop("_src", iso)
    url, label = SRC[src_key]
    county_name, fips = counties.lookup(c["state"], c["county"])
    if not county_name and c["county"] and str(c["county"]).strip().upper() not in ("NA", "N/A"):
        c["extra"]["location_text"] = str(c["county"]).strip()  # not a Census county name
    name = c["name"] or f"{iso} queue {c['queue_id']}" + (
        f" ({county_name.replace(' County', '')}, {c['state']})" if county_name else
        f" ({c['city']}, {c['state']})" if c["city"] else "")
    row = {
        "_synthetic_name": not c["name"],
        "id": f"iso-{slug(iso)}-{slug(c['queue_id'])}",
        "type": "bess",
        "name": name,
    }
    if c["operator"]:
        row["operator"] = c["operator"]
    row.update({
        "city": c["city"],
        "state": c["state"],
        "county_name": county_name,
        "county_fips": fips,
        "lat": None,
        "lng": None,
        "capacity_mw": c["mw"],
    })
    if c["mwh"]:
        row["capacity_mwh"] = c["mwh"]
    row.update({
        "status": "queued",
        "year_online": year_of(c["in_service"]),
        "requested_in_service_date": c["in_service"],
        "source": url,
        "source_label": label,
        "queue_id": c["queue_id"],
        "iso": iso,
        "queue_asof": c["asof"],
        "queue_status": c["queue_status"],
        "queue_stage": c["stage"],
        "standalone": True,
    })
    for k, v in c["extra"].items():
        if v not in (None, ""):
            row[f"queue_{k}" if not k.startswith(("queue_", "ia_", "min_")) else k] = (
                clean_text(v) if isinstance(v, str) else v)
    return row


NAME_STOP = {"energy", "storage", "battery", "bess", "ess", "project", "llc", "the", "facility",
             "center", "station", "system", "systems", "lp", "inc", "power", "grid", "hybrid"}


def name_key(s):
    toks = re.findall(r"[a-z0-9]+", str(s or "").lower())
    return " ".join(t for t in toks if t not in NAME_STOP)


def county_key(s):
    return Counties.key(s) if s else ""


NUM_TOK = re.compile(r"^(\d+[a-z]?|[ivx]+|[a-z])$")


def num_tokens(s):
    return {t for t in re.findall(r"[a-z0-9#]+", str(s or "").lower().replace("#", ""))
            if NUM_TOK.match(t) and t not in ("a",)}


def find_match(row, existing, by_qid):
    """Return (existing_id, reason) for a suspected duplicate, else (None, None).

    1. Same ISO and queue ID: certain duplicate.
    2. Rows already sourced from the same ISO queue are only matched by queue
       ID (a different queue position is a different request).
    3. Otherwise (EIA-860M, FERC 556, hand-curated rows) match on state plus
       name, county and capacity. Names that differ only by a phase number
       ("KCE NY 21" vs "KCE NY 29") are not treated as the same project.
       Rows with no queue-published name (SPP, ISO-NE cluster) are matched on
       county plus near-identical capacity only.
    """
    qkey = (row["iso"], row["queue_id"].upper())
    if qkey in by_qid:
        return by_qid[qkey], "same ISO and queue ID"
    synthetic = row.get("_synthetic_name", False)
    nk = "" if synthetic else name_key(row["name"])
    nums = num_tokens(row["name"]) if not synthetic else set()
    best = None
    for p in existing:
        if p.get("state") != row["state"] or p.get("iso") == row["iso"]:
            continue
        pn = name_key(p.get("name"))
        ratio = difflib.SequenceMatcher(None, nk, pn).ratio() if nk and pn else 0.0
        if nk and pn and nums != num_tokens(p.get("name")):
            ratio = 0.0  # different phase / unit number
        same_cty = bool(row["county_name"]) and county_key(p.get("county_name")) == county_key(row["county_name"])
        mw_a, mw_b = row.get("capacity_mw"), p.get("capacity_mw")
        cap_close = bool(mw_a and mw_b) and abs(mw_a - mw_b) <= max(1.0, 0.02 * max(mw_a, mw_b))
        reason = None
        if synthetic:
            if same_cty and cap_close:
                reason = "same county and capacity (queue publishes no project name)"
        elif nk and pn and nk == pn and ratio and (same_cty or cap_close):
            reason = "same name" + (" and county" if same_cty else " and capacity")
        elif ratio >= 0.8 and same_cty:
            reason = f"similar name ({ratio:.2f}) in same county"
        elif same_cty and cap_close and ratio >= 0.65:
            reason = f"same county and capacity, name similarity {ratio:.2f}"
        if reason and (best is None or ratio > best[2]):
            best = (p["id"], reason, ratio)
    return (best[0], best[1]) if best else (None, None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", default=str(ROOT / "data/queues/raw"))
    ap.add_argument("--census", default=str(ROOT / ".cache/census/national_county2020.txt"),
                    help=f"Census county code list ({CENSUS_URL})")
    ap.add_argument("--asof", default=dt.date.today().isoformat())
    a = ap.parse_args()
    raw = Path(a.raw_dir)
    if not Path(a.census).exists():
        sys.exit(f"missing {a.census}; download {CENSUS_URL}")
    counties = Counties(a.census)

    existing = [p for p in json.loads(PROJECTS.read_text())["projects"] if p.get("type") == "bess"]
    by_qid = {(p["iso"], str(p["queue_id"]).upper()): p["id"]
              for p in existing if p.get("iso") and p.get("queue_id")}

    staged, held, missing = [], [], []
    seen = set()
    for iso, fn in READERS:
        cands = fn(raw, a.asof)
        if cands is None:
            missing.append(iso)
            print(f"[{iso}] raw file not found in {raw}; skipped")
            continue
        n_s = n_h = 0
        for c in cands:
            row = build_row(c, counties)
            synthetic = row.pop("_synthetic_name")
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            if not row.get("state"):
                # No state in the queue file: the row cannot be placed on the map
                # or checked against existing projects, so hold it for review.
                held.append({**row, "held_match_id": None,
                             "held_reason": "queue file gives no state for this request"})
                n_h += 1
                continue
            mid, why = find_match({**row, "_synthetic_name": synthetic}, existing, by_qid)
            if mid:
                held.append({**row, "held_match_id": mid, "held_reason": why})
                n_h += 1
            else:
                staged.append(row)
                n_s += 1
        print(f"[{iso}] standalone storage rows: {len(cands)}  staged: {n_s}  held: {n_h}")

    meta = {"generated": dt.date.today().isoformat(),
            "generator": "scripts/ingest_iso_queue_bess.py",
            "isos_missing_raw_file": missing,
            "notes": "Standalone BESS from ISO/RTO interconnection queues. status is 'queued' "
                     "for every row (site convention); queue_stage normalizes the ISO's own "
                     "status. lat/lng are null: no queue publishes coordinates."}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({**meta, "count": len(staged), "projects": staged}, indent=2, ensure_ascii=False) + "\n")
    HELD.write_text(json.dumps({**meta, "count": len(held), "projects": held}, indent=2, ensure_ascii=False) + "\n")
    print(f"staged {len(staged)} -> {OUT.relative_to(ROOT)}")
    print(f"held   {len(held)} -> {HELD.relative_to(ROOT)}")
    by = Counter((r["iso"], r["queue_stage"]) for r in staged)
    for k in sorted(by):
        print("  ", k, by[k])


if __name__ == "__main__":
    main()
