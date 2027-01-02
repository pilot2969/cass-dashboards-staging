#!/usr/bin/env python3
"""Phase 2E-R (P2E-F1) — positive end-to-end forecast propagation through a GATE-PASSING
dashboard fixture.

Same isolated synthetic fixture as Phase 2E (one eligible unresolved card changed as a
wire run changes it: confidence_score 55 -> 80, unresolved -> HIT, resolution_date
2026-12-31; re-sealed under its own digest, never the production pin), now run to the end:
  - step_export_record.py reconciles record.json to the resolved register (new row for the
    newly resolved card, authored rows preserved);
  - verify_prod.js compares data.json against the run's declared prediction source
    (--space=<sandbox bundle space>) so recipe reconciliation is against the input the
    board was built from;
  - the prepush gate must return exit 0 with 0 FAIL — data.json, history.json, record.json
    and the promoted page all propagate the legitimate resolution.
Assertions are stricter than Phase 2E: every build must exit 0 (it exited 7 before).
"""
import hashlib, json, os, shutil, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phase2d_verification"))
import replay3 as R
import input_bundle as IB

CARD = "2026-11-05-hegseth-out-before-120th-congress"
NEW_SCORE = 80
TMP = "/tmp/cass-2er-propagation"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def seal(mut):
    mp = os.path.join(mut, "bundle_manifest.json")
    mm = json.load(open(mp))
    for rel, rec in mm["files"].items():
        b = open(os.path.join(mut, rel), "rb").read()
        rec["sha256"] = sha(b); rec["bytes"] = len(b)
    for e in mm["entries"]:
        b = open(os.path.join(mut, e["path"]), "rb").read()
        e["sha256"] = sha(b); e["bytes"] = len(b)
    body = {k: mm[k] for k in ("files", "collections")}
    mm["bundle_digest"] = sha(json.dumps(body, sort_keys=True).encode())
    json.dump(mm, open(mp, "w"), indent=1, sort_keys=True)
    return IB.verify(mut)["bundle_digest"]


shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP)
mut = os.path.join(TMP, "bundle")
shutil.copytree(R.BUNDLE, mut)
card_path = os.path.join(mut, "space/prediction", CARD + ".json")
card = json.load(open(card_path))
before = {k: card.get(k) for k in ("resolution", "resolution_date", "status", "confidence_score")}
card["resolution"] = "hit"
card["resolution_date"] = "2026-12-31"
card["status"] = "confirmed"
card["confidence_score"] = NEW_SCORE
json.dump(card, open(card_path, "w"), indent=1, ensure_ascii=False)
MUT_DIGEST = seal(mut)

base = R.run_once(R.BUNDLE, os.path.join(TMP, "base"), R.BUNDLE_DIGEST, run_gates=True)
P = R.run_once(mut, os.path.join(TMP, "P"), MUT_DIGEST, run_gates=True)
Q = R.run_once(mut, os.path.join(TMP, "Q"), MUT_DIGEST, run_gates=True, as_of="2027-01-01")
Q2 = R.run_once(mut, os.path.join(TMP, "Q2"), MUT_DIGEST, run_gates=True, as_of="2027-01-01",
                seed_from=os.path.join(TMP, "Q", "repo"))


def load(run, name):
    return json.load(open(os.path.join(run["sandbox"], "repo", name)))


def gate_summary(run):
    vp = next((g for g in run["gates"] if g["gate"] == "verify_prod.js --mode=prepush"), {})
    return vp.get("summary", ""), vp.get("fails", []), vp.get("rc")


out = {"card": CARD, "card_before": before,
       "card_after": {k: card.get(k) for k in before},
       "production_pin": R.BUNDLE_DIGEST, "synthetic_bundle_digest": MUT_DIGEST,
       "synthetic_is_not_production": MUT_DIGEST != R.BUNDLE_DIGEST}

dp, db = load(P, "data.json"), load(base, "data.json")
ep = next(p for p in dp["predictions"] if p["basename"] == CARD)
eb = next(p for p in db["predictions"] if p["basename"] == CARD)
rp, rb = load(P, "record.json"), load(base, "record.json")
out["P_data_json"] = {
    "exit_code": P["exit_code"],
    "gate_summary": gate_summary(P)[0], "gate_fails": gate_summary(P)[1],
    "before": {k: eb.get(k) for k in ("resolution", "resolution_date", "status", "confidence")},
    "after": {k: ep.get(k) for k in ("resolution", "resolution_date", "status", "confidence")},
    "rows_changed": sum(1 for p in dp["predictions"]
                        if p != next((q for q in db["predictions"] if q["basename"] == p["basename"]), None)),
}
resolved_p = [p for p in dp["predictions"] if str(p.get("resolution", "")).lower() in ("hit", "miss")]
out["P_record"] = {
    "rows_before": len(rb["rows"]), "rows_after": len(rp["rows"]),
    "resolved_before": len([p for p in db["predictions"] if str(p.get("resolution","")).lower() in ("hit","miss")]),
    "resolved_after": len(resolved_p),
    "new_card_row": next((r for r in rp["rows"] if r.get("basename") == CARD), None),
    "existing_rows_preserved": rp["rows"][:len(rb["rows"])] == rb["rows"],
}
hp, hb = load(P, "history.json")["points"], load(base, "history.json")["points"]
out["P_history"] = {
    "series_changed": sum(1 for k in hp if hp[k] != hb.get(k)),
    "same_day_point_not_rewritten": hp[CARD][-1] == hb[CARD][-1] == ["2026-12-31", 55]}
hq, hq2 = load(Q, "history.json")["points"], load(Q2, "history.json")["points"]
card_new = hq[CARD][-1]
others_appended = [k for k in hq if k != CARD and hq[k][-1][0] == "2027-01-01"]
carried = [k for k in others_appended if hq[k][-1][1] == hq[k][-2][1]]
out["Q_new_day"] = {
    "exit_code": Q["exit_code"], "gate_summary": gate_summary(Q)[0], "gate_fails": gate_summary(Q)[1],
    "card_reassessed": card_new == ["2027-01-01", NEW_SCORE],
    "prior_points_preserved": all(hb[k] == hq[k][:len(hb[k])] for k in hb),
    "other_series_appended_carried_forward": len(carried),
    "series_total": len(hq)}
out["Q2_same_day_repeat"] = {
    "exit_code": Q2["exit_code"], "gate_summary": gate_summary(Q2)[0],
    "history_identical": sha(open(os.path.join(Q2["sandbox"], "repo", "history.json"), "rb").read())
                        == sha(open(os.path.join(Q["sandbox"], "repo", "history.json"), "rb").read()),
    "outputs_digest_equal": Q2["outputs_digest"] == Q["outputs_digest"]}
out["baseline_gate"] = {"exit_code": base["exit_code"], "summary": gate_summary(base)[0],
                        "fails": gate_summary(base)[1]}

ok = (out["synthetic_is_not_production"]
      and base["exit_code"] == 0 and gate_summary(base)[2] == 0
      and out["P_data_json"]["after"] == {
          "resolution": "hit", "resolution_date": "2026-12-31",
          "status": "confirmed", "confidence": NEW_SCORE}
      and out["P_data_json"]["exit_code"] == 0 and gate_summary(P)[2] == 0
      and not gate_summary(P)[1]
      and out["P_record"]["rows_after"] == out["P_record"]["resolved_after"] == 29
      and out["P_record"]["rows_before"] == 28
      and out["P_record"]["existing_rows_preserved"]
      and out["P_record"]["new_card_row"] is not None
      and out["P_history"]["same_day_point_not_rewritten"]
      and out["P_history"]["series_changed"] == 0
      and out["Q_new_day"]["exit_code"] == 0 and gate_summary(Q)[2] == 0
      and out["Q_new_day"]["card_reassessed"] and out["Q_new_day"]["prior_points_preserved"]
      and out["Q_new_day"]["other_series_appended_carried_forward"] == 87
      and out["Q2_same_day_repeat"]["exit_code"] == 0
      and out["Q2_same_day_repeat"]["history_identical"]
      and out["Q2_same_day_repeat"]["outputs_digest_equal"])
out["as_expected"] = ok
out["exit_code"] = 0 if ok else 1
json.dump(out, open(os.path.join(HERE, "propagation_gatepass.json"), "w"), indent=1, default=str)
print(json.dumps(out, indent=1, default=str)[:3500])
sys.exit(out["exit_code"])
