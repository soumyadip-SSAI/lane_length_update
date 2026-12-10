"""DB connection and table helpers (psycopg2). Credentials come from .env (DB_*), filled in on the server only."""
import os

import pandas as pd


def settings():
    missing = [k for k in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"Missing DB setting(s) {', '.join(missing)}: fill them in .env on the server (empty in git)")
    return {"host": os.environ["DB_HOST"], "port": int(os.environ.get("DB_PORT") or "5432"),
            "dbname": os.environ["DB_NAME"], "user": os.environ["DB_USER"], "password": os.environ["DB_PASSWORD"]}


def schema():
    return os.environ.get("DB_SCHEMA") or "public"


def describe(cfg, schema_name):
    return f"{cfg['host']}:{cfg['port']}/{cfg['dbname']} schema {schema_name} as {cfg['user']}"


def connect(cfg, app="lane_length_updation"):
    import psycopg2
    return psycopg2.connect(connect_timeout=15, application_name=app, **cfg)


def table_columns(cur, schema_name, table):
    """{column: {"type", "not_null"}} of schema.table, in table order; error when the table does not exist."""
    from psycopg2 import sql
    name = sql.Identifier(schema_name, table).as_string(cur.connection)
    cur.execute("SELECT to_regclass(%s)", (name,))
    if cur.fetchone()[0] is None:
        raise ValueError(f"Table {schema_name}.{table} not found in the DB")
    cur.execute("""SELECT attname, format_type(atttypid, atttypmod), attnotnull FROM pg_attribute
                   WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum""", (name,))
    return {c: {"type": t, "not_null": n} for c, t, n in cur.fetchall()}


def need(columns, table, wanted):
    missing = [c for c in wanted if c not in columns]
    if missing:
        raise ValueError(f"{table}: column(s) {', '.join(missing)} not in the DB table")


def read_as_text(cur, schema_name, table):
    """The whole table, every column as text (NULL -> ''), in table column order."""
    from psycopg2 import sql
    columns = list(table_columns(cur, schema_name, table))
    cur.execute(sql.SQL("SELECT {} FROM {}").format(
        sql.SQL(", ").join(sql.SQL("{}::text").format(sql.Identifier(c)) for c in columns),
        sql.Identifier(schema_name, table)))
    df = pd.DataFrame(cur.fetchall(), columns=columns, dtype=object)
    return df.where(df.notna(), "").astype(str)


def temp_table(cur, name, columns, rows):
    """A text-only temp table, dropped at the end of the transaction."""
    from psycopg2 import sql
    from psycopg2.extras import execute_values
    cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))
    cur.execute(sql.SQL("CREATE TEMP TABLE {} ({}) ON COMMIT DROP").format(
        sql.Identifier(name), sql.SQL(", ").join(sql.SQL("{} text").format(sql.Identifier(c)) for c in columns)))
    if rows:
        execute_values(cur, sql.SQL("INSERT INTO {} VALUES %s").format(sql.Identifier(name)).as_string(cur.connection),
                       rows, page_size=5000)
