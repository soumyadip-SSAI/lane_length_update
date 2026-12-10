"""Reading the updates file and the working files (CSV, every value as text, empty cells stay '')."""
from pathlib import Path

import pandas as pd

from lane_length import config

UPDATE_COLUMNS = [config.UPC, config.COLUMN]


def read_csv(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    df = pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False, encoding="utf-8-sig")
    df.columns = [c.strip().lower() for c in df.columns]
    return df.apply(lambda s: s.str.strip())


def write_csv(df, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path


def work_file(name):
    return config.WORK_DIR / name


def read_work(name, step):
    path = work_file(name)
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found: run `lane-length {step}` first")
    return read_csv(path)


def read_updates(path=None):
    """The updates file: upc, lane_length_km (other columns are kept, e.g. a remark)."""
    path = Path(path or config.UPDATES_FILE)
    df = read_csv(path)
    missing = [c for c in UPDATE_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"{path}: column(s) {', '.join(missing)} missing (need: {', '.join(UPDATE_COLUMNS)})")
    df = df[df[config.UPC] != ""].reset_index(drop=True)
    if df.empty:
        raise ValueError(f"{path}: no UPC listed")
    return df
