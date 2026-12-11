"""fetch -> prepare -> push on a throwaway Postgres (pgserver), plus the checks on their own.
The DB tests are skipped without pgserver / psycopg2 (pip install -e .[dev])."""
import pandas as pd
import pytest

from lane_length import checks, config, db, fetch, prepare, push

A, B, C, D = ("00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2",
              "00000000-0000-0000-0000-0000000000a3", "00000000-0000-0000-0000-0000000000a4")
DDL = f"""
DROP TABLE IF EXISTS master_upc_project;
CREATE TABLE master_upc_project (id uuid PRIMARY KEY, upc text NOT NULL, length_km double precision,
    lane_config double precision, number_of_lanes double precision, lane_length_km double precision,
    updated_at timestamptz NOT NULL DEFAULT '2000-01-01');
INSERT INTO master_upc_project (id, upc, length_km, lane_config, number_of_lanes, lane_length_km) VALUES
    ('{A}', 'N/02001/10003/GJ', 30.5, 4, 4, NULL),
    ('{B}', 'N/02001/11001/GJ', 10, NULL, 6, NULL),
    ('{C}', 'N/02007/11001/HR', 20, 2, 2, 40),
    ('{D}', 'N/09001/01002/PB', 12, 4, 4, NULL);
"""


# --- checks (no DB) ---------------------------------------------------------------------------------------------

def _snapshot():
    return pd.DataFrame({"id": [A, B, C, D, "x"],
                         "upc": ["N/1/GJ", "N/2/GJ", "N/3/HR", "N/4/PB", "N/4/PB"],
                         "length_km": ["30.5", "10", "20", "12", "12"], "lane_config": ["4", "", "2", "4", "4"],
                         "number_of_lanes": ["4", "6", "2", "4", "4"], "lane_length_km": ["", "", "40", "", ""]})


def _validate(rows, **kw):
    updates = pd.DataFrame(rows, columns=["upc", "lane_length_km"])
    return checks.validate(checks.lookup(_snapshot(), updates), **kw).set_index("upc")


def test_checks_statuses():
    r = _validate([("n/1/gj ", "122"), ("N/2/GJ", "55"), ("N/3/HR", "40.0"), ("N/9/XX", "5"), ("N/4/PB", "48")])
    assert r.loc["n/1/gj ", "status"] == "change" and r.loc["n/1/gj ", "note"] == ""     # 30.5 x 4, upc case/space
    assert r.loc["N/2/GJ", "status"] == "change" and "not length_km x lanes (60.0)" in r.loc["N/2/GJ", "note"]
    assert r.loc["N/3/HR", "status"] == "already_same"
    assert r.loc["N/9/XX", "status"] == "error" and "not in" in r.loc["N/9/XX", "note"]
    assert r.loc["N/4/PB", "status"] == "error" and "2 times" in r.loc["N/4/PB", "note"]


def test_checks_bad_values_and_duplicates():
    r = _validate([("N/1/GJ", ""), ("N/2/GJ", "abc"), ("N/3/HR", "-1")])
    assert list(r["status"]) == ["error"] * 3
    r = checks.validate(checks.lookup(_snapshot(), pd.DataFrame(
        {"upc": ["N/1/GJ", "N/1/GJ", "N/2/GJ", "N/2/GJ"], "lane_length_km": ["122", "122.0", "60", "61"]})))
    assert list(r["status"]) == ["change", "duplicate", "error", "error"]


def test_checks_lane_config_text():
    snap = pd.DataFrame({"id": ["1", "2", "3"], "upc": ["N/1/GJ", "N/2/HR", "N/3/HR"],
                         "length_km": ["93.210", "34.500", "50.860"], "lane_config": ["6L", "6L", "4L"],
                         "number_of_lanes": ["", "", ""], "lane_length_km": ["", "", ""]})
    upd = pd.DataFrame({"upc": ["N/1/GJ", "N/2/HR", "N/3/HR"], "lane_length_km": ["559", "199.99", "168.84"]})
    r = checks.validate(checks.lookup(snap, upd)).set_index("upc")
    assert r.loc["N/1/GJ", "expected_by_lane_config"] == 559.26 and r.loc["N/1/GJ", "note"] == ""   # rounded: ok
    assert "not length_km x lanes (207.0)" in r.loc["N/2/HR", "note"]
    assert "not length_km x lanes (203.44)" in r.loc["N/3/HR", "note"]
    assert list(r["status"]) == ["change"] * 3


def test_checks_overwrite_and_small_value():
    assert _validate([("N/3/HR", "80")]).loc["N/3/HR", "status"] == "error"
    r = _validate([("N/3/HR", "80")], allow_overwrite=True).loc["N/3/HR"]
    assert r["status"] == "change" and "replaces 40" in r["note"]
    assert "smaller than length_km" in _validate([("N/1/GJ", "20")]).loc["N/1/GJ", "note"]


# --- fetch -> prepare -> push on Postgres -----------------------------------------------------------------------

@pytest.fixture(scope="module")
def server(tmp_path_factory):
    pgserver = pytest.importorskip("pgserver")
    pytest.importorskip("psycopg2")
    srv = pgserver.get_server(str(tmp_path_factory.mktemp("pg")), cleanup_mode="stop")
    yield srv
    srv.cleanup()


@pytest.fixture
def env(server, tmp_path, monkeypatch):
    import psycopg2
    conn = psycopg2.connect(server.get_uri())
    with conn.cursor() as cur:
        cur.execute(DDL)
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(config, "UPDATES_FILE", tmp_path / "updates.csv")
    monkeypatch.setattr(db, "settings", lambda: {"host": "test", "port": 0, "dbname": "test", "user": "test"})
    monkeypatch.setattr(db, "schema", lambda: "public")
    monkeypatch.setattr(db, "connect", lambda cfg, app=None: psycopg2.connect(server.get_uri()))
    (tmp_path / "log").mkdir()
    return tmp_path


def _db(server):
    import psycopg2
    with psycopg2.connect(server.get_uri()) as conn, conn.cursor() as cur:
        cur.execute("SELECT upc, lane_length_km, updated_at > '2000-01-01' FROM master_upc_project ORDER BY upc")
        return {u: (v, touched) for u, v, touched in cur.fetchall()}


def _updates(env, rows):
    pd.DataFrame(rows, columns=["upc", "lane_length_km"]).to_csv(config.UPDATES_FILE, index=False)


def test_full_flow(env, server):
    _updates(env, [("N/02001/10003/GJ", ""), ("N/02001/11001/GJ", ""), ("N/02007/11001/HR", "")])
    fetch.fetch(env / "log")
    snap = pd.read_csv(config.WORK_DIR / config.SNAPSHOT_FILE, dtype=str, keep_default_na=False)
    assert len(snap) == 4 and snap.loc[snap.upc == "N/02001/10003/GJ", "lane_length_km"].item() == ""
    check = pd.read_csv(config.WORK_DIR / config.CHECK_FILE, dtype=str, keep_default_na=False).set_index("upc")
    assert check.loc["N/02001/10003/GJ", "expected_by_number_of_lanes"] == "122.0"
    assert check.loc["N/02001/11001/GJ", "expected_by_number_of_lanes"] == "60.0"

    with pytest.raises(ValueError, match="3 UPC"):     # values not filled in yet
        prepare.prepare(env / "log")
    assert not (config.WORK_DIR / config.CHANGES_FILE).exists()

    _updates(env, [("N/02001/10003/GJ", "122"), ("N/02001/11001/GJ", "60"), ("N/02007/11001/HR", "40")])
    changes = prepare.prepare(env / "log")
    assert sorted(changes["upc"]) == ["N/02001/10003/GJ", "N/02001/11001/GJ"]
    before = _db(server)

    report = push.run(env / "log", dry_run=True)
    assert list(report["action"]) == ["update", "update"]
    assert _db(server) == before                      # rolled back

    push.run(env / "log", dry_run=False)
    after = _db(server)
    assert after["N/02001/10003/GJ"] == (122.0, True) and after["N/02001/11001/GJ"] == (60.0, True)
    assert after["N/02007/11001/HR"] == before["N/02007/11001/HR"]
    assert after["N/09001/01002/PB"] == (None, False)

    report = push.run(env / "log", dry_run=False)    # again: the DB is no longer as fetched, but already has the value
    assert list(report["action"]) == ["already_same", "already_same"]


def test_push_stops_when_db_changed_since_fetch(env, server):
    import psycopg2
    _updates(env, [("N/02001/10003/GJ", "122"), ("N/09001/01002/PB", "48")])
    fetch.fetch(env / "log")
    prepare.prepare(env / "log")
    with psycopg2.connect(server.get_uri()) as conn, conn.cursor() as cur:
        cur.execute("UPDATE master_upc_project SET lane_length_km = 50 WHERE upc = 'N/09001/01002/PB'")
    with pytest.raises(ValueError, match="changed in the DB since fetch"):
        push.run(env / "log", dry_run=False)
    after = _db(server)
    assert after["N/02001/10003/GJ"] == (None, False) and after["N/09001/01002/PB"][0] == 50   # nothing written


def test_push_bad_value_fails_in_dry_run(env, server):
    _updates(env, [("N/02001/10003/GJ", "122")])
    fetch.fetch(env / "log")
    prepare.prepare(env / "log")
    path = config.WORK_DIR / config.CHANGES_FILE
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df["new_lane_length_km"] = "12x"                  # edited by hand after prepare
    df.to_csv(path, index=False)
    with pytest.raises(Exception, match="invalid input syntax"):
        push.run(env / "log", dry_run=True)
    assert _db(server)["N/02001/10003/GJ"] == (None, False)
