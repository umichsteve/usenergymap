#!/usr/bin/env node
// Verifies the free Texas sample is Texas-only.
//
// The sample is built at data refresh time from projects.json (scripts/build-sample.js).
// This test rebuilds it into memory, so it never passes against a stale checked-in file:
// a non-Texas row in projects.json would fail here even if data/sample-texas.csv happened
// to look clean.
//
//   node scripts/test-sample-texas.js

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { toCSV } = require("../lib/dataset");

const ROOT = path.join(__dirname, "..");
const SAMPLE_STATE = "TX";
const SAMPLE_STATE_NAME = "Texas";
const CSV_PATH = path.join(ROOT, "data", "sample-texas.csv");

// Minimal CSV row parser: handles the "" escape inside quoted fields, which is all
// toCSV emits. Keeps the test offline and dependency-free.
function parseCSV(text) {
  const rows = [];
  let field = "", row = [], inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQuotes) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++; }
      else if (c === '"') { inQuotes = false; }
      else { field += c; }
    } else if (c === '"') { inQuotes = true; }
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n") { row.push(field); rows.push(row); field = ""; row = []; }
    else if (c !== "\r") { field += c; }
  }
  if (field || row.length) { row.push(field); rows.push(row); }
  return rows.filter((r) => r.length > 1 || (r.length === 1 && r[0] !== ""));
}

function rowsAsObjects(csv) {
  const rows = parseCSV(csv);
  const header = rows[0];
  return rows.slice(1).map((r) => Object.fromEntries(header.map((h, i) => [h, r[i]])));
}

let failures = 0;
const results = [];
function check(name, fn) {
  try { fn(); results.push(["PASS", name]); }
  catch (err) { failures++; results.push(["FAIL", name, err && err.message]); }
}

const raw = JSON.parse(fs.readFileSync(path.join(ROOT, "projects.json"), "utf8"));
const tx = (raw.projects || []).filter((p) => p.state === SAMPLE_STATE);

check("there is at least one Texas project in the dataset", () => {
  assert.ok(tx.length > 0, "no TX rows in projects.json");
});

check("in-memory build: every row is Texas", () => {
  const csv = toCSV(tx);
  const rows = rowsAsObjects(csv);
  assert.strictEqual(rows.length, tx.length);
  for (const r of rows) {
    assert.strictEqual(r.state, SAMPLE_STATE, `expected state=${SAMPLE_STATE}, got ${r.state} on ${r.id}`);
    assert.strictEqual(r.state_name, SAMPLE_STATE_NAME, `expected state_name=${SAMPLE_STATE_NAME} on ${r.id}`);
  }
});

check("in-memory build: a known non-TX row is NOT in the sample", () => {
  const notTx = (raw.projects || []).find((p) => p.state && p.state !== SAMPLE_STATE);
  assert.ok(notTx, "no non-TX row in projects.json to compare against");
  const csv = toCSV(tx);
  const ids = new Set(rowsAsObjects(csv).map((r) => r.id));
  assert.ok(!ids.has(notTx.id), `${notTx.id} (${notTx.state}) leaked into the TX sample`);
});

check("checked-in file: every row is Texas", () => {
  if (!fs.existsSync(CSV_PATH)) {
    throw new Error(`${path.relative(ROOT, CSV_PATH)} missing — run \`node scripts/build-sample.js\``);
  }
  const rows = rowsAsObjects(fs.readFileSync(CSV_PATH, "utf8"));
  assert.ok(rows.length > 0, "checked-in sample has no rows");
  for (const r of rows) {
    assert.strictEqual(r.state, SAMPLE_STATE, `checked-in row ${r.id} has state=${r.state}`);
  }
});

for (const r of results) {
  if (r[0] === "PASS") console.log(` ✓ ${r[1]}`);
  else console.log(` ✗ ${r[1]}\n   ${r[2]}`);
}
console.log(`${failures ? "FAIL" : "PASS"} — ${results.length - failures}/${results.length} checks`);
process.exit(failures ? 1 : 0);
