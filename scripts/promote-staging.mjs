#!/usr/bin/env node
// Promotes approved field changes from projects_staging.json into projects.json.
//
//   node scripts/promote-staging.mjs --check   # dry run: print the diff, write nothing
//   node scripts/promote-staging.mjs           # apply
//
// Only fields whose "review" is "approved" are applied. Held fields are skipped.
// Uses apply-record-fixes.mjs underneath, so projects.json keeps its byte layout.

import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const staging = JSON.parse(readFileSync(join(ROOT, "projects_staging.json"), "utf8"));

const fixes = [];
for (const row of staging.rows) {
  // eia- rows are rebuilt by scripts/ingest_eia.py each month; their approved
  // fields go through data/eia_overrides.json instead (see README in the PR).
  if (row.id.startsWith("eia-")) continue;
  const fields = {};
  const sources = new Set();
  for (const [key, f] of Object.entries(row.fields || {})) {
    if (f.review !== "approved") continue;
    fields[key] = f.new;
    if (f.source_url) sources.add(f.source_url);
  }
  if (Object.keys(fields).length === 0) continue;
  fixes.push({ id: row.id, action: "FIX", new_id: null, fields, sources: [...sources],
               rationale: `Verification ${row.checked_at}: ${row.verdict}` });
}

const dir = mkdtempSync(join(tmpdir(), "promote-staging-"));
const tmp = join(dir, "fixes.json");
writeFileSync(tmp, JSON.stringify(fixes, null, 2));
const args = [join(ROOT, "scripts", "apply-record-fixes.mjs"), "--fixes", relative(ROOT, tmp),
              "--allow-new-fields", "source_date,hidden,hidden_reason"];
if (process.argv.includes("--check")) args.push("--check");
console.log(`[promote] ${fixes.length} records with approved fields`);
execFileSync(process.execPath, args, { stdio: "inherit", cwd: ROOT });
