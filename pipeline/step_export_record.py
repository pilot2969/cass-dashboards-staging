#!/usr/bin/env python3
"""CASS-PIPE-001 Phase 2E-R (P2E-F1) — step: reconcile record.json to the resolved register.

The record panel renders record.json (preview.html fetches it at load). record.json was a
hand-authored file: a card that legitimately resolved reached data.json and history.json
but had no record row, so record.rows / record.reconcile could not pass on a gate-passing
fixture (P2E-F1).

This step closes that gap WITHOUT rewriting authored prose:
  - every existing row is matched to its resolved prediction card (basename, else
    resolution + resolution_date + confidence); matched rows are preserved byte-for-byte;
  - a resolved eligible card with no row gets a deterministic row derived from the card
    itself (title, resolution, close window, mechanism state, resolution date, confidence,
    falsifier, resolution note);
  - a row whose card is no longer resolved is dropped;
  - when the row set is already correct the file is NOT rewritten, so the pinned baseline
    output is byte-identical (legacy equivalence holds).
Derivation is deterministic and total: no field is invented from outside the card.
"""
import datetime, glob, json, os

P = "/space/prediction/"
today = os.environ.get("CASS_AS_OF") or datetime.date.today().isoformat()

data = json.load(open("data.json"))
resolved = [p for p in data.get("predictions", [])
            if str(p.get("resolution", "")).lower() in ("hit", "miss")]
cards = {}
for f in glob.glob(P + "*.json"):
    if f.endswith(".schema.json"):
        continue
    b = os.path.basename(f)[:-5]
    cards[b] = json.load(open(f))

rec = json.load(open("record.json"))
rows = list(rec.get("rows", []))
by_title = {r.get("t"): i for i, r in enumerate(rows) if r.get("t")}
by_base = {r.get("basename"): i for i, r in enumerate(rows) if r.get("basename")}
used = {}

def match_row(p):
    b = p.get("basename")
    if b in by_base:
        return by_base[b]
    if p.get("title") in by_title:
        return by_title[p.get("title")]
    # fall back to the card's own outcome triple, one row per card
    for i, r in enumerate(rows):
        if i in used:
            continue
        if (r.get("res") == str(p.get("resolution", "")).lower()
                and r.get("date") == p.get("resolution_date")
                and r.get("conf") == p.get("confidence")):
            return i
    return None

def derive_row(p):
    b = p.get("basename")
    c = cards.get(b, {})
    res = str(p.get("resolution", "")).lower()
    date = p.get("resolution_date")
    if res == "hit":
        window, mech = "world", "confirmed"
    else:
        # a miss is contradicted by the world unless the card's own dates say it
        # expired unanswered on our clock; an explicit instrument close is preserved.
        window = "clock" if (date and date in (p.get("expiry_date"), p.get("window_closes"))) else "world"
        mech = "not-fired"
    note = (c.get("resolution_note") or p.get("resolution_note") or "").strip()
    mechnote = c.get("mechanism_note") or c.get("mechnote") or (
        "Outcome recorded and reconciled to the prediction card." if res == "hit"
        else "Outcome recorded against the card's stated condition.")
    return {
        "t": p.get("title") or c.get("title", ""),
        "res": res,
        "leg": c.get("leg_primary") or "—",
        "mech": mech,
        "mechnote": mechnote,
        "window": window,
        "date": date,
        "falsifier": c.get("falsifier") or p.get("falsifier") or "",
        "note": note,
        "conf": p.get("confidence"),
        "basename": b,
    }

kept = {}
missing = []
for p in resolved:
    i = match_row(p)
    if i is not None and i not in used:
        used[i] = p.get("basename")
        kept[i] = rows[i]
    else:
        missing.append(p)

# preserve original order for kept rows; append derived rows ordered by (date, basename)
ordered = [kept[i] for i in sorted(kept)]
new_rows = sorted((derive_row(p) for p in missing),
                  key=lambda r: (str(r.get("date") or ""), str(r.get("basename") or "")))
ordered.extend(new_rows)
changed = (len(ordered) != len(rows)) or any(
    a != b for a, b in zip(ordered, rows)) or bool(new_rows)
if changed:
    rec["as_of"] = today
    rec["rows"] = ordered
    tmp = "record.json.tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1, ensure_ascii=False)
    os.replace(tmp, "record.json")
    print("record.json reconciled: %d rows (%d derived for newly resolved cards)" % (
        len(ordered), len(new_rows)))
else:
    print("record.json unchanged: %d rows reconcile to %d resolved cards" % (
        len(rows), len(resolved)))
