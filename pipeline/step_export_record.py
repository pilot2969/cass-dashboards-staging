#!/usr/bin/env python3
"""CASS-PIPE-001 Phase 2E-R (P2E-F1 + P2E-R05) — step: reconcile record.json to the resolved register.

The record panel renders record.json (preview.html fetches it at load). record.json was a
hand-authored file: a card that legitimately resolved reached data.json and history.json
but had no record row, so record.rows / record.reconcile could not pass on a gate-passing
fixture (P2E-F1).

This step closes that gap WITHOUT rewriting authored prose, and WITHOUT crossing the line
between the two independent epistemic outcomes the record panel reports:

  EVENT (res / window)   did the named thing happen, and what closed the call.
  MECHANISM (mech)       did the chain of causes the card described actually run.

Rules (PI directive 2027-01-01, GPT review P2E-R05):
  1. IDENTITY is the card basename. Every row is bound to a card by `basename`; a row that
     carries none is bound only by an exact, unique card title. A row that matches zero or
     more than one card is AMBIGUOUS and the step FAILS CLOSED (exit 3) — no outcome-triple
     (resolution+date+confidence) matching, because an outcome is not an identity.
  2. A resolved eligible card with no row gets a deterministic row derived from the card
     itself. Its mechanism state is `unadjudicable` with `mech_source: "unassessed"`: a HIT
     does NOT confirm a mechanism and a MISS does NOT falsify one. Mechanism confirmation is
     only ever an authored adjudication carried on an existing row.
  3. The close state (`window`) of a derived row comes from the card's recorded `close_cell`
     classification, never from a date coincidence (resolution_date == expiry_date says when
     the card was booked, not what closed it). A resolved card with no recognisable close_cell
     FAILS CLOSED (exit 3).
  4. Authored rows are preserved verbatim, including mech, mechnote, note and every other
     field. Authored rows are never re-derived and a row whose card is resolved is never
     dropped. A row bound to a card that is not resolved FAILS CLOSED (exit 3).
  5. When the row set is already correct the file is NOT rewritten (idempotent; the pinned
     baseline output stays byte-identical).
"""
import datetime, glob, json, os, sys

P = "/space/prediction/"
today = os.environ.get("CASS_AS_OF") or datetime.date.today().isoformat()

CLOSE_CELL_TO_WINDOW = {
    "A1_HIT_IN": "world",
    "B1_MISS_IN_CONTRADICTED": "world",
    "B2_MISS_OUT_UNANSWERED": "clock",
    "U_UNMEASURED": "instrument",
}
NO_ADJUDICATION = "unadjudicable"
UNASSESSED_NOTE = ("Mechanism not adjudicated. No authoritative mechanism classification is "
                   "recorded for this card; the outcome is recorded and the mechanism state is "
                   "explicitly unassessed.")


def die(msg, rows=None):
    sys.stderr.write("record export FAILED CLOSED: " + msg + "\n")
    if rows:
        for r in rows:
            sys.stderr.write("  - " + r + "\n")
    sys.exit(3)


data = json.load(open("data.json"))
resolved = [p for p in data.get("predictions", [])
            if str(p.get("resolution", "")).lower() in ("hit", "miss")]
cards = {}
for f in sorted(glob.glob(P + "*.json")):
    if f.endswith(".schema.json"):
        continue
    cards[os.path.basename(f)[:-5]] = json.load(open(f))

resolved_by_base = {p.get("basename"): p for p in resolved}
title_to_bases = {}
for f in sorted(glob.glob(P + "*.json")):
    if f.endswith(".schema.json"):
        continue
    b = os.path.basename(f)[:-5]
    t = cards[b].get("title")
    if t:
        title_to_bases.setdefault(t, []).append(b)

rec = json.load(open("record.json"))
rows = list(rec.get("rows", []))

# --- 1. bind every row to a card by stable identity; fail closed on anything ambiguous
bound = []           # [(row_index, basename)]
errors = []
seen_base = {}
for i, r in enumerate(rows):
    b = r.get("basename")
    if b:
        if b not in cards:
            errors.append("row %d (%r) is bound to unknown card basename %r" % (i, r.get("t"), b))
            continue
        if b in seen_base:
            errors.append("rows %d and %d both bind to card %r" % (seen_base[b], i, b))
            continue
        if b not in resolved_by_base:
            errors.append("row %d (%r) is bound to card %r, which is not resolved in the export"
                          % (i, r.get("t"), b))
            continue
        seen_base[b] = i
        bound.append((i, b))
        continue
    t = r.get("t")
    cands = title_to_bases.get(t, []) if t else []
    if len(cands) != 1:
        errors.append("row %d (%r) carries no basename and its title matches %d cards "
                      "(an ambiguous or unmatched title fails closed)"
                      % (i, t, len(cands)))
        continue
    b = cands[0]
    if b in seen_base:
        errors.append("rows %d and %d both resolve to card %r" % (seen_base[b], i, b))
        continue
    if b not in resolved_by_base:
        errors.append("row %d (%r) resolves to card %r, which is not resolved in the export"
                      % (i, r.get("t"), b))
        continue
    seen_base[b] = i
    bound.append((i, b))

if errors:
    die("%d row(s) could not be bound to a card by stable identity" % len(errors), errors)

missing = [p for p in resolved if p.get("basename") not in seen_base]


# --- 2. derive rows for newly resolved cards; mechanism stays unassessed, close from close_cell
def derive_row(p):
    b = p.get("basename")
    c = cards.get(b, {})
    res = str(p.get("resolution", "")).lower()
    cc = c.get("close_cell") or p.get("close_cell")
    if cc not in CLOSE_CELL_TO_WINDOW:
        die("card %r is resolved (%s) but carries no recognised close_cell classification (%r); "
            "the close state cannot be derived and is not inferred from dates" % (b, res, cc))
    window = CLOSE_CELL_TO_WINDOW[cc]
    if res == "hit" and window != "world":
        die("card %r is a HIT but its close_cell %r closes on %r — refusing to write a "
            "contradictory row" % (b, cc, window))
    return {
        "t": c.get("title") or p.get("title") or "",
        "res": res,
        "leg": c.get("leg_primary") or "—",
        "mech": NO_ADJUDICATION,
        "mech_source": "unassessed",
        "mechnote": UNASSESSED_NOTE,
        "window": window,
        "date": p.get("resolution_date"),
        "falsifier": c.get("falsifier") or p.get("falsifier") or "",
        "note": (c.get("resolution_note") or p.get("resolution_note") or "").strip(),
        "conf": p.get("confidence"),
        "basename": b,
    }


kept = {i: rows[i] for i, _ in bound}
new_rows = sorted((derive_row(p) for p in missing),
                  key=lambda r: (str(r.get("date") or ""), str(r.get("basename") or "")))
ordered = [kept[i] for i in sorted(kept)] + new_rows
changed = (len(ordered) != len(rows)) or any(a != b for a, b in zip(ordered, rows))

if changed:
    rec["as_of"] = today
    rec["rows"] = ordered
    tmp = "record.json.tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1, ensure_ascii=False)
    os.replace(tmp, "record.json")
    print("record.json reconciled: %d rows (%d derived for newly resolved cards, mechanism "
          "state unassessed; %d authored rows preserved verbatim)" % (
              len(ordered), len(new_rows), len(bound)))
else:
    print("record.json unchanged: %d rows reconcile by basename to %d resolved cards" % (
        len(rows), len(resolved)))
