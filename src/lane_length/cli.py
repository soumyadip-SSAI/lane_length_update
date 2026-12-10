"""Command line: `lane-length <step>` (or `python -m lane_length <step>`).

    lane-length fetch                        # 1. master_upc_project from the DB -> work/ (read only)
    lane-length prepare                      # 2. lane_length_updates.csv + work/ -> work/lane_length_changes.csv
    lane-length prepare --allow-overwrite    #    also replace lane_length_km values that are not empty
    lane-length push                         # 3. dry run: UPDATE, then ROLLBACK
    lane-length push --dry-run false         # 4. UPDATE, then COMMIT

Log: <LOG_DIR>/<step>_<YYYY-MM-DD_HHMMSS>/<step>.log. Exit code 1 when the step failed.
"""
import argparse
import logging
import sys
from datetime import datetime

from lane_length import config

log = logging.getLogger("lane_length")


def setup_logging(log_file):
    log_file.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in (logging.StreamHandler(sys.stdout), logging.FileHandler(log_file, encoding="utf-8")):
        handler.setFormatter(fmt)
        root.addHandler(handler)


def build_parser():
    parser = argparse.ArgumentParser(prog="lane-length",
                                     description=f"Set {config.TABLE}.{config.COLUMN} for the UPCs of the updates file.")
    steps = parser.add_subparsers(dest="step", required=True)
    steps.add_parser("fetch", help=f"read {config.TABLE} from the DB into {config.WORK_DIR.name}/ (read only)")
    p = steps.add_parser("prepare", help="check the updates file and build the changes to push (no DB access)")
    p.add_argument("--updates", metavar="CSV", help=f"updates file (default: UPDATES_FILE, {config.UPDATES_FILE.name})")
    p.add_argument("--allow-overwrite", action="store_true",
                   help=f"also replace {config.COLUMN} values that are not empty in the DB")
    p = steps.add_parser("push", help="UPDATE the DB from the prepared changes (dry run by default)")
    p.add_argument("--dry-run", choices=["true", "false"], default="true",
                   help="true (default): run everything, then ROLLBACK; false: COMMIT")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    name = args.step
    if name == "push":
        name += "_dry-run" if args.dry_run == "true" else "_live"
    folder = config.LOG_DIR / f"{name}_{datetime.now():%Y-%m-%d_%H%M%S}"
    setup_logging(folder / f"{args.step}.log")
    log.info("Log: %s", folder / f"{args.step}.log")
    try:
        if args.step == "fetch":
            from lane_length.fetch import fetch
            fetch(folder)
        elif args.step == "prepare":
            from lane_length.prepare import prepare
            prepare(folder, args.updates, args.allow_overwrite)
        else:
            from lane_length.push import run
            run(folder, dry_run=args.dry_run == "true")
    except BaseException as e:
        if isinstance(e, SystemExit) and e.code in (0, None):
            raise
        log.exception("!! %s FAILED — nothing written to the DB", args.step.upper())
        logging.shutdown()
        sys.exit(1)
    logging.shutdown()


if __name__ == "__main__":
    main()
