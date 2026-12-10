"""All settings in one place. They come from the .env file in the project root; an environment variable of the same
name wins. Without .env the defaults below apply.

    UPDATES_FILE    the new values: CSV with the columns upc, lane_length_km
    WORK_DIR        the fetched master_upc_project and the prepared changes (read by the push)
    LOG_DIR         <LOG_DIR>/<step>_<YYYY-MM-DD_HHMMSS>/ per run
    SET_UPDATED_AT  true: the push also sets updated_at = now() on the changed rows
    DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, DB_SCHEMA   (empty in git; filled in on the server only)
"""
import os
from pathlib import Path

ROOT_DIR = Path(os.getenv("LANE_LENGTH_ROOT") or Path(__file__).resolve().parents[2])
ENV_FILE = ROOT_DIR / ".env"


def load_env(path=ENV_FILE):
    """KEY=VALUE lines of the .env file into os.environ (variables already set win). Returns True when it exists."""
    path = Path(path)
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)
    return True


def _setting(name, default):
    return (os.getenv(name) or default).strip()


def _path(value):
    """Relative to the project root, or absolute."""
    path = Path(value)
    return path if path.is_absolute() else ROOT_DIR / path


ENV_FILE_FOUND = load_env()

UPDATES_FILE = _path(_setting("UPDATES_FILE", "lane_length_updates.csv"))
WORK_DIR = _path(_setting("WORK_DIR", "work"))
LOG_DIR = _path(_setting("LOG_DIR", "logs"))
SET_UPDATED_AT = _setting("SET_UPDATED_AT", "true").lower() in ("1", "true", "yes")

# --- DB table ---
TABLE = "master_upc_project"
KEY = "id"                  # rows are updated on id ...
UPC = "upc"                 # ... found from the upc of the updates file
COLUMN = "lane_length_km"   # the column that is set
TOUCHED = "updated_at"
# Shown next to each change to check the new value (lane_length_km is normally length_km x lanes)
CONTEXT_COLUMNS = ["length_km", "lane_config", "number_of_lanes"]

# --- working files (WORK_DIR) ---
SNAPSHOT_FILE = "master_upc_project.csv"      # `fetch`: the whole table, every value as text
CHECK_FILE = "lane_length_check.csv"          # `fetch`: the listed UPCs, current values + suggestions
CHANGES_FILE = "lane_length_changes.csv"      # `prepare`: id, upc, old, new (what `push` sends)
