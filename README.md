# lane_length_updation

Sets `master_upc_project.lane_length_km` for the UPCs listed in `lane_length_updates.csv`, in three steps:

| Step | Command | DB | What it does |
|---|---|---|---|
| 1 | `lane-length fetch` | read only | `master_upc_project` → `work/master_upc_project.csv`; the listed UPCs with their current values → `work/lane_length_check.csv` |
| 2 | `lane-length prepare` | none | checks `lane_length_updates.csv` against the fetched table → `work/lane_length_changes.csv` |
| 3 | `lane-length push` | dry run | the UPDATE runs, then ROLLBACK: nothing written |
| 4 | `lane-length push --dry-run false` | write | the same UPDATE, then COMMIT |

## The updates file

`lane_length_updates.csv` holds one row per UPC, in the columns `upc` and `lane_length_km`. Other columns, such as a remark, are kept and ignored.

```
upc,lane_length_km
N/02001/10003/GJ,122
```

`work/lane_length_check.csv`, written by `fetch`, helps fill it in. For every listed UPC it shows the current `lane_length_km`, `length_km`, `lane_config` and `number_of_lanes`. It also shows the expected value, `length_km × number_of_lanes` and `length_km × lane_config`. It never fills the value in for you.

## What `prepare` checks

| Result | When |
|---|---|
| **error**, and the step stops | No value, or the value isn't a number > 0. The UPC isn't in `master_upc_project`, or is in it twice. The same UPC is listed twice with different values. The UPC already has a different `lane_length_km` (only allowed with `--allow-overwrite`). |
| **already_same** | The DB already has this value, so nothing is pushed. |
| **change** | Pushed. The `note` column warns, without stopping, when the value is smaller than `length_km` or is not `length_km × lanes`. |

UPCs are compared ignoring case and spaces. When there is an error, `work/lane_length_changes.csv` is deleted so that an old list can't be pushed. `work/master_upc_project_updated.csv` is the whole table with the new values, so you can check the result before pushing.

## What `push` does

Everything runs in one transaction:

1. **Checks:** every id in the changes must still be in the DB with the same `upc`. Its `lane_length_km` must still be the value that was fetched. If someone changed it since `fetch`, the push stops; run `fetch` and `prepare` again. A row that already has the new value is counted and left alone.
2. **UPDATE:** `lane_length_km` is set to the new value, plus `updated_at = now()` when `SET_UPDATED_AT=true`. Rows are matched on `id`, and only where the value differs. The value is cast to the column's DB type, so a bad value fails here, including in the dry run.
3. **Read back:** every row must now have the new value; otherwise ROLLBACK.

Any error means ROLLBACK, and nothing is written. The dry run runs exactly the same statements and ends with ROLLBACK.

## Files

| Location | Contents |
|---|---|
| `lane_length_updates.csv` | The input: `upc`, `lane_length_km` |
| `work/` | The latest `fetch` / `prepare` output (not in git) |
| `logs/<step>_<YYYY-MM-DD_HHMMSS>/` | `<step>.log`, plus `empty_lane_length_km.csv` (fetch), `prepare_report.csv` (prepare) or `push_report.csv` (push) |

The settings are in `.env`: `UPDATES_FILE`, `WORK_DIR`, `LOG_DIR`, `SET_UPDATED_AT`, and `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SCHEMA`.

## Setup on EC2 (once)

```bash
cd ~/lane_length_updation
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
nano .env                                  # fill in DB_HOST, DB_NAME, DB_USER, DB_PASSWORD (empty in git)
git update-index --skip-worktree .env      # git then ignores the filled-in values: never committed
```

## Run

```bash
source .venv/bin/activate
lane-length fetch                      # then look at work/lane_length_check.csv
nano lane_length_updates.csv           # fill in lane_length_km
lane-length prepare                    # check the table it prints; fix and rerun until there are no errors
lane-length push                       # dry run: "would UPDATE n", "DRY RUN ... ROLLBACK"
lane-length push --dry-run false       # "UPDATED n", "COMMITTED"
lane-length push                       # check: every row "already_same", would UPDATE 0
```

After the push, the RIS surveys of these UPCs need a fresh DB export in `S3_DB_TABLES_DIR` before they are rerun, because RIS reads `master_upc_project` from there.

## Tests

```bash
pip install -e .[dev]      # pytest + pgserver (a throwaway Postgres)
pytest
```
