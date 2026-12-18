#!/usr/bin/env node
// Build the free Texas sample CSV from projects.json.
//
// The paid Snapshot and Always Current downloads build their CSV with the same
// toCSV + enrich pipeline from lib/dataset.js. Using it here means the free
// sample has the same column set, the same formatting and the same source of
// truth — one data refresh updates both. The output is a plain static file so
// the subscribe-plus-download flow can serve it without a function round-trip.
//
//   node scripts/build-sample.js

const fs = require("fs");
const path = require("path");
const { toCSV } = require("../lib/dataset");

const ROOT = path.join(__dirname, "..");
const SAMPLE_STATE = "TX";
const OUT = path.join(ROOT, "data", "sample-texas.csv");

function main() {
  const raw = JSON.parse(fs.readFileSync(path.join(ROOT, "projects.json"), "utf8"));
  const rows = (raw.projects || []).filter((p) => p.state === SAMPLE_STATE && !p.hidden);
  if (!rows.length) {
    throw new Error(`No ${SAMPLE_STATE} projects found in projects.json`);
  }
  fs.writeFileSync(OUT, toCSV(rows));
  console.log(`build-sample: wrote ${rows.length} ${SAMPLE_STATE} rows to ${path.relative(ROOT, OUT)}`);
}

main();
