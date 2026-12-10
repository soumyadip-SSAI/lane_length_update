"""Step 1, `lane-length fetch`: master_upc_project from the DB -> WORK_DIR (read only, nothing is changed).

    work/master_upc_project.csv   the whole table, every value as text (empty = NULL)
    work/lane_length_check.csv    the UPCs of the updates file: their current lane_length_km, length_km, lanes and
                                  the expected value length_km x lanes, to help fill in the updates file
"""
import logging

from lane_length import checks, config, db, files

log = logging.getLogger("lane_length.fetch")


def fetch(folder):
    cfg, schema = db.settings(), db.schema()
    log.info("DB %s", db.describe(cfg, schema))
    conn = db.connect(cfg)
    try:
        with conn.cursor() as cur:
            columns = db.table_columns(cur, schema, config.TABLE)
            db.need(columns, config.TABLE, [config.KEY, config.UPC, config.COLUMN])
            log.info("%s.%s is %s%s", config.TABLE, config.COLUMN, columns[config.COLUMN]["type"],
                     " NOT NULL" if columns[config.COLUMN]["not_null"] else "")
            snapshot = db.read_as_text(cur, schema, config.TABLE)
        conn.rollback()
    finally:
        conn.close()
    path = files.write_csv(snapshot, files.work_file(config.SNAPSHOT_FILE))
    empty = snapshot[snapshot[config.COLUMN] == ""]
    log.info("Fetched %s: %s rows -> %s", config.TABLE, f"{len(snapshot):,}", path)
    log.info("%s row(s) have an empty %s in the DB%s", f"{len(empty):,}", config.COLUMN,
             (":\n  " + "\n  ".join(empty[config.UPC].tolist()[:50])) if len(empty) else "")
    files.write_csv(empty, folder / f"empty_{config.COLUMN}.csv")

    try:
        updates = files.read_updates()
    except (FileNotFoundError, ValueError) as e:
        log.warning("No check of the updates file: %s", e)
        return snapshot
    check = checks.lookup(snapshot, updates)
    path = files.write_csv(check, files.work_file(config.CHECK_FILE))
    files.write_csv(check, folder / config.CHECK_FILE)
    log.info("The %s UPC(s) of %s now in the DB -> %s\n%s", len(check), config.UPDATES_FILE.name, path,
             check.to_string(index=False))
    log.info("Next: fill in %s in %s, then `lane-length prepare`", config.COLUMN, config.UPDATES_FILE)
    return snapshot
