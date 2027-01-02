#!/usr/bin/env python3
"""CASS-PIPE-001 Phase 2E-R — executable NEGATIVE acceptance tests (P2E-R01..R04).

Every case asserts that a defective run FAILS and leaves no false success behind:

  R01  actual multiprocess interruption during commit: a real child process is SIGKILLed
       inside a multi-file commit; the journal is rolled back so no partial output remains.
  R02  missing verification evidence: outer verdict and run_build --gates refuse success
       when a gate or its evidence line is absent.
  R03  unauthorized partial writes: a step that writes its own output AND an unauthorized
       or undeclared file commits NOTHING (fail closed).
  R04  token loss during an unchanged step: a writer superseded while its step changes
       nothing still fails with token-lost (14), never exit 0.
"""
import json, multiprocessing as mp, os, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "pipeline"))
sys.path.insert(0, os.path.join(REPO, "phase2d_verification"))
import authorized_writer as AW
import replay3 as R

BASE = "/tmp/cass-2er-negative"
MAN = {"outputs": [
    {"path": "a.json", "owner": "step_a", "generated": True, "required": True},
    {"path": "b.json", "owner": "step_a", "generated": True, "required": True}]}


def fixture(tag, man=None):
    base = os.path.join(BASE, tag)
    shutil.rmtree(base, ignore_errors=True)
    root, fence = os.path.join(base, "repo"), os.path.join(base, ".cass-fence")
    os.makedirs(root)
    open(os.path.join(root, "a.json"), "w").write('{"v":0}')
    open(os.path.join(root, "b.json"), "w").write('{"v":0}')
    json.dump(man or MAN, open(os.path.join(root, "manifest.json"), "w"))
    return root, fence


def run_steps(root, fence, steps, run_id="run", lease=60):
    w = AW.Writer(root, os.path.join(root, "manifest.json"), fence_dir=fence,
                  run_id=run_id, lease=lease)
    try:
        w.acquire()
    except AW.FenceHeld as e:
        return AW.EXIT_FENCE, {"fence_refused": str(e)}
    rc = 0
    try:
        for name, fn in steps:
            w.run_step(name, lambda fn=fn: fn(w))
    except AW.TokenLost:
        w.lost = True
        rc = AW.EXIT_TOKEN_LOST
    except AW.Violation:
        rc = 4
    except Exception:
        rc = 4
    code = w.finalise(rc)
    w.release()
    w.record["exit_code"] = code
    return code, w.record

out = {}

# ---- R01: actual multiprocess interruption during commit ---------------------------
root, fence = fixture("r01")
marker = os.path.join(BASE, "r01-marker")
try:
    os.remove(marker)
except FileNotFoundError:
    pass
child_src = os.path.join(BASE, "r01-child.py")
os.makedirs(BASE, exist_ok=True)
open(child_src, "w").write(r'''
import os, sys, time
sys.path.insert(0, sys.argv[4])
import authorized_writer as AW
root, fence, marker = sys.argv[1], sys.argv[2], sys.argv[3]
_orig = os.replace
_seen = {"n": 0}
def _replace(src, dst, *a, **k):
    r = _orig(src, dst, *a, **k)
    if (_seen["n"] == 0 and os.path.abspath(dst).startswith(os.path.abspath(root) + os.sep)
            and not os.path.abspath(dst).startswith(os.path.abspath(fence) + os.sep)):
        _seen["n"] = 1
        open(marker, "w").write(dst)
        time.sleep(60)
    return r
os.replace = _replace
w = AW.Writer(root, os.path.join(root, "manifest.json"), fence_dir=fence,
              run_id="interrupted-A", lease=60)
w.acquire()
def step():
    open(os.path.join(w.work, "a.json"), "w").write('{"v":"A-new"}')
    open(os.path.join(w.work, "b.json"), "w").write('{"v":"A-new"}')
w.run_step("step_a", step)
w.finalise(0)
''')
p = subprocess.Popen([sys.executable, child_src, root, fence, marker,
                      os.path.join(REPO, "pipeline")])
deadline = time.time() + 20
while not os.path.exists(marker) and time.time() < deadline:
    time.sleep(0.02)
marker_seen = os.path.exists(marker)
if marker_seen:
    os.kill(p.pid, signal.SIGKILL)          # real interruption INSIDE commit
p.wait(timeout=20)
mid_a = open(os.path.join(root, "a.json")).read()
mid_b = open(os.path.join(root, "b.json")).read()
# a successor acquires: recovery must roll the whole transaction back
w2 = AW.Writer(root, os.path.join(root, "manifest.json"), fence_dir=fence,
               run_id="successor-recover", lease=60)
w2.acquire()
recov = w2.record.get("recovered_transactions", [])
after_a = open(os.path.join(root, "a.json")).read()
after_b = open(os.path.join(root, "b.json")).read()
ledger_rest = sorted(os.listdir(os.path.join(fence, "transactions"))) if os.path.isdir(
    os.path.join(fence, "transactions")) else []
# successor now commits its own two outputs cleanly
def good(w):
    open(os.path.join(w.work, "a.json"), "w").write('{"v":"B-good"}')
    open(os.path.join(w.work, "b.json"), "w").write('{"v":"B-good"}')
w2.run_step("step_a", lambda: good(w2))
code_good = w2.finalise(0)
w2.release()
out["R01_interrupted_commit_multiprocess"] = {
    "marker_seen": marker_seen,
    "child_killed_signal": -p.returncode,
    "partial_state_visible_before_recovery": mid_a == '{"v":"A-new"}' and mid_b == '{"v":0}',
    "mid_a": mid_a, "mid_b": mid_b,
    "recovered_transactions": recov,
    "after_recovery_a": after_a, "after_recovery_b": after_b,
    "rollback_complete": after_a == '{"v":0}' and after_b == '{"v":0}',
    "journal_empty_after_recovery": ledger_rest == [],
    "successor_commit_exit_code": code_good,
    "successor_both_committed": open(os.path.join(root, "a.json")).read() == '{"v":"B-good"}'
        and open(os.path.join(root, "b.json")).read() == '{"v":"B-good"}',
}
out["R01_interrupted_commit_multiprocess"]["as_expected"] = (
    marker_seen and -p.returncode == signal.SIGKILL
    and out["R01_interrupted_commit_multiprocess"]["partial_state_visible_before_recovery"]
    and out["R01_interrupted_commit_multiprocess"]["rollback_complete"]
    and out["R01_interrupted_commit_multiprocess"]["journal_empty_after_recovery"]
    and code_good == 0
    and out["R01_interrupted_commit_multiprocess"]["successor_both_committed"])

# ---- R03: unauthorized partial write must commit nothing ---------------------------
MAN_UNAUTH = {"outputs": [
    {"path": "a.json", "owner": "step_a", "generated": True, "required": True},
    {"path": "b.json", "owner": "step_b", "generated": True, "required": True}]}
root, fence = fixture("r03", man=MAN_UNAUTH)
old_a = open(os.path.join(root, "a.json")).read()
def step_unauth(w):
    open(os.path.join(w.work, "a.json"), "w").write('{"v":"A-mine"}')
    open(os.path.join(w.work, "b.json"), "w").write('{"v":"stolen"}')
code_unauth, rec_unauth = run_steps(root, fence, [("step_a", step_unauth)])
root2, fence2 = fixture("r03b")
def step_undecl(w):
    open(os.path.join(w.work, "a.json"), "w").write('{"v":"A-mine"}')
    open(os.path.join(w.work, "extra.txt"), "w").write("undeclared")
code_undecl, rec_undecl = run_steps(root2, fence2, [("step_a", step_undecl)])
out["R03_unauthorized_partial_write"] = {
    "unauthorized_exit_code": code_unauth,
    "unauthorized_owned_output_withheld": open(os.path.join(root, "a.json")).read() == old_a,
    "unauthorized_target_unchanged": open(os.path.join(root, "b.json")).read() == '{"v":0}',
    "commit_blocked_by_violation": rec_unauth["steps"][0]["commit"].get("blocked_by_violation"),
    "undeclared_exit_code": code_undecl,
    "undeclared_owned_output_withheld": open(os.path.join(root2, "a.json")).read() == '{"v":0}',
}
out["R03_unauthorized_partial_write"]["as_expected"] = (
    code_unauth == AW.EXIT_UNAUTHORIZED
    and out["R03_unauthorized_partial_write"]["unauthorized_owned_output_withheld"]
    and out["R03_unauthorized_partial_write"]["unauthorized_target_unchanged"]
    and out["R03_unauthorized_partial_write"]["commit_blocked_by_violation"]
    and code_undecl == AW.EXIT_UNDECLARED
    and out["R03_unauthorized_partial_write"]["undeclared_owned_output_withheld"])

# ---- R04: token loss during an unchanged step --------------------------------------
root, fence = fixture("r04")
def unchanged_child(root, fence, q):
    w = AW.Writer(root, os.path.join(root, "manifest.json"), fence_dir=fence,
                  run_id="stale-noop", lease=0.6)
    w.acquire()
    try:
        w.run_step("noop_step", lambda: time.sleep(1.6))    # step changes NOTHING
        code = w.finalise(0)
        q.put({"raised_token_lost": False, "exit_code": code,
               "violations": w.record["violations"]})
    except AW.TokenLost as e:
        code = w.finalise(AW.EXIT_TOKEN_LOST)
        q.put({"raised_token_lost": True, "exit_code": code, "error": str(e)[:120],
               "violations": w.record["violations"]})
q = mp.Queue()
pa = mp.Process(target=unchanged_child, args=(root, fence, q))
pa.start()
time.sleep(1.0)                     # lease (0.6 s) expired, A still alive mid-step
B = AW.Writer(root, os.path.join(root, "manifest.json"), fence_dir=fence,
              run_id="successor-B", lease=60)
B.acquire()
B.release()
pa.join(timeout=20)
resA = q.get(timeout=5)
out["R04_token_loss_unchanged_step"] = {
    "raised_token_lost": resA["raised_token_lost"],
    "exit_code": resA["exit_code"],
    "violations": resA["violations"],
}
out["R04_token_loss_unchanged_step"]["as_expected"] = (
    resA["raised_token_lost"] and resA["exit_code"] == AW.EXIT_TOKEN_LOST
    and any(v.get("kind") == "token-lost" for v in resA["violations"]))

# ---- R02: missing verification evidence -------------------------------------------
# (a) the outer verdict: gates absent, one gate absent, or summary absent never pass
OK = {"exit_code": 0, "outputs_digest": "aaa",
      "gates": [{"gate": "reconcile_predictions.py --check", "rc": 0},
                {"gate": "verify_prod.js --mode=prepush", "rc": 0,
                 "summary": "prepush: 10 pass, 0 warn, 0 FAIL"}]}
NO_GATES = {"exit_code": 0, "outputs_digest": "aaa", "gates": []}
ONE_GATE = {"exit_code": 0, "outputs_digest": "aaa",
            "gates": [{"gate": "reconcile_predictions.py --check", "rc": 0}]}
NO_SUMMARY = {"exit_code": 0, "outputs_digest": "aaa",
              "gates": [{"gate": "reconcile_predictions.py --check", "rc": 0},
                        {"gate": "verify_prod.js --mode=prepush", "rc": 0, "summary": ""}]}
PROBE = {"all_blocked": True, "result": {}}
outer_cases = {
    "all_evidence_present": (OK, 0),
    "gates_missing": (NO_GATES, 7),
    "one_gate_missing": (ONE_GATE, 7),
    "gate_summary_missing": (NO_SUMMARY, 7),
}
out["R02_outer_missing_evidence"] = {}
for name, (run, expected) in outer_cases.items():
    d = R.outer_decision(PROBE, run, run)
    out["R02_outer_missing_evidence"][name] = {
        "exit_code": d["exit_code"], "expected": expected,
        "failed_checks": d["failed_checks"],
        "as_expected": d["exit_code"] == expected}

# (b) the real command entry point: run_build --gates with a gate that exits 0 but
#     prints no evidence line must NOT return operational success.
bfix = os.path.join(BASE, "r02-build")
shutil.rmtree(bfix, ignore_errors=True)
os.makedirs(os.path.join(bfix, "pipeline"))
for name in ("build_leg2.py", "build_m_flow.py", "build_debt_service.py",
             "build_housing.py", "build_relief.py", "build_leg_g.py", "build_flow_panel.py"):
    open(os.path.join(bfix, name), "w").write("pass\n")
open(os.path.join(bfix, "pipeline", "step_export_data.py"), "w").write("pass\n")
open(os.path.join(bfix, "pipeline", "step_export_record.py"), "w").write("pass\n")
open(os.path.join(bfix, "pipeline", "step_promote_page.py"), "w").write("pass\n")
open(os.path.join(bfix, "reconcile_predictions.py"), "w").write("import sys; sys.exit(0)\n")
# silent-success gate: rc 0 but no prepush evidence line
open(os.path.join(bfix, "verify_prod.js"), "w").write("process.exit(0)\n")
open(os.path.join(bfix, "eligibility_authorization.json"), "w").write("{}\n")
open(os.path.join(bfix, "a.json"), "w").write('{"v":0}')
open(os.path.join(bfix, "b.json"), "w").write('{"v":0}')
json.dump(MAN, open(os.path.join(bfix, "pipeline", "outputs_manifest.json"), "w"))
for name in ("authorized_writer.py", "run_build.py"):
    shutil.copy(os.path.join(REPO, "pipeline", name),
                os.path.join(bfix, "pipeline", name))
p1 = subprocess.run([sys.executable, os.path.join(bfix, "pipeline", "run_build.py"),
                     "--dir=" + bfix, "--gates",
                     "--record=" + os.path.join(BASE, "r02-record-missing.json")],
                    capture_output=True, text=True, timeout=300)
p2 = subprocess.run([sys.executable, os.path.join(bfix, "pipeline", "run_build.py"),
                     "--dir=" + bfix, "--gates",
                     "--record=" + os.path.join(BASE, "r02-record-present.json")],
                    capture_output=True, text=True, timeout=300)
rec_missing = json.load(open(os.path.join(BASE, "r02-record-missing.json")))
# now make the gate emit its evidence line; a clean run must pass
open(os.path.join(bfix, "verify_prod.js"), "w").write(
    'console.log("[PASS] x  ok");\nconsole.log("prepush: 1 pass, 0 warn, 0 FAIL");\n')
p3 = subprocess.run([sys.executable, os.path.join(bfix, "pipeline", "run_build.py"),
                     "--dir=" + bfix, "--gates",
                     "--record=" + os.path.join(BASE, "r02-record-ok.json")],
                    capture_output=True, text=True, timeout=300)
rec_ok = json.load(open(os.path.join(BASE, "r02-record-ok.json")))
out["R02_run_build_missing_evidence"] = {
    "silent_gate_exit_code": p1.returncode,
    "silent_gate_evidence": rec_missing.get("verification_evidence"),
    "silent_gate_not_success": p1.returncode == 7
        and not (rec_missing.get("verification_evidence") or {}).get("complete"),
    "with_evidence_exit_code": p3.returncode,
    "with_evidence_complete": (rec_ok.get("verification_evidence") or {}).get("complete"),
    "stderr_tail": (p1.stderr or "")[-200:],
}
out["R02_run_build_missing_evidence"]["as_expected"] = (
    p1.returncode == 7
    and not (rec_missing.get("verification_evidence") or {}).get("complete")
    and p3.returncode == 0
    and (rec_ok.get("verification_evidence") or {}).get("complete"))

out["R02_missing_verification_evidence"] = {
    "outer": out.pop("R02_outer_missing_evidence"),
    "run_build": out.pop("R02_run_build_missing_evidence"),
}
out["R02_missing_verification_evidence"]["as_expected"] = (
    all(c["as_expected"] for c in out["R02_missing_verification_evidence"]["outer"].values())
    and out["R02_missing_verification_evidence"]["run_build"]["as_expected"])

out["as_expected"] = all(
    out[k]["as_expected"] for k in
    ("R01_interrupted_commit_multiprocess", "R03_unauthorized_partial_write",
     "R04_token_loss_unchanged_step", "R02_missing_verification_evidence"))
out["exit_code"] = 0 if out["as_expected"] else 1
json.dump(out, open(os.path.join(HERE, "test_negative_acceptance.json"), "w"), indent=1,
          default=str)
print(json.dumps(out, indent=1, default=str)[:4000])
sys.exit(out["exit_code"])
