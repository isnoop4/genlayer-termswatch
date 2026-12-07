"""Logic tests for TermsWatch. Standard library only.

Run either way:
    python3 tests/test_logic.py
    python -m pytest tests/test_logic.py -v

These run the real contract source against tests/_stub_sdk.py, a small
stand-in for the GenLayer SDK. They check the contract's own logic. They
prove nothing about GenVM behaviour or about a live fetch.
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _stub_sdk  # noqa: E402

URL = "https://docs.github.com/en/site-policy/github-terms/github-terms-of-service"
URL2 = "https://policies.google.com/terms"
OWNER = _stub_sdk.Address(b"\x01" * 20)
STRANGER = _stub_sdk.Address(b"\x02" * 20)
BODY_V1 = "<html><body>Terms version one.</body></html>"
BODY_V2 = "<html><body>Terms version two, with a new clause.</body></html>"


def fresh():
    world = _stub_sdk.World()
    mod = _stub_sdk.load(world)
    world.sender = OWNER
    return world, mod, mod.TermsWatch()


def raises(fn, fragment=""):
    try:
        fn()
    except Exception as err:  # the stub's UserError, or ValueError for pure helpers
        assert fragment in str(err), "expected %r in %r" % (fragment, str(err))
        return True
    raise AssertionError("expected an error containing %r" % fragment)


def h(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def serve(world, url, body=None, status=200):
    """What the mocked web answers for `url`. None body = HTTP 500."""
    if body is None:
        world.mock(url, 500, "oops")
    else:
        world.mock(url, status, body)


# ---------------------------------------------------------------- pure helpers
def test_validate_url():
    _, mod, _ = fresh()
    v = mod.validate_url
    assert v("https://example.com/terms") == "https://example.com/terms"
    assert v("  https://example.com/terms  ") == "https://example.com/terms"
    assert v("https://example.com/" + "a" * 280)  # exactly 300 chars
    raises(lambda: v("http://example.com/terms"), "https://")
    raises(lambda: v("https://"), "https URL")
    raises(lambda: v("https://example.com/terms with space"), "whitespace")
    raises(lambda: v("https://example.com/" + "a" * 281), "300 chars")
    raises(lambda: v(""), "https URL")
    raises(lambda: v("ftp://example.com/terms"), "https://")


def test_validate_label_and_summary():
    _, mod, _ = fresh()
    assert mod.validate_label(" GitHub Terms ") == "GitHub Terms"
    assert mod.validate_label("x" * 80) == "x" * 80
    raises(lambda: mod.validate_label(""), "1-80")
    raises(lambda: mod.validate_label("x" * 81), "1-80")
    raises(lambda: mod.validate_label("   "), "1-80")
    assert mod.validate_summary("") == ""
    assert mod.validate_summary("s" * 280) == "s" * 280
    raises(lambda: mod.validate_summary("s" * 281), "280 chars")
    raises(lambda: mod.validate_summary(None), "string")
    raises(lambda: mod.validate_summary(12), "string")


def test_sha256_hex_on_bytes():
    _, mod, _ = fresh()
    assert mod.sha256_hex(b"") == hashlib.sha256(b"").hexdigest()
    assert mod.sha256_hex(b"abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert mod.sha256_hex("abc".encode("utf-8")) == mod.sha256_hex(b"abc")
    # hashing is on bytes: the same text in another encoding hashes differently
    assert mod.sha256_hex("é".encode("utf-8")) != mod.sha256_hex("é".encode("utf-16"))
    raises(lambda: mod.sha256_hex("abc"), "bytes")
    raises(lambda: mod.sha256_hex(None), "bytes")


def test_is_hash_hex():
    _, mod, _ = fresh()
    good = "a" * 64
    assert mod.is_hash_hex(good) is True
    assert mod.is_hash_hex("A" * 64) is True
    assert mod.is_hash_hex("0123456789abcdef" * 4) is True
    assert mod.is_hash_hex("a" * 63) is False
    assert mod.is_hash_hex("a" * 65) is False
    assert mod.is_hash_hex("g" * 64) is False
    assert mod.is_hash_hex("") is False
    assert mod.is_hash_hex(None) is False
    assert mod.is_hash_hex(123) is False


def test_consistent_verdict_rule():
    _, mod, _ = fresh()
    r = mod.consistent_verdict
    old, new = h(BODY_V1), h(BODY_V2)
    # no previous hash: only FIRST_CHECK with an empty summary
    assert r("FIRST_CHECK", "", None, new) is True
    assert r("FIRST_CHECK", "something", None, new) is False
    assert r("UNCHANGED", "", None, new) is False
    assert r("MATERIAL_CHANGE", "x", None, new) is False
    # unchanged: only UNCHANGED with an empty summary
    assert r("UNCHANGED", "", old, old) is True
    assert r("UNCHANGED", "x", old, old) is False
    assert r("FIRST_CHECK", "", old, old) is False
    assert r("MATERIAL_CHANGE", "changed", old, old) is False
    assert r("NO_MATERIAL_CHANGE", "", old, old) is False
    # changed: MATERIAL_CHANGE needs a non-empty summary, NO_MATERIAL_CHANGE any summary <=280
    assert r("MATERIAL_CHANGE", "words changed", old, new) is True
    assert r("MATERIAL_CHANGE", "", old, new) is False
    assert r("MATERIAL_CHANGE", "s" * 281, old, new) is False
    assert r("NO_MATERIAL_CHANGE", "", old, new) is True
    assert r("NO_MATERIAL_CHANGE", "only the date", old, new) is True
    assert r("NO_MATERIAL_CHANGE", "s" * 281, old, new) is False
    assert r("UNCHANGED", "", old, new) is False
    assert r("FIRST_CHECK", "", old, new) is False
    assert r("SOMETHING_ELSE", "", old, new) is False
    assert r("MATERIAL_CHANGE", "x", "not-a-hash", new) is False
    assert r("MATERIAL_CHANGE", "x", old, "not-a-hash") is False


def test_change_summary_is_factual_and_short():
    _, mod, _ = fresh()
    old, new = h(BODY_V1), h(BODY_V2)
    s = mod.change_summary(old, len(BODY_V1), new, len(BODY_V2))
    assert len(s) <= 280
    assert old[:12] in s and new[:12] in s
    assert str(len(BODY_V1)) in s and str(len(BODY_V2)) in s


def test_build_proposal():
    _, mod, _ = fresh()
    old, new = h(BODY_V1), h(BODY_V2)
    # fetch failed: no hash, no verdict
    assert mod.build_proposal(None, None, 0) == {"ok": False, "reason": "fetch failed"}
    assert mod.build_proposal(None, old, 10) == {"ok": False, "reason": "fetch failed"}
    # first check
    first = mod.build_proposal({"hash": new, "length": 5}, None, 0)
    assert first == {"ok": True, "hash": new, "length": 5, "verdict": "FIRST_CHECK", "summary": ""}
    # unchanged
    assert mod.build_proposal({"hash": old, "length": 5}, old, 5) == {
        "ok": True, "hash": old, "length": 5, "verdict": "UNCHANGED", "summary": ""}
    # changed: this leader always reports MATERIAL_CHANGE with a factual summary
    changed = mod.build_proposal({"hash": new, "length": 9}, old, 5)
    assert changed["verdict"] == "MATERIAL_CHANGE"
    assert changed["hash"] == new and changed["length"] == 9
    assert 0 < len(changed["summary"]) <= 280
    assert mod.consistent_verdict(changed["verdict"], changed["summary"], old, new) is True


def test_clean_proposal():
    _, mod, _ = fresh()
    c = mod.clean_proposal
    good = {"ok": True, "hash": h(BODY_V1), "length": 42, "verdict": "UNCHANGED", "summary": ""}
    assert c(good) == good
    assert c(dict(good, hash=good["hash"].upper()))["hash"] == good["hash"]  # lower-cased
    failed = {"ok": False, "reason": "fetch failed"}
    assert c(failed) == failed
    for bad in (
        None, "junk", [],
        dict(good, hash="zz" * 32), dict(good, hash="a" * 63),
        dict(good, length=0), dict(good, length=-1), dict(good, length=True),
        dict(good, length="42"), dict(good, verdict="CHANGED"),
        dict(good, verdict="UNCHANGED", summary="s" * 281),
        dict(good, extra=1), {k: v for k, v in good.items() if k != "summary"},
        {"ok": False, "reason": "other"}, {"ok": False},
        {"ok": False, "reason": "fetch failed", "hash": good["hash"]},
        {"ok": "yes", "hash": good["hash"], "length": 1, "verdict": "UNCHANGED", "summary": ""},
        {"ok": True, "hash": good["hash"], "length": 1, "verdict": "UNCHANGED", "summary": None},
    ):
        assert c(bad) is None, bad
    assert mod.same_proposal(good, dict(good)) is True
    assert mod.same_proposal(good, dict(good, length=43)) is False
    assert mod.same_proposal(good, dict(good, ok=1)) is False
    assert mod.same_proposal(good, dict(good, summary=b"")) is False


def test_judge():
    _, mod, _ = fresh()
    old, new = h(BODY_V1), h(BODY_V2)
    own_v1 = {"hash": old, "length": len(BODY_V1)}
    own_v2 = {"hash": new, "length": len(BODY_V2)}
    j = mod.judge
    # first check: exact proposal accepted
    assert j(mod.build_proposal(own_v2, None, 0), own_v2, None) is True
    # unchanged: exact proposal accepted
    assert j(mod.build_proposal(own_v1, old, len(BODY_V1)), own_v1, old) is True
    # changed: exact proposal accepted, and NO_MATERIAL_CHANGE is accepted too
    changed = mod.build_proposal(own_v2, old, len(BODY_V1))
    assert j(changed, own_v2, old) is True
    assert j(dict(changed, verdict="NO_MATERIAL_CHANGE", summary="only the footer date"), own_v2, old) is True
    assert j(dict(changed, verdict="NO_MATERIAL_CHANGE", summary=""), own_v2, old) is True
    # the hash is the hard fact: any other hash or length is rejected
    assert j(dict(changed, hash=old), own_v2, old) is False
    assert j(dict(changed, length=len(BODY_V2) + 1), own_v2, old) is False
    assert j(dict(changed, hash=new, length=len(BODY_V2)), {"hash": old, "length": len(BODY_V1)}, old) is False
    # a verdict the rule does not allow for this hash pair is rejected
    assert j(dict(changed, verdict="UNCHANGED", summary=""), own_v2, old) is False
    assert j(dict(changed, verdict="FIRST_CHECK", summary=""), own_v2, old) is False
    assert j(dict(changed, verdict="MATERIAL_CHANGE", summary=""), own_v2, old) is False
    assert j(dict(changed, summary="s" * 281), own_v2, old) is False
    assert j(dict(changed, extra=0), own_v2, old) is False
    assert j("junk", own_v2, old) is False
    assert j(None, own_v2, old) is False
    # failed fetch: agreed only when the validator also cannot fetch
    failed = {"ok": False, "reason": "fetch failed"}
    assert j(failed, None, old) is True
    assert j(failed, own_v2, old) is False
    assert j(changed, None, old) is False
    # a validator whose own fetch failed never vouches for a success
    assert j(mod.build_proposal(own_v2, None, 0), None, None) is False


# ---------------------------------------------------------------- contract flow
def test_register_watch_and_views():
    world, mod, watch = fresh()
    assert watch.register_watch(URL, "GitHub Terms of Service") == 1
    assert watch.get_watch_count() == 1
    assert watch.watch_id_of(URL) == 1
    assert watch.watch_id_of(URL2) == 0
    got = json.loads(watch.get_watch(1))
    assert got["url"] == URL and got["label"] == "GitHub Terms of Service"
    assert got["latest_hash"] == "" and got["latest_verdict"] == "" and got["check_count"] == 0
    assert got["created_by"] == "0x" + "01" * 20
    assert len(json.loads(watch.list_watches())) == 1
    assert json.loads(watch.get_history(1, 10)) == []
    raises(lambda: watch.get_watch(9), "Watch not found")
    raises(lambda: watch.get_history(9, 10), "Watch not found")
    raises(lambda: watch.check_watch(9), "Watch not found")
    # one watch per URL
    raises(lambda: watch.register_watch(URL, "Same URL again"), "already watched")
    # validation
    raises(lambda: watch.register_watch("http://example.com/terms", "x"), "https://")
    raises(lambda: watch.register_watch("https://example.com/" + "a" * 281, "x"), "300")
    raises(lambda: watch.register_watch("https://example.com/a b", "x"), "whitespace")
    raises(lambda: watch.register_watch(URL2, ""), "1-80")
    raises(lambda: watch.register_watch(URL2, "x" * 81), "1-80")
    assert watch.register_watch(URL2, "Google Terms") == 2
    assert watch.get_owner() == "0x" + "01" * 20


def test_check_first_then_unchanged():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    mod.now_ts = lambda: 1000
    serve(world, URL, BODY_V1)
    assert watch.check_watch(1) == "FIRST_CHECK"
    assert world.run_validator() is True
    got = json.loads(watch.get_watch(1))
    assert got["latest_hash"] == h(BODY_V1) and got["latest_verdict"] == "FIRST_CHECK"
    assert got["check_count"] == 1
    hist = json.loads(watch.get_history(1, 10))
    assert hist == [{"watch_id": 1, "check_no": 1, "hash": h(BODY_V1),
                     "length": len(BODY_V1), "fetched_at": 1000,
                     "verdict": "FIRST_CHECK", "summary": ""}]
    # same content again: UNCHANGED, same hash
    mod.now_ts = lambda: 2000
    assert watch.check_watch(1) == "UNCHANGED"
    assert world.run_validator() is True
    got = json.loads(watch.get_watch(1))
    assert got["latest_hash"] == h(BODY_V1) and got["latest_verdict"] == "UNCHANGED"
    assert got["check_count"] == 2
    hist = json.loads(watch.get_history(1, 10))
    assert [v["check_no"] for v in hist] == [2, 1]      # newest first
    assert hist[0]["verdict"] == "UNCHANGED" and hist[0]["fetched_at"] == 2000
    assert json.loads(watch.get_version(1, 1))["verdict"] == "FIRST_CHECK"
    assert json.loads(watch.get_history(1, 1))[0]["check_no"] == 2


def test_check_material_change():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    mod.now_ts = lambda: 1000
    serve(world, URL, BODY_V1)
    watch.check_watch(1)
    mod.now_ts = lambda: 2000
    serve(world, URL, BODY_V2)
    assert watch.check_watch(1) == "MATERIAL_CHANGE"
    assert world.run_validator() is True
    got = json.loads(watch.get_watch(1))
    assert got["latest_hash"] == h(BODY_V2) and got["latest_verdict"] == "MATERIAL_CHANGE"
    version = json.loads(watch.get_version(1, 2))
    assert version["hash"] == h(BODY_V2) and version["length"] == len(BODY_V2)
    assert 0 < len(version["summary"]) <= 280
    assert h(BODY_V1)[:12] in version["summary"] and h(BODY_V2)[:12] in version["summary"]
    # and the stored version re-derives the verdict from the rule alone
    prev = json.loads(watch.get_version(1, 1))
    assert mod.consistent_verdict(version["verdict"], version["summary"],
                                  prev["hash"], version["hash"]) is True


def test_check_fetch_failure_reverts_without_version():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    mod.now_ts = lambda: 1000
    serve(world, URL, BODY_V1)
    watch.check_watch(1)
    before = watch.get_watch(1)
    # the page goes down: no version is written, nothing moves
    mod.now_ts = lambda: 2000
    serve(world, URL, None)
    raises(lambda: watch.check_watch(1), "fetch failed")
    assert world.run_validator() is True                 # validators agree it failed
    assert watch.get_watch(1) == before
    assert json.loads(watch.get_history(1, 10))[0]["check_no"] == 1
    # a page that answers a non-200 is the same failure
    world.mock(URL, 404, "not found")
    raises(lambda: watch.check_watch(1), "fetch failed")
    assert watch.get_watch(1) == before
    # network error, not an HTTP status
    world.fail(URL)
    raises(lambda: watch.check_watch(1), "fetch failed")
    assert watch.get_watch(1) == before
    # the next good check is check 2, on the new content
    mod.now_ts = lambda: 3000
    serve(world, URL, BODY_V2)
    assert watch.check_watch(1) == "MATERIAL_CHANGE"
    assert json.loads(watch.get_watch(1))["check_count"] == 2


def test_tampered_proposal_never_reaches_storage():
    """Whatever a leader result claims, only a proposal that passes the
    deterministic re-check can be stored."""
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    mod.now_ts = lambda: 1000
    serve(world, URL, BODY_V1)
    assert watch.check_watch(1) == "FIRST_CHECK"
    record = watch.get_watch(1)

    mod.now_ts = lambda: 2000
    serve(world, URL, BODY_V1)                            # content is unchanged
    exact = mod.build_proposal({"hash": h(BODY_V1), "length": len(BODY_V1)},
                               h(BODY_V1), len(BODY_V1))
    assert exact["verdict"] == "UNCHANGED"
    tampered = [
        dict(exact, verdict="MATERIAL_CHANGE", summary="trust me"),   # wrong verdict for this hash
        dict(exact, verdict="FIRST_CHECK"),
        dict(exact, summary="not empty"),                             # UNCHANGED needs an empty summary
        dict(exact, hash=h(BODY_V2)),                                 # a hash nobody fetched
        dict(exact, extra=0),
        {k: v for k, v in exact.items() if k != "hash"},
        "junk",
    ]
    # Note: a tampered LENGTH is not in this list. The length is a fetch
    # fact, like a price reading: the deterministic re-check cannot
    # re-derive it without fetching, so only the validators catch it (see
    # test_validator_catches_a_wrong_length). In the stub the validator
    # does not run inside check_watch, so forcing one here would store it.
    for bad in tampered:
        world.forced = bad
        raises(lambda: watch.check_watch(1), "Check failed")
        assert world.run_validator() is False            # and no validator accepts it
        assert watch.get_watch(1) == record
    world.forced = None

    # NO_MATERIAL_CHANGE in place of MATERIAL_CHANGE is the one allowed
    # substitution, and only when the hash really changed
    serve(world, URL, BODY_V2)
    changed = mod.build_proposal({"hash": h(BODY_V2), "length": len(BODY_V2)},
                                 h(BODY_V1), len(BODY_V1))
    world.forced = dict(changed, verdict="NO_MATERIAL_CHANGE", summary="only the footer date")
    assert watch.check_watch(1) == "NO_MATERIAL_CHANGE"
    assert world.run_validator() is True
    assert json.loads(watch.get_watch(1))["latest_verdict"] == "NO_MATERIAL_CHANGE"
    world.forced = None


def test_validator_catches_a_wrong_length():
    """A length that does not match the validator's own fetch is rejected
    by the validator, even when the hash and the verdict are right. Only
    run_validator is exercised here: the length is a fetch fact, so the
    deterministic re-check cannot catch it (see the note in
    test_tampered_proposal_never_reaches_storage)."""
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    serve(world, URL, BODY_V1)
    watch.check_watch(1)
    exact = world.captured[-1][0]
    assert exact["verdict"] == "FIRST_CHECK"
    # the leader's own result, but with the length off by one
    assert world.run_validator(dict(exact, length=len(BODY_V1) + 1)) is False
    assert world.run_validator(dict(exact, length=len(BODY_V1) - 1)) is False
    assert world.run_validator(exact) is True


def test_validator_rejects_a_changed_page_claimed_unchanged():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    serve(world, URL, BODY_V1)
    watch.check_watch(1)
    # the leader's proposal says UNCHANGED, but the validator fetches the new body
    serve(world, URL, BODY_V2)
    assert world.run_validator() is False
    # one validator that cannot fetch the page never vouches for a success
    world.fail(URL)
    assert world.run_validator() is False


def test_history_ring_keeps_last_32():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    for i in range(1, 41):
        mod.now_ts = lambda i=i: 1000 + i
        serve(world, URL, "<html>version %d</html>" % i)
        watch.check_watch(1)
    assert json.loads(watch.get_watch(1))["check_count"] == 40
    hist = json.loads(watch.get_history(1, 100))
    assert len(hist) == 32
    assert [v["check_no"] for v in hist] == list(range(40, 8, -1))
    assert hist[0]["fetched_at"] == 1040 and hist[-1]["fetched_at"] == 1009
    assert [v["check_no"] for v in json.loads(watch.get_history(1, 3))] == [40, 39, 38]
    assert json.loads(watch.get_history(1, 0)) == []
    assert json.loads(watch.get_version(1, 9))["fetched_at"] == 1009
    raises(lambda: watch.get_version(1, 8), "no longer kept")
    raises(lambda: watch.get_version(1, 41), "Version not found")
    raises(lambda: watch.get_version(1, 0), "Version not found")


def test_two_watches_do_not_share_history():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    watch.register_watch(URL2, "Google Terms")
    serve(world, URL, BODY_V1)
    watch.check_watch(1)
    serve(world, URL2, BODY_V2)
    assert watch.check_watch(2) == "FIRST_CHECK"
    assert json.loads(watch.get_watch(1))["latest_hash"] == h(BODY_V1)
    assert json.loads(watch.get_watch(2))["latest_hash"] == h(BODY_V2)
    assert len(json.loads(watch.get_history(1, 10))) == 1
    assert len(json.loads(watch.get_history(2, 10))) == 1
    assert len(json.loads(watch.list_watches())) == 2


def test_owner_controls():
    world, mod, watch = fresh()
    watch.register_watch(URL, "GitHub Terms")
    world.sender = STRANGER
    raises(lambda: watch.transfer_ownership(STRANGER), "Only owner")
    world.sender = OWNER
    watch.transfer_ownership(STRANGER)
    assert watch.get_owner() == "0x" + "02" * 20
    raises(lambda: watch.transfer_ownership(OWNER), "Only owner")
    world.sender = STRANGER
    watch.transfer_ownership(OWNER)
    assert watch.get_owner() == "0x" + "01" * 20


if __name__ == "__main__":
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print("PASS", name)
        except Exception as err:
            failed += 1
            print("FAIL", name, "-", type(err).__name__, err)
    print("%d passed, %d failed" % (len(tests) - failed, failed))
    sys.exit(1 if failed else 0)
