// TermsWatch re-check (run 2): the run-1 live check passed 5/6. The one
// failure was watch B, Google Privacy Policy — Google serves varying content
// per fetch, so validators disagreed on its hash (MAJORITY_DISAGREE). The
// contract was not implicated. This run registers a replacement watch B on
// the SAME deployed contract (route i: register_watch after deploy) and
// checks it once. The replacement URL was verified byte-identical across
// two curl fetches 4 minutes apart on 2026-12-08:
//   https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement
//   200, 305,763 bytes, sha256 beb95cb9044f97ae0895849842fb1126d845468eb53c2083c4b8672088e956f1
// (genlayer.foundation/ was also identical and already used as watch A, so
// GitHub Privacy was chosen as the new page.)
//
//   CONTRACT=0x<deployed instance> node deploy/live-check-rerun-b.mjs
//
// Same environment as live-check.mjs (no key needed; throwaway account
// funded by the Studio faucet). Fresh state file
// live-check-rerun-b.state.local.json, results to live-check-results-rerun-b.json.
// Exit codes: 0 all checks pass · 1 a check failed · 2 bad configuration ·
// 3 RPC rate limit (stop, rerun same command later) · 4 tx still pending
// (run again later) · 5 unknown outcome (read the message; nothing re-sent).
import { writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import {
  ConfigError, fileStore, isAddress, openJournal, sendOnce, succeeded,
} from "./v2-helpers.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const STOP_ERRORS = new Set(["RateLimitError", "PendingError", "UnknownOutcomeError", "ConfigError"]);

export const WATCH_B2 = {
  url: "https://docs.github.com/en/site-policy/privacy-policies/github-privacy-statement",
  label: "GitHub Privacy Statement (re-check)",
};
export const FUNDING_GEN = 3;

async function main() {
  const env = process.env;
  const contract = (env.CONTRACT || "").trim();
  if (!isAddress(contract)) throw new ConfigError("CONTRACT env must be the 0x address of the deployed TermsWatch instance");
  const stateFile = path.resolve(ROOT, env.STATE_FILE || "live-check-rerun-b.state.local.json");
  if (!/\.local\.json$/.test(stateFile)) throw new ConfigError("STATE_FILE must end in .local.json (git-ignored): it holds a throwaway key while a run is open");
  const resultsFile = path.resolve(ROOT, env.RESULTS_FILE || "live-check-results-rerun-b.json");

  const journal = openJournal(fileStore(stateFile), { contract: contract.toLowerCase() });
  if (journal.data.finishedAt) {
    console.log(`This run already finished at ${journal.data.finishedAt} (${path.basename(stateFile)}). Move that file away to start a new run.`);
    return 0;
  }
  const { createStudioChain } = await import("./studio-chain.mjs");
  const chain = createStudioChain({ contract });
  const guard = chain.guard;
  const results = {
    network: "studionet", chainId: 61999, version: "termswatch-1", run: "rerun-b",
    contract, explorer: chain.explorer || null,
    startedAt: journal.data.startedAt, resumed: journal.resumed,
    accounts: {}, transactions: {}, checks: [],
  };
  const log = console.log;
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
    const record = { ...info, contract };
    results.transactions[label] = record;
    if (!expectRefusal && !succeeded(info)) throw new Error(`${fn} ${info.tx} ended ${info.status} / ${info.execution} / ${info.consensus}`);
    if (!expectRefusal && info.consensus !== "MAJORITY_AGREE") throw new Error(`${fn} ${info.tx} finalized without majority agreement: ${info.consensus}`);
    return record;
  }
  async function check(name, expect, fn) {
    const entry = { name, expect, contract };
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
    return entry;
  }
  const seen = (key, fn) => journal.memo(key, fn);
  const getWatch = (id) => chain.readJson("get_watch", [id]);
  const getHistory = (id, limit) => chain.readJson("get_history", [id, limit]);
  const writeResults = (r) => writeFileSync(resultsFile, JSON.stringify(r, (_k, v) => (typeof v === "bigint" ? v.toString() : v), 2) + "\n");

  let latest = null;
  try {
    await check("register replacement watch B (GitHub Privacy Statement, verified stable)", "watch exists with the registered URL and label, latest_hash empty", async () => {
      await tx("register_watch B2", "register_watch", [WATCH_B2.url, WATCH_B2.label]);
      const idB2 = Number(await seen("idB2", async () => String(await chain.read("watch_id_of", [WATCH_B2.url]))));
      const watch = await seen("watchB2", () => getWatch(idB2));
      return { watchId: idB2, watch,
        pass: idB2 > 0 && watch.url === WATCH_B2.url && watch.label === WATCH_B2.label
          && watch.latest_hash === "" && watch.latest_verdict === "" && Number(watch.check_count) === 0 };
    });

    await check("check_watch B2 #1: first check of the stable replacement page", "verdict FIRST_CHECK; one version in history with a 64-hex hash", async () => {
      const idB2 = Number(await seen("idB2", async () => String(await chain.read("watch_id_of", [WATCH_B2.url]))));
      await tx("check_watch B2 #1", "check_watch", [idB2]);
      const watch = await seen("watchB2-after-1", () => getWatch(idB2));
      const hist = await seen("historyB2-after-1", () => getHistory(idB2, 10));
      const v = hist[0] || {};
      return { watch, history: hist,
        pass: watch.latest_verdict === "FIRST_CHECK" && Number(watch.check_count) === 1
          && hist.length === 1 && v.verdict === "FIRST_CHECK" && /^[0-9a-f]{64}$/.test(v.hash || "")
          && Number(v.length) > 0 && watch.latest_hash === v.hash };
    });

    await check("check_watch B2 #2: same content again", "verdict UNCHANGED; the hash is the same as check #1; two versions, newest first", async () => {
      const idB2 = Number(await seen("idB2", async () => String(await chain.read("watch_id_of", [WATCH_B2.url]))));
      const before = await seen("watchB2-after-1", () => getWatch(idB2));
      await tx("check_watch B2 #2", "check_watch", [idB2]);
      const watch = await seen("watchB2-after-2", () => getWatch(idB2));
      const hist = await seen("historyB2-after-2", () => getHistory(idB2, 10));
      return { watch, history: hist,
        pass: watch.latest_verdict === "UNCHANGED" && Number(watch.check_count) === 2
          && watch.latest_hash === before.latest_hash
          && hist.length === 2 && hist[0].verdict === "UNCHANGED" && hist[1].verdict === "FIRST_CHECK"
          && hist[0].check_no === 2 && hist[1].check_no === 1 && hist[0].hash === hist[1].hash };
    });

    results.passed = results.checks.filter((c) => c.pass).length;
    results.failed = results.checks.length - results.passed;
    results.finishedAt = new Date().toISOString();
    results.rpcRequests = guard.total;
    writeResults(results);
    if (results.failed === 0) {
      const memo = journal.data.memo;
      if (memo.account) delete memo.account.key;
      journal.data.finishedAt = results.finishedAt;
      journal.save();
    } else {
      console.log(`State kept in ${path.basename(stateFile)} (mode 600, git-ignored; holds a throwaway key only).`);
    }
    console.log(`\n${results.passed} of ${results.checks.length} checks pass · ${Object.keys(results.transactions).length} transactions · ${guard.total} RPC requests`);
    console.log(`Wrote ${path.basename(resultsFile)}`);
    return results.failed === 0 ? 0 : 1;
  } catch (e) {
    if (latest) writeResults({ ...results, finishedAt: null, stopped: { reason: e.name, message: e.message, at: new Date().toISOString() }, rpcRequests: guard.total });
    throw e;
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().then((code) => process.exit(code)).catch((e) => { console.error(e); process.exit(e && e.name === "ConfigError" ? 2 : 1); });
}
