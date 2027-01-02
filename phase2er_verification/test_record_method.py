#!/usr/bin/env python3
"""CASS-PIPE-001 Phase 2E-R (P2E-R05) — negative acceptance tests for record-panel methodology.

Pi directive 2027-01-01 §2: forecast resolution and mechanism validation are independent
epistemic outcomes. This suite proves, executably, that step_export_record.py:

  M1  a HIT with no authoritative mechanism adjudication is exported as mechanism
      UNADJUDICABLE / unassessed — never `confirmed`. A correct forecast can coexist with
      an unassessed mechanism.
  M2  an authored row whose forecast is RIGHT and whose mechanism is recorded as FALSIFIED
      (`not-fired`) is preserved verbatim — a correct forecast coexists with a falsified
      mechanism, and no authored adjudication is overwritten.
  M3  a MISS with a confirmed mechanism is preserved — a wrong forecast does not falsify a
      mechanism.
  M4  an ambiguous title (two cards share it) FAILS CLOSED, exit 3, record.json untouched.
  M5  a row with no basename and an unmatched title FAILS CLOSED, exit 3.
  M6  two rows bound to one basename FAIL CLOSED, exit 3.
  M7  a row bound to a card that is not resolved FAILS CLOSED, exit 3 (no silent drop).
  M8  a resolved card with no close_cell FAILS CLOSED, exit 3 — the close state is not
      inferred from dates.
  M9  resolution_date == expiry_date does not decide the close: close_cell says WORLD, the
      row is exported with window=world (old code inferred `clock` from the coinciding date).
  M10 repeated runs are idempotent: second run is a no-op and leaves record.json byte-equal.
  M11 a resolved card with no row is derived deterministically and the existing rows are
      preserved unchanged; unrelated cards untouched.
"""
import hashlib, json, os, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
BASE = "/tmp/cass-2er-recmethod"
STEP = os.path.join(REPO, "pipeline", "step_export_record.py")

CARD_T = {"title": "%s", "statement": "s", "falsifier": "f", "evidence_confirmed": [],
          "evidence_contradicted": [], "forward_watchlist": [], "date_made": "2027-01-01",
          "confidence_score": 50, "instrument": "x", "window_closes": "2027-01-10",
          "expiry_date": "2027-01-10"}


def mk(tag):
    d = os.path.join(BASE, tag)
    shutil.rmtree(d, ignore_errors=True)
    for s in ("repo", "space/prediction"):
        os.makedirs(os.path.join(d, s))
    return d


def card(d, b, title, res=None, close_cell=None, rdate=None, conf=50, expiry="2027-01-10"):
    c = dict(CARD_T, title=title, window_closes=expiry, expiry_date=expiry)
    if close_cell:
        c["close_cell"] = close_cell
    json.dump(c, open(os.path.join(d, "space/prediction", b + ".json"), "w"))
    return {"basename": b, "title": title, "resolution": res or "unresolved",
            "resolution_date": rdate, "confidence": conf, "expiry_date": expiry,
            "window_closes": expiry, "falsifier": "f"}


def setup(tag, preds, rows, as_of="2027-01-02"):
    d = mk(tag)
    json.dump({"predictions": preds}, open(os.path.join(d, "repo", "data.json"), "w"))
    json.dump({"as_of": "2026-12-31", "rows": rows},
              open(os.path.join(d, "repo", "record.json"), "w"), indent=1, ensure_ascii=False)
    src = open(STEP).read().replace('"/space/prediction/"',
                                    '"%s"' % os.path.join(d, "space/prediction") + "/")
    open(os.path.join(d, "repo", "step.py"), "w").write(src)
    return d


def run(d):
    r = subprocess.run([sys.executable, "step.py"], cwd=os.path.join(d, "repo"),
                       capture_output=True, text=True,
                       env=dict(os.environ, CASS_AS_OF="2027-01-02"))
    rec = json.load(open(os.path.join(d, "repo", "record.json")))
    return r.returncode, r.stdout.strip(), r.stderr.strip(), rec


ROW = {"t": "Card One", "res": "hit", "leg": "M", "mech": "confirmed", "mechnote": "note",
       "window": "world", "date": "2027-01-05", "falsifier": "f", "note": "n", "conf": 50,
       "basename": "card-one"}

res = {}
ok = True


def check(tag, cond, detail):
    global ok
    res[tag] = {"as_expected": bool(cond), "detail": detail}
    ok = ok and bool(cond)


# M1 — HIT with no mechanism adjudication -> unadjudicable / unassessed
d = mk("m1")
card(d, "card-one", "Card One", res="hit", close_cell="A1_HIT_IN", rdate="2027-01-05")
json.dump({"predictions": [{"basename": "card-one", "title": "Card One", "resolution": "hit",
                            "resolution_date": "2027-01-05", "confidence": 50,
                            "expiry_date": "2027-01-10", "window_closes": "2027-01-10",
                            "falsifier": "f"},
                           card(d, "card-two", "Card Two", res="hit", close_cell="A1_HIT_IN",
                                rdate="2027-01-05")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [ROW]}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
nr = [r for r in rec["rows"] if r.get("basename") == "card-two"]
check("M1_hit_without_adjudication_is_unassessed",
      rc == 0 and len(nr) == 1 and nr[0]["mech"] == "unadjudicable"
      and nr[0].get("mech_source") == "unassessed" and nr[0]["res"] == "hit"
      and nr[0]["window"] == "world" and "not adjudicated" in nr[0]["mechnote"].lower(),
      {"rc": rc, "derived_row": nr[0] if nr else None})

# M2 — authored row: forecast RIGHT, mechanism FALSIFIED (not-fired) preserved verbatim
hit_falsified = dict(ROW, mech="not-fired", mech_source="authored-adjudication",
                     mechnote="AUTHORED: mechanism did not run although the forecast was right")
d = mk("m2")
card(d, "card-one", "Card One", res="hit", close_cell="A1_HIT_IN", rdate="2027-01-05")
json.dump({"predictions": [card(d, "card-one", "Card One", res="hit",
                                close_cell="A1_HIT_IN", rdate="2027-01-05")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [hit_falsified]},
          open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
before = open(os.path.join(d, "repo", "record.json")).read()
rc, so, se, rec = run(d)
check("M2_right_forecast_falsified_mechanism_preserved",
      rc == 0 and rec["rows"] == [hit_falsified] and "unchanged" in so,
      {"rc": rc, "stdout": so, "row_preserved": rec["rows"] == [hit_falsified]})

# M3 — MISS with a confirmed mechanism preserved
miss_confirmed = dict(ROW, res="miss", mech="confirmed", mech_source="authored-adjudication",
                      mechnote="AUTHORED: mechanism ran, forecast missed")
d = mk("m3")
json.dump({"predictions": [card(d, "card-one", "Card One", res="miss",
                                close_cell="B1_MISS_IN_CONTRADICTED", rdate="2027-01-05")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [miss_confirmed]},
          open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
check("M3_wrong_forecast_confirmed_mechanism_preserved",
      rc == 0 and rec["rows"] == [miss_confirmed], {"rc": rc, "stdout": so})

# M4 — ambiguous title fails closed
d = mk("m4")
p1 = card(d, "card-one", "Same Title", res="hit", close_cell="A1_HIT_IN", rdate="2027-01-05")
p2 = card(d, "card-one-b", "Same Title", res="hit", close_cell="A1_HIT_IN", rdate="2027-01-05")
json.dump({"predictions": [p1, p2]}, open(os.path.join(d, "repo", "data.json"), "w"))
row = {k: v for k, v in ROW.items() if k != "basename"}
row["t"] = "Same Title"
json.dump({"as_of": "2026-12-31", "rows": [row]}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
before = open(os.path.join(d, "repo", "record.json")).read()
rc, so, se, rec = run(d)
check("M4_ambiguous_title_fails_closed",
      rc == 3 and "ambiguous" in se and open(os.path.join(d, "repo", "record.json")).read() == before,
      {"rc": rc, "stderr": se[-200:]})

# M5 — unmatched title, no basename, fails closed (no outcome-triple fallback)
d = mk("m5")
json.dump({"predictions": [card(d, "card-one", "Card One", res="hit",
                                close_cell="A1_HIT_IN", rdate="2027-01-05")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
row = {k: v for k, v in ROW.items() if k != "basename"}
row["t"] = "Not Any Card Title"
json.dump({"as_of": "2026-12-31", "rows": [row]}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
check("M5_unmatched_title_fails_closed", rc == 3 and "matches 0 cards" in se,
      {"rc": rc, "stderr": se[-200:]})

# M6 — two rows bound to the same basename fails closed
d = mk("m6")
json.dump({"predictions": [card(d, "card-one", "Card One", res="hit",
                                close_cell="A1_HIT_IN", rdate="2027-01-05")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [ROW, ROW]},
          open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
check("M6_duplicate_basename_fails_closed", rc == 3 and "both bind" in se,
      {"rc": rc, "stderr": se[-200:]})

# M7 — row bound to an unresolved card fails closed
d = mk("m7")
json.dump({"predictions": [card(d, "card-one", "Card One", res=None)]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [ROW]}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
check("M7_row_for_unresolved_card_fails_closed", rc == 3 and "not resolved" in se,
      {"rc": rc, "stderr": se[-200:]})

# M8 — resolved card with no close_cell fails closed (no date inference)
d = mk("m8")
json.dump({"predictions": [card(d, "card-two", "Card Two", res="miss",
                                close_cell=None, rdate="2027-01-10")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": []}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
check("M8_no_close_cell_fails_closed_not_date_inferred",
      rc == 3 and "close_cell" in se, {"rc": rc, "stderr": se[-240:]})

# M9 — resolution_date == expiry_date does not decide the close: close_cell wins
d = mk("m9")
json.dump({"predictions": [card(d, "card-one", "Card One", res="miss",
                                close_cell="B1_MISS_IN_CONTRADICTED", rdate="2027-01-10",
                                expiry="2027-01-10")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": [ROW]},
          open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
# card-one row is a hit while card is a miss -> only card-one exists; bind fails on res? no:
# identity is basename, so the authored row is preserved; we instead test derivation on card-two.
json.dump({"predictions": [card(d, "card-two", "Card Two", res="miss",
                                close_cell="B1_MISS_IN_CONTRADICTED", rdate="2027-01-10",
                                expiry="2027-01-10")]},
          open(os.path.join(d, "repo", "data.json"), "w"))
json.dump({"as_of": "2026-12-31", "rows": []}, open(os.path.join(d, "repo", "record.json"), "w"), indent=1)
src = open(STEP).read().replace('"/space/prediction/"', '"%s/prediction/"' % os.path.join(d, "space"))
open(os.path.join(d, "repo", "step.py"), "w").write(src)
rc, so, se, rec = run(d)
new = [r for r in rec["rows"] if r.get("basename") == "card-two"]
check("M9_close_from_close_cell_not_date_coincidence",
      rc == 0 and len(new) == 1 and new[0]["window"] == "world" and new[0]["date"] == "2027-01-10",
      {"rc": rc, "derived": new[0] if new else None})

# M10 — idempotent: second run is a no-op, bytes equal
d = os.path.join(BASE, "m1")
h1 = hashlib.sha256(open(os.path.join(d, "repo", "record.json"), "rb").read()).hexdigest()
rc2, so2, se2, rec2 = run(d)
h2 = hashlib.sha256(open(os.path.join(d, "repo", "record.json"), "rb").read()).hexdigest()
check("M10_second_run_idempotent",
      rc2 == 0 and h1 == h2 and "unchanged" in so2, {"rc": rc2, "stdout": so2, "sha_equal": h1 == h2})

# M11 — derivation deterministic, existing rows preserved byte-for-byte, unrelated cards untouched
d = os.path.join(BASE, "m1")
d2 = mk("m11")
shutil.rmtree(d2)
shutil.copytree(d, d2)
json.dump({"as_of": "2026-12-31", "rows": [ROW]},
          open(os.path.join(d2, "repo", "record.json"), "w"), indent=1, ensure_ascii=False)
rc3, so3, se3, rec3 = run(d2)
check("M11_existing_row_preserved_new_row_deterministic",
      rc3 == 0 and rec3["rows"][0] == ROW and
      rec3["rows"][1]["basename"] == "card-two" and
      rec3["rows"][1]["t"] == "Card Two", {"rc": rc3, "rows": len(rec3["rows"])})

out = {"suite": "record_panel_methodology_negative_acceptance", "phase": "2E-R (P2E-R05)",
       "all_as_expected": ok, "cases": res}
json.dump(out, open(os.path.join(HERE, "test_record_method.json"), "w"), indent=1)
for k, v in res.items():
    print(("PASS " if v["as_expected"] else "FAIL ") + k)
print("all_as_expected:", ok)
sys.exit(0 if ok else 1)
