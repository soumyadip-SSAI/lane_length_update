"""Step 2, `lane-length prepare`: the updates file + the fetched table -> the changes to push (no DB access).

Every updates row is checked against work/master_upc_project.csv:
    error         no value / not a number > 0 / UPC not in the table / UPC twice in the table / the same UPC listed
                  twice with different values / the UPC already has another value (unless --allow-overwrite)
    already_same  the DB already has this value: nothing to push
    change        pushed; `note` warns (does not stop) when the value is smaller than length_km or is not
                  length_km x lanes

Any error stops the step and work/lane_length_changes.csv is removed, so the push cannot send an old list.
Written: work/lane_length_changes.csv (id, upc, old and new value: what the push sends) and, to check the result,
work/master_upc_project_updated.csv (the whole table with the new values).
"""
import logging

from lane_length import checks, config, files

log = logging.getLogger("lane_length.prepare")

UPDATED_FILE = "master_upc_project_updated.csv"


def prepare(folder, updates_file=None, allow_overwrite=False):
    snapshot = files.read_work(config.SNAPSHOT_FILE, "fetch")
    updates = files.read_updates(updates_file)
    log.info("%s UPC(s) in %s; %s fetched row(s) of %s", len(updates), updates_file or config.UPDATES_FILE,
             f"{len(snapshot):,}", config.TABLE)
    report = checks.validate(checks.lookup(snapshot, updates), allow_overwrite=allow_overwrite)
    files.write_csv(report, folder / "prepare_report.csv")
    log.info("Check of every UPC:\n%s", report.to_string(index=False))

    changes_path = files.work_file(config.CHANGES_FILE)
    counts = report["status"].value_counts()
    errors = report[report["status"] == "error"]
    if len(errors):
        if changes_path.is_file():
            changes_path.unlink()
        raise ValueError(f"{len(errors)} UPC(s) with an error, nothing prepared (fix {updates_file or config.UPDATES_FILE}"
                         " and run prepare again):\n  " +
                         "\n  ".join(f"{r.upc}: {r.note}" for r in errors.itertuples()))

    new, cur = "new_" + config.COLUMN, "current_" + config.COLUMN
    changes = report[report["status"] == "change"].rename(columns={cur: "old_" + config.COLUMN})
    changes = changes[["id", "upc", "old_" + config.COLUMN, new] + [c for c in config.CONTEXT_COLUMNS
                                                                       if c in changes] + ["note"]]
    files.write_csv(changes, changes_path)
    files.write_csv(changes, folder / config.CHANGES_FILE)
    files.write_csv(checks.apply(snapshot, changes), files.work_file(UPDATED_FILE))
    log.info("%s to change, %s already the same, %s duplicate row(s) ignored -> %s", int(counts.get("change", 0)),
             int(counts.get("already_same", 0)), int(counts.get("duplicate", 0)), changes_path)
    warned = changes[changes["note"] != ""]
    if len(warned):
        log.warning("Check these values (pushed anyway):\n  %s",
                    "\n  ".join(f"{r.upc}: {getattr(r, new)} — {r.note}" for r in warned.itertuples()))
    log.info("Next: `lane-length push` (dry run), then `lane-length push --dry-run false`")
    return changes
