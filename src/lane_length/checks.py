"""The pure checks (no DB): numbers, the expected lane length, matching the updates file to master_upc_project."""
import math
import re

import pandas as pd

from lane_length import config


def number(value):
    """float of a text value, or None when empty / not a number."""
    try:
        x = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def same_number(a, b):
    x, y = number(a), number(b)
    if x is None or y is None:
        return x is None and y is None and str(a).strip() == "" and str(b).strip() == ""
    return math.isclose(x, y, rel_tol=0, abs_tol=1e-6)


def norm_upc(series):
    return series.astype(str).str.strip().str.upper()


def lanes_of(value):
    """Number of lanes from a number or a text like '6L' / '4 Lane', or None."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(value))
    return float(m.group(1)) if m else None


def expected(row):
    """{name: length_km x lanes} for number_of_lanes and lane_config ('6L' = 6), where both are numbers > 0."""
    length = number(row.get("length_km", ""))
    out = {}
    for lanes_col in ("number_of_lanes", "lane_config"):
        lanes = lanes_of(row.get(lanes_col, ""))
        if length and lanes and length > 0 and lanes > 0:
            out[lanes_col] = round(length * lanes, 3)
    return out


TOLERANCE_KM = 0.5     # a value within 0.5 km of length_km x lanes counts as matching (rounded to whole km)


def lookup(snapshot, updates):
    """updates + the matching master_upc_project rows: upc, the new value, rows_found, id, current value and the
    context columns (length_km, lane_config, number_of_lanes) and the expected values. One line per updates row;
    a UPC found twice in the table gives rows_found 2 and the first row's values."""
    snap = snapshot.copy()
    snap["_key"] = norm_upc(snap[config.UPC])
    counts = snap["_key"].value_counts()
    first = snap.drop_duplicates("_key").set_index("_key")
    context = [c for c in config.CONTEXT_COLUMNS if c in snap.columns]
    rows = []
    for _, u in updates.iterrows():
        key = str(u[config.UPC]).strip().upper()
        found = int(counts.get(key, 0))
        rec = {"upc": u[config.UPC], "new_" + config.COLUMN: u[config.COLUMN], "rows_found": found}
        m = first.loc[key] if found else {}
        rec["id"] = m.get(config.KEY, "") if found else ""
        rec["current_" + config.COLUMN] = m.get(config.COLUMN, "") if found else ""
        for c in context:
            rec[c] = m.get(c, "") if found else ""
        exp = expected(rec)
        rec["expected_by_number_of_lanes"] = exp.get("number_of_lanes", "")
        rec["expected_by_lane_config"] = exp.get("lane_config", "")
        rows.append(rec)
    return pd.DataFrame(rows)


def validate(table, allow_overwrite=False):
    """table: lookup(). Adds `status` (change / already_same / error) and `note`. Returns it."""
    new, cur = "new_" + config.COLUMN, "current_" + config.COLUMN
    table = table.copy()
    status, notes = [], []
    keys = norm_upc(table["upc"])
    for i, r in table.iterrows():
        note, err = [], None
        value = number(r[new])
        dups = table[keys == keys[i]]
        if len(dups) > 1 and dups[new].map(number).nunique(dropna=False) > 1:
            err = "listed twice with different values"
        elif len(dups) > 1 and keys[:i].eq(keys[i]).any():
            err = "duplicate"           # same value again: only the first one counts
        elif r[new] == "":
            err = f"no {config.COLUMN} given"
        elif value is None or value <= 0:
            err = f"{config.COLUMN} {r[new]!r} is not a number > 0"
        elif r["rows_found"] == 0:
            err = f"UPC not in {config.TABLE}"
        elif r["rows_found"] > 1:
            err = f"UPC found {r['rows_found']} times in {config.TABLE}"
        elif r[cur] != "" and not same_number(r[cur], r[new]) and not allow_overwrite:
            err = f"already has {config.COLUMN} {r[cur]} (use --allow-overwrite to replace it)"
        if err is None:
            length = number(r.get("length_km", ""))
            exp = [e for e in (r["expected_by_number_of_lanes"], r["expected_by_lane_config"]) if e != ""]
            if length and value < length:
                note.append(f"smaller than length_km {r['length_km']}")
            if exp and not any(math.isclose(value, e, abs_tol=TOLERANCE_KM) for e in exp):
                note.append("not length_km x lanes (" + " / ".join(str(e) for e in exp) + ")")
            if r[cur] != "" and not same_number(r[cur], r[new]):
                note.append(f"replaces {r[cur]}")
            status.append("already_same" if same_number(r[cur], r[new]) else "change")
        else:
            status.append("duplicate" if err == "duplicate" else "error")
            note.append(err)
        notes.append("; ".join(note))
    table["status"], table["note"] = status, notes
    return table


def apply(snapshot, changes):
    """The whole table with the new values set (to check the result before the push)."""
    out = snapshot.copy()
    new = dict(zip(changes["id"], changes["new_" + config.COLUMN]))
    hit = out[config.KEY].isin(new)
    out.loc[hit, config.COLUMN] = out.loc[hit, config.KEY].map(new)
    return out
