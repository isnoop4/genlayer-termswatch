// TermsWatch live check for GenLayer studionet: fee-aware, one transaction
// at a time, resumable, and every check verified by reading the contract
// state back after finalization.
//
//   CONTRACT=0x<deployed instance> node deploy/live-check.mjs
//
// Environment (no key is needed: every account here is a throwaway account
// created by this script and funded by the Studio faucet, sim_fundAccount):
//   CONTRACT            deployed instance (required)
//   STATE_FILE          default live-check.state.local.json (git-ignored, mode 600)
//   RESULTS_FILE        default live-check-results.json
//   RPC_MIN_INTERVAL_MS / RPC_MAX_PER_MINUTE   pacing, default 2500 ms / 24 (Studio allows about 30 a minute)
//   POLL_MS / WAIT_MINUTES                     finalization polling, default 10000 ms / 20 min per transaction
//
// What it checks, on the deployed instance only:
//   1. register a watch on a real public page (GenLayer homepage — not one
//      of the seeded watches, so it never collides with the deploy seeds)
//   2. check_watch #1 -> FIRST_CHECK, one version in history
//   3. check_watch #2 on the same content -> UNCHANGED, same hash, two versions
//   4. register a second watch (Google Privacy Policy), check once -> FIRST_CHECK
//   5. list_watches shows both; get_history is newest-first
//   6. negative cases, refused on-chain: register an http URL, check a
//      watch id that does not exist
// The MATERIAL_CHANGE path cannot be exercised live: it needs the watched
// page's content to change between two checks, and no public page can be
// made to do that on demand. It is covered by the unit tests
// (tests/test_logic.py), where the mocked page changes between checks.
//
// Resuming: each transaction's hash is written to STATE_FILE as soon as it
// is sent. Running the same command again confirms a transaction that was
// sent earlier instead of sending it again, and continues with the next
// step. The state file also holds the throwaway account's key; it is
// removed from it when the run finishes.
//
// Exit codes: 0 all checks pass · 1 a check failed · 2 bad configuration ·
// 3 the RPC answered with a rate limit (stopped, nothing retried) ·
// 4 a transaction is still pending (run again later) · 5 a send has an
// unknown outcome (read the message; nothing was re-sent).
import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  ConfigError, fileStore, isAddress, openJournal,
  refusedOnChain, sendOnce, succeeded,
} from "./v2-helpers.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const STOP_ERRORS = new Set(["RateLimitError", "PendingError", "UnknownOutcomeError", "ConfigError"]);

// Live-check-only URLs: real public pages, verified 200 to a plain curl.
// Neither is one of the deploy seeds, so registration never collides.
// WATCH_B was the Google Privacy Policy page; it was replaced on 2026-12-08
// after run 1 (see deploy/live-check-rerun-b.mjs): Google serves varying
// content per fetch, so validators disagreed on its hash (MAJORITY_DISAGREE).
// The replacement is the GitHub Privacy Statement, verified byte-identical
// across two curl fetches 4 minutes apart (200, 305,763 bytes).
export const WATCH_A = { url: "https://genlayer.foundation/", label: "GenLayer homepage (live check)" };
export const WATCH_B = { url: "https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement", label: "GitHub Privacy Statement (live check)" };
export const FUNDING_GEN = 3;

export async function runLiveCheck({ chain, journal, log = console.log, onProgress = () => {} }) {
  const results = {
    network: "studionet", chainId: 61999, version: "termswatch-1",
    contract: chain.contract, explorer: chain.explorer || null,
    startedAt: journal.data.startedAt, resumed: journal.resumed,
    accounts: {}, transactions: {}, checks: [],
  };
  const account = await journal.memo("account", async () => chain.newAccount());
  results.accounts.checker = account.address;
  await journal.memo("funded", async () => {
    await chain.fund(account.address, FUNDING_GEN);
    log(`funded checker ${account.address} with ${FUNDING_GEN} GEN`);
    return FUNDING_GEN;
  });

  async function tx(label, fn, args, value = 0n, expectRefusal = false) {
    const info = await sendOnce(journal, chain, label,
      { key: account.key, from: account.address, fn, args, value, expectRefusal }, log);
    const record = { ...info, contract: chain.contract };
    if (expectRefusal) record.refused = refusedOnChain(info);
    results.transactions[label] = record;
    onProgress(results);
    if (!expectRefusal && !succeeded(info)) throw new Error(`${fn} ${info.tx} ended ${info.status} / ${info.execution} / ${info.consensus}`);
    if (!expectRefusal && info.consensus !== "MAJORITY_AGREE") throw new Error(`${fn} ${info.tx} finalized without majority agreement: ${info.consensus}`);
    return record;
  }
  async function check(name, expect, fn) {
    const entry = { name, expect, contract: chain.contract };
    try {
      const out = await fn(entry);
      Object.assign(entry, out || {});
      entry.pass = Boolean(entry.pass);
    } catch (e) {
      if (e && STOP_ERRORS.has(e.name)) throw e;
      entry.pass = false;
      entry.error = String(e && e.message ? e.message : e).replace(/\s+/g, " ").slice(0, 400);
    }
    results.checks.push(entry);
    log(`${entry.pass ? "PASS" : "FAIL"}  ${entry.name}${entry.error ? " — " + entry.error : ""}`);
    onProgress(results);
    return entry;
  }
  const seen = (key, fn) => journal.memo(key, fn);
  const getWatch = (id) => chain.readJson("get_watch", [id]);
  const getHistory = (id, limit) => chain.readJson("get_history", [id, limit]);

  let idA = 0;
  let idB = 0;

  await check("register watch A (GenLayer homepage, a real public page)",
    "watch exists with the registered URL and label, latest_hash empty", async () => {
      await tx("register_watch A", "register_watch", [WATCH_A.url, WATCH_A.label]);
      idA = Number(await seen("idA", async () => String(await chain.read("watch_id_of", [WATCH_A.url]))));
      const watch = await seen("watchA", () => getWatch(idA));
      return { watchId: idA, watch,
        pass: idA > 0 && watch.url === WATCH_A.url && watch.label === WATCH_A.label
          && watch.latest_hash === "" && watch.latest_verdict === "" && Number(watch.check_count) === 0 };
    });
  if (!idA) throw new Error("live check: watch A was not registered, the remaining checks cannot run");

  await check("check_watch A #1: first check of a never-checked page",
    "verdict FIRST_CHECK; one version in history with a 64-hex hash", async () => {
      await tx("check_watch A #1", "check_watch", [idA]);
      const watch = await seen("watchA-after-1", () => getWatch(idA));
      const hist = await seen("historyA-after-1", () => getHistory(idA, 10));
      const v = hist[0] || {};
      return { watch, history: hist,
        pass: watch.latest_verdict === "FIRST_CHECK" && Number(watch.check_count) === 1
          && hist.length === 1 && v.verdict === "FIRST_CHECK" && /^[0-9a-f]{64}$/.test(v.hash || "")
          && Number(v.length) > 0 && watch.latest_hash === v.hash };
    });

  await check("check_watch A #2: same content again",
    "verdict UNCHANGED; the hash is the same as check #1; two versions, newest first", async () => {
      const before = await seen("watchA-after-1", () => getWatch(idA));
      await tx("check_watch A #2", "check_watch", [idA]);
      const watch = await seen("watchA-after-2", () => getWatch(idA));
      const hist = await seen("historyA-after-2", () => getHistory(idA, 10));
      return { watch, history: hist,
        pass: watch.latest_verdict === "UNCHANGED" && Number(watch.check_count) === 2
          && watch.latest_hash === before.latest_hash
          && hist.length === 2 && hist[0].verdict === "UNCHANGED" && hist[1].verdict === "FIRST_CHECK"
          && hist[0].check_no === 2 && hist[1].check_no === 1 && hist[0].hash === hist[1].hash };
    });

  await check("register watch B (GitHub Privacy Statement) and check it once",
    "second watch exists; its first check is FIRST_CHECK with its own hash", async () => {
      await tx("register_watch B", "register_watch", [WATCH_B.url, WATCH_B.label]);
      idB = Number(await seen("idB", async () => String(await chain.read("watch_id_of", [WATCH_B.url]))));
      await tx("check_watch B #1", "check_watch", [idB]);
      const watchB = await seen("watchB-after-1", () => getWatch(idB));
      const watchA = await seen("watchA-after-2", () => getWatch(idA));
      const all = await seen("list", () => chain.readJson("list_watches", []));
      const ids = all.map((w) => Number(w.id));
      return { watchIdB: idB, watchB, watchIds: ids,
        pass: idB > 0 && idB !== idA && watchB.latest_verdict === "FIRST_CHECK"
          && Number(watchB.check_count) === 1 && watchB.latest_hash !== watchA.latest_hash
          && ids.includes(idA) && ids.includes(idB) };
    });

  await check("registering an http URL is refused on-chain",
    "register_watch with http:// is refused; no new watch appears", async () => {
      const before = Number(await chain.read("get_watch_count"));
      const info = await tx("register_watch http URL — must be refused", "register_watch",
        ["http://example.com/terms", "Insecure"], 0n, true);
      const after = Number(await chain.read("get_watch_count"));
      return { refusal: info, watchCount: { before, after },
        pass: info.refused === true && after === before };
    });

  await check("checking a watch that does not exist is refused on-chain",
    "check_watch on an unregistered id is refused", async () => {
      const info = await tx("check_watch #999999 — must be refused", "check_watch", [999999], 0n, true);
      return { refusal: info, pass: info.refused === true };
    });

  results.passed = results.checks.filter((c) => c.pass).length;
  results.failed = results.checks.length - results.passed;
  results.finishedAt = new Date().toISOString();
  return results;
}

export function scrubJournal(journal) {
  const memo = journal.data.memo;
  if (memo.account) delete memo.account.key;
  journal.data.finishedAt = new Date().toISOString();
  journal.save();
}

async function main() {
  const env = process.env;
  const contract = (env.CONTRACT || "").trim();
  if (!isAddress(contract)) throw new ConfigError("CONTRACT env must be the 0x address of the deployed TermsWatch instance");
  const stateFile = path.resolve(ROOT, env.STATE_FILE || "live-check.state.local.json");
  if (!/\.local\.json$/.test(stateFile)) throw new ConfigError("STATE_FILE must end in .local.json (git-ignored): it holds a throwaway key while a run is open");
  const resultsFile = path.resolve(ROOT, env.RESULTS_FILE || "live-check-results.json");

  const journal = openJournal(fileStore(stateFile), { contract: contract.toLowerCase() });
  if (journal.data.finishedAt) {
    console.log(`This run already finished at ${journal.data.finishedAt} (${path.basename(stateFile)}). Move that file away to start a new run.`);
    return 0;
  }
  const { createStudioChain } = await import("./studio-chain.mjs");
  const chain = createStudioChain({ contract });
  const guard = chain.guard;
  const writeResults = (r) => writeFileSync(resultsFile, JSON.stringify(r, (_k, v) => (typeof v === "bigint" ? v.toString() : v), 2) + "\n");
  let latest = null;
  console.log(`TermsWatch live check · ${contract}${journal.resumed ? " · RESUMING from " + path.basename(stateFile) : ""}`);
  try {
    const results = await runLiveCheck({ chain, journal, onProgress: (r) => { latest = r; } });
    results.rpcRequests = guard.total;
    writeResults(results);
    if (results.failed === 0) scrubJournal(journal);
    else console.log(`State kept in ${path.basename(stateFile)} (mode 600, git-ignored; holds a throwaway key only).`);
    console.log(`\n${results.passed} of ${results.checks.length} checks pass · ${Object.keys(results.transactions).length} transactions · ${guard.total} RPC requests in this process`);
    console.log(`Wrote ${path.basename(resultsFile)}`);
    return results.failed === 0 ? 0 : 1;
  } catch (e) {
    if (latest) writeResults({ ...latest, finishedAt: null, stopped: { reason: e.name, message: e.message, at: new Date().toISOString() }, rpcRequests: guard.total });
    throw e;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().then((code) => process.exit(code), (e) => {
    const stop = e && STOP_ERRORS.has(e.name);
    console.error(`\n${stop ? "STOPPED" : "ERROR"}: ${e && e.message ? e.message : e}`);
    if (stop && e.name !== "ConfigError") console.error("The run state is saved. Nothing is retried automatically.");
    process.exit(stop ? e.exitCode : 1);
  });
}
