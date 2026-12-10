"""Step 3, `lane-length push`: UPDATE master_upc_project.lane_length_km from work/lane_length_changes.csv.

    lane-length push                     # dry run (default): every statement runs, then ROLLBACK
    lane-length push --dry-run false     # the same, then COMMIT

In one transaction:
  1. every id of the changes must be in the DB with the same upc, and its lane_length_km must still be the value
     fetched (else someone changed it since `fetch`: the push stops; fetch + prepare again). A row that already has
     the new value is counted and left alone.
  2. UPDATE lane_length_km = the new value (+ updated_at = now() when SET_UPDATED_AT=true), on id, only where the
     value differs. The value is cast to the column's DB type, so a bad value fails here (also in the dry run).
  3. read back: every row must now have the new value, else ROLLBACK.
Any error: ROLLBACK, nothing written. Report: <LOG_DIR>/push_<dry-run|live>_<time>/push_report.csv.
"""
import logging

import pandas as pd

from lane_length import config, db, files

log = logging.getLogger("lane_length.push")

OLD, NEW = "old_" + config.COLUMN, "new_" + config.COLUMN


def load_changes():
    changes = files.read_work(config.CHANGES_FILE, "prepare")
    missing = [c for c in ("id", "upc", OLD, NEW) if c not in changes.columns]
    if missing:
        raise ValueError(f"{files.work_file(config.CHANGES_FILE)}: column(s) {', '.join(missing)} missing")
    if changes["id"].eq("").any() or changes[NEW].eq("").any():
        raise ValueError(f"{files.work_file(config.CHANGES_FILE)}: a row without id or new value — run prepare again")
    if changes["id"].duplicated().any():
        raise ValueError(f"{files.work_file(config.CHANGES_FILE)}: an id appears twice — run prepare again")
    return changes


def push_changes(cur, schema, changes, set_updated_at=True):
    """Steps 1-3 above inside the caller's transaction. Returns (report DataFrame, number of rows updated)."""
    from psycopg2 import sql
    columns = db.table_columns(cur, schema, config.TABLE)
    db.need(columns, config.TABLE, [config.KEY, config.UPC, config.COLUMN])
    t = sql.Identifier(schema, config.TABLE)
    col, upc = sql.Identifier(config.COLUMN), sql.Identifier(config.UPC)
    id_type, col_type = sql.SQL(columns[config.KEY]["type"]), sql.SQL(columns[config.COLUMN]["type"])
    db.temp_table(cur, "_lane_length", ["id", "upc", "old", "new"], changes[["id", "upc", OLD, NEW]].values.tolist())
    join = sql.SQL("t.{k} = u.id::{it}").format(k=sql.Identifier(config.KEY), it=id_type)
    new_value = sql.SQL("u.new::{}").format(col_type)

    # 1. the DB rows as they are now (the cast of u.new to the DB type also checks the values)
    cur.execute(sql.SQL("""SELECT u.id, u.upc, t.{k} IS NOT NULL, t.{upc}::text, t.{c}::text,
                                  t.{c} IS NOT DISTINCT FROM NULLIF(u.old, '')::{ct}, t.{c} IS NOT DISTINCT FROM {nv}
                           FROM _lane_length u LEFT JOIN {t} t ON {j}""").format(
        k=sql.Identifier(config.KEY), upc=upc, c=col, ct=col_type, nv=new_value, t=t, j=join))
    report = pd.DataFrame(cur.fetchall(), columns=["id", "upc", "in_db", "db_upc", "db_before", "as_fetched",
                                                   "already_new"])
    report["new_" + config.COLUMN] = changes[NEW].values
    report["db_before"] = report["db_before"].fillna("")
    same_upc = report["db_upc"].fillna("").str.strip().str.upper() == report["upc"].str.strip().str.upper()
    report["action"] = "update"
    report.loc[report["already_new"].fillna(False).astype(bool), "action"] = "already_same"
    bad = ~report["in_db"] | ~same_upc
    report.loc[bad, "action"] = "error: id not in the DB or another upc"
    drift = report["in_db"] & same_upc & ~report["as_fetched"].fillna(False).astype(bool) & (report["action"] == "update")
    report.loc[drift, "action"] = "error: changed in the DB since fetch"
    errors = report[report["action"].str.startswith("error")]
    if len(errors):
        return report, None

    # 2. the update
    sets = [sql.SQL("{} = {}").format(col, new_value)]
    if set_updated_at and config.TOUCHED in columns:
        sets.append(sql.SQL("{} = now()").format(sql.Identifier(config.TOUCHED)))
    cur.execute(sql.SQL("UPDATE {t} t SET {s} FROM _lane_length u WHERE {j} AND t.{c} IS DISTINCT FROM {nv}").format(
        t=t, s=sql.SQL(", ").join(sets), j=join, c=col, nv=new_value))
    updated = cur.rowcount

    # 3. read back
    cur.execute(sql.SQL("SELECT u.id, t.{c}::text FROM _lane_length u JOIN {t} t ON {j} "
                        "WHERE t.{c} IS DISTINCT FROM {nv}").format(c=col, t=t, j=join, nv=new_value))
    wrong = cur.fetchall()
    if wrong:
        raise RuntimeError(f"{len(wrong)} row(s) do not have the new value after the UPDATE: {wrong[:5]}")
    cur.execute(sql.SQL("SELECT u.id, t.{c}::text FROM _lane_length u JOIN {t} t ON {j}").format(c=col, t=t, j=join))
    report["db_after"] = report["id"].map(dict(cur.fetchall()))
    return report, updated


def push(conn, schema, changes, dry_run, folder=None, set_updated_at=True):
    """One transaction; ROLLBACK (dry run or error) or COMMIT. Returns the report."""
    try:
        with conn.cursor() as cur:
            report, updated = push_changes(cur, schema, changes, set_updated_at)
    except Exception:
        conn.rollback()
        raise
    shown = report.drop(columns=["in_db", "as_fetched", "already_new"])
    if folder is not None:
        files.write_csv(shown, folder / "push_report.csv")
    log.info("Rows:\n%s", shown.to_string(index=False))
    if updated is None:
        conn.rollback()
        bad = report[report["action"].str.startswith("error")]
        raise ValueError(f"{len(bad)} row(s) cannot be pushed, nothing written (run fetch + prepare again):\n  " +
                         "\n  ".join(f"{r.upc} ({r.id}): {r.action[7:]}, DB value now {r.db_before or '(empty)'}"
                                     for r in bad.itertuples()))
    already = int((report["action"] == "already_same").sum())
    log.info("%s: %s row(s) -> %s %s %s, %s already the same%s", config.TABLE, len(report),
             "would UPDATE" if dry_run else "UPDATED", updated, config.COLUMN, already,
             " (+ updated_at = now())" if set_updated_at else "")
    if dry_run:
        conn.rollback()
        log.info("DRY RUN: every statement ran, then ROLLBACK — nothing written. Push: lane-length push --dry-run false")
    else:
        conn.commit()
        log.info("COMMITTED")
    return report


def run(folder, dry_run):
    changes = load_changes()
    log.info("%s change(s) from %s", len(changes), files.work_file(config.CHANGES_FILE))
    if changes.empty:
        log.info("Nothing to push")
        return None
    cfg, schema = db.settings(), db.schema()
    log.info("DB %s", db.describe(cfg, schema))
    conn = db.connect(cfg)
    try:
        return push(conn, schema, changes, dry_run, folder, config.SET_UPDATED_AT)
    finally:
        conn.close()
