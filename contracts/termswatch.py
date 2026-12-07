# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""TermsWatch — consensus over whether a real public terms page changed.

Anyone registers a real terms-of-service / privacy page URL. Anyone may
call check_watch(watch_id); validators fetch the page themselves and reach
consensus on its content hash and on whether a material change occurred.

No LLM is involved anywhere. What GenLayer contributes is the consensus,
and the hard fact validators agree on is the page's SHA-256 HASH, never a
judgement about the page:

  leader     fetches the URL, hashes the response body, and proposes
             {hash, length, verdict, summary}. The hash and length are
             facts about the fetch; the verdict follows the rule below.
  validator  fetches the same URL itself and accepts only if
             1. the proposal is well-formed (hash is 64 hex chars, length
                is a positive integer, verdict is one of the four values,
                summary is a string of at most 280 chars),
             2. the leader's hash AND length equal the hash and length of
                the validator's own fetch, and
             3. the verdict is consistent with the rule, given the hash
                stored from the previous check (see consistent_verdict).
  contract   after consensus, deterministic code re-checks rule 3 against
             the stored previous hash, then stores the new version. The
             same hash history always gives the same stored verdicts.

The verdict rule (consistent_verdict), given the previously stored hash
(or None when the page has never been checked) and the new hash:

  no previous hash      -> FIRST_CHECK, summary must be empty.
                           There is nothing to compare against yet.
  new hash == previous  -> UNCHANGED, summary must be empty.
  new hash != previous  -> MATERIAL_CHANGE or NO_MATERIAL_CHANGE.
                           MATERIAL_CHANGE needs a non-empty summary of
                           at most 280 chars; NO_MATERIAL_CHANGE needs a
                           summary of at most 280 chars (it may be empty).

Which of the two change verdicts applies is the LEADER's call: this
build's leader reports MATERIAL_CHANGE on any hash difference, with a
factual summary (old and new hash prefixes and byte lengths). A
validator accepts either change verdict when the hash differs, because
it cannot re-derive "materiality" from a hash. So: a change is never
silently downgraded by this leader, but the contract does NOT prove that
a NO_MATERIAL_CHANGE verdict is right — it proves only that the hash
really did change (or really did not). That is the limit of what a hash
can say, and it is stated as such in the README.

A failed fetch is itself agreed on: the leader proposes
{"ok": False, "reason": "fetch failed"} and a validator agrees only if
its own fetch of the same URL also fails. check_watch() then reverts and
no version is written; the previous version, hash and verdict stay
exactly as they were.

State (all storage is TreeMap + JSON strings / u256):
  owner                 Address   may transfer ownership
  watch_count           u256      watch ids are 1..watch_count
  watches[id]           str       JSON watch (url, label, created_by,
                                  created_at, latest_hash, latest_verdict,
                                  check_count)
  url_index[url]        u256      url -> watch id (one watch per URL)
  check_counts[id]      u256      latest check number of a watch (0 = none)
  history[id*32 + slot] str       JSON version; slot = (check_no-1) % 32, a
                                  ring that keeps the last 32 versions per
                                  watch. A version holds its hash, length,
                                  fetched_at, verdict and summary.
"""
import datetime
import hashlib
import json

from genlayer import *


HISTORY_SIZE = 32          # versions kept per watch (ring buffer)
MAX_URL_LEN = 300
MAX_LABEL_LEN = 80
MAX_SUMMARY_LEN = 280

VERDICT_FIRST_CHECK = "FIRST_CHECK"
VERDICT_UNCHANGED = "UNCHANGED"
VERDICT_MATERIAL_CHANGE = "MATERIAL_CHANGE"
VERDICT_NO_MATERIAL_CHANGE = "NO_MATERIAL_CHANGE"
VERDICTS = (
    VERDICT_FIRST_CHECK,
    VERDICT_UNCHANGED,
    VERDICT_MATERIAL_CHANGE,
    VERDICT_NO_MATERIAL_CHANGE,
)


# ----------------------------------------------------------------------
# Pure helpers. No storage, no network: each is unit-tested on its own.
# ----------------------------------------------------------------------
def validate_url(url: str) -> str:
    """An https URL of at most 300 chars with no whitespace. Returns it
    stripped. Anything else is a caller error, not a fetch failure."""
    text = str(url).strip()
    if len(text) < 9 or len(text) > MAX_URL_LEN:
        raise ValueError("url must be an https URL of at most 300 chars")
    if not text.startswith("https://"):
        raise ValueError("url must start with https://")
    if any(ch.isspace() for ch in text):
        raise ValueError("url must not contain whitespace")
    return text


def validate_label(label: str) -> str:
    """A human label of 1-80 chars. Returns it stripped."""
    text = str(label).strip()
    if len(text) < 1 or len(text) > MAX_LABEL_LEN:
        raise ValueError("label must be 1-80 chars")
    return text


def validate_summary(summary: str) -> str:
    """A change summary of at most 280 chars. Returns it as-is (the
    caller decides whether it may be empty)."""
    if not isinstance(summary, str):
        raise ValueError("summary must be a string")
    if len(summary) > MAX_SUMMARY_LEN:
        raise ValueError("summary must be at most 280 chars")
    return summary


def sha256_hex(data: bytes) -> str:
    """SHA-256 of raw bytes as lowercase hex. Hashing is on bytes, never
    on a decoded string, so two fetches of the same body always agree."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("sha256_hex needs bytes")
    return hashlib.sha256(bytes(data)).hexdigest()


def is_hash_hex(value) -> bool:
    """True when `value` is a 64-char lowercase-or-any-case hex string."""
    if not isinstance(value, str) or len(value) != 64:
        return False
    for ch in value:
        if not (ch.isascii() and ch in "0123456789abcdefABCDEF"):
            return False
    return True


def consistent_verdict(verdict, summary, prev_hash, new_hash) -> bool:
    """The verdict rule. `prev_hash` is None when the page has never been
    checked; `new_hash` is the hash of the just-fetched body.

      no previous hash     -> FIRST_CHECK, empty summary
      new == previous      -> UNCHANGED, empty summary
      new != previous      -> MATERIAL_CHANGE (non-empty summary, <=280)
                              or NO_MATERIAL_CHANGE (summary <=280)
    """
    if not isinstance(summary, str) or len(summary) > MAX_SUMMARY_LEN:
        return False
    if prev_hash is None:
        return verdict == VERDICT_FIRST_CHECK and summary == ""
    if not is_hash_hex(prev_hash) or not is_hash_hex(new_hash):
        return False
    if new_hash == prev_hash:
        return verdict == VERDICT_UNCHANGED and summary == ""
    if verdict == VERDICT_MATERIAL_CHANGE:
        return len(summary) > 0
    if verdict == VERDICT_NO_MATERIAL_CHANGE:
        return True
    return False


def change_summary(prev_hash: str, prev_length: int, new_hash: str, new_length: int) -> str:
    """The factual summary this build's leader attaches to a change: old
    and new hash prefixes and byte lengths. It says WHAT changed at the
    byte level (the hash and the size); it does not claim to know which
    words changed. Always well under 280 chars."""
    return "Content changed: %s... (%d bytes) -> %s... (%d bytes)." % (
        prev_hash[:12], prev_length, new_hash[:12], new_length)


def clean_proposal(raw):
    """Check the shape of a leader proposal and return a plain copy, or
    None. A success proposal is exactly {ok, hash, length, verdict,
    summary}; a fetch-failure proposal is exactly {ok, reason}."""
    if not isinstance(raw, dict):
        return None
    if raw.get("ok") is False:
        if set(raw.keys()) != {"ok", "reason"}:
            return None
        if raw.get("reason") != "fetch failed":
            return None
        return {"ok": False, "reason": "fetch failed"}
    if raw.get("ok") is not True:
        return None
    if set(raw.keys()) != {"ok", "hash", "length", "verdict", "summary"}:
        return None
    if not is_hash_hex(raw.get("hash")):
        return None
    length = raw.get("length")
    if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
        return None
    if raw.get("verdict") not in VERDICTS:
        return None
    if not isinstance(raw.get("summary"), str) or len(raw["summary"]) > MAX_SUMMARY_LEN:
        return None
    return {
        "ok": True,
        "hash": str(raw["hash"]).lower(),
        "length": int(length),
        "verdict": raw["verdict"],
        "summary": raw["summary"],
    }


def build_proposal(fetched, prev_hash, prev_length):
    """The one proposal that belongs to a fetch. `fetched` is None when
    the fetch failed, else {"hash", "length"}. The verdict is forced by
    the rule except for the MATERIAL_CHANGE / NO_MATERIAL_CHANGE choice,
    where this leader always reports MATERIAL_CHANGE: any byte difference
    is treated as material until a human says otherwise."""
    if fetched is None:
        return {"ok": False, "reason": "fetch failed"}
    new_hash = fetched["hash"]
    new_length = fetched["length"]
    if prev_hash is None:
        verdict = VERDICT_FIRST_CHECK
        summary = ""
    elif new_hash == prev_hash:
        verdict = VERDICT_UNCHANGED
        summary = ""
    else:
        verdict = VERDICT_MATERIAL_CHANGE
        summary = change_summary(prev_hash, prev_length, new_hash, new_length)
    return {
        "ok": True,
        "hash": new_hash,
        "length": new_length,
        "verdict": verdict,
        "summary": summary,
    }


def same_proposal(left, right) -> bool:
    """Exact equality of two proposals, key for key and type for type
    (True is not 1). Anything that cannot be written as JSON is unequal."""
    try:
        return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)
    except (TypeError, ValueError):
        return False


def judge(leader, own_fetched, prev_hash) -> bool:
    """The validator's decision. `leader` is the leader's proposal,
    `own_fetched` is what this validator fetched itself (None on failure),
    `prev_hash` is the hash stored from the previous check (None if none).

    1. The proposal must be well-formed (clean_proposal).
    2. A failed fetch is agreed on only if my fetch also failed.
    3. Otherwise the leader's hash AND length must equal mine, and the
       verdict must satisfy consistent_verdict() for the stored previous
       hash. The leader cannot attach a verdict, a hash or a summary its
       own fetch and the rule do not produce.
    """
    proposal = clean_proposal(leader)
    if proposal is None:
        return False
    if proposal["ok"] is not True:
        return own_fetched is None
    if own_fetched is None:
        return False
    if not isinstance(own_fetched, dict):
        return False
    if proposal["hash"] != own_fetched.get("hash"):
        return False
    if proposal["length"] != own_fetched.get("length"):
        return False
    return consistent_verdict(proposal["verdict"], proposal["summary"],
                              prev_hash, proposal["hash"])


def now_ts() -> int:
    """Transaction time as unix seconds (UTC). GenVM serves datetime.now()
    from the transaction's own datetime, so this is the same on every
    node; it is read only outside the non-deterministic block."""
    return int(datetime.datetime.now(datetime.timezone.utc).timestamp())


# ----------------------------------------------------------------------
# Non-deterministic part: runs inside the leader/validator sub-VM only.
# ----------------------------------------------------------------------
def fetch_page(url: str):
    """Fetch one page. Returns {"hash", "length"} or None on any failure
    (network, non-200 status, empty body). The hash is over the raw
    response bytes."""
    try:
        response = gl.nondet.web.get(url)
        if response.status != 200:
            return None
        body = response.body
        if isinstance(body, bytes):
            raw = bytes(body)
        else:
            raw = str(body).encode("utf-8")
        if len(raw) == 0:
            return None
        return {"hash": sha256_hex(raw), "length": len(raw)}
    except Exception:
        return None


class TermsWatch(gl.Contract):
    owner: Address
    watch_count: u256
    watches: TreeMap[u256, str]
    url_index: TreeMap[str, u256]
    check_counts: TreeMap[u256, u256]
    history: TreeMap[u256, str]

    def __init__(self):
        self.owner = gl.message.sender_address
        self.watch_count = u256(0)

    # ------------------------------------------------------------------
    # Internal helpers (deterministic)
    # ------------------------------------------------------------------
    def _addr_key(self, addr) -> str:
        # The same address can arrive as an SDK Address, raw bytes or a
        # "0x..." string; compare on the lowercase hex of the 20 raw bytes.
        if isinstance(addr, str):
            return Address(addr).as_bytes.hex()
        raw = addr.as_bytes if hasattr(addr, "as_bytes") else bytes(addr)
        return raw.hex()

    def _only_owner(self) -> None:
        if self._addr_key(gl.message.sender_address) != self._addr_key(self.owner):
            raise gl.vm.UserError("Only owner")

    def _watch(self, watch_id: u256) -> dict:
        raw = self.watches.get(watch_id, "")
        if raw == "":
            raise gl.vm.UserError("Watch not found")
        return json.loads(raw)

    def _history_key(self, watch_id: u256, check_no: int) -> u256:
        return u256(int(watch_id) * HISTORY_SIZE + (check_no - 1) % HISTORY_SIZE)

    def _stored_version(self, watch_id: u256, check_no: u256) -> str:
        self._watch(watch_id)
        count = int(self.check_counts.get(watch_id, u256(0)))
        wanted = int(check_no)
        if wanted < 1 or wanted > count:
            raise gl.vm.UserError("Version not found")
        if wanted <= count - HISTORY_SIZE:
            raise gl.vm.UserError("Version no longer kept (history holds the last 32)")
        return self.history[self._history_key(watch_id, wanted)]

    # ------------------------------------------------------------------
    # Anyone: register a watch
    # ------------------------------------------------------------------
    @gl.public.write
    def register_watch(self, url: str, label: str) -> u256:
        """Register a real public terms/privacy page URL for watching.
        Anyone may register; one watch per URL. Returns the new watch id."""
        try:
            url = validate_url(url)
            label = validate_label(label)
        except ValueError as err:
            raise gl.vm.UserError(str(err))
        if int(self.url_index.get(url, u256(0))) != 0:
            raise gl.vm.UserError("URL already watched")
        watch_id = self.watch_count + u256(1)
        self.watch_count = watch_id
        watch = {
            "id": int(watch_id),
            "url": url,
            "label": label,
            "created_by": "0x" + self._addr_key(gl.message.sender_address),
            "created_at": now_ts(),
            "latest_hash": "",
            "latest_verdict": "",
            "check_count": 0,
        }
        self.watches[watch_id] = json.dumps(watch)
        self.url_index[url] = watch_id
        self.check_counts[watch_id] = u256(0)
        return watch_id

    # ------------------------------------------------------------------
    # Anyone: check a watch
    # ------------------------------------------------------------------
    @gl.public.write
    def check_watch(self, watch_id: u256) -> str:
        """Fetch the watch's URL, reach consensus on its content hash and
        verdict, and store a new version. Returns the verdict
        (FIRST_CHECK, UNCHANGED, MATERIAL_CHANGE or NO_MATERIAL_CHANGE).
        Reverts when the fetch fails on all sides: no version is written
        and the previous version, hash and verdict stay untouched."""
        watch = self._watch(watch_id)
        url = watch["url"]
        prev_hash = watch["latest_hash"] or None
        prev_length = 0
        count = int(self.check_counts.get(watch_id, u256(0)))
        if count > 0:
            prev_length = int(json.loads(
                self.history[self._history_key(watch_id, count)])["length"])

        def leader() -> dict:
            return build_proposal(fetch_page(url), prev_hash, prev_length)

        def validator(leader_result) -> bool:
            if not isinstance(leader_result, gl.vm.Return):
                return False
            try:
                own_fetched = fetch_page(url)
            except Exception:
                return False
            return judge(leader_result.calldata, own_fetched, prev_hash)

        proposal = gl.vm.run_nondet_unsafe(leader, validator)

        # From here on everything is deterministic and identical on all nodes.
        # The verdict is NOT taken from the proposal on trust: it is
        # re-checked here against the stored previous hash, and the stored
        # version is built here from the accepted hash.
        cleaned = clean_proposal(proposal)
        if cleaned is None:
            raise gl.vm.UserError("Check failed, malformed proposal")
        if cleaned["ok"] is not True:
            raise gl.vm.UserError("Check failed, fetch failed")
        if not consistent_verdict(cleaned["verdict"], cleaned["summary"],
                                  prev_hash, cleaned["hash"]):
            raise gl.vm.UserError("Check failed, verdict inconsistent with the hash")
        # The canonical proposal for this fetch is build_proposal(): the
        # leader's verdict must be the one the rule forces, except that
        # NO_MATERIAL_CHANGE is accepted in place of MATERIAL_CHANGE when
        # the hash changed (the leader's materiality call, see docstring).
        canonical = build_proposal(
            {"hash": cleaned["hash"], "length": cleaned["length"]},
            prev_hash, prev_length)
        if cleaned["hash"] != canonical["hash"] or cleaned["length"] != canonical["length"]:
            raise gl.vm.UserError("Check failed, malformed proposal")
        if cleaned["verdict"] != canonical["verdict"]:
            if not (cleaned["verdict"] == VERDICT_NO_MATERIAL_CHANGE
                    and canonical["verdict"] == VERDICT_MATERIAL_CHANGE):
                raise gl.vm.UserError("Check failed, verdict inconsistent with the hash")

        check_no = count + 1
        record = {
            "watch_id": int(watch_id),
            "check_no": check_no,
            "hash": cleaned["hash"],
            "length": int(cleaned["length"]),
            "fetched_at": now_ts(),
            "verdict": cleaned["verdict"],
            "summary": cleaned["summary"],
        }
        self.history[self._history_key(watch_id, check_no)] = json.dumps(record)
        self.check_counts[watch_id] = u256(check_no)
        watch["latest_hash"] = cleaned["hash"]
        watch["latest_verdict"] = cleaned["verdict"]
        watch["check_count"] = check_no
        self.watches[watch_id] = json.dumps(watch)
        return cleaned["verdict"]

    # ------------------------------------------------------------------
    # Owner
    # ------------------------------------------------------------------
    @gl.public.write
    def transfer_ownership(self, new_owner: Address) -> None:
        self._only_owner()
        self.owner = Address("0x" + self._addr_key(new_owner))

    # ------------------------------------------------------------------
    # Views
    # ------------------------------------------------------------------
    @gl.public.view
    def get_watch(self, watch_id: u256) -> str:
        """One watch as JSON: id, url, label, created_by, created_at,
        latest_hash, latest_verdict, check_count."""
        return json.dumps(self._watch(watch_id))

    @gl.public.view
    def list_watches(self) -> str:
        """All watches as a JSON array, in registration order."""
        out = []
        for watch_id in range(1, int(self.watch_count) + 1):
            out.append(json.loads(self.watches[u256(watch_id)]))
        return json.dumps(out)

    @gl.public.view
    def get_watch_count(self) -> u256:
        return self.watch_count

    @gl.public.view
    def watch_id_of(self, url: str) -> u256:
        """Watch id for a URL; 0 if it is not registered."""
        return self.url_index.get(url.strip(), u256(0))

    @gl.public.view
    def get_history(self, watch_id: u256, limit: u256) -> str:
        """Up to `limit` most recent versions (max 32), newest first, as
        JSON. Each version holds hash, length, fetched_at, verdict and
        summary, so anyone can redo the verdict rule from the history."""
        self._watch(watch_id)
        count = int(self.check_counts.get(watch_id, u256(0)))
        wanted = min(int(limit), HISTORY_SIZE, count)
        out = []
        for check_no in range(count, count - wanted, -1):
            out.append(json.loads(self.history[self._history_key(watch_id, check_no)]))
        return json.dumps(out)

    @gl.public.view
    def get_version(self, watch_id: u256, check_no: u256) -> str:
        """One version as JSON. Only the last 32 versions of a watch are kept."""
        return self._stored_version(watch_id, check_no)

    @gl.public.view
    def get_owner(self) -> str:
        return "0x" + self._addr_key(self.owner)
